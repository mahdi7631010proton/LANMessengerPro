"""TCP transport: presence, chat, receipts, typing and file streaming."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ..config import PROTOCOL_VERSION
from . import proto
from .discovery import Discovery


class NetworkError(Exception):
    pass


def _close(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(Exception):
        writer.close()


async def _await_closed(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(Exception):
        await writer.wait_closed()


class NetCore:
    """Owns the TCP listener and the discovery announcer."""

    def __init__(self, cfg: Any, handler: Any) -> None:
        self.cfg = cfg
        self.handler = handler
        self.channel = cfg.get("channel")
        self.requested_port = int(cfg.get("tcp_port"))
        self.port = self.requested_port
        self.server: asyncio.AbstractServer | None = None
        self._closing = False
        self._file_slots = asyncio.Semaphore(3)
        self.discovery = Discovery(
            identity=self._identity,
            on_announce=self._on_announce,
            on_bye=self._on_bye,
            group=str(cfg.get("multicast_group")),
            port=int(cfg.get("discovery_port")),
            channel=self.channel,
            enabled=bool(cfg.get("discovery")),
        )

    def _identity(self) -> Dict[str, Any]:
        profile = self.cfg.profile()
        return {
            "id": profile["id"],
            "name": profile["name"],
            "org": profile["org"],
            "port": self.port,
            "status": profile["status"],
            "message": profile["message"],
            "host": socket.gethostname()[:40],
        }

    async def start(self) -> None:
        last_error: Optional[Exception] = None
        for offset in range(0, 40):
            port = self.requested_port + offset
            try:
                self.server = await asyncio.start_server(self._on_client, "0.0.0.0", port)
                self.port = port
                break
            except OSError as exc:
                last_error = exc
        if self.server is None:
            raise NetworkError("could not bind a TCP port: %s" % last_error)
        if self.port != self.requested_port:
            self.cfg.set("tcp_port", self.port)
            self.cfg.save()
        await self.discovery.start()

    async def stop(self) -> None:
        self._closing = True
        with contextlib.suppress(Exception):
            await self.discovery.stop()
        if self.server is not None:
            self.server.close()
            with contextlib.suppress(Exception):
                await self.server.wait_closed()

    async def announce_now(self) -> None:
        with contextlib.suppress(Exception):
            await self.discovery.announce()

    def _on_announce(self, payload: Dict[str, Any], ip: str) -> None:
        info = {
            "id": str(payload.get("id") or ""),
            "name": str(payload.get("name") or "Unknown"),
            "org": str(payload.get("org") or ""),
            "status": str(payload.get("status") or "online"),
            "message": str(payload.get("message") or ""),
            "port": int(payload.get("port") or 0),
            "host": str(payload.get("host") or ""),
        }
        if not info["id"] or not info["port"]:
            return
        with contextlib.suppress(Exception):
            self.handler.peer_seen(info, ip)

    def _on_bye(self, peer_id: str) -> None:
        with contextlib.suppress(Exception):
            self.handler.peer_bye(peer_id)

    # ------------------------------------------------------------------ inbound

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = {"id": "", "name": "", "ip": "", "port": 0}
        try:
            address = writer.get_extra_info("peername")
            if address:
                peer["ip"] = address[0]
                peer["port"] = address[1]
            header, _ = await proto.read_frame(reader, 10)
            if header.get("t") != "hello":
                return
            if str(header.get("channel") or "") != self.channel:
                writer.write(proto.pack({"t": "error", "code": "channel"}))
                await writer.drain()
                return
            peer["id"] = str(header.get("id") or "")
            peer["name"] = str(header.get("name") or "")
            if not peer["id"] or peer["id"] == self._identity()["id"]:
                return
            self.handler.peer_seen(
                {"id": peer["id"], "name": peer["name"], "org": str(header.get("org") or ""),
                 "status": str(header.get("status") or "online"), "message": str(header.get("message") or ""),
                 "port": int(header.get("port") or 0), "host": ""},
                peer["ip"],
            )
            writer.write(proto.pack({
                "t": "hello-ok",
                "id": self._identity()["id"],
                "name": self._identity()["name"],
                "port": self.port,
                "v": PROTOCOL_VERSION,
            }))
            await writer.drain()
            while not self._closing:
                header, blob = await proto.read_frame(reader, 180)
                await self._dispatch(header, blob, reader, writer, peer)
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError, proto.ProtocolError, OSError):
            pass
        except Exception:
            pass
        finally:
            _close(writer)
            await _await_closed(writer)

    async def _dispatch(self, header: Dict[str, Any], blob: bytes, reader: asyncio.StreamReader,
                        writer: asyncio.StreamWriter, peer: Dict[str, Any]) -> None:
        kind = header.get("t")
        peer_id = peer["id"]
        if kind == "msg":
            message_id = self.handler.text_message(peer, header)
            if message_id:
                writer.write(proto.pack({"t": "receipt", "ids": [message_id], "state": "delivered"}))
                await writer.drain()
            return
        if kind == "edit":
            self.handler.edit_text(peer, header)
            writer.write(proto.pack({"t": "edit-ack", "ids": [str(header.get("id") or "")]}))
            await writer.drain()
            return
        if kind == "receipt":
            self.handler.receipt(peer_id, list(header.get("ids") or []), str(header.get("state") or "delivered"))
            return
        if kind == "typing":
            self.handler.typing(peer_id)
            return
        if kind == "file-offer":
            self.handler.file_offer(peer_id, {
                "tid": str(header.get("tid") or ""),
                "mid": str(header.get("mid") or ""),
                "name": str(header.get("name") or "file"),
                "size": int(header.get("size") or 0),
                "mime": str(header.get("mime") or ""),
                "broadcast": bool(header.get("broadcast")),
                "from_name": str(header.get("from_name") or ""),
                "group": str(header.get("group") or ""),
                "root": str(header.get("root") or ""),
                "rel": str(header.get("rel") or ""),
                "folder": str(header.get("folder") or ""),
                "fcount": int(header.get("fcount") or 0),
                "fsize": int(header.get("fsize") or 0),
            })
            return
        if kind == "file-accept":
            await self._serve_file(str(header.get("tid") or ""), reader, writer)
            return
        if kind == "file-decline":
            self.handler.file_declined(peer_id, str(header.get("tid") or ""))
            return
        if kind == "file-ack":
            self.handler.file_delivered(str(header.get("tid") or ""))
            return
        if kind == "file-abort":
            self.handler.file_abort(str(header.get("tid") or ""), str(header.get("reason") or "aborted"))
            return
        if kind == "error":
            return

    async def _serve_file(self, tid: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        source = self.handler.transfer_source(tid)
        if not source:
            writer.write(proto.pack({"t": "file-abort", "tid": tid, "reason": "missing"}))
            await writer.drain()
            return
        async with self._file_slots:
            try:
                await self._stream_file(tid, source, writer)
            except Exception as exc:
                with contextlib.suppress(Exception):
                    writer.write(proto.pack({"t": "file-abort", "tid": tid, "reason": str(exc)[:120]}))
                    await writer.drain()
                self.handler.file_abort(tid, "connection lost")

    async def _stream_file(self, tid: str, source: Dict[str, Any], writer: asyncio.StreamWriter) -> None:
        path = str(source.get("path") or "")
        live = source.get("live")
        size = int(source.get("size") or 0)
        if not size and path:
            size = os.path.getsize(path)
        name = source.get("name") or os.path.basename(path) or "file"
        writer.write(proto.pack({"t": "file-begin", "tid": tid, "name": name, "size": size}))
        await writer.drain()
        sent = 0
        last_emit = 0.0
        handle = None
        if live is None:
            handle = await asyncio.to_thread(open, path, "rb", 0)
        try:
            while sent < size:
                if live is not None:
                    available, done, error = await asyncio.to_thread(live.wait_for, sent, 10.0)
                    if error:
                        raise NetworkError(str(error))
                    if available <= sent:
                        if done:
                            raise NetworkError("upload ended before all bytes arrived")
                        continue
                    want = min(proto.CHUNK_SIZE, size - sent, available - sent)
                    chunk = await asyncio.to_thread(live.read_at, sent, want)
                    if not chunk:
                        if done and available >= size:
                            raise NetworkError("file source closed during transfer")
                        # The window has not handed over these bytes yet.
                        await asyncio.sleep(0.02)
                        continue
                else:
                    want = min(proto.CHUNK_SIZE, size - sent)
                    chunk = await asyncio.to_thread(handle.read, want)
                    if not chunk:
                        raise NetworkError("file became shorter during transfer")
                writer.write(proto.pack({"t": "file-chunk", "tid": tid, "blen": len(chunk)}, chunk))
                await writer.drain()
                sent += len(chunk)
                now = time.monotonic()
                if now - last_emit > 0.15 or sent >= size:
                    last_emit = now
                    self.handler.file_progress(tid, sent)
            writer.write(proto.pack({"t": "file-end", "tid": tid}))
            await writer.drain()
        finally:
            if handle is not None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(handle.close)

    # ------------------------------------------------------------------ outbound

    def _hello(self) -> Dict[str, Any]:
        identity = self._identity()
        return {
            "t": "hello",
            "id": identity["id"],
            "name": identity["name"],
            "org": identity["org"],
            "port": self.port,
            "status": identity["status"],
            "message": identity["message"],
            "channel": self.channel,
            "v": PROTOCOL_VERSION,
        }

    async def _dial(self, peer: Dict[str, Any]) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        addresses: List[str] = list(peer.get("addresses") or [])
        fallback = str(peer.get("ip") or "")
        if fallback and fallback not in addresses:
            addresses.append(fallback)
        port = int(peer.get("port") or 0)
        if not addresses or not port:
            raise NetworkError("peer is offline")
        last_error: Optional[Exception] = None
        for address in addresses[:4]:
            writer: asyncio.StreamWriter | None = None
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(address, port), 4.5)
                writer.write(proto.pack(self._hello()))
                await writer.drain()
                header, _ = await proto.read_frame(reader, 6)
                if header.get("t") != "hello-ok":
                    raise NetworkError(str(header.get("code") or "rejected"))
                self.handler.peer_address_hint(str(peer.get("id") or ""), address)
                return reader, writer
            except Exception as exc:
                last_error = exc
                if writer is not None:
                    _close(writer)
                    await _await_closed(writer)
                continue
        raise NetworkError("unreachable: %s" % (last_error or "unknown"))

    async def send_text(self, peer: Dict[str, Any], message: Dict[str, Any]) -> str:
        reader, writer = await self._dial(peer)
        try:
            writer.write(proto.pack({
                "t": "msg",
                "id": message["id"],
                "text": message.get("text") or "",
                "ts": message.get("ts"),
                "kind": "text",
                "broadcast": bool(message.get("broadcast")),
            }))
            await writer.drain()
            deadline = time.monotonic() + 4.0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0.05:
                    return "sent"
                try:
                    header, _ = await proto.read_frame(reader, remaining)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, proto.ProtocolError):
                    return "sent"
                if header.get("t") == "receipt" and message["id"] in (header.get("ids") or []):
                    return str(header.get("state") or "delivered")
        finally:
            _close(writer)
            await _await_closed(writer)

    async def send_edit(self, peer: Dict[str, Any], message: Dict[str, Any]) -> None:
        reader, writer = await self._dial(peer)
        try:
            writer.write(proto.pack({
                "t": "edit",
                "id": message["id"],
                "text": message.get("text") or "",
                "edited_at": message.get("edited_at") or time.time(),
                "broadcast": bool(message.get("broadcast")),
            }))
            await writer.drain()
            deadline = time.monotonic() + 4.0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0.05:
                    return
                try:
                    header, _ = await proto.read_frame(reader, remaining)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, proto.ProtocolError):
                    return
                if header.get("t") == "edit-ack":
                    return
        finally:
            _close(writer)
            await _await_closed(writer)

    async def _send_packets(self, peer: Dict[str, Any], packets: List[Dict[str, Any]]) -> None:
        reader, writer = await self._dial(peer)
        try:
            for packet in packets:
                writer.write(proto.pack(packet))
            await writer.drain()
        finally:
            _close(writer)
            await _await_closed(writer)

    async def send_receipt(self, peer: Dict[str, Any], ids: List[str], state: str) -> None:
        if not ids:
            return
        await self._send_packets(peer, [{"t": "receipt", "ids": ids, "state": state}])

    async def send_typing(self, peer: Dict[str, Any]) -> None:
        await self._send_packets(peer, [{"t": "typing"}])

    async def offer_file(self, peer: Dict[str, Any], offer: Dict[str, Any]) -> None:
        await self._send_packets(peer, [{"t": "file-offer", **offer}])

    async def accept_file(self, peer: Dict[str, Any], tid: str) -> None:
        await self._send_packets(peer, [{"t": "file-accept", "tid": tid}])

    async def decline_file(self, peer: Dict[str, Any], tid: str) -> None:
        await self._send_packets(peer, [{"t": "file-decline", "tid": tid}])

    async def receive_file(self, peer: Dict[str, Any], tid: str, save_path: str,
                           progress: Callable[[int], None]) -> int:
        reader, writer = await self._dial(peer)
        received = 0
        try:
            writer.write(proto.pack({"t": "file-accept", "tid": tid}))
            await writer.drain()
            header, _ = await proto.read_frame(reader, 25)
            if header.get("t") == "file-abort":
                raise NetworkError(str(header.get("reason") or "aborted"))
            if header.get("t") != "file-begin":
                raise NetworkError("unexpected response")
            with open(save_path, "wb") as handle:
                while True:
                    frame, blob = await proto.read_frame(reader, 90)
                    kind = frame.get("t")
                    if kind == "file-chunk":
                        await asyncio.to_thread(handle.write, blob)
                        received += len(blob)
                        progress(received)
                    elif kind == "file-end":
                        break
                    elif kind in ("file-abort", "error"):
                        raise NetworkError(str(frame.get("reason") or "aborted"))
                await asyncio.to_thread(handle.flush)
            writer.write(proto.pack({"t": "file-ack", "tid": tid}))
            await writer.drain()
            return received
        finally:
            _close(writer)
            await _await_closed(writer)

