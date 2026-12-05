"""Zero configuration peer discovery over UDP multicast and broadcast."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import threading
import time
from typing import Any, Callable, Dict, List

from ..config import PROTOCOL_VERSION

APP_TAG = "softrose"
ANNOUNCE_INTERVAL = 4.0


def local_ipv4() -> List[str]:
    """Best effort list of usable IPv4 addresses on this machine."""
    found = set()
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            found.add(ip)
    except OSError:
        pass
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 53))
        found.add(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    found.discard("0.0.0.0")
    return sorted(ip for ip in found if ip and not ip.startswith("127."))


class Discovery:
    """Announces this instance and reports other SoftRose peers on the LAN.

    Datagrams are received on a dedicated daemon thread (Windows asyncio has no
    add_reader for sockets) and handed to the event loop thread safely.
    """

    def __init__(
        self,
        identity: Callable[[], Dict[str, Any]],
        on_announce: Callable[[Dict[str, Any], str], None],
        on_bye: Callable[[str], None],
        group: str,
        port: int,
        channel: str,
        enabled: bool = True,
    ) -> None:
        self._identity = identity
        self._on_announce = on_announce
        self._on_bye = on_bye
        self.group = group
        self.port = int(port)
        self.channel = channel
        self.enabled = bool(enabled)
        self._rx: socket.socket | None = None
        self._rx_thread: threading.Thread | None = None
        self._senders: List[socket.socket] = []
        self._task: asyncio.Task | None = None
        self._seq = 0
        self._seen: Dict[Any, float] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closing = False
        self.interface_count = 0

    async def start(self) -> None:
        if not self.enabled:
            return
        self._loop = asyncio.get_running_loop()
        self._closing = False
        self._open_receiver()
        self._open_senders()
        await self.announce()
        self._task = asyncio.create_task(self._heartbeat())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self.enabled:
            with contextlib.suppress(Exception):
                await self.announce(bye=True)
        self._closing = True
        thread = self._rx_thread
        if thread is not None:
            thread.join(1.5)
            self._rx_thread = None
        if self._rx is not None:
            with contextlib.suppress(OSError):
                self._rx.close()
            self._rx = None
        for sock in self._senders:
            with contextlib.suppress(OSError):
                sock.close()
        self._senders.clear()

    def _open_receiver(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                with contextlib.suppress(OSError, AttributeError):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            sock.bind(("", self.port))
            sock.settimeout(0.5)
        except OSError as exc:
            with contextlib.suppress(OSError):
                sock.close()
            raise RuntimeError("discovery port %d unavailable: %s" % (self.port, exc))

        joined = 0
        for address in ["0.0.0.0"] + local_ipv4():
            try:
                membership = socket.inet_aton(self.group) + socket.inet_aton(address)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
                joined += 1
            except OSError:
                continue
        if not joined:
            # Broadcast discovery still works without a multicast membership.
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        self._rx = sock
        self._rx_thread = threading.Thread(target=self._receive_loop, args=(sock,),
                                           name="softrose-discovery", daemon=True)
        self._rx_thread.start()

    def _receive_loop(self, sock: socket.socket) -> None:
        while not self._closing:
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            loop = self._loop
            if loop is None or loop.is_closed():
                return
            try:
                loop.call_soon_threadsafe(self._handle, data, addr[0])
            except RuntimeError:
                return

    def _open_senders(self) -> None:
        for address in [""] + local_ipv4():
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 8)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
                if address:
                    sock.bind((address, 0))
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
                else:
                    sock.bind(("", 0))
                sock.setblocking(False)
                self._senders.append(sock)
            except OSError:
                continue
        self.interface_count = max(1, len(self._senders))

    async def announce(self, bye: bool = False) -> None:
        if not self.enabled or not self._senders:
            return
        self._seq += 1
        payload: Dict[str, Any] = {
            "app": APP_TAG,
            "v": PROTOCOL_VERSION,
            "seq": self._seq,
            "ts": round(time.time(), 3),
            "channel": self.channel,
        }
        payload.update(self._identity())
        if bye:
            payload["bye"] = True
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        for sock in self._senders:
            for target in ((self.group, self.port), ("255.255.255.255", self.port)):
                try:
                    sock.sendto(data, target)
                except OSError:
                    continue

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(ANNOUNCE_INTERVAL)
            try:
                await self.announce()
            except Exception:
                pass

    def _handle(self, data: bytes, source_ip: str) -> None:
        try:
            payload = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if not isinstance(payload, dict) or payload.get("app") != APP_TAG:
            return
        if payload.get("channel") != self.channel:
            return
        peer_id = payload.get("id")
        if not peer_id or peer_id == self._identity().get("id"):
            return
        now = time.time()
        key = (peer_id, payload.get("seq"))
        if key in self._seen and now - self._seen[key] < 30:
            return
        self._seen[key] = now
        if len(self._seen) > 600:
            cutoff = now - 60
            self._seen = {k: v for k, v in self._seen.items() if v > cutoff}
        if payload.get("bye"):
            with contextlib.suppress(Exception):
                self._on_bye(str(peer_id))
            return
        if payload.get("status") == "invisible":
            return
        with contextlib.suppress(Exception):
            self._on_announce(payload, source_ip)
