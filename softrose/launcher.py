"""Desktop launcher: window lifecycle, single instance and autostart."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import logging
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional

from .api import ApiServer
from .bus import EventBus
from .config import APP_NAME, APP_VERSION, Config, data_dir
from .service import Service
from .store import Store
from .tray import TrayIcon, find_icon

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "SoftRose"
WINDOW_SIZE = "1180,800"


# --------------------------------------------------------------------- support

def setup_logging(home: Path) -> logging.Logger:
    logger = logging.getLogger("softrose")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    try:
        handler = RotatingFileHandler(str(home / "softrose.log"), maxBytes=512 * 1024,
                                      backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        pass
    encoding = (getattr(sys.stderr, "encoding", "") or "").lower().replace("-", "") if sys.stderr else ""
    if encoding in ("utf8", "cp65001"):
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(stream)
    return logger


def desktop_dir() -> Path:
    buffer = ctypes.create_unicode_buffer(260)
    try:
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buffer) == 0:
            value = buffer.value.strip()
            if value:
                return Path(value)
    except Exception:
        pass
    return Path.home() / "Desktop"


def _ps_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _shortcut_target(link: Path) -> Optional[Path]:
    """Return the existing .lnk target, or None when it is unreadable/missing."""
    script = (
        "$w = New-Object -ComObject WScript.Shell; "
        "$s = $w.CreateShortcut(" + _ps_literal(str(link)) + "); "
        "[Console]::Out.Write($s.TargetPath)"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=flags, timeout=15, check=False,
        )
    except Exception:
        return None
    value = (done.stdout or "").strip().lstrip("\ufeff")
    return Path(value) if value else None


def ensure_desktop_shortcut(home: Path, log: logging.Logger) -> None:
    """Create a per-user Desktop shortcut once when the portable exe is run."""
    if not getattr(sys, "frozen", False):
        return
    exe = Path(sys.executable).resolve()
    if exe.name.lower() != "softrose.exe":
        return
    marker = home / ".desktop-shortcut"
    try:
        if marker.read_text(encoding="utf-8").strip() == str(exe):
            return
    except OSError:
        pass
    target = desktop_dir() / "SoftRose.lnk"
    public = Path(os.environ.get("PUBLIC") or r"C:\Users\Public") / "Desktop" / "SoftRose.lnk"
    for link in (target, public):
        if not link.exists():
            continue
        pointed = _shortcut_target(link)
        if pointed is not None and pointed.exists():
            with contextlib.suppress(OSError):
                marker.write_text(str(exe), encoding="utf-8")
            return
    script = (
        "$w = New-Object -ComObject WScript.Shell; "
        "$s = $w.CreateShortcut(" + _ps_literal(str(target)) + "); "
        "$s.TargetPath = " + _ps_literal(str(exe)) + "; "
        "$s.WorkingDirectory = " + _ps_literal(str(exe.parent)) + "; "
        "$s.IconLocation = " + _ps_literal(str(exe)) + "; "
        "$s.Description = 'SoftRose Messenger'; "
        "$s.Save()"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            creationflags=flags, timeout=25, check=False,
        )
        if target.exists():
            marker.write_text(str(exe), encoding="utf-8")
            log.info("created desktop shortcut at %s", target)
        else:
            log.warning("desktop shortcut was not created")
    except Exception as exc:
        log.warning("could not create desktop shortcut: %s", exc)


def instance_path(home: Path) -> Path:
    return home / "instance.json"


def read_instance(home: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(instance_path(home).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def write_instance(home: Path, payload: Dict[str, Any]) -> None:
    target = instance_path(home)
    tmp = target.with_name("instance.json.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, target)


def clear_instance(home: Path) -> None:
    target = instance_path(home)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if int(raw.get("pid") or 0) != os.getpid():
            return
    except Exception:
        pass
    try:
        target.unlink()
    except OSError:
        pass


def is_alive(info: Dict[str, Any]) -> bool:
    try:
        url = "http://127.0.0.1:%d/api/ping" % int(info.get("port") or 0)
        with urllib.request.urlopen(url, timeout=1.5) as response:
            return int(response.status) == 200
    except Exception:
        return False


def focus_running(info: Dict[str, Any]) -> None:
    focus_window()
    try:
        request = urllib.request.Request(
            "http://127.0.0.1:%d/api/focus" % int(info.get("port") or 0),
            data=b"{}",
            method="POST",
            headers={
                "X-SoftRose-Token": str(info.get("token") or ""),
                "Content-Type": "application/json",
            },
        )
        urllib.request.urlopen(request, timeout=2.0).read()
    except Exception:
        pass


SOUND_TONES = ("1", "2", "3", "5", "6")


def play_tone(tone: str) -> None:
    """Play one of the bundled notification tones outside the browser."""
    if os.name != "nt":
        return
    tone = str(tone or "1")
    if tone not in SOUND_TONES:
        tone = "1"
    path = resource_dir("web") / "sounds" / ("notify-%s.wav" % tone)
    if not path.is_file():
        return
    try:
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        pass


class IncomingNotifier:
    """Tray toasts and tones while the window is closed or minimized."""

    def __init__(self, service: Service, cfg: Config, tray: Optional[TrayIcon],
                 stop: threading.Event, log: logging.Logger) -> None:
        self.service = service
        self.cfg = cfg
        self.tray = tray
        self.stop = stop
        self.log = log
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="softrose-notify", daemon=True)
        self._thread.start()

    def stop_listening(self) -> None:
        """The shared stop event ends the loop; used before the bus shuts down."""
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(1.5)

    def _run(self) -> None:
        channel = self.service.bus.subscribe()
        try:
            while not self.stop.is_set():
                try:
                    event = channel.get(timeout=0.5)
                except queue.Empty:
                    continue
                except Exception:
                    continue
                if not isinstance(event, dict) or event.get("type") != "message":
                    continue
                try:
                    self._handle(event.get("message") or {})
                except Exception:
                    self.log.exception("incoming notification failed")
        finally:
            self.service.bus.unsubscribe(channel)

    def _handle(self, message: Dict[str, Any]) -> None:
        if message.get("direction") != "in":
            return
        if window_mode() == "open":
            return
        lang = str(self.cfg.get("lang") or "fa")
        fa = lang == "fa"
        name = str(message.get("from_name") or "SoftRose")
        kind = str(message.get("kind") or "text")
        meta = message.get("meta") or {}
        if kind == "folder":
            body = "📁 " + str(meta.get("name") or message.get("text") or ("پوشه" if fa else "Folder"))
        elif kind == "file":
            body = "📎 " + str(meta.get("name") or message.get("text") or ("فایل" if fa else "File"))
        else:
            body = str(message.get("text") or "")
        body = body.strip() or ("پیام داری" if fa else "You have a new message")
        title = ("از طرف " + name) if fa else ("From " + name)
        if bool(self.cfg.get("notify")) and self.tray is not None:
            self.tray.notify(title, body[:255])
        if bool(self.cfg.get("sound")):
            play_tone(str(self.cfg.get("notify_sound") or "1"))


def resource_dir(name: str) -> Path:
    """Locate bundled resources both in a source checkout and in a frozen exe."""
    base = getattr(sys, "_MEIPASS", "")
    if base:
        candidate = Path(base) / "softrose" / name
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / name


def find_edge() -> Optional[str]:
    candidates: List[str] = []
    override = os.environ.get("SOFTROSE_EDGE", "").strip()
    if override:
        candidates.append(override)
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
            ) as key:
                candidates.append(str(winreg.QueryValue(key, None)))
        except OSError:
            pass
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def open_window(url: str, home: Path) -> Optional[subprocess.Popen]:
    edge = find_edge()
    if edge:
        profile = home / "browser"
        profile.mkdir(parents=True, exist_ok=True)
        flags = [
            edge,
            "--app=" + url,
            "--user-data-dir=" + str(profile),
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate,msEdgeIdentityFeatures",
            "--window-size=" + WINDOW_SIZE,
            "--allow-file-access-from-files",
        ]
        try:
            return subprocess.Popen(flags, close_fds=True)
        except OSError:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return None


def find_windows() -> List[int]:
    """Return top-level window handles whose title mentions SoftRose."""
    if os.name != "nt":
        return []
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return []
    found: List[int] = []

    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip().lower()
            if "softrose messenger" in title and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
        return True

    try:
        proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(callback)
        user32.EnumWindows(proc, 0)
    except Exception:
        return []
    return found


def focus_window() -> bool:
    """Bring an existing SoftRose window (also minimized) to the front."""
    try:
        user32 = ctypes.windll.user32
        windows = find_windows()
        if not windows:
            return False
        hwnd = windows[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.ShowWindow(hwnd, 5)      # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def window_mode() -> str:
    """Return "open", "minimized" or "closed" for the desktop window."""
    if os.name != "nt":
        return "open"
    windows = find_windows()
    if not windows:
        return "closed"
    try:
        user32 = ctypes.windll.user32
        if all(user32.IsIconic(hwnd) for hwnd in windows):
            return "minimized"
    except Exception:
        pass
    return "open"


def close_windows() -> None:
    """Ask the Edge app window to close (used when quitting from the tray)."""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        for hwnd in find_windows():
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
    except Exception:
        pass


def autostart_command() -> str:
    """Command line that starts SoftRose hidden in the notification area."""
    if getattr(sys, "frozen", False):
        return '"%s" --minimized' % sys.executable
    script = Path(__file__).resolve().parent.parent / "run.py"
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    exe = windowless if windowless.is_file() else python
    return '"%s" "%s" --minimized' % (exe, script)


def sync_autostart(enabled: bool) -> None:
    if os.name != "nt":
        return
    try:
        import winreg
    except ImportError:
        return
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


class WindowManager:
    """Opens the Edge app window and remembers whether it is still alive."""

    def __init__(self, home: Path, url: str, log: logging.Logger) -> None:
        self.home = home
        self.url = url
        self.log = log
        self.tray: Optional[TrayIcon] = None
        self._proc: Optional[subprocess.Popen] = None
        self._last_open = 0.0
        self._lock = threading.Lock()

    def is_open(self) -> bool:
        return bool(find_windows())

    def open(self) -> bool:
        with self._lock:
            if focus_window():
                return True
            # Two quick shortcut launches can both reach this point before the
            # new Edge window exists. Keep one pending open instead of two.
            if self._proc is not None and self._proc.poll() is None and time.time() - self._last_open < 4.0:
                return True
            self._last_open = time.time()
            self._proc = open_window(self.url, self.home)
            if self._proc is None:
                self.log.warning("could not open a browser window")
                return False
            self.log.info("window requested")
            return True

    def focus_or_open(self) -> None:
        if not focus_window():
            self.open()


def build_tray(cfg: Config, wm: WindowManager, stop: threading.Event,
               log: logging.Logger) -> Optional[TrayIcon]:
    if os.name != "nt":
        return None
    lang = str(cfg.get("lang") or "fa")
    if lang == "fa":
        open_label = "باز کردن SoftRose"
        exit_label = "خروج از SoftRose"
        notice = "SoftRose هنوز در سینی سیستم اجرا می‌شود."
    else:
        open_label = "Open SoftRose"
        exit_label = "Exit SoftRose"
        notice = "SoftRose is still running in the notification area."
    tray = TrayIcon(APP_NAME, find_icon(), open_label, exit_label,
                    on_open=wm.focus_or_open, on_exit=stop.set)
    tray.notice = notice
    if tray.start():
        log.info("notification-area icon ready")
        return tray
    log.warning("could not create the notification-area icon")
    return None


def watch_windows(stop: threading.Event, keep_alive: bool,
                  log: logging.Logger, tray: Optional[TrayIcon]) -> None:
    """Show the close notice exactly once when the window disappears.

    Only the real window handle is used here. A final heartbeat from the page
    while Edge shuts down must not trigger the notice a second time.
    """
    closed = False
    had_window = False
    while not stop.wait(1.0):
        windows = find_windows()
        if windows:
            had_window = True
            closed = False
            continue
        if not had_window or closed:
            continue
        closed = True
        if not keep_alive:
            stop.set()
            return
        log.info("window closed; staying in the notification area")
        if tray is not None:
            tray.notify(APP_NAME, getattr(tray, "notice", "SoftRose is still running."))


# ------------------------------------------------------------------------ main

def parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="softrose", description=APP_NAME + " " + APP_VERSION)
    parser.add_argument("--headless", action="store_true",
                        help="run without opening the desktop window")
    parser.add_argument("--no-window", action="store_true", help="alias for --headless")
    parser.add_argument("--minimized", action="store_true",
                        help="start hidden in the notification area (used by autostart)")
    parser.add_argument("--no-tray", action="store_true", help="do not create a notification-area icon")
    parser.add_argument("--port", type=int, default=0, help="local UI port (0 = automatic)")
    parser.add_argument("--home", default="", help="data folder (default: %%APPDATA%%\\SoftRose)")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.home:
        os.environ["SOFTROSE_HOME"] = args.home
    home = data_dir()
    log = setup_logging(home)
    if args.version:
        print(APP_NAME + " " + APP_VERSION)
        return 0

    info = read_instance(home)
    if info and is_alive(info):
        log.info("already running on port %s", info.get("port"))
        focus_running(info)
        return 0
    if info:
        clear_instance(home)

    cfg = Config()
    store = Store(home / "messages.db")
    service = Service(cfg, store, EventBus())
    token = secrets.token_urlsafe(24)
    base_port = max(0, int(args.port))
    server = None
    for attempt in range(12):
        try:
            server = ApiServer(service, resource_dir("web"), token,
                               port=base_port + attempt)
            break
        except OSError as exc:
            log.warning("local port %d unavailable: %s", base_port + attempt, exc)
    if server is None:
        log.error("could not bind a local UI port")
        store.close()
        return 1
    stop = threading.Event()
    wm = WindowManager(home, server.url(token), log)
    server.set_focus_handler(wm.focus_or_open)
    server.set_settings_handler(
        lambda settings: sync_autostart(bool(settings.get("start_with_windows")))
    )

    tray: Optional[TrayIcon] = None
    notifier: Optional[IncomingNotifier] = None
    code = 0
    try:
        service.start()
        server.start()
        write_instance(home, {"pid": os.getpid(), "port": server.port,
                              "token": token, "started": time.time()})
        sync_autostart(bool(cfg.get("start_with_windows")))
        if not (args.headless or args.no_window):
            if not args.no_tray:
                tray = build_tray(cfg, wm, stop, log)
                wm.tray = tray
            threading.Thread(target=ensure_desktop_shortcut, args=(home, log),
                             name="softrose-shortcut", daemon=True).start()
            notifier = IncomingNotifier(service, cfg, tray, stop, log)
            notifier.start()
            if tray is not None and args.minimized:
                log.info("started in the notification area")
            else:
                wm.open()
            threading.Thread(target=watch_windows,
                             args=(stop, tray is not None, log, tray),
                             name="softrose-watch", daemon=True).start()
        log.info("ready at %s", server.url(token))
        if service.last_error:
            log.error("network error: %s", service.last_error)
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    except Exception:
        log.exception("launcher failed")
        code = 1
    finally:
        stop.set()
        if notifier is not None:
            notifier.stop_listening()
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        close_windows()
        for closer in (server.stop, service.shutdown, store.close):
            try:
                closer()
            except Exception:
                pass
        clear_instance(home)
        log.info("stopped")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
