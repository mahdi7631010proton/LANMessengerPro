"""Length prefixed JSON framing with optional binary payload."""

from __future__ import annotations

import asyncio
import json
import struct
from typing import Any, Dict, Tuple

MAX_HEADER = 256 * 1024
CHUNK_SIZE = 64 * 1024


class ProtocolError(Exception):
    pass


def pack(header: Dict[str, Any], payload: bytes = b"") -> bytes:
    body = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_HEADER:
        raise ProtocolError("header too large")
    return struct.pack("!I", len(body)) + body + payload


async def read_frame(reader: asyncio.StreamReader, timeout: float = 30.0) -> Tuple[Dict[str, Any], bytes]:
    raw = await asyncio.wait_for(reader.readexactly(4), timeout)
    (size,) = struct.unpack("!I", raw)
    if size <= 2 or size > MAX_HEADER:
        raise ProtocolError("invalid frame size")
    body = await asyncio.wait_for(reader.readexactly(size), timeout)
    try:
        header = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise ProtocolError("invalid json header") from exc
    blob = b""
    length = int(header.get("blen") or 0)
    if length:
        if length > 8 * 1024 * 1024:
            raise ProtocolError("payload too large")
        blob = await asyncio.wait_for(reader.readexactly(length), max(timeout, 120.0))
    return header, blob

