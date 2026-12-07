"""Local HTTP API and event stream consumed by the desktop window.

Hardening compared with the first version:

* the access token is accepted in the URL only for the very first page load,
  which immediately swaps it for an HttpOnly cookie and redirects to a clean
  URL; every API call needs the cookie or the token header, never ``?t=``;
* the token is compared in constant time;
* the Host header must be the loopback address and port of this server
  (blocks DNS-rebinding), and every POST with an Origin must come from it
  (blocks cross-site requests);
* failed logins and mutating calls are rate limited;
* uploads are limited to the configured maximum file size;
* downloads are streamed, and anything that a browser could execute is sent
  as an attachment inside a sandbox;
* internal errors are logged, and the window only gets a generic message;
* new routes for the trusted-device list (approve, block, forget).
"""

from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
import queue
import threading
import time
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from .config import APP_NAME, APP_VERSION, BROADCAST_CONV
from .service import LiveSource, Service

log = logging.getLogger("lanmsgr.api")

COOKIE_NAME = "lmp_token"
TOKEN_HEADERS = ("X-LMP-Token", "X-SoftRose-Token")  # the second one keeps the current web files working

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".webp": "image/webp",
}

# A browser may show these inline; everything else is downloaded, never run.
INLINE_TYPES = (
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
    "application/pdf", "audio/", "video/",
)

PAGE_CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob: data:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

# Calls that fire constantly and must not be counted by the rate limiter.
UNLIMITED = {"/api/beat", "/api/typing", "/api/read", "/api/upload", "/api/focus"}


class RateLimiter:
    """Sliding window counter, shared by all handler threads."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self._hits: Deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._hits and now - self._hits[0] > self.window:
                self._hits.popleft()
            if len(self._hits) >= self.limit:
                return False
            self._hits.append(now)
            return True

    def peek(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._hits and now - self._hits[0] > self.window:
                self._hits.popleft()
            return len(self._hits) < self.limit


class Context:
    def __init__(self, service: Service, web_dir: Path, token: str, port: int = 0) -> None:
        self.service = service
        self.web_dir = web_dir.resolve()
        self.token = token
        self.port = port
        self.on_focus: Optional[Callable[[], None]] = None
        self.on_settings: Optional[Callable[[Dict[str, Any]], None]] = None
        self.last_beat = 0.0
        self.failed_auth = RateLimiter(30, 60.0)
        self.mutations = RateLimiter(900, 60.0)

    def allowed_hosts(self) -> set:
        return {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}

    def allowed_origins(self) -> set:
        return {"http://127.0.0.1:%d" % self.port, "http://localhost:%d" % self.port}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LANMessengerPro"
    sys_version = ""

    @property
    def ctx(self) -> Context:
        return self.server.ctx

    def version_string(self) -> str:
        return "LANMessengerPro"

    def log_message(self, format: str, *args: Any) -> None:
        return

    # ------------------------------------------------------------------ helpers

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == COOKIE_NAME:
                return value
        return ""

    @staticmethod
    def _same(a: str, b: str) -> bool:
        return hmac.compare_digest(a.encode("utf-8", "ignore"), b.encode("utf-8", "ignore"))

    def _authorized(self, allow_query: bool = False) -> bool:
        token = self.ctx.token
        if not self.ctx.failed_auth.peek():
            return False
        candidates = [self._cookie_token()]
        for name in TOKEN_HEADERS:
            candidates.append(self.headers.get(name) or "")
        if allow_query:
            query = urllib.parse.urlparse(self.path).query
            candidates.append(urllib.parse.parse_qs(query).get("t", [""])[0])
        if any(value and self._same(value, token) for value in candidates):
            return True
        if any(candidates):
            self.ctx.failed_auth.allow()  # count a wrong credential
        return False

    def _host_ok(self) -> bool:
        return (self.headers.get("Host") or "").lower() in self.ctx.allowed_hosts()

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True  # same-origin navigations and non-browser clients
        return origin.lower() in self.ctx.allowed_origins()

    def _send(self, status: int, payload: bytes, content_type: str,
              extra: Optional[Dict[str, str]] = None, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _json(self, status: int, data: Any, extra: Optional[Dict[str, str]] = None) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8", extra)

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"ok": False, "error": message})

    def _body(self, limit: int = 4 * 1024 * 1024) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._unread_body = 0
            return {}
        if length > limit:
            raise ValueError("body-too-large")
        raw = self.rfile.read(length)
        self._unread_body = 0
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    # ------------------------------------------------------------------ routing

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._host_ok():
            self._error(403, "bad-host")
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._serve_index(parsed)
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
            return
        if path == "/favicon.ico":
            self._serve_static("favicon.svg")
            return
        if path == "/api/ping":
            self._json(200, {"ok": True, "app": APP_NAME, "version": APP_VERSION})
            return
        if not self._authorized():
            self._error(403, "forbidden")
            return
        try:
            self._route_get(path, query)
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception:
            log.exception("GET %s failed", path)
            self._error(500, "internal-error")

    def _serve_index(self, parsed: urllib.parse.ParseResult) -> None:
        if not self._authorized(allow_query=True):
            self._error(403, "forbidden")
            return
        cookie = "%s=%s; Path=/; SameSite=Strict; HttpOnly" % (COOKIE_NAME, self.ctx.token)
        if "t" in urllib.parse.parse_qs(parsed.query):
            # First load: store the cookie and drop the token from the URL so it
            # never lands in history, logs or a screenshot.
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", cookie)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.ctx.last_beat = time.time()
        html = (self.ctx.web_dir / "index.html").read_bytes()
        self._send(200, html, "text/html; charset=utf-8",
                   {"Set-Cookie": cookie, "Content-Security-Policy": PAGE_CSP})

    def _route_get(self, path: str, query: Dict[str, List[str]]) -> None:
        service = self.ctx.service
        if path == "/api/state":
            self._json(200, {"ok": True, **service.state()})
            return
        if path == "/api/events":
            self._events()
            return
        if path == "/api/history":
            conv = query.get("conv", [""])[0]
            try:
                limit = int(query.get("limit", ["60"])[0] or 60)
                before = query.get("before", [""])[0]
                before_value = float(before) if before else None
            except ValueError:
                raise ValueError("bad-number")
            items = service.history(conv, limit, before_value)
            self._json(200, {"ok": True, "messages": items})
            return
        if path == "/api/search":
            self._json(200, {"ok": True, "messages": service.search(query.get("q", [""])[0])})
            return
        if path == "/api/devices":
            self._json(200, {"ok": True, "devices": service.devices_payload()})
            return
        if path == "/api/browse":
            self._json(200, {"ok": True, **self._folder_info(query.get("path", [""])[0])})
            return
        if path == "/api/download":
            self._download(query.get("path", [""])[0])
            return
        self._error(404, "not-found")

    def do_POST(self) -> None:
        self._unread_body = int(self.headers.get("Content-Length") or 0)
        try:
            self._handle_post()
        finally:
            self._drain_body()

    def _drain_body(self) -> None:
        remaining = getattr(self, "_unread_body", 0)
        self._unread_body = 0
        if remaining <= 0:
            return
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    return
                remaining -= len(chunk)
        except OSError:
            return

    def _handle_post(self) -> None:
        if not self._host_ok():
            self._error(403, "bad-host")
            return
        if not self._origin_ok():
            self._error(403, "bad-origin")
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self._authorized():
            self._error(403, "forbidden")
            return
        if path not in UNLIMITED and not self.ctx.mutations.allow():
            self._error(429, "too-many-requests")
            return
        try:
            self._route_post(path, parsed)
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception:
            log.exception("POST %s failed", path)
            self._error(500, "internal-error")

    def _route_post(self, path: str, parsed: urllib.parse.ParseResult) -> None:
        service = self.ctx.service
        if path == "/api/beat":
            self.ctx.last_beat = time.time()
            self._json(200, {"ok": True})
            return
        if path == "/api/send":
            body = self._body()
            created = service.send_text(str(body.get("conv") or ""), str(body.get("text") or ""),
                                         bool(body.get("broadcast")))
            self._json(200, {"ok": True, "messages": created})
            return
        if path == "/api/edit":
            body = self._body()
            updated = service.edit_message(str(body.get("id") or ""), str(body.get("text") or ""))
            self._json(200, {"ok": True, "message": updated})
            return
        if path == "/api/typing":
            body = self._body(64 * 1024)
            service.send_typing(str(body.get("peerId") or ""))
            self._json(200, {"ok": True})
            return
        if path == "/api/read":
            body = self._body(64 * 1024)
            service.mark_read(str(body.get("conv") or ""))
            self._json(200, {"ok": True})
            return
        if path == "/api/upload":
            self._upload(urllib.parse.parse_qs(parsed.query))
            return
        if path == "/api/mkdir":
            body = self._body(64 * 1024)
            parent = str(body.get("path") or "")
            name = "".join(ch for ch in str(body.get("name") or "")
                           if ch not in '\\/:*?"<>|' and ord(ch) >= 32).strip().strip(".")
            if not name:
                raise ValueError("empty-name")
            if not Path(parent).is_dir():
                raise ValueError("not-a-folder")
            target = Path(parent) / name[:64]
            target.mkdir(parents=True, exist_ok=True)
            self._json(200, {"ok": True, **self._folder_info(str(target))})
            return
        if path in ("/api/transfer/accept", "/api/transfer/decline"):
            body = self._body(64 * 1024)
            tid = str(body.get("tid") or "")
            if path.endswith("accept"):
                service.accept_file(tid)
            else:
                service.decline_file(tid)
            self._json(200, {"ok": True})
            return
        if path in ("/api/folder/accept", "/api/folder/decline"):
            body = self._body(64 * 1024)
            message_id = str(body.get("id") or "")
            if path.endswith("accept"):
                service.accept_folder(message_id)
            else:
                service.decline_folder(message_id)
            self._json(200, {"ok": True})
            return
        if path == "/api/devices/trust":
            body = self._body(64 * 1024)
            device = service.set_device_trust(str(body.get("id") or ""), str(body.get("status") or ""))
            self._json(200, {"ok": True, "device": device})
            return
        if path == "/api/devices/forget":
            body = self._body(64 * 1024)
            service.forget_device(str(body.get("id") or ""))
            self._json(200, {"ok": True})
            return
        if path == "/api/settings":
            body = self._body()
            patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
            settings = service.update_settings(patch or {})
            if self.ctx.on_settings:
                try:
                    self.ctx.on_settings(settings)
                except Exception:
                    log.exception("settings handler failed")
            self._json(200, {"ok": True, "settings": settings})
            return
        if path == "/api/open":
            body = self._body(64 * 1024)
            service.open_path(str(body.get("path") or ""), bool(body.get("reveal")))
            self._json(200, {"ok": True})
            return
        if path == "/api/clear":
            body = self._body(64 * 1024)
            service.store.clear_history(str(body.get("conv") or ""))
            self._json(200, {"ok": True})
            return
        if path == "/api/focus":
            if self.ctx.on_focus:
                self.ctx.on_focus()
            self._json(200, {"ok": True})
            return
        self._error(404, "not-found")

    # ------------------------------------------------------------------ payloads

    def _serve_static(self, relative: str) -> None:
        relative = urllib.parse.unquote(relative)
        candidate = (self.ctx.web_dir / relative).resolve()
        try:
            candidate.relative_to(self.ctx.web_dir)
        except ValueError:
            self._error(403, "forbidden")
            return
        if not candidate.is_file():
            self._error(404, "not-found")
            return
        content_type = (STATIC_TYPES.get(candidate.suffix.lower())
                        or mimetypes.guess_type(candidate.name)[0]
                        or "application/octet-stream")
        self._send(200, candidate.read_bytes(), content_type, cache="no-cache")

    def _download(self, path: str) -> None:
        if not path or not self.ctx.service.is_allowed_path(path):
            self._error(403, "forbidden")
            return
        target = Path(path)
        if not target.is_file() or target.is_symlink():
            self._error(404, "not-found")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        inline = any(content_type == kind or (kind.endswith("/") and content_type.startswith(kind))
                     for kind in INLINE_TYPES)
        if not inline:
            content_type = "application/octet-stream"
        name = urllib.parse.quote(target.name)
        disposition = ("inline" if inline else "attachment") + "; filename*=UTF-8''" + name
        try:
            size = target.stat().st_size
            handle = target.open("rb")
        except OSError:
            self._error(404, "not-found")
            return
        with handle:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", disposition)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                while True:
                    chunk = handle.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                self.close_connection = True

    @staticmethod
    def _clean_part(value: str, limit: int = 64) -> str:
        return "".join(ch for ch in str(value or "")
                       if ch not in '\\/:*?"<>|' and ord(ch) >= 32).strip().strip(".")[:limit]

    @classmethod
    def _rel_path(cls, raw: str, name: str) -> str:
        """Sanitise the path of a file inside a dropped folder."""
        parts: List[str] = []
        for part in str(raw or "").replace("\\", "/").split("/"):
            part = cls._clean_part(part)
            if part and part not in (".", ".."):
                parts.append(part)
        if not parts:
            return name
        parts = parts[:24]
        parts[-1] = name
        return "/".join(parts)

    def _upload(self, query: Dict[str, List[str]]) -> None:
        service = self.ctx.service
        peer_id = query.get("peerId", [""])[0]
        name = urllib.parse.unquote(self.headers.get("X-File-Name") or "file")
        clean = self._clean_part(os.path.basename(name), 180) or "file"
        rel = self._rel_path(urllib.parse.unquote(self.headers.get("X-File-Rel") or ""), clean)
        group = "".join(ch for ch in urllib.parse.unquote(self.headers.get("X-File-Group") or "")
                        if ch.isalnum())[:32]
        root = self._clean_part(urllib.parse.unquote(self.headers.get("X-File-Root") or ""))
        folder = self._clean_part(urllib.parse.unquote(self.headers.get("X-File-Folder") or ""))
        try:
            folder_count = max(0, int(self.headers.get("X-File-Count") or 0))
        except (TypeError, ValueError):
            folder_count = 0
        try:
            folder_total = max(0, int(self.headers.get("X-File-Total") or 0))
        except (TypeError, ValueError):
            folder_total = 0
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._error(400, "empty")
            return
        if length > service.max_file_bytes():
            # Do not read gigabytes just to refuse them.
            self._unread_body = 0
            self.close_connection = True
            self._error(413, "file-too-large")
            return
        # The bytes go straight from the window to the peer: no staging file in
        # the app data folder and nothing left behind once the send is over.
        source = LiveSource(length, clean)
        try:
            upload = service.begin_upload(peer_id, source, clean, length,
                                          broadcast=(peer_id == BROADCAST_CONV),
                                          group=group, root=root, rel=rel,
                                          folder=folder, count=folder_count,
                                          total=folder_total)
        except ValueError as exc:
            source.dispose()
            self._error(400, str(exc))
            return
        except Exception:
            log.exception("upload rejected")
            source.dispose()
            self._error(500, "upload-rejected")
            return
        self._unread_body = 0
        remaining = length
        error = ""
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    error = "upload-interrupted"
                    break
                source.add(chunk)
                remaining -= len(chunk)
        except OSError as exc:
            error = str(exc)[:80] or "upload-failed"
        finally:
            if error:
                source.finish(error)
                service.abort_upload(source, error)
                self.close_connection = True
            else:
                source.finish()
        if error:
            self._error(500, error)
            return
        self._json(200, {"ok": True, "messages": upload["messages"]})

    @staticmethod
    def _drives() -> List[Dict[str, str]]:
        if os.name != "nt":
            return [{"name": "/", "path": "/"}]
        drives = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = letter + ":\\"
            if os.path.isdir(root):
                drives.append({"name": letter + ":", "path": root})
        return drives

    def _folder_info(self, raw: str) -> Dict[str, Any]:
        """List the sub folders of a directory for the in-app folder picker."""
        try:
            target = Path(str(raw or "").strip() or Path.home()).expanduser()
        except (OSError, ValueError):
            raise ValueError("not-a-folder")
        if not target.is_dir():
            raise ValueError("not-a-folder")
        entries: List[Dict[str, str]] = []
        try:
            with os.scandir(target) as scan:
                for entry in scan:
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    entries.append({"name": entry.name, "path": entry.path})
        except PermissionError:
            raise ValueError("folder-denied")
        except OSError:
            raise ValueError("folder-error")
        entries.sort(key=lambda item: item["name"].lower())
        parent = target.parent
        return {
            "path": str(target),
            "parent": "" if parent == target else str(parent),
            "home": str(Path.home()),
            "dirs": entries[:500],
            "drives": self._drives(),
        }

    def _events(self) -> None:
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        channel = self.ctx.service.bus.subscribe()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    event = channel.get(timeout=15.0)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                data = json.dumps(event, ensure_ascii=False)
                self.wfile.write(("data: " + data + "\n\n").encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.ctx.service.bus.unsubscribe(channel)


class _LocalServer(ThreadingHTTPServer):
    # Windows honours SO_REUSEADDR by letting a second process bind the same
    # port, which would silently split the UI between two servers.
    allow_reuse_address = False
    daemon_threads = True


class ApiServer:
    def __init__(self, service: Service, web_dir: Path, token: str, port: int = 0) -> None:
        self.httpd = _LocalServer(("127.0.0.1", port), Handler)
        self.port = self.httpd.server_address[1]
        self.httpd.ctx = Context(service, web_dir, token, self.port)
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="lanmsgr-http", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def set_focus_handler(self, callback: Callable[[], None]) -> None:
        self.httpd.ctx.on_focus = callback

    def set_settings_handler(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        self.httpd.ctx.on_settings = callback

    @property
    def last_beat(self) -> float:
        return self.httpd.ctx.last_beat

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def url(self, token: str) -> str:
        return "http://127.0.0.1:%d/?t=%s" % (self.port, token)