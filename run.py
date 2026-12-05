"""Entry point: python run.py [--headless] [--port 45870] [--home DIR]."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from softrose.launcher import main

if __name__ == "__main__":
    raise SystemExit(main())
