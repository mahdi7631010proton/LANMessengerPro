"""LAN Messenger Pro entry point.

    python run.py [--headless] [--minimized] [--no-tray] [--port N] [--home DIR]

Works from a source checkout, a virtual environment and the PyInstaller
build. The package import is resolved at runtime so this file does not need
to change when the package folder is renamed.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PACKAGE_CANDIDATES = ("lanmessenger", "softrose")


def _load_main():
    last_error: Exception | None = None
    for name in PACKAGE_CANDIDATES:
        if not (ROOT / name / "launcher.py").is_file():
            continue
        try:
            module = importlib.import_module(name + ".launcher")
            return module.main
        except ImportError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise ImportError(
        "LAN Messenger Pro package not found next to run.py "
        "(expected one of: %s)" % ", ".join(PACKAGE_CANDIDATES)
    )


if __name__ == "__main__":
    raise SystemExit(_load_main()())
