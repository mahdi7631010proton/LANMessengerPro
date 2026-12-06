"""LAN Messenger Pro - zero configuration, serverless LAN messenger.

Every peer carries an Ed25519 device identity, all traffic runs over TLS 1.3
inside one VLAN, and discovery announcements are signed. Nothing leaves the
local network and no central server is involved.
"""

from __future__ import annotations

from .config import APP_NAME, APP_SLUG, APP_VERSION, PROTOCOL_VERSION

__version__ = APP_VERSION

__all__ = ["APP_NAME", "APP_SLUG", "APP_VERSION", "PROTOCOL_VERSION", "__version__"]