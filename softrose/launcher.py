"""Desktop launcher for LAN Messenger Pro.

Manages the local UI server, Edge application window, single-instance state,
Windows autostart, desktop shortcut, notification-area icon and notifications.
"""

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
from .config import APP_NAME, APP_SLUG, APP_VERSION, Config, data_dir
from .service import Service
from .store import Store
from .tray import TrayIcon, find_icon

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = APP_SLUG
WINDOW_SIZE = "1180,800"
EXECUTABLE_NAME = APP_SLUG + ".exe"
LOG_FILE_NAME = "lanmessenger-pro.log"
WINDOW_TITLE_FRAGMENT = APP_NAME.casefold()

LEGACY_HOME_ENV = "SOFTROSE_HOME"
HOME_ENV = "LANMESSENGERPRO_HOME"
SHORT_HOME_ENV = "LMP_HOME"

EDGE_ENV = "LANMESSENGERPRO_EDGE"
SHORT_EDGE_ENV = "LMP_EDGE"
LEGACY_EDGE_ENV = "SOFTROSE_EDGE"


# --------------------------------------------------------------------- support

def setup_logging(home: Path) -> logging.Logger:
    """Configure the application logger once."""

    logger = logging.getLogger("lanmessenger")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)

    try:
        home.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            str(home / LOG_FILE_NAME),
            maxBytes=512 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)
    except OSError:
        pass

    encoding = (
        (getattr(sys.stderr, "encoding", "") or "")
        .lower()
        .replace("-", "")
        if sys.stderr
        else ""
    )
    if encoding in ("utf8", "cp65001"):
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(stream)

    return logger


def desktop_dir() -> Path:
    """Return the current user's Windows Desktop folder."""

    buffer = ctypes.create_unicode_buffer(260)
    try:
        if ctypes.windll.shell32.SHGetFolderPathW(
            None, 0x10, None, 0, buffer
        ) == 0:
            value = buffer.value.strip()
            if value:
                return Path(value)
    except Exception:
        pass

    return Path.home() / "Desktop"


def _ps_literal(value: str) -> str:
    """Quote a string as a single-quoted PowerShell literal."""

    return "'" + value.replace("'", "''") + "'"


def _shortcut_target(link: Path) -> Optional[Path]:
    """Return a shortcut's target, or None if it cannot be read."""

    script = (
        "$w = New-Object -ComObject WScript.Shell; "
        "$s = $w.CreateShortcut(" + _ps_literal(str(link)) + "); "
        "[Console]::Out.Write($s.TargetPath)"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        done = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
            timeout=15,
            check=False,
        )
    except Exception:
        return None

    value = (done.stdout or "").strip().lstrip("\ufeff")
    return Path(value) if value else None


def ensure_desktop_shortcut(home: Path, log: logging.Logger) -> None:
    """Create the current user's desktop shortcut for the frozen executable."""

    if not getattr(sys, "frozen", False):
        return

    exe = Path(sys.executable).resolve()
    if exe.name.casefold() != EXECUTABLE_NAME.casefold():
        return

    marker = home / ".desktop-shortcut"
    try:
        if marker.read_text(encoding="utf-8").strip() == str(exe):
            return
    except OSError:
        pass

    shortcut_name = APP_NAME + ".lnk"
    user_link = desktop_dir() / shortcut_name
    public_link = (
        Path(os.environ.get("PUBLIC") or r"C:\Users\Public")
        / "Desktop"
        / shortcut_name
    )

    for link in (user_link, public_link):
        if not link.exists():
            continue

        pointed = _shortcut_target(link)
        if pointed is not None and pointed.exists():
            try:
                if pointed.resolve() == exe:
                    with contextlib.suppress(OSError):
                        marker.write_text(str(exe), encoding="utf-8")
                    return
            except OSError:
                pass

    script = (
        "$w = New-Object -ComObject WScript.Shell; "
        "$s = $w.CreateShortcut(" + _ps_literal(str(user_link)) + "); "
        "$s.TargetPath = " + _ps_literal(str(exe)) + "; "
        "$s.WorkingDirectory = " + _ps_literal(str(exe.parent)) + "; "
        "$s.IconLocation = " + _ps_literal(str(exe)) + "; "
        "$s.Description = " + _ps_literal(APP_NAME) + "; "
        "$s.Save()"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            creationflags=flags,
            timeout=25,
            check=False,
        )

        if user_link.exists():
            marker.write_text(str(exe), encoding="utf-8")
            log.info("created desktop shortcut at %s", user_link)
        else:
            log.warning("desktop shortcut was not created")
    except Exception as exc:
        log.warning("could not create desktop shortcut: %s", exc)


