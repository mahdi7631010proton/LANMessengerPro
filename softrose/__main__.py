"""Allow ``python -m <package>`` to start LAN Messenger Pro."""

from __future__ import annotations

from .launcher import main

if __name__ == "__main__":
    raise SystemExit(main())