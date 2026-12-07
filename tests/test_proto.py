"""Framing and canonical-JSON tests."""

from __future__ import annotations

import asyncio
import struct

import pytest

from lanmessenger.net import proto


def reader_with(data: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return reader


async def test_frame_roundtrip():
    frame = proto.pack({"t": "msg", "text": "سلام", "blen": 3}, b"abc")
    header, blob = await proto.read_frame(reader_with(frame))
    assert header["t"] == "msg"
    assert header["text"] == "سلام"
    assert blob == b"abc"


async def test_frame_without_payload():
    header, blob = await proto.read_frame(reader_with(proto.pack({"t": "typing"})))
    assert header == {"t": "typing"}
    assert blob == b""


async def test_rejects_empty_frame():
    with pytest.raises(proto.ProtocolError):
        await proto.read_frame(reader_with(struct.pack("!I", 0)))


async def test_rejects_oversized_declared_payload():
    frame = proto.pack({"t": "file-chunk", "blen": proto.MAX_PAYLOAD + 1})
    with pytest.raises(proto.ProtocolError):
        await proto.read_frame(reader_with(frame))


async def test_rejects_non_object_header():
    body = b"[1,2,3]"
    with pytest.raises(proto.ProtocolError):
        await proto.read_frame(reader_with(struct.pack("!I", len(body)) + body))


async def test_header_timeout_is_bounded():
    with pytest.raises(asyncio.TimeoutError):
        await proto.read_frame(asyncio.StreamReader(), timeout=0.05)


def test_pack_refuses_huge_header():
    with pytest.raises(proto.ProtocolError):
        proto.pack({"x": "a" * (proto.MAX_HEADER + 10)})


def test_pack_refuses_huge_payload():
    with pytest.raises(proto.ProtocolError):
        proto.pack({"t": "x"}, b"a" * (proto.MAX_PAYLOAD + 1))


def test_canonical_is_order_independent():
    assert proto.canonical({"a": 1, "b": 2}) == proto.canonical({"b": 2, "a": 1})


def test_canonical_is_compact_and_utf8():
    assert proto.canonical({"n": "سلام"}) == '{"n":"سلام"}'.encode("utf-8")