def instance_path(home: Path) -> Path:
    """Return the per-user single-instance state file."""

    return home / "instance.json"


def read_instance(home: Path) -> Dict[str, Any]:
    """Read the previous running-instance record."""

    try:
        raw = json.loads(instance_path(home).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def write_instance(home: Path, payload: Dict[str, Any]) -> None:
    """Atomically write the running-instance record."""

    target = instance_path(home)
    tmp = target.with_name("instance.json.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, target)


def clear_instance(home: Path) -> None:
    """Remove this process's running-instance record."""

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
    """Check whether a recorded local API server is still running."""

    try:
        port = int(info.get("port") or 0)
        if port <= 0:
            return False

        url = "http://127.0.0.1:%d/api/ping" % port
        with urllib.request.urlopen(url, timeout=1.5) as response:
            return int(response.status) == 200
    except Exception:
        return False


def focus_running(info: Dict[str, Any]) -> None:
    """Focus the already-running instance through its authenticated API."""

    focus_window()

    try:
        port = int(info.get("port") or 0)
        token = str(info.get("token") or "")
        origin = "http://127.0.0.1:%d" % port

        request = urllib.request.Request(
            origin + "/api/focus",
            data=b"{}",
            method="POST",
            headers={
                "X-LMP-Token": token,
                "Content-Type": "application/json",
                "Origin": origin,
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

        winsound.PlaySound(
            str(path),
            winsound.SND_FILENAME
            | winsound.SND_ASYNC
            | winsound.SND_NODEFAULT,
        )
    except Exception:
        pass


class IncomingNotifier:
    """Show tray notifications while the desktop window is closed or minimized."""

    def __init__(
        self,
        service: Service,
        cfg: Config,
        tray: Optional[TrayIcon],
        stop: threading.Event,
        log: logging.Logger,
    ) -> None:
        self.service = service
        self.cfg = cfg
        self.tray = tray
        self.stop = stop
        self.log = log
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run,
            name="lanmessengerpro-notify",
            daemon=True,
        )
        self._thread.start()

    def stop_listening(self) -> None:
        """Wait briefly for the notification listener to stop."""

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

                if (
                    not isinstance(event, dict)
                    or event.get("type") != "message"
                ):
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
        name = str(message.get("from_name") or APP_NAME)
        kind = str(message.get("kind") or "text")
        meta = message.get("meta") or {}

        if kind == "folder":
            body = "📁 " + str(
                meta.get("name")
                or message.get("text")
                or ("پوشه" if fa else "Folder")
            )
        elif kind == "file":
            body = "📎 " + str(
                meta.get("name")
                or message.get("text")
                or ("فایل" if fa else "File")
            )
        else:
            body = str(message.get("text") or "")

        body = body.strip() or (
            "پیام جدیدی دارید" if fa else "You have a new message"
        )
        title = ("از طرف " + name) if fa else ("From " + name)

        if bool(self.cfg.get("notify")) and self.tray is not None:
            self.tray.notify(title, body[:255])

        if bool(self.cfg.get("sound")):
            play_tone(str(self.cfg.get("notify_sound") or "1"))


def resource_dir(name: str) -> Path:
    """Locate bundled resources in source and frozen builds.

    Both package folder names are checked during the one-time migration from
    ``softrose`` to ``lanmessenger``.
    """

    frozen_base = getattr(sys, "_MEIPASS", "")
    if frozen_base:
        base = Path(frozen_base)
        candidates = (
            base / "lanmessenger" / name,
            base / "softrose" / name,
            base / name,
        )
        for candidate in candidates:
            if candidate.exists():
                return candidate

    return Path(__file__).resolve().parent / name


def find_edge() -> Optional[str]:
    """Locate Microsoft Edge, allowing an explicit environment override."""

    candidates: List[str] = []

    for env_name in (EDGE_ENV, SHORT_EDGE_ENV, LEGACY_EDGE_ENV):
        override = os.environ.get(env_name, "").strip()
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

        for base in (
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("ProgramFiles"),
            os.environ.get("LOCALAPPDATA"),
        ):
            if base:
                candidates.append(
                    os.path.join(
                        base,
                        "Microsoft",
                        "Edge",
                        "Application",
                        "msedge.exe",
                    )
                )

    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate

    return None


def open_window(url: str, home: Path) -> Optional[subprocess.Popen]:
    """Open the local UI as an Edge application window."""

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
    """Return visible top-level windows belonging to LAN Messenger Pro."""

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
            title = buffer.value.strip().casefold()

            if (
                WINDOW_TITLE_FRAGMENT in title
                and user32.IsWindowVisible(hwnd)
            ):
                found.append(hwnd)

        return True

    try:
        proc = ctypes.WINFUNCTYPE(
            ctypes.c_bool,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )(callback)
        user32.EnumWindows(proc, 0)
    except Exception:
        return []

    return found


def focus_window() -> bool:
    """Bring an existing LAN Messenger Pro window to the foreground."""

    if os.name != "nt":
        return False

    try:
        user32 = ctypes.windll.user32
        windows = find_windows()
        if not windows:
            return False

        hwnd = windows[0]

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE

        user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def window_mode() -> str:
    """Return ``open``, ``minimized`` or ``closed`` for the desktop window."""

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
    """Ask every LAN Messenger Pro Edge window to close."""

    if os.name != "nt":
        return

    try:
        user32 = ctypes.windll.user32
        for hwnd in find_windows():
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
    except Exception:
        pass


def autostart_command() -> str:
    """Return the Windows command used for per-user autostart."""

    if getattr(sys, "frozen", False):
        return '"%s" --minimized' % sys.executable

    script = Path(__file__).resolve().parent.parent / "run.py"
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    executable = windowless if windowless.is_file() else python

    return '"%s" "%s" --minimized' % (executable, script)


def sync_autostart(enabled: bool) -> None:
    """Synchronize the current user's Windows Run registry value."""

    if os.name != "nt":
        return

    try:
        import winreg
    except ImportError:
        return

    try:
        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY,
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key,
                    RUN_VALUE,
                    0,
                    winreg.REG_SZ,
                    autostart_command(),
                )
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


class WindowManager:
    """Open, focus and track the Edge application window."""

    def __init__(
        self,
        home: Path,
        url: str,
        log: logging.Logger,
    ) -> None:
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

            if (
                self._proc is not None
                and self._proc.poll() is None
                and time.time() - self._last_open < 4.0
            ):
                return True

            self._last_open = time.time()
            self._proc = open_window(self.url, self.home)

            if self._proc is None:
                self.log.warning(
                    "Edge application window was unavailable; "
                    "the system browser was requested"
                )
                return False

            self.log.info("window requested")
            return True

    def focus_or_open(self) -> None:
        if not focus_window():
            self.open()


def build_tray(
    cfg: Config,
    wm: WindowManager,
    stop: threading.Event,
    log: logging.Logger,
) -> Optional[TrayIcon]:
    """Create the Windows notification-area icon."""

    if os.name != "nt":
        return None

    lang = str(cfg.get("lang") or "fa")

    if lang == "fa":
        open_label = "باز کردن " + APP_NAME
        exit_label = "خروج از " + APP_NAME
        notice = APP_NAME + " هنوز در سینی سیستم اجرا می‌شود."
    else:
        open_label = "Open " + APP_NAME
        exit_label = "Exit " + APP_NAME
        notice = APP_NAME + " is still running in the notification area."

    tray = TrayIcon(
        APP_NAME,
        find_icon(),
        open_label,
        exit_label,
        on_open=wm.focus_or_open,
        on_exit=stop.set,
    )
    tray.notice = notice

    if tray.start():
        log.info("notification-area icon ready")
        return tray

    log.warning("could not create the notification-area icon")
    return None


def watch_windows(
    stop: threading.Event,
    keep_alive: bool,
    log: logging.Logger,
    tray: Optional[TrayIcon],
) -> None:
    """Watch for the desktop window closing.

    When a tray icon exists, closing the Edge window keeps the application
    running and displays one short notification. Without a tray icon, closing
    the window stops the application.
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
            fallback = (
                APP_NAME
                + " is still running in the notification area."
            )
            tray.notify(
                APP_NAME,
                getattr(tray, "notice", fallback),
            )


# ------------------------------------------------------------------------ main

def parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    """Parse command-line arguments."""

    parser = argparse.ArgumentParser(
        prog=APP_SLUG,
        description=APP_NAME + " " + APP_VERSION,
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="run without opening the desktop window",
    )
    parser.add_argument(
        "--no-window",
        action="store_true",
        help="alias for --headless",
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="start hidden in the notification area",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="do not create a notification-area icon",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="local UI port (0 = automatic)",
    )
    parser.add_argument(
        "--home",
        default="",
        help=r"data folder (default: %APPDATA%\LANMessengerPro)",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="print the version and exit",
    )
    return parser.parse_args(argv)


def _set_home_override(path: str) -> None:
    """Expose an explicit data folder to new and transitional configurations."""

    if not path:
        return

    os.environ[HOME_ENV] = path
    os.environ[SHORT_HOME_ENV] = path

    # Kept only until the package/config migration is complete. It allows this
    # launcher to work with an older local config.py during staged replacement.
    os.environ[LEGACY_HOME_ENV] = path


def main(argv: Optional[List[str]] = None) -> int:
    """Start LAN Messenger Pro."""

    args = parse_args(argv)
    _set_home_override(args.home)

    home = data_dir()
    home.mkdir(parents=True, exist_ok=True)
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

    token = secrets.token_urlsafe(32)
    base_port = max(0, int(args.port))
    server: Optional[ApiServer] = None

    for attempt in range(12):
        port = 0 if base_port == 0 else base_port + attempt
        try:
            server = ApiServer(
                service,
                resource_dir("web"),
                token,
                port=port,
            )
            break
        except OSError as exc:
            log.warning(
                "local UI port %d unavailable: %s",
                port,
                exc,
            )

    if server is None:
        log.error("could not bind a local UI port")
        store.close()
        return 1

    stop = threading.Event()
    wm = WindowManager(home, server.url(token), log)

    server.set_focus_handler(wm.focus_or_open)
    server.set_settings_handler(
        lambda settings: sync_autostart(
            bool(settings.get("start_with_windows"))
        )
    )

    tray: Optional[TrayIcon] = None
    notifier: Optional[IncomingNotifier] = None
    code = 0

    try:
        service.start()
        server.start()

        write_instance(
            home,
            {
                "app": APP_SLUG,
                "version": APP_VERSION,
                "pid": os.getpid(),
                "port": server.port,
                "token": token,
                "started": time.time(),
            },
        )

        sync_autostart(bool(cfg.get("start_with_windows")))

        if not (args.headless or args.no_window):
            if not args.no_tray:
                tray = build_tray(cfg, wm, stop, log)
                wm.tray = tray

            threading.Thread(
                target=ensure_desktop_shortcut,
                args=(home, log),
                name="lanmessengerpro-shortcut",
                daemon=True,
            ).start()

            notifier = IncomingNotifier(
                service,
                cfg,
                tray,
                stop,
                log,
            )
            notifier.start()

            if tray is not None and args.minimized:
                log.info("started in the notification area")
            else:
                wm.open()

            threading.Thread(
                target=watch_windows,
                args=(stop, tray is not None, log, tray),
                name="lanmessengerpro-watch",
                daemon=True,
            ).start()

        log.info("ready at http://127.0.0.1:%d/", server.port)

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

        for closer in (
            server.stop,
            service.shutdown,
            store.close,
        ):
            try:
                closer()
            except Exception:
                pass

        clear_instance(home)
        log.info("stopped")

    return code


if __name__ == "__main__":
    raise SystemExit(main())