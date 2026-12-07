"""Networking primitives for LAN Messenger Pro.

- ``identity``: Ed25519 device identity, fingerprints and TLS 1.3 contexts.
- ``proto``: length-prefixed framing and canonical JSON.
- ``discovery``: signed multicast/broadcast presence announcements.
- ``core``: the TLS peer-to-peer transport for messages and file transfers.
"""
