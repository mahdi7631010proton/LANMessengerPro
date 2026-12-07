"""Secure TCP transport for LAN Messenger Pro: TLS 1.3 + device authentication.

Every connection:

1. is wrapped in TLS 1.3 using the per-device self-signed certificate;
2. runs a mutual Ed25519 challenge so both sides prove they own the key that
   their device_id and certificate fingerprint are derived from;
3. is checked against the trust store (TOFU): a device whose fingerprint
   changed is refused until the user explicitly accepts the new identity.

Files are hashed with SHA-256 on both ends, written to a ``.partial`` file
and only renamed when the hash matches. Oversized offers are rejected before
a single byte is written.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import secrets
import socket
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..config import PROTOCOL_VERSION
from . import proto
from .discovery import Discovery
from .identity import DeviceIdentity

log = logging.getLogger("lanmsgr.net")

HANDSHAKE_TIMEOUT = 8.0
IDLE_TIMEOUT = 180.0
FILE_FRAME_TIMEOUT = 60.0
MAX_CONNECTIONS_PER_IP = 12
MAX_FILE_SLOTS = 3


class NetworkError(Exception):
    pass


class TrustError(NetworkError):
    """The peer is authenticated but not (yet) trusted."""


def _close(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(Exception):
        writer.close()


async def _await_closed(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(Exception):
        await asyncio.wait_for(writer.wait_closed(), 2.0)


def _safe_str(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


class NetCore:
    """Owns the TLS listener, the discovery announcer and all outbound calls."""

    def __init__(self, cfg: Any, handler: Any, identity: DeviceIdentity) -> None:
        self.cfg = cfg
        self.handler = handler
        self.identity = identity
        self.port = int(cfg.get("tcp_port"))
        self.server: Optional[asyncio.AbstractServer] = None
        self._closing = False
        self._serve_slots = asyncio.Semaphore(MAX_FILE_SLOTS)
        self._recv_slots = asyncio.Semaphore(MAX_FILE_SLOTS)
        self._per_ip: Dict[str, int] = {}
        self._server_ctx = identity.server_context()
        self._client_ctx = identity.client_context()
        self.discovery = Discovery(
            identity=identity,
            presence=self._presence,
            on_announce=self._on_announce,
            on_bye=self._on_bye,
            group=str(cfg.get("multicast_group")),
            port=int(cfg.get("discovery_port")),
            channel=str(cfg.get("channel")),
            enabled=bool(cfg.get("discovery")),
        )

    # ---------------------------------------------------------------- identity

    def _presence(self) -> Dict[str, Any]:
        profile = self.cfg.profile()
        return {
            "name": _safe_str(profile["name"], 32),
            "org": _safe_str(profile["org"], 48),
            "port": self.port,
            "status": _safe_str(profile["status"], 16),
            "message": _safe_str(profile["message"], 200),
            "host": socket.gethostname()[:40],
        }

    @property
    def device_id(self) -> str:
        return self.identity.device_id

    # ---------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        try:
            self.server = await asyncio.start_server(
                self._on_client, "0.0.0.0", self.port, ssl=self._server_ctx,
                ssl_handshake_timeout=HANDSHAKE_TIMEOUT, backlog=64,
            )
        except OSError as exc:
            # Never silently drift to another port: the firewall rule and the
            # other peers' expectations are tied to the configured one.
            raise NetworkError("TCP port %d is in use or blocked: %s" % (self.port, exc))
        await self.discovery.start()
        log.info("listening with TLS 1.3 on port %d, device %s", self.port, self.device_id[:12])

    async def stop(self) -> None:
        self._closing = True
        with contextlib.suppress(Exception):
            await self.discovery.stop()
        if self.server is not None:
            self.server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.server.wait_closed(), 3.0)

    async def announce_now(self) -> None:
        self.discovery.boost()
        with contextlib.suppress(Exception):
            await self.discovery.announce()

    def _on_announce(self, info: Dict[str, Any], ip: str) -> None:
        with contextlib.suppress(Exception):
            self.handler.peer_seen(info, ip)

    def _on_bye(self, peer_id: str) -> None:
        with contextlib.suppress(Exception):
            self.handler.peer_bye(peer_id)

    # ---------------------------------------------------------------- auth

    def _hello(self, nonce: str) -> Dict[str, Any]:
        presence = self._presence()
        return {
            "t": "hello",
            "v": PROTOCOL_VERSION,
            "id": self.device_id,
            "pk": self.identity.public_b64,
            "fp": self.identity.fingerprint,
            "nonce": nonce,
            **presence,
        }

    def _prove(self, their_nonce: str, their_fp: str) -> Dict[str, Any]:
        """Sign (my fingerprint, their fingerprint, their nonce) to prove key ownership."""
        material = proto.canonical({
            "a": self.identity.fingerprint, "b": their_fp, "n": their_nonce, "v": PROTOCOL_VERSION,
        })
        return {"t": "proof", "sig": self.identity.sign_b64(material)}

    @staticmethod
    def _check_proof(public_b64: str, their_fp: str, my_fp: str, my_nonce: str, sig: str) -> bool:
        material = proto.canonical({"a": their_fp, "b": my_fp, "n": my_nonce, "v": PROTOCOL_VERSION})
        return DeviceIdentity.verify(public_b64, material, sig)

    def _validate_hello(self, header: Dict[str, Any], tls_fp: str) -> Dict[str, Any]:
        if header.get("t") != "hello":
            raise NetworkError("expected hello")
        if header.get("v") != PROTOCOL_VERSION:
            raise NetworkError("incompatible protocol version")
        peer_id = _safe_str(header.get("id"), 64)
        public = _safe_str(header.get("pk"), 128)
        claimed_fp = _safe_str(header.get("fp"), 64).lower()
        nonce = _safe_str(header.get("nonce"), 64)
        if not peer_id or not public or len(claimed_fp) != 64 or len(nonce) < 16:
            raise NetworkError("malformed hello")
        if peer_id == self.device_id:
            raise NetworkError("self connection")
        if DeviceIdentity.device_id_for(public) != peer_id:
            raise NetworkError("device id does not match key")
        # The certificate used for TLS must be the one the device claims.
        if not tls_fp or tls_fp != claimed_fp:
            raise NetworkError("certificate fingerprint mismatch")
        return {
            "id": peer_id, "pk": public, "fp": claimed_fp, "nonce": nonce,
            "name": _safe_str(header.get("name"), 32) or "Unknown",
            "org": _safe_str(header.get("org"), 48),
            "status": _safe_str(header.get("status"), 16) or "online",
            "message": _safe_str(header.get("message"), 200),
            "port": int(header.get("port") or 0),
            "host": _safe_str(header.get("host"), 40),
        }

    def _tls_fingerprint(self, writer: asyncio.StreamWriter) -> str:
        return DeviceIdentity.peer_fingerprint(writer.get_extra_info("ssl_object"))

    # ---------------------------------------------------------------- inbound

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        ip = ""
        address = writer.get_extra_info("peername")
        if address:
            ip = address[0]
        if self._per_ip.get(ip, 0) >= MAX_CONNECTIONS_PER_IP:
            _close(writer)
            return
        self._per_ip[ip] = self._per_ip.get(ip, 0) + 1
        peer: Dict[str, Any] = {"id": "", "name": "", "ip": ip, "fp": ""}
        try:
            tls_fp = self._tls_fingerprint(writer)
            header, _ = await proto.read_frame(reader, HANDSHAKE_TIMEOUT)
            info = self._validate_hello(header, tls_fp)

            my_nonce = secrets.token_hex(16)
            writer.write(proto.pack(self._hello(my_nonce)))
            writer.write(proto.pack(self._prove(info["nonce"], info["fp"])))
            await writer.drain()

            proof, _ = await proto.read_frame(reader, HANDSHAKE_TIMEOUT)
            if proof.get("t") != "proof" or not self._check_proof(
                info["pk"], info["fp"], self.identity.fingerprint, my_nonce, _safe_str(proof.get("sig"), 256)
            ):
                raise NetworkError("bad proof")

            decision = self.handler.trust_decision(info, ip)
            if decision != "trusted":
                writer.write(proto.pack({"t": "error", "code": decision}))
                await writer.drain()
                return
            writer.write(proto.pack({"t": "ready"}))
            await writer.drain()

            peer.update({"id": info["id"], "name": info["name"], "fp": info["fp"]})
            self.handler.peer_seen({**info, "host": info["host"]}, ip)

            while not self._closing:
                header, blob = await proto.read_frame(reader, IDLE_TIMEOUT)
                await self._dispatch(header, blob, reader, writer, peer)
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError,
                proto.ProtocolError, OSError, NetworkError) as exc:
            if peer["id"]:
                log.debug("connection from %s ended: %s", peer["id"][:12], exc)
            else:
                log.info("rejected connection from %s: %s", ip, exc)
        except Exception:
            log.exception("unexpected error on inbound connection from %s", ip)
        finally:
            self._per_ip[ip] = max(0, self._per_ip.get(ip, 1) - 1)
            if not self._per_ip[ip]:
                self._per_ip.pop(ip, None)
            _close(writer)
            await _await_closed(writer)

    async def _dispatch(self, header: Dict[str, Any], blob: bytes, reader: asyncio.StreamReader,
                        writer: asyncio.StreamWriter, peer: Dict[str, Any]) -> None:
        kind = header.get("t")
        peer_id = peer["id"]
        if kind == "msg":
            if len(_safe_str(header.get("text"), proto.MAX_TEXT + 1)) > proto.MAX_TEXT:
                return
            message_id = self.handler.text_message(peer, header)
            if message_id:
                writer.write(proto.pack({"t": "receipt", "ids": [message_id], "state": "delivered"}))
                await writer.drain()
            return
        if kind == "edit":
            self.handler.edit_text(peer, header)
            writer.write(proto.pack({"t": "edit-ack", "ids": [_safe_str(header.get("id"), 64)]}))
            await writer.drain()
            return
        if kind == "receipt":
            ids = [_safe_str(i, 64) for i in (header.get("ids") or [])][:200]
            self.handler.receipt(peer_id, ids, _safe_str(header.get("state"), 16) or "delivered")
            return
        if kind == "typing":
            self.handler.typing(peer_id)
            return
        if kind == "file-offer":
            size = int(header.get("size") or 0)
            if size < 0 or size > self.max_file_bytes():
                writer.write(proto.pack({"t": "file-decline", "tid": _safe_str(header.get("tid"), 64),
                                         "reason": "too-large"}))
                await writer.drain()
                return
            self.handler.file_offer(peer_id, {
                "tid": _safe_str(header.get("tid"), 64),
                "mid": _safe_str(header.get("mid"), 64),
                "name": _safe_str(header.get("name"), 255) or "file",
                "size": size,
                "mime": _safe_str(header.get("mime"), 100),
                "sha256": _safe_str(header.get("sha256"), 64).lower(),
                "broadcast": bool(header.get("broadcast")),
                "from_name": _safe_str(header.get("from_name"), 32),
                "group": _safe_str(header.get("group"), 64),
                "root": _safe_str(header.get("root"), 255),
                "rel": _safe_str(header.get("rel"), 1024),
                "folder": _safe_str(header.get("folder"), 255),
                "fcount": max(0, int(header.get("fcount") or 0)),
                "fsize": max(0, int(header.get("fsize") or 0)),
            })
            return
        if kind == "file-accept":
            await self._serve_file(_safe_str(header.get("tid"), 64), writer)
            return
        if kind == "file-decline":
            self.handler.file_declined(peer_id, _safe_str(header.get("tid"), 64))
            return
        if kind == "file-ack":
            self.handler.file_delivered(_safe_str(header.get("tid"), 64))
            return
        if kind == "file-abort":
            self.handler.file_abort(_safe_str(header.get("tid"), 64), _safe_str(header.get("reason"), 120) or "aborted")
            return

    def max_file_bytes(self) -> int:
        return int(self.cfg.get("max_file_mb") or 2048) * 1024 * 1024

    # ---------------------------------------------------------------- file serving

    async def _serve_file(self, tid: str, writer: asyncio.StreamWriter) -> None:
        source = self.handler.transfer_source(tid)
        if not source:
            writer.write(proto.pack({"t": "file-abort", "tid": tid, "reason": "missing"}))
            await writer.drain()
            return
        async with self._serve_slots:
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
        digest = hashlib.sha256()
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
                        await asyncio.sleep(0.02)
                        continue
                else:
                    want = min(proto.CHUNK_SIZE, size - sent)
                    chunk = await asyncio.to_thread(handle.read, want)
                    if not chunk:
                        raise NetworkError("file became shorter during transfer")
                digest.update(chunk)
                writer.write(proto.pack({"t": "file-chunk", "tid": tid, "blen": len(chunk)}, chunk))
                await writer.drain()
                sent += len(chunk)
                now = time.monotonic()
                if now - last_emit > 0.15 or sent >= size:
                    last_emit = now
                    self.handler.file_progress(tid, sent)
            writer.write(proto.pack({"t": "file-end", "tid": tid, "sha256": digest.hexdigest()}))
            await writer.drain()
        finally:
            if handle is not None:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(handle.close)

    # ---------------------------------------------------------------- outbound

    async def _dial(self, peer: Dict[str, Any]) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        addresses: List[str] = list(peer.get("addresses") or [])
        fallback = str(peer.get("ip") or "")
        if fallback and fallback not in addresses:
            addresses.append(fallback)
        port = int(peer.get("port") or 0)
        expected_id = str(peer.get("id") or "")
        if not addresses or not port or not expected_id:
            raise NetworkError("peer is offline")

        last_error: Optional[Exception] = None
        for address in addresses[:4]:
            writer: Optional[asyncio.StreamWriter] = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(address, port, ssl=self._client_ctx,
                                            server_hostname="lanmsgr",
                                            ssl_handshake_timeout=HANDSHAKE_TIMEOUT),
                    HANDSHAKE_TIMEOUT,
                )
                tls_fp = self._tls_fingerprint(writer)
                my_nonce = secrets.token_hex(16)
                writer.write(proto.pack(self._hello(my_nonce)))
                await writer.drain()

                header, _ = await proto.read_frame(reader, HANDSHAKE_TIMEOUT)
                if header.get("t") == "error":
                    raise TrustError(_safe_str(header.get("code"), 32) or "rejected")
                info = self._validate_hello(header, tls_fp)
                if info["id"] != expected_id:
                    raise NetworkError("answered by a different device")

                proof, _ = await proto.read_frame(reader, HANDSHAKE_TIMEOUT)
                if proof.get("t") != "proof" or not self._check_proof(
                    info["pk"], info["fp"], self.identity.fingerprint, my_nonce, _safe_str(proof.get("sig"), 256)
                ):
                    raise NetworkError("bad proof")

                decision = self.handler.trust_decision(info, address)
                if decision != "trusted":
                    raise TrustError(decision)

                writer.write(proto.pack(self._prove(info["nonce"], info["fp"])))
                await writer.drain()
                ready, _ = await proto.read_frame(reader, HANDSHAKE_TIMEOUT)
                if ready.get("t") == "error":
                    raise TrustError(_safe_str(ready.get("code"), 32) or "rejected")
                if ready.get("t") != "ready":
                    raise NetworkError("handshake failed")

                self.handler.peer_address_hint(expected_id, address)
                return reader, writer
            except TrustError:
                if writer is not None:
                    _close(writer)
                    await _await_closed(writer)
                raise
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
                "text": (message.get("text") or "")[:proto.MAX_TEXT],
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
                    return _safe_str(header.get("state"), 16) or "delivered"
        finally:
            _close(writer)
            await _await_closed(writer)

    async def send_edit(self, peer: Dict[str, Any], message: Dict[str, Any]) -> None:
        reader, writer = await self._dial(peer)
        try:
            writer.write(proto.pack({
                "t": "edit",
                "id": message["id"],
                "text": (message.get("text") or "")[:proto.MAX_TEXT],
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
        await self._send_packets(peer, [{"t": "receipt", "ids": ids[:200], "state": state}])

    async def send_typing(self, peer: Dict[str, Any]) -> None:
        await self._send_packets(peer, [{"t": "typing"}])

    async def offer_file(self, peer: Dict[str, Any], offer: Dict[str, Any]) -> None:
        await self._send_packets(peer, [{"t": "file-offer", **offer}])

    async def decline_file(self, peer: Dict[str, Any], tid: str) -> None:
        await self._send_packets(peer, [{"t": "file-decline", "tid": tid}])

    async def receive_file(self, peer: Dict[str, Any], tid: str, save_path: str,
                           expected_size: int, progress: Callable[[int], None]) -> Dict[str, Any]:
        """Pull one accepted transfer into ``save_path``.

        Bytes go to ``save_path + '.partial'`` first; the final rename happens
        only after the size and the sender's SHA-256 both check out.
        Returns {"size": int, "sha256": str}.
        """
        limit = self.max_file_bytes()
        if expected_size < 0 or expected_size > limit:
            raise NetworkError("too-large")
        partial = save_path + ".partial"
        async with self._recv_slots:
            reader, writer = await self._dial(peer)
            received = 0
            digest = hashlib.sha256()
            try:
                writer.write(proto.pack({"t": "file-accept", "tid": tid}))
                await writer.drain()
                header, _ = await proto.read_frame(reader, 25)
                if header.get("t") == "file-abort":
                    raise NetworkError(_safe_str(header.get("reason"), 120) or "aborted")
                if header.get("t") != "file-begin":
                    raise NetworkError("unexpected response")
                announced = int(header.get("size") or 0)
                if announced != expected_size:
                    raise NetworkError("size changed")
                sender_hash = ""
                with open(partial, "wb") as handle:
                    while True:
                        frame, blob = await proto.read_frame(reader, FILE_FRAME_TIMEOUT)
                        kind = frame.get("t")
                        if kind == "file-chunk":
                            received += len(blob)
                            if received > expected_size:
                                raise NetworkError("sender exceeded announced size")
                            digest.update(blob)
                            await asyncio.to_thread(handle.write, blob)
                            progress(received)
                        elif kind == "file-end":
                            sender_hash = _safe_str(frame.get("sha256"), 64).lower()
                            break
                        elif kind in ("file-abort", "error"):
                            raise NetworkError(_safe_str(frame.get("reason"), 120) or "aborted")
                    await asyncio.to_thread(handle.flush)
                if received != expected_size:
                    raise NetworkError("incomplete")
                actual = digest.hexdigest()
                if sender_hash and sender_hash != actual:
                    raise NetworkError("checksum mismatch")
                os.replace(partial, save_path)
                writer.write(proto.pack({"t": "file-ack", "tid": tid}))
                await writer.drain()
                return {"size": received, "sha256": actual}
            except Exception:
                with contextlib.suppress(OSError):
                    os.unlink(partial)
                raise
            finally:
                _close(writer)
                await _await_closed(writer)