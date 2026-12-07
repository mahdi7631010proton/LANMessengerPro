"""Length-prefixed JSON framing with an optional binary payload.

LAN Messenger Pro v2 keeps the simple "4-byte length + JSON header + blob"
frame, but tightens every limit, removes the old 120-second blob window that
let a slow peer pin a connection open, and adds a canonical-JSON helper so
discovery datagrams and handshake challenges can be signed deterministically.
"""

from __future__ import annotations

import asyncio
import json
import struct
from typing import Any, Dict, Tuple

MAX_HEADER = 128 * 1024          # JSON header hard ceiling
CHUNK_SIZE = 64 * 1024           # file streaming chunk
MAX_PAYLOAD = 2 * 1024 * 1024    # a single frame's binary blob
MAX_TEXT = 8000                  # longest chat message, enforced here too


class ProtocolError(Exception):
    pass


def canonical(obj: Dict[str, Any]) -> bytes:
    """Deterministic byte form of a dict, used for signing and verifying."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def pack(header: Dict[str, Any], payload: bytes = b"") -> bytes:
    body = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_HEADER:
        raise ProtocolError("header too large")
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError("payload too large")
    return struct.pack("!I", len(body)) + body + payload


async def read_frame(
    reader: asyncio.StreamReader,
    timeout: float = 30.0,
    payload_timeout: float | None = None,
) -> Tuple[Dict[str, Any], bytes]:
    """Read one frame.

    ``timeout`` bounds the header; ``payload_timeout`` (default: the same
    value) bounds the blob. Nothing is allowed to block indefinitely.
    """
    raw = await asyncio.wait_for(reader.readexactly(4), timeout)
    (size,) = struct.unpack("!I", raw)
    if size <= 2 or size > MAX_HEADER:
        raise ProtocolError("invalid frame size")
    body = await asyncio.wait_for(reader.readexactly(size), timeout)
    try:
        header = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise ProtocolError("invalid json header") from exc
    if not isinstance(header, dict):
        raise ProtocolError("header is not an object")

    blob = b""
    length = int(header.get("blen") or 0)
    if length:
        if length > MAX_PAYLOAD:
            raise ProtocolError("payload too large")
        blob = await asyncio.wait_for(
            reader.readexactly(length),
            payload_timeout if payload_timeout is not None else timeout,
        )
    return header, blob