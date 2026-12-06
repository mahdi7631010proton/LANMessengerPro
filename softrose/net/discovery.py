"""Signed zero-configuration peer discovery over UDP multicast + broadcast.

Changes from protocol 1:

* every datagram is signed with the sender's Ed25519 device key, and the
  device_id is derived from that key, so a name or id cannot be forged;
* the raw channel name is never sent; a non-reversible channel tag is used;
* replay protection by (device_id, seq) and a 90-second timestamp window;
* local addresses are found by enumerating interfaces instead of connecting
  to 8.8.8.8, which fails or lies on isolated networks and VPNs;
* heartbeat is adaptive: fast for the first minute, then slow, so 50 peers no
  longer flood the VLAN with broadcast traffic.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from ..config import PROTOCOL_VERSION
from .identity import DeviceIdentity
from .proto import canonical

APP_TAG = "lanmsgr"
FAST_INTERVAL = 4.0         # first minute after start, or after a change
SLOW_INTERVAL = 20.0        # steady state
FAST_WINDOW = 60.0
MAX_DATAGRAM = 4096
TIME_SKEW = 90.0


def channel_tag(channel: str) -> str:
    """Non-reversible tag of a channel name; keeps raw names off the wire."""
    clean = (channel or "default").strip().lower()
    return hashlib.sha256(("lanmsgr-channel:" + clean).encode("utf-8")).hexdigest()[:16]


def _is_usable(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version != 4:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        return False
    return True


def local_ipv4() -> List[str]:
    """IPv4 addresses of real interfaces, without touching the internet."""
    found: set[str] = set()
    # 1. Address records of the host name (works on every Windows build).
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    # 2. Enumerate adapters when psutil-free enumeration is available
    #    (Python 3.12 on Windows exposes this through getaddrinfo already;
    #    older builds fall back to the host name records above).
    with contextlib.suppress(Exception):
        import subprocess  # noqa: WPS433  (stdlib, Windows only)

        if socket.gethostname() and hasattr(socket, "AF_INET"):
            out = subprocess.run(
                ["ipconfig"], capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            for line in out.splitlines():
                if "IPv4" in line and ":" in line:
                    candidate = line.split(":")[-1].strip()
                    if _is_usable(candidate):
                        found.add(candidate)
    return sorted(ip for ip in found if _is_usable(ip))


class Discovery:
    """Announces this device and reports other LAN Messenger Pro peers.

    Datagrams are received on a daemon thread (Windows asyncio has no
    add_reader for UDP sockets) and handed to the event loop safely.
    """

    def __init__(
        self,
        identity: DeviceIdentity,
        presence: Callable[[], Dict[str, Any]],
        on_announce: Callable[[Dict[str, Any], str], None],
        on_bye: Callable[[str], None],
        group: str,
        port: int,
        channel: str,
        enabled: bool = True,
    ) -> None:
        self.identity = identity
        self._presence = presence
        self._on_announce = on_announce
        self._on_bye = on_bye
        self.group = group
        self.port = int(port)
        self.channel_tag = channel_tag(channel)
        self.enabled = bool(enabled)
        self._rx: Optional[socket.socket] = None
        self._rx_thread: Optional[threading.Thread] = None
        self._senders: List[socket.socket] = []
        self._task: Optional[asyncio.Task] = None
        self._seq = 0
        self._seen_seq: Dict[str, int] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event = threading.Event()
        self._started_at = 0.0
        self._boost_until = 0.0
        self.interface_count = 0

    # ---------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        if not self.enabled:
            return
        self._loop = asyncio.get_running_loop()
        self._stop_event.clear()
        self._started_at = time.monotonic()
        self._open_receiver()
        self._open_senders()
        await self.announce()
        self._task = asyncio.create_task(self._heartbeat(), name="discovery-heartbeat")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self.enabled and self._senders:
            with contextlib.suppress(Exception):
                await self.announce(bye=True)
        self._stop_event.set()
        sock = self._rx
        self._rx = None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()
        thread = self._rx_thread
        self._rx_thread = None
        if thread is not None:
            thread.join(2.0)
        for sender in self._senders:
            with contextlib.suppress(OSError):
                sender.close()
        self._senders.clear()

    def boost(self) -> None:
        """Announce quickly for the next minute (status/name changed)."""
        self._boost_until = time.monotonic() + FAST_WINDOW

    # ---------------------------------------------------------------- sockets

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
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        self._rx = sock
        self._rx_thread = threading.Thread(
            target=self._receive_loop, args=(sock,), name="lanmsgr-discovery", daemon=True,
        )
        self._rx_thread.start()

    def _receive_loop(self, sock: socket.socket) -> None:
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(MAX_DATAGRAM + 1)
            except socket.timeout:
                continue
            except OSError:
                return
            if len(data) > MAX_DATAGRAM:
                continue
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
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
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

    # ---------------------------------------------------------------- sending

    def _build(self, bye: bool) -> bytes:
        self._seq += 1
        body: Dict[str, Any] = {
            "app": APP_TAG,
            "v": PROTOCOL_VERSION,
            "seq": self._seq,
            "ts": int(time.time()),
            "ch": self.channel_tag,
            "id": self.identity.device_id,
            "pk": self.identity.public_b64,
            "fp": self.identity.fingerprint,
        }
        body.update(self._presence())
        if bye:
            body["bye"] = True
        body["sig"] = self.identity.sign_b64(canonical(body))
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    async def announce(self, bye: bool = False) -> None:
        if not self.enabled or not self._senders:
            return
        data = self._build(bye)
        if len(data) > MAX_DATAGRAM:
            return
        for sock in self._senders:
            for target in ((self.group, self.port), ("255.255.255.255", self.port)):
                with contextlib.suppress(OSError):
                    sock.sendto(data, target)

    def _interval(self) -> float:
        now = time.monotonic()
        if now - self._started_at < FAST_WINDOW or now < self._boost_until:
            return FAST_INTERVAL
        return SLOW_INTERVAL

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(self._interval())
            with contextlib.suppress(Exception):
                await self.announce()

    # ---------------------------------------------------------------- receiving

    def _handle(self, data: bytes, source_ip: str) -> None:
        try:
            payload = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if not isinstance(payload, dict) or payload.get("app") != APP_TAG:
            return
        if payload.get("v") != PROTOCOL_VERSION:
            return  # protocol 1 clients are ignored entirely
        if payload.get("ch") != self.channel_tag:
            return

        peer_id = str(payload.get("id") or "")
        public = str(payload.get("pk") or "")
        signature = str(payload.get("sig") or "")
        fingerprint = str(payload.get("fp") or "").lower()
        if not peer_id or not public or not signature or len(fingerprint) != 64:
            return
        if peer_id == self.identity.device_id:
            return
        # The id must be the hash of the key it claims.
        try:
            if DeviceIdentity.device_id_for(public) != peer_id:
                return
        except Exception:
            return

        stamp = payload.get("ts")
        if not isinstance(stamp, int) or abs(time.time() - stamp) > TIME_SKEW:
            return
        seq = payload.get("seq")
        if not isinstance(seq, int) or seq <= 0:
            return
        last = self._seen_seq.get(peer_id, 0)
        # Accept a reset (peer restarted) but refuse exact replays.
        if seq == last:
            return
        if seq < last and last - seq < 1000:
            return

        body = {k: v for k, v in payload.items() if k != "sig"}
        if not DeviceIdentity.verify(public, canonical(body), signature):
            return

        self._seen_seq[peer_id] = seq
        if len(self._seen_seq) > 2000:
            self._seen_seq = dict(list(self._seen_seq.items())[-1000:])

        if payload.get("bye"):
            with contextlib.suppress(Exception):
                self._on_bye(peer_id)
            return
        if payload.get("status") == "invisible":
            return

        port = payload.get("port")
        if not isinstance(port, int) or not (1024 <= port <= 65000):
            return
        info = {
            "id": peer_id,
            "fp": fingerprint,
            "pk": public,
            "name": str(payload.get("name") or "Unknown")[:32],
            "org": str(payload.get("org") or "")[:48],
            "status": str(payload.get("status") or "online")[:16],
            "message": str(payload.get("message") or "")[:200],
            "port": port,
            "host": str(payload.get("host") or "")[:40],
        }
        with contextlib.suppress(Exception):
            self._on_announce(info, source_ip)