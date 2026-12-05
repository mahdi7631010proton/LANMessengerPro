"""Configuration and filesystem locations for SoftRose Messenger."""

from __future__ import annotations

import getpass
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict

APP_NAME = "SoftRose Messenger"
APP_VERSION = "1.0.0"
PROTOCOL_VERSION = 1
BROADCAST_CONV = "broadcast"


def data_dir() -> Path:
    override = os.environ.get("SOFTROSE_HOME")
    if override:
        path = Path(override).expanduser()
    else:
        base = os.environ.get("APPDATA") or str(Path.home())
        path = Path(base) / "SoftRose"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_download_dir() -> Path:
    path = Path.home() / "Downloads" / "SoftRose"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_display_name() -> str:
    try:
        raw = getpass.getuser()
    except Exception:
        raw = "User"
    cleaned = (raw or "User").replace(".", " ").replace("_", " ").strip()
    return (cleaned.title() or "User")[:32]


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _as_int(value: Any) -> int:
    return int(value)


def _as_text(value: Any) -> str:
    return str(value or "").strip()


def _as_multiline(value: Any) -> str:
    return str(value or "").strip()[:200]


def _as_channel(value: Any) -> str:
    text = "".join(ch for ch in str(value or "").strip() if ch.isprintable())[:48]
    return text or "default"


def _status(value: Any) -> str:
    text = str(value or "").lower()
    return text if text in ("online", "away", "busy", "invisible") else "online"


def _lang(value: Any) -> str:
    text = str(value or "").lower()
    return text if text in ("fa", "en") else "fa"


def _theme(value: Any) -> str:
    text = str(value or "").lower()
    return text if text in ("dark", "light") else "dark"


def _sound_choice(value: Any) -> str:
    text = str(value or "1").strip()
    return text if text in ("1", "2", "3", "5", "6") else "1"


def _tcp_port(value: Any) -> int:
    port = int(value)
    return port if 1024 <= port <= 65000 else 45900


def _discovery_port(value: Any) -> int:
    port = int(value)
    return port if 1024 <= port <= 65000 else 45911


DEFAULTS: Dict[str, Any] = {
    "user_id": "",
    "display_name": "",
    "org": "",
    "status": "online",
    "status_message": "",
    "channel": "default",
    "tcp_port": 45900,
    "discovery_port": 45911,
    "multicast_group": "239.255.77.77",
    "discovery": True,
    "lang": "fa",
    "theme": "dark",
    "notify": True,
    "sound": True,
    "notify_sound": "1",
    "hide_offline": True,
    "auto_accept_files": False,
    "download_dir": "",
    "start_with_windows": False,
    "window": {"w": 1200, "h": 780},
    "first_run": True,
}

VALIDATORS: Dict[str, Callable[[Any], Any]] = {
    "user_id": lambda v: str(v or ""),
    "display_name": lambda v: _as_text(v)[:32],
    "org": lambda v: _as_text(v)[:48],
    "status": _status,
    "status_message": _as_multiline,
    "channel": _as_channel,
    "tcp_port": _tcp_port,
    "discovery_port": _discovery_port,
    "multicast_group": lambda v: _as_text(v) or "239.255.77.77",
    "discovery": _as_bool,
    "lang": _lang,
    "theme": _theme,
    "notify": _as_bool,
    "sound": _as_bool,
    "notify_sound": _sound_choice,
    "hide_offline": _as_bool,
    "auto_accept_files": _as_bool,
    "download_dir": lambda v: str(Path(str(v)).expanduser()) if str(v or "").strip() else "",
    "start_with_windows": _as_bool,
    "window": lambda v: {"w": max(900, int(v.get("w", 1200))), "h": max(600, int(v.get("h", 780)))} if isinstance(v, dict) else {"w": 1200, "h": 780},
    "first_run": _as_bool,
}


class Config:
    """Thread safe JSON configuration with validation."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else data_dir() / "config.json"
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        raw: Dict[str, Any] = {}
        try:
            parsed = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                raw = parsed
        except FileNotFoundError:
            raw = {}
        except Exception:
            try:
                self.path.replace(self.path.with_suffix(".broken.json"))
            except OSError:
                pass
        for key, value in raw.items():
            if key in DEFAULTS:
                try:
                    self.data[key] = VALIDATORS[key](value)
                except Exception:
                    continue
        if not self.data.get("user_id"):
            self.data["user_id"] = uuid.uuid4().hex
        if not self.data.get("display_name"):
            self.data["display_name"] = default_display_name()
        if not self.data.get("download_dir"):
            self.data["download_dir"] = str(default_download_dir())
        try:
            os.makedirs(self.data["download_dir"], exist_ok=True)
        except OSError:
            self.data["download_dir"] = str(default_download_dir())
        self.save()

    def save(self) -> None:
        with self._lock:
            payload = json.dumps(self.data, ensure_ascii=False, indent=2)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self.path)

    def get(self, key: str, fallback: Any = None) -> Any:
        with self._lock:
            return self.data.get(key, fallback)

    def set(self, key: str, value: Any) -> Any:
        with self._lock:
            if key not in DEFAULTS:
                raise KeyError(key)
            self.data[key] = VALIDATORS[key](value)
            return self.data[key]

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for key, value in patch.items():
                if key in DEFAULTS and key != "user_id":
                    try:
                        self.data[key] = VALIDATORS[key](value)
                    except Exception:
                        continue
            self.save()
            return dict(self.data)

    def profile(self) -> Dict[str, Any]:
        return {
            "id": self.data["user_id"],
            "name": self.data["display_name"],
            # The General settings no longer expose a department; keep the field
            # empty in the wire profile so older configs cannot leak a stale value.
            "org": "",
            "status": self.data["status"],
            "message": self.data["status_message"],
        }

