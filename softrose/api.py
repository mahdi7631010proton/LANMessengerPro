"""Local HTTP API and event stream consumed by the desktop window."""

from __future__ import annotations

import json
import mimetypes
import os
import queue
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import APP_NAME, APP_VERSION, BROADCAST_CONV
from .service import LiveSource, Service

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


class Context:
    def __init__(self, service: Service, web_dir: Path, token: str) -> None:
        self.service = service
        self.web_dir = web_dir.resolve()
        self.token = token
        self.on_focus: Optional[Callable[[], None]] = None
        self.on_settings: Optional[Callable[[Dict[str, Any]], None]] = None
        self.last_beat = 0.0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SoftRose/" + APP_VERSION

    @property
    def ctx(self) -> Context:
        return self.server.ctx

    def log_message(self, format: str, *args: Any) -> None:
        return

    # ------------------------------------------------------------------ helpers

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == "sr_token":
                return value
        return ""

    def _authorized(self) -> bool:
        token = self.ctx.token
        query = urllib.parse.urlparse(self.path).query
        supplied = urllib.parse.parse_qs(query).get("t", [""])[0]
        header = self.headers.get("X-SoftRose-Token") or ""
        cookie = self._cookie_token()
        return supplied == token or header == token or cookie == token

    def _send(self, status: int, payload: bytes, content_type: str, extra: Optional[Dict[str, str]] = None,
              cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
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
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._unread_body = 0
            return {}
        if length > limit:
            self._unread_body = length
            return {}
        raw = self.rfile.read(length)
        self._unread_body = 0
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    # ------------------------------------------------------------------ routing

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            if not self._authorized():
                self._error(403, "forbidden")
                return
            self.ctx.last_beat = time.time()
            cookie = "sr_token=%s; Path=/; SameSite=Strict; HttpOnly" % self.ctx.token
            html = (self.ctx.web_dir / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8", {"Set-Cookie": cookie})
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
        if path == "/api/state":
            self._json(200, {"ok": True, **self.ctx.service.state()})
            return
        if path == "/api/events":
            self._events()
            return
        if path == "/api/history":
            conv = query.get("conv", [""])[0]
            limit = int(query.get("limit", ["60"])[0] or 60)
            before = query.get("before", [""])[0]
            items = self.ctx.service.history(conv, limit, float(before) if before else None)
            self._json(200, {"ok": True, "messages": items})
            return
        if path == "/api/search":
            term = query.get("q", [""])[0]
            self._json(200, {"ok": True, "messages": self.ctx.service.search(term)})
            return
        if path == "/api/browse":
            try:
                info = self._folder_info(query.get("path", [""])[0])
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:
                self._json(500, {"ok": False, "error": str(exc)[:200]})
                return
            self._json(200, {"ok": True, **info})
            return
        if path == "/api/download":
            target = query.get("path", [""])[0]
            self._download(target)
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
        except Exception:
            return

    def _handle_post(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self._authorized():
            self._error(403, "forbidden")
            return
        service = self.ctx.service
        try:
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
                query = urllib.parse.parse_qs(parsed.query)
                self._upload(query)
                return
            if path == "/api/mkdir":
                body = self._body(64 * 1024)
                parent = str(body.get("path") or "")
                name = "".join(ch for ch in str(body.get("name") or "")
                               if ch not in '\\/:*?"<>|').strip().strip(".")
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
            if path == "/api/settings":
                body = self._body()
                patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
                settings = service.update_settings(patch or {})
                if self.ctx.on_settings:
                    try:
                        self.ctx.on_settings(settings)
                    except Exception:
                        pass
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
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:
            self._json(500, {"ok": False, "error": str(exc)[:200]})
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
        content_type = STATIC_TYPES.get(candidate.suffix.lower()) or mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        self._send(200, candidate.read_bytes(), content_type, cache="no-cache")

    def _download(self, path: str) -> None:
        if not path or not self.ctx.service.is_allowed_path(path):
            self._error(403, "forbidden")
            return
        target = Path(path)
        if not target.is_file():
            self._error(404, "not-found")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        payload = target.read_bytes()
        name = urllib.parse.quote(target.name)
        self._send(200, payload, content_type, {"Content-Disposition": "inline; filename*=UTF-8''" + name})

    @staticmethod
    def _rel_path(raw: str, name: str) -> str:
        """Sanitise the path of a file inside a dropped folder."""
        parts: List[str] = []
        for part in str(raw or "").replace("\\", "/").split("/"):
            part = "".join(ch for ch in part if ch not in '\\/:*?"<>|').strip().strip(".")
            if part and part not in (".", ".."):
                parts.append(part[:64])
        if not parts:
            return name
        parts[-1] = name
        return "/".join(parts)

    def _upload(self, query: Dict[str, list]) -> None:
        peer_id = query.get("peerId", [""])[0]
        name = urllib.parse.unquote(self.headers.get("X-File-Name") or "file")
        clean = os.path.basename(name)
        clean = "".join(ch for ch in clean if ch not in '\\/:*?"<>|').strip().strip(".")[:180] or "file"
        rel = self._rel_path(urllib.parse.unquote(self.headers.get("X-File-Rel") or ""), clean)
        group = "".join(ch for ch in urllib.parse.unquote(self.headers.get("X-File-Group") or "")
                        if ch.isalnum())[:32]
        root = "".join(ch for ch in urllib.parse.unquote(self.headers.get("X-File-Root") or "")
                       if ch not in '\\/:*?"<>|').strip().strip(".")[:64]
        folder = "".join(ch for ch in urllib.parse.unquote(self.headers.get("X-File-Folder") or "")
                         if ch not in '\\/:*?"<>|').strip().strip(".")[:64]
        try:
            folder_count = max(0, int(self.headers.get("X-File-Count") or 0))
        except (TypeError, ValueError):
            folder_count = 0
        try:
            folder_total = max(0, int(self.headers.get("X-File-Total") or 0))
        except (TypeError, ValueError):
            folder_total = 0
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._error(400, "empty")
            return
        # The bytes go straight from the window to the peer: no staging file in
        # the app data folder and nothing left behind once the send is over.
        source = LiveSource(length, clean)
        service = self.ctx.service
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
            if remaining:
                error = error or "upload-incomplete"
        except Exception as exc:
            error = str(exc)[:80] or "upload-failed"
        finally:
            if error:
                source.finish(error)
                service.abort_upload(source, error)
                self._unread_body = remaining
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
        """List the sub folders of a directory for the in-app folder picker.

        The picker runs inside the chat window; the old native Windows dialog
        could open behind the application window, which made it look frozen.
        """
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
        except OSError as exc:
            raise ValueError("folder-error: %s" % str(exc)[:80])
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
        self.httpd.ctx = Context(service, web_dir, token)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="softrose-http", daemon=True)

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

