"""Application service: ties configuration, storage and networking together."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import mimetypes
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .bus import EventBus
from .config import APP_VERSION, BROADCAST_CONV, Config, data_dir
from .net.core import NetCore
from .store import Store

PRESENCE_TIMEOUT = 15.0
TYPING_TIMEOUT = 4.0
QUEUE_MAX_AGE = 3 * 24 * 3600
MAX_TEXT = 8000
# A file offer nobody picked up must not keep its bytes in memory forever.
OFFER_MAX_AGE = 15 * 60


log = logging.getLogger("softrose.service")


def _now() -> float:
    return time.time()


def staging_dir() -> Path:
    """Private temp folder used only by a send that is still in flight."""
    return Path(tempfile.gettempdir()) / "SoftRose" / "out"


def cleanup_staging() -> None:
    """Drop leftovers of the old on-disk staging and of interrupted sends."""
    legacy = data_dir() / "uploads"
    if legacy.exists():
        with contextlib.suppress(OSError):
            shutil.rmtree(legacy)
            log.info("removed the old upload staging folder")
    with contextlib.suppress(OSError):
        for item in staging_dir().glob("send-*"):
            with contextlib.suppress(OSError):
                item.unlink()


class LiveSource:
    """Bytes of one outgoing file, travelling straight to the peer.

    An upload from the window is never written to the app data folder any
    more: the bytes are kept in memory until the receiver has taken them.
    Only a file far bigger than a normal chat attachment spills into a private
    temp file, which is unlinked the moment its last transfer ends.
    """

    # A single attachment stays in memory up to this size; only bigger files
    # (or a folder that is already using up the budget) go to a private temp
    # file that is unlinked as soon as its transfer ends.
    SPILL_LIMIT = 24 * 1024 * 1024
    MEMORY_BUDGET = 192 * 1024 * 1024
    _budget_lock = threading.Lock()
    _budget_used = 0

    def __init__(self, size: int, name: str = "") -> None:
        self.size = int(size)
        self.name = name
        self.uploaded = 0
        self.done = False
        self.error = ""
        self._buffer = bytearray()
        self._spill_file = None
        self._spill_path = ""
        self._spill_lock = threading.Lock()
        self._condition = threading.Condition()
        self._refs = set()
        self._disposed = False
        self._reserved = False
        if self.size <= self.SPILL_LIMIT:
            with LiveSource._budget_lock:
                if LiveSource._budget_used + self.size <= LiveSource.MEMORY_BUDGET:
                    LiveSource._budget_used += self.size
                    self._reserved = True

    @property
    def spilled(self) -> bool:
        return not self._reserved

    def is_disposed(self) -> bool:
        return self._disposed

    def _release_memory(self) -> None:
        if not self._reserved:
            return
        self._reserved = False
        with LiveSource._budget_lock:
            LiveSource._budget_used = max(0, LiveSource._budget_used - self.size)

    # ---------------------------------------------------------- producer side

    def add(self, chunk: bytes) -> None:
        data = bytes(chunk)
        if not data or self._disposed:
            return
        if not self._reserved:
            with self._spill_lock:
                if self._disposed:
                    return
                handle = self._open_spill()
                # Readers seek around in the same file, so always append.
                handle.seek(0, os.SEEK_END)
                handle.write(data)
                handle.flush()
            with self._condition:
                self.uploaded += len(data)
                self._condition.notify_all()
            return
        with self._condition:
            self._buffer.extend(data)
            self.uploaded += len(data)
            self._condition.notify_all()

    def _open_spill(self):
        if self._spill_file is not None:
            return self._spill_file
        folder = staging_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("send-%s.part" % uuid.uuid4().hex)
        self._spill_file = open(path, "w+b")
        self._spill_path = str(path)
        return self._spill_file

    def finish(self, error: str = "") -> None:
        with self._condition:
            self.done = True
            self.error = str(error or "")
            self._condition.notify_all()

    # ---------------------------------------------------------- consumer side

    def wait_for(self, offset: int, timeout: float = 5.0) -> tuple[int, bool, str]:
        with self._condition:
            if self.uploaded <= offset and not self.done:
                self._condition.wait(timeout)
            return self.uploaded, self.done, self.error

    def read_at(self, offset: int, want: int) -> bytes:
        if self._disposed or want <= 0 or offset < 0:
            return b""
        if self._reserved:
            with self._condition:
                if offset >= len(self._buffer):
                    return b""
                return bytes(self._buffer[offset:offset + want])
        with self._spill_lock:
            handle = self._spill_file
            if handle is None:
                return b""
            handle.seek(offset)
            return handle.read(want)

    def attach(self, tid: str) -> None:
        with self._condition:
            if not self._disposed:
                self._refs.add(str(tid))

    def detach(self, tid: str) -> None:
        with self._condition:
            self._refs.discard(str(tid))
            idle = self.done and not self._refs
        if idle:
            self.dispose()

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._release_memory()
        with self._condition:
            self._buffer = bytearray()
            self._condition.notify_all()
        with self._spill_lock:
            handle, path = self._spill_file, self._spill_path
            self._spill_file, self._spill_path = None, ""
        if handle is not None:
            with contextlib.suppress(Exception):
                handle.close()
        if path:
            with contextlib.suppress(OSError):
                os.unlink(path)


class Service:
    def __init__(self, cfg: Config, store: Store, bus: EventBus) -> None:
        self.cfg = cfg
        self.store = store
        self.bus = bus
        self.peers: Dict[str, Dict[str, Any]] = {}
        self.transfers: Dict[str, Dict[str, Any]] = {}
        # One shared folder per dropped folder, keyed by (peer, batch id).
        self._group_dirs: Dict[tuple, Path] = {}
        # A dropped folder travels as one message, shared by all its files.
        self._folder_msgs: Dict[tuple, str] = {}
        self._folder_meta: Dict[str, Dict[str, Any]] = {}
        self._folder_accept = set()
        self._folder_decline = set()
        self._folder_lock = threading.RLock()
        self._typing: Dict[str, float] = {}
        self._lock = threading.RLock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._tasks: List[asyncio.Task] = []
        self._typing_sent: Dict[str, float] = {}
        self._last_peer_signature = ""
        self.core: NetCore | None = None
        self.last_error = ""
        self.started_at = _now()

    # -------------------------------------------------------------- lifecycle

    def start(self) -> None:
        cleanup_staging()
        self._thread = threading.Thread(target=self._run, name="softrose-network", daemon=True)
        self._thread.start()
        self._ready.wait(15.0)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._boot())
        except Exception as exc:
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
            self._ready.set()
            loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            with contextlib.suppress(Exception):
                loop.close()
            if self._loop is loop:
                self._loop = None

    async def _boot(self) -> None:
        self.core = NetCore(self.cfg, self)
        await self.core.start()
        self._tasks = [
            asyncio.create_task(self._presence_loop(), name="presence"),
            asyncio.create_task(self._outbox_loop(), name="outbox"),
        ]

    def shutdown(self) -> None:
        loop = self._loop
        if not loop or loop.is_closed() or not loop.is_running():
            return
        self._loop = None
        try:
            future = asyncio.run_coroutine_threadsafe(self._shutdown(), loop)
            future.result(6.0)
        except Exception:
            pass
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(loop.stop)
        for transfer in list(self.transfers.values()):
            live = transfer.get("live")
            if isinstance(live, LiveSource):
                live.dispose()

    async def _shutdown(self) -> None:
        current = asyncio.current_task()
        for task in asyncio.all_tasks():
            if task is not current:
                task.cancel()
        if self.core:
            with contextlib.suppress(Exception):
                await self.core.stop()
        with contextlib.suppress(Exception):
            await asyncio.sleep(0)

    def _spawn(self, coro) -> None:
        if not self._loop or self._loop.is_closed() or not self._loop.is_running():
            coro.close()
            return
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        future.add_done_callback(self._report_failure)

    @staticmethod
    def _report_failure(future) -> None:
        with contextlib.suppress(Exception):
            future.result()

    # -------------------------------------------------------------- presence

    @staticmethod
    def _is_online(peer: Dict[str, Any]) -> bool:
        return bool(peer.get("online")) and (_now() - float(peer.get("lastSeen") or 0)) < PRESENCE_TIMEOUT

    def _rename_source(self, peer_id: str, info: Dict[str, Any], ip: str) -> Optional[Dict[str, Any]]:
        """A known contact announced under a new id from the same machine/port.

        A peer that loses its config (or is reinstalled) comes back with a fresh
        random user_id while keeping the same host name, TCP port and address.
        Treating that as a second person leaves the old, renamed contact behind.
        """
        host = str(info.get("host") or "").strip().lower()
        port = int(info.get("port") or 0)
        if not host or not port:
            return None
        with self._lock:
            candidates = list(self.peers.values())
        candidates.extend(self.store.peers())
        seen = set()
        best: Optional[tuple] = None
        for peer in candidates:
            other_id = str(peer.get("id") or "")
            if not other_id or other_id == peer_id or other_id in seen:
                continue
            seen.add(other_id)
            if str(peer.get("host") or "").strip().lower() != host:
                continue
            other_port = int(peer.get("port") or 0)
            if other_port and other_port != port:
                continue
            addresses = [a for a in (peer.get("addresses") or []) if a]
            if not addresses and peer.get("ip"):
                addresses = [str(peer.get("ip"))]
            if ip and addresses and ip not in addresses:
                continue
            stamp = float(peer.get("lastSeen") or peer.get("last_seen") or 0)
            if best is None or stamp > best[0]:
                best = (stamp, peer)
        return best[1] if best else None

    def _adopt_renamed_peer(self, peer_id: str, info: Dict[str, Any], ip: str) -> None:
        old = self._rename_source(peer_id, info, ip)
        if not old:
            return
        old_id = str(old.get("id") or "")
        if not old_id or old_id == peer_id:
            return
        self.store.rekey_peer(old_id, peer_id)
        with self._lock:
            self.peers.pop(old_id, None)
            for mapping in (self._folder_msgs, self._group_dirs, self._typing, self._typing_sent):
                for key in list(mapping.keys()):
                    if isinstance(key, tuple) and key and key[0] == old_id:
                        mapping[(peer_id,) + tuple(key[1:])] = mapping.pop(key)
                    elif key == old_id:
                        mapping[peer_id] = mapping.pop(key)
            for bucket in (self._folder_accept, self._folder_decline):
                moved = {key for key in bucket if isinstance(key, tuple) and key and key[0] == old_id}
                for key in moved:
                    bucket.discard(key)
                    bucket.add((peer_id,) + tuple(key[1:]))
            for transfer in self.transfers.values():
                if transfer.get("peerId") == old_id:
                    transfer["peerId"] = peer_id
            for meta in self._folder_meta.values():
                if meta.get("peer") == old_id:
                    meta["peer"] = peer_id
        self.bus.publish({
            "type": "peer-renamed",
            "oldId": old_id,
            "newId": peer_id,
            "name": info.get("name") or old.get("name") or "",
        })

    def peer_seen(self, info: Dict[str, Any], ip: str) -> None:
        peer_id = info.get("id")
        if not peer_id:
            return
        self._adopt_renamed_peer(peer_id, info, ip)
        with self._lock:
            peer = self.peers.get(peer_id)
            if peer is None:
                peer = {
                    "id": peer_id,
                    "name": info.get("name") or "Unknown",
                    "org": info.get("org") or "",
                    "status": info.get("status") or "online",
                    "message": info.get("message") or "",
                    "host": info.get("host") or "",
                    "port": int(info.get("port") or 0),
                    "addresses": [],
                    "online": True,
                    "lastSeen": _now(),
                }
                self.peers[peer_id] = peer
            peer.update({
                "name": info.get("name") or peer.get("name"),
                "org": info.get("org") or peer.get("org") or "",
                "status": info.get("status") or "online",
                "message": info.get("message") or "",
                "port": int(info.get("port") or peer.get("port") or 0),
                "online": True,
                "lastSeen": _now(),
            })
            if info.get("host"):
                peer["host"] = info["host"]
            if ip:
                addresses = [a for a in peer.get("addresses") or [] if a != ip]
                peer["addresses"] = (addresses + [ip])[:4]
        self.store.upsert_peer({
            "id": peer_id, "name": peer["name"], "org": peer["org"], "ip": (peer["addresses"] or [""])[-1],
            "status": peer["status"], "message": peer["message"], "last_seen": peer["lastSeen"],
            "host": peer["host"], "port": peer["port"],
        })

    def peer_address_hint(self, peer_id: str, address: str) -> None:
        with self._lock:
            peer = self.peers.get(peer_id)
            if not peer:
                return
            current = [a for a in peer.get("addresses") or [] if a != address]
            peer["addresses"] = ([address] + current)[:4]

    def peer_bye(self, peer_id: str) -> None:
        with self._lock:
            peer = self.peers.get(peer_id)
            if peer:
                peer["online"] = False
                peer["lastSeen"] = min(float(peer.get("lastSeen") or 0), _now() - PRESENCE_TIMEOUT - 1)

    async def _presence_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                payload = self.peers_payload()
                signature = "|".join(sorted(
                    "%s:%s:%s:%s" % (p["id"], p["online"], p["status"], p["name"]) for p in payload
                ))
                if signature != self._last_peer_signature:
                    self._last_peer_signature = signature
                    self.bus.publish({"type": "peers", "peers": payload})
                expired = [pid for pid, stamp in list(self._typing.items()) if _now() - stamp > TYPING_TIMEOUT]
                for pid in expired:
                    self._typing.pop(pid, None)
                    self.bus.publish({"type": "typing", "peerId": pid, "on": False})
                # An offer nobody accepted must not hold its bytes in memory.
                now = _now()
                for tid, transfer in list(self.transfers.items()):
                    if transfer.get("dir") != "out":
                        continue
                    if transfer.get("state") not in ("offering", "waiting"):
                        continue
                    if now - float(transfer.get("ts") or now) > OFFER_MAX_AGE:
                        self._fail_transfer(tid, "expired")
            except Exception:
                continue

    def peers_payload(self) -> List[Dict[str, Any]]:
        with self._lock:
            peers = list(self.peers.values())
        result = []
        for peer in peers:
            online = self._is_online(peer)
            result.append({
                "id": peer["id"],
                "name": peer.get("name") or "Unknown",
                "org": peer.get("org") or "",
                "status": peer.get("status") if online else "offline",
                "message": peer.get("message") or "",
                "host": peer.get("host") or "",
                "port": peer.get("port") or 0,
                "ip": (peer.get("addresses") or [""])[0],
                "online": online,
                "lastSeen": peer.get("lastSeen") or 0,
            })
        result.sort(key=lambda p: (not p["online"], p["name"].lower()))
        return result

    # -------------------------------------------------------------- chat

    def send_text(self, conv: str, text: str, broadcast: bool = False) -> List[Dict[str, Any]]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("empty")
        clean = clean[:MAX_TEXT]
        profile = self.cfg.profile()
        stamp = _now()
        if broadcast or conv == BROADCAST_CONV:
            targets = [peer["id"] for peer in self.peers_payload() if peer["online"]]
            if not targets:
                raise ValueError("no-peers")
            message = self.store.add_message({
                "conv": BROADCAST_CONV,
                "from_id": profile["id"],
                "from_name": profile["name"],
                "to_id": BROADCAST_CONV,
                "kind": "text",
                "text": clean,
                "ts": stamp,
                "state": "pending",
                "direction": "out",
                "broadcast": True,
            })
            self.bus.publish({"type": "message", "message": message})
            self._spawn(self._fanout(message, targets))
            return [message]
        message = self.store.add_message({
            "conv": conv,
            "from_id": profile["id"],
            "from_name": profile["name"],
            "to_id": conv,
            "kind": "text",
            "text": clean,
            "ts": stamp,
            "state": "pending",
            "direction": "out",
            "broadcast": False,
        })
        self.bus.publish({"type": "message", "message": message})
        self._spawn(self._deliver(message))
        return [message]

    def edit_message(self, message_id: str, text: str) -> Dict[str, Any]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("empty")
        message = self.store.get_message(message_id)
        if not message or message.get("direction") != "out" or message.get("kind") != "text":
            raise ValueError("not-editable")
        updated = self.store.update_text(message_id, clean[:MAX_TEXT], _now(), "out")
        if not updated:
            raise ValueError("not-editable")
        self.bus.publish({"type": "message-edit", "message": updated})
        self._spawn(self._deliver_edit(updated))
        return updated

    async def _deliver_edit(self, message: Dict[str, Any]) -> None:
        if message.get("broadcast"):
            targets = [peer["id"] for peer in self.peers_payload() if peer["online"]]
        else:
            targets = [message.get("conv") or ""]
        for peer_id in targets:
            peer = self.peers.get(peer_id)
            if not peer or not self._is_online(peer) or not self.core:
                continue
            try:
                await self.core.send_edit(peer, message)
            except Exception:
                continue

    async def _fanout(self, message: Dict[str, Any], targets: List[str]) -> None:
        """Deliver one announcement to every peer that is online right now."""
        delivered = 0
        try:
            for peer_id in targets:
                peer = self.peers.get(peer_id)
                if not peer or not self._is_online(peer) or not self.core:
                    continue
                try:
                    await self.core.send_text(peer, message)
                    delivered += 1
                except Exception:
                    continue
        finally:
            try:
                current = self.store.get_message(message["id"]) or {}
                if current.get("state") in ("pending", "queued"):
                    self._set_state([message["id"]], "sent" if delivered else "failed")
            except Exception:
                pass

    async def _deliver(self, message: Dict[str, Any]) -> None:
        peer = self.peers.get(message.get("conv") or "")
        if not peer or not self._is_online(peer) or not self.core:
            self._set_state([message["id"]], "queued")
            return
        try:
            state = await self.core.send_text(peer, message)
        except Exception:
            self._set_state([message["id"]], "queued")
            return
        self._set_state([message["id"]], "delivered" if state == "delivered" else "sent")

    def _set_state(self, ids: List[str], state: str) -> None:
        changed = self.store.update_state(ids, state)
        if changed:
            self.bus.publish({"type": "message-state", "ids": changed, "state": state})

    def text_message(self, peer: Dict[str, Any], header: Dict[str, Any]) -> Optional[str]:
        text = str(header.get("text") or "")[:MAX_TEXT]
        profile = self.cfg.profile()
        message = self.store.add_message({
            "id": str(header.get("id") or "") or None,
            "conv": peer.get("id"),
            "from_id": peer.get("id"),
            "from_name": peer.get("name") or "Unknown",
            "to_id": profile["id"],
            "kind": "text",
            "text": text,
            "ts": float(header.get("ts") or _now()),
            "state": "delivered",
            "direction": "in",
            "broadcast": bool(header.get("broadcast")),
        })
        self.bus.publish({"type": "message", "message": message})
        return message.get("id")

    def edit_text(self, peer: Dict[str, Any], header: Dict[str, Any]) -> bool:
        message_id = str(header.get("id") or "")
        text = str(header.get("text") or "")[:MAX_TEXT]
        if not message_id or not text.strip():
            return False
        updated = self.store.update_text(message_id, text, float(header.get("edited_at") or _now()), "in")
        if not updated:
            return False
        self.bus.publish({"type": "message-edit", "message": updated})
        return True

    def receipt(self, peer_id: str, ids: List[str], state: str) -> None:
        self._set_state(ids, state)

    def typing(self, peer_id: str) -> None:
        with self._lock:
            self._typing[peer_id] = _now()
        self.bus.publish({"type": "typing", "peerId": peer_id, "on": True})

    def send_typing(self, peer_id: str) -> None:
        peer = self.peers.get(peer_id)
        if not peer or not self._is_online(peer) or not self.core:
            return
        now = _now()
        if now - self._typing_sent.get(peer_id, 0) < 2.0:
            return
        self._typing_sent[peer_id] = now
        self._spawn(self.core.send_typing(peer))

    def mark_read(self, conv: str) -> None:
        ids = self.store.mark_read(conv)
        if not ids:
            return
        self.bus.publish({"type": "read", "conv": conv, "ids": ids})
        peer = self.peers.get(conv)
        if peer and self._is_online(peer) and self.core:
            self._spawn(self.core.send_receipt(peer, ids, "read"))

    async def _outbox_loop(self) -> None:
        while True:
            await asyncio.sleep(6.0)
            try:
                for message in self.store.queued_messages(_now() - QUEUE_MAX_AGE):
                    peer = self.peers.get(message.get("conv") or "")
                    if peer and self._is_online(peer):
                        await self._deliver(message)
            except Exception:
                continue

    # -------------------------------------------------------------- files

    def send_files(self, peer_id: str, paths: List[str]) -> List[Dict[str, Any]]:
        """Queue one or more already-complete files (kept for API compatibility)."""
        created: List[Dict[str, Any]] = []
        for raw in paths:
            path = Path(raw)
            if not path.is_file():
                continue
            result = self.begin_upload(peer_id, str(path), path.name, path.stat().st_size)
            source = result.get("source")
            if isinstance(source, LiveSource):
                source.finish()
            created.extend(result["messages"])
        return created

    def begin_upload(self, peer_id: str, origin: Any, name: str,
                     size: int, broadcast: bool = False,
                     group: str = "", root: str = "", rel: str = "",
                     folder: str = "", count: int = 0, total: int = 0) -> Dict[str, Any]:
        """Create transfers and offer the file before its HTTP upload finishes.

        `origin` is either a LiveSource (bytes coming from the window, never
        written to disk) or a real path chosen on this machine (served in place,
        so again nothing is copied).  Every file of a dropped folder shares one
        "folder" message: the first upload creates it and the others only add
        their path to it.
        """
        source = origin if isinstance(origin, LiveSource) else None
        path_obj = None
        if source is None:
            path_obj = Path(str(origin))
            if not path_obj.is_file():
                raise ValueError("missing-file")
        else:
            size = source.size
        profile = self.cfg.profile()
        broadcast = bool(broadcast or peer_id == BROADCAST_CONV)
        if broadcast:
            targets = [peer["id"] for peer in self.peers_payload() if peer["online"]]
            if not targets:
                raise ValueError("no-peers")
        else:
            peer = self.peers.get(peer_id)
            if not peer or not self._is_online(peer):
                raise ValueError("peer-offline")
            targets = [peer_id]

        safe_name = "".join(ch for ch in os.path.basename(name) if ch not in '\\/:*?"<>|').strip().strip(".")[:180] or "file"
        safe_rel = rel or safe_name
        mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        messages: List[Dict[str, Any]] = []
        for target in targets:
            target_peer = self.peers.get(target) or {}
            tid = uuid.uuid4().hex
            folder_id = ""
            if group and folder:
                folder_id, _folder = self._folder_out_message(
                    target, group, folder, count, total, safe_rel, int(size),
                    broadcast, target_peer)
            if folder_id:
                message_id = folder_id
            else:
                meta: Dict[str, Any] = {"tid": tid, "name": safe_name, "size": int(size), "mime": mime}
                if group:
                    meta["group"] = group
                    meta["root"] = root
                    meta["rel"] = safe_rel
                if broadcast:
                    meta["to_id"] = target
                    meta["to_name"] = target_peer.get("name") or "?"
                message = self.store.add_message({
                    "conv": BROADCAST_CONV if broadcast else target,
                    "from_id": profile["id"],
                    "from_name": profile["name"],
                    "to_id": BROADCAST_CONV if broadcast else target,
                    "kind": "file",
                    "text": safe_name,
                    "ts": _now(),
                    "state": "pending",
                    "direction": "out",
                    "broadcast": broadcast,
                    "meta": meta,
                })
                message_id = message["id"]
                messages.append(message)
                self.bus.publish({"type": "message", "message": message})
            transfer = {
                "tid": tid,
                "dir": "out",
                "peerId": target,
                "name": safe_name,
                "size": int(size),
                "mime": mime,
                "progress": 0,
                "state": "offering",
                "messageId": message_id,
                "path": str(path_obj) if path_obj is not None else "",
                "live": source,
                "broadcast": broadcast,
                "toName": target_peer.get("name") or "",
                "group": group,
                "root": root,
                "rel": safe_rel,
                "folder": bool(folder_id),
                "folderName": folder if folder_id else "",
                "folderCount": int(count or 0) if folder_id else 0,
                "folderSize": int(total or 0) if folder_id else 0,
                "ts": _now(),
            }
            self.transfers[tid] = transfer
            if source is not None:
                source.attach(tid)
            self._emit_transfer(tid)
            self._spawn(self._offer(target, tid, transfer))
        return {"messages": messages, "source": source}

    def abort_upload(self, source: LiveSource, reason: str = "upload-failed") -> None:
        source.finish(reason)
        for tid, transfer in list(self.transfers.items()):
            if transfer.get("live") is source and transfer.get("state") not in ("done", "failed"):
                self._fail_transfer(tid, reason)

    async def _offer(self, peer_id: str, tid: str, transfer: Dict[str, Any]) -> None:
        peer = self.peers.get(peer_id)
        if not peer:
            self._fail_transfer(tid, "peer-offline")
            return
        try:
            await self.core.offer_file(peer, {
                "tid": tid, "mid": transfer.get("messageId") or "",
                "name": transfer["name"], "size": transfer["size"], "mime": transfer["mime"],
                "broadcast": bool(transfer.get("broadcast")),
                "from_name": self.cfg.profile()["name"],
                "group": transfer.get("group") or "",
                "root": transfer.get("root") or "",
                "rel": transfer.get("rel") or "",
                "folder": transfer.get("folderName") or "",
                "fcount": int(transfer.get("folderCount") or 0),
                "fsize": int(transfer.get("folderSize") or 0),
            })
            if transfer["state"] == "offering":
                transfer["state"] = "waiting"
                self._emit_transfer(tid)
            if transfer.get("messageId"):
                # One tick as soon as the offer left this machine. The
                # receiver shares this message id, so its read receipt can
                # turn the tick into the second (read) tick.
                self._set_state([transfer["messageId"]], "sent")
        except Exception:
            self._fail_transfer(tid, "unreachable")

    def transfer_source(self, tid: str) -> Optional[Dict[str, Any]]:
        transfer = self.transfers.get(tid)
        if not transfer or transfer.get("dir") != "out":
            return None
        live = transfer.get("live")
        path = str(transfer.get("path") or "")
        if isinstance(live, LiveSource):
            if live.is_disposed():
                return None
        elif not path or not os.path.isfile(path):
            return None
        return {"path": path, "name": transfer["name"], "size": transfer["size"],
                "live": live}

    def _release_source(self, transfer: Dict[str, Any]) -> None:
        """Give the bytes of a finished send back, so nothing is kept."""
        live = transfer.get("live")
        if transfer.get("dir") == "out" and isinstance(live, LiveSource):
            live.detach(transfer["tid"])

    def file_progress(self, tid: str, sent: int) -> None:
        transfer = self.transfers.get(tid)
        if not transfer:
            return
        transfer["progress"] = sent
        if transfer["state"] != "active":
            transfer["state"] = "active"
        self._emit_transfer(tid)

    def file_delivered(self, tid: str) -> None:
        transfer = self.transfers.get(tid)
        if not transfer:
            return
        transfer["state"] = "done"
        transfer["progress"] = transfer["size"]
        self._emit_transfer(tid)
        if transfer.get("messageId"):
            if transfer.get("folder"):
                # The folder bubble turns green only when every file is done.
                self._folder_out_state(transfer["messageId"])
            else:
                self._set_state([transfer["messageId"]], "delivered")
        self._release_source(transfer)

    def file_abort(self, tid: str, reason: str) -> None:
        self._fail_transfer(tid, reason or "aborted")

    def _fail_transfer(self, tid: str, reason: str) -> None:
        transfer = self.transfers.get(tid)
        if not transfer or transfer["state"] in ("done", "failed"):
            return
        transfer["state"] = "failed"
        transfer["error"] = reason
        self._emit_transfer(tid)
        if transfer.get("messageId"):
            if transfer.get("folder"):
                message = self.store.get_message(transfer["messageId"]) or {}
                if message.get("direction") == "out":
                    self._folder_out_state(transfer["messageId"])
                else:
                    self._folder_in_state(transfer["messageId"])
            else:
                self._set_state([transfer["messageId"]], "failed")
        self._release_source(transfer)

    def file_offer(self, peer_id: str, offer: Dict[str, Any]) -> None:
        tid = offer.get("tid")
        if not tid:
            return
        if tid in self.transfers:
            return
        profile = self.cfg.profile()
        sender = (self.peers.get(peer_id) or {}).get("name") or offer.get("from_name") or "Unknown"
        broadcast = bool(offer.get("broadcast"))
        group = str(offer.get("group") or "")
        folder = str(offer.get("folder") or "")
        rel = str(offer.get("rel") or offer.get("name") or "")
        key = (peer_id, group) if (group and folder) else None
        if key:
            # One bubble per folder: the first file creates it and tells the
            # user how many files and bytes are coming.
            message_id, _message = self._folder_in_message(
                peer_id, group, folder, int(offer.get("fcount") or 0),
                int(offer.get("fsize") or 0), rel, int(offer.get("size") or 0),
                broadcast, sender, str(offer.get("mid") or ""))
        else:
            message = self.store.add_message({
                "id": str(offer.get("mid") or "") or None,
                "conv": BROADCAST_CONV if broadcast else peer_id,
                "from_id": peer_id,
                "from_name": sender,
                "to_id": profile["id"],
                "kind": "file",
                "text": offer.get("name") or "file",
                "ts": _now(),
                "state": "offered",
                "direction": "in",
                "broadcast": broadcast,
                "meta": {"tid": tid, "name": offer.get("name"), "size": offer.get("size"), "mime": offer.get("mime"),
                         "group": group, "root": offer.get("root") or "",
                         "rel": offer.get("rel") or ""},
            })
            message_id = message["id"]
            self.bus.publish({"type": "message", "message": message})
        self.transfers[tid] = {
            "tid": tid,
            "dir": "in",
            "peerId": peer_id,
            "name": offer.get("name") or "file",
            "size": int(offer.get("size") or 0),
            "mime": offer.get("mime") or "",
            "progress": 0,
            "state": "offered",
            "messageId": message_id,
            "broadcast": broadcast,
            "group": group,
            "root": offer.get("root") or "",
            "rel": rel,
            "folder": bool(key),
            "folderName": folder if key else "",
            "folderCount": int(offer.get("fcount") or 0) if key else 0,
            "folderSize": int(offer.get("fsize") or 0) if key else 0,
            "ts": _now(),
        }
        self._emit_transfer(tid)
        with self._folder_lock:
            declined = bool(key and key in self._folder_decline)
            accepted = bool(key and key in self._folder_accept)
        if declined:
            self.decline_file(tid)
        elif accepted or self.cfg.get("auto_accept_files"):
            self.accept_file(tid)

    @staticmethod
    def _safe_component(value: str, fallback: str) -> str:
        clean = "".join(ch for ch in str(value or "") if ch not in '\\/:*?"<>|').strip().strip(".")
        return (clean or fallback)[:64]

    def _transfer_folder(self, peer_id: str, label: str = "", exclusive: bool = False) -> Path:
        peer = self.peers.get(peer_id) or {}
        sender = self._safe_component(peer.get("name") or "Unknown", "Unknown")
        base = Path(self.cfg.get("download_dir"))
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
        if label:
            stamp += " " + self._safe_component(label, "folder")
        folder = base / sender / stamp
        if exclusive:
            # A dropped folder always gets a folder of its own, even when two
            # folders with the same name arrive in the same minute.
            candidate = folder
            index = 2
            while candidate.exists():
                candidate = folder.with_name(folder.name + " (%d)" % index)
                index += 1
            folder = candidate
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _group_folder(self, peer_id: str, group: str) -> Path:
        """The folder shared by every file of one dropped folder."""
        key = (peer_id, group)
        with self._lock:
            folder = self._group_dirs.get(key)
            if folder is None:
                folder = self._transfer_folder(peer_id, exclusive=True)
                self._group_dirs[key] = folder
            return folder

    # ---------------------------------------------------------- folder messages

    def _folder_out_message(self, target: str, group: str, folder: str, count: int,
                            total: int, rel: str, size: int, broadcast: bool,
                            target_peer: Dict[str, Any]) -> tuple:
        """The single outgoing bubble shared by every file of one folder."""
        key = (target, group)
        created = None
        updated = None
        with self._folder_lock:
            mid = self._folder_msgs.get(key)
            if mid:
                meta = dict(self._folder_meta.get(mid) or {})
                if not meta:
                    meta = dict((self.store.get_message(mid) or {}).get("meta") or {})
            else:
                profile = self.cfg.profile()
                name = self._safe_component(folder, "folder")
                meta = {"group": group, "name": name,
                        "count": max(1, int(count or 0)),
                        "size": int(total or size or 0), "files": []}
                if broadcast:
                    meta["to_id"] = target
                    meta["to_name"] = target_peer.get("name") or "?"
                created = self.store.add_message({
                    "conv": BROADCAST_CONV if broadcast else target,
                    "from_id": profile["id"],
                    "from_name": profile["name"],
                    "to_id": BROADCAST_CONV if broadcast else target,
                    "kind": "folder",
                    "text": name,
                    "ts": _now(),
                    "state": "pending",
                    "direction": "out",
                    "broadcast": broadcast,
                    "meta": meta,
                })
                mid = created["id"]
                self._folder_msgs[key] = mid
            files = list(meta.get("files") or [])
            if not any(item.get("rel") == rel for item in files):
                files.append({"rel": rel, "size": int(size or 0)})
            meta["files"] = files
            meta["count"] = max(int(meta.get("count") or 0), len(files))
            if int(total or 0) > int(meta.get("size") or 0):
                meta["size"] = int(total)
            self._folder_meta[mid] = meta
            updated = self.store.update_meta(mid, meta)
        if created is not None:
            self.bus.publish({"type": "message", "message": created})
        if updated:
            self.bus.publish({"type": "message-meta", "message": updated})
        return mid, updated or created

    def _folder_in_message(self, peer_id: str, group: str, folder: str, count: int,
                           total: int, rel: str, size: int, broadcast: bool,
                           sender: str, message_id: str = "") -> tuple:
        """The single incoming bubble that collects a dropped folder."""
        key = (peer_id, group)
        created = None
        updated = None
        with self._folder_lock:
            mid = self._folder_msgs.get(key)
            if mid:
                meta = dict(self._folder_meta.get(mid) or {})
                if not meta:
                    meta = dict((self.store.get_message(mid) or {}).get("meta") or {})
            else:
                profile = self.cfg.profile()
                name = self._safe_component(folder, "folder")
                meta = {"group": group, "name": name, "peer": peer_id,
                        "count": max(1, int(count or 0)),
                        "size": int(total or size or 0), "files": []}
                created = self.store.add_message({
                    "id": message_id or None,
                    "conv": BROADCAST_CONV if broadcast else peer_id,
                    "from_id": peer_id,
                    "from_name": sender,
                    "to_id": profile["id"],
                    "kind": "folder",
                    "text": name,
                    "ts": _now(),
                    "state": "offered",
                    "direction": "in",
                    "broadcast": broadcast,
                    "meta": meta,
                })
                mid = created["id"]
                self._folder_msgs[key] = mid
            files = list(meta.get("files") or [])
            if not any(item.get("rel") == rel for item in files):
                files.append({"rel": rel, "size": int(size or 0)})
            meta["files"] = files
            meta["count"] = max(int(meta.get("count") or 0), len(files))
            if int(total or 0) > int(meta.get("size") or 0):
                meta["size"] = int(total)
            self._folder_meta[mid] = meta
            updated = self.store.update_meta(mid, meta)
        if created is not None:
            self.bus.publish({"type": "message", "message": created})
        if updated:
            self.bus.publish({"type": "message-meta", "message": updated})
        return mid, updated or created

    def _folder_out_state(self, message_id: str) -> None:
        items = [t for t in self.transfers.values()
                 if t.get("folder") and t.get("messageId") == message_id]
        if not items or not all(t["state"] in ("done", "failed", "declined") for t in items):
            return
        expected = int((((self.store.get_message(message_id) or {}).get("meta") or {})
                        .get("count")) or 0)
        if expected and len(items) < expected:
            return
        states = [t["state"] for t in items]
        if all(state == "done" for state in states):
            self._set_state([message_id], "delivered")
        elif all(state == "declined" for state in states):
            self._set_state([message_id], "declined")
        elif all(state == "failed" for state in states):
            self._set_state([message_id], "failed")

    def _folder_saved(self, transfer: Dict[str, Any]) -> None:
        mid = transfer.get("messageId") or ""
        if not mid:
            return
        meta = (self.store.get_message(mid) or {}).get("meta") or {}
        group = str(meta.get("group") or transfer.get("group") or "")
        peer = str(meta.get("peer") or transfer.get("peerId") or "")
        name = self._safe_component(meta.get("name") or "", "folder")
        if not group:
            return
        folder = self._group_folder(peer, group)
        if name:
            folder = folder / name
        updated = self.store.update_meta(mid, {"path": str(folder)})
        if updated:
            self.bus.publish({"type": "message-meta", "message": updated})
        self._set_state([mid], "delivered")

    def _folder_in_done(self, transfer: Dict[str, Any]) -> None:
        mid = transfer.get("messageId") or ""
        items = [t for t in self.transfers.values() if t.get("messageId") == mid]
        expected = int((((self.store.get_message(mid) or {}).get("meta") or {})
                        .get("count")) or 0)
        if expected and len(items) < expected:
            return
        if not items or all(t["state"] == "done" for t in items):
            self._folder_saved(transfer)

    def _folder_in_state(self, message_id: str) -> None:
        items = [t for t in self.transfers.values() if t.get("messageId") == message_id]
        if not items or any(t["state"] not in ("done", "failed", "declined") for t in items):
            return
        states = [t["state"] for t in items]
        if all(state == "declined" for state in states):
            self._set_state([message_id], "declined")
        elif all(state == "failed" for state in states):
            self._set_state([message_id], "failed")

    def _folder_key_of(self, message_id: str) -> tuple:
        message = self.store.get_message(message_id)
        if not message or message.get("kind") != "folder" or message.get("direction") != "in":
            return None, None
        meta = message.get("meta") or {}
        group = str(meta.get("group") or "")
        peer = str(meta.get("peer") or message.get("conv") or "")
        if not group:
            return None, None
        return (peer, group), message

    def accept_folder(self, message_id: str) -> None:
        """Accept every file of a folder, also the ones still on their way."""
        key, _message = self._folder_key_of(message_id)
        if not key:
            raise ValueError("not-folder")
        with self._folder_lock:
            self._folder_decline.discard(key)
            self._folder_accept.add(key)
        for tid, transfer in list(self.transfers.items()):
            if transfer.get("messageId") == message_id and transfer.get("state") == "offered":
                self.accept_file(tid)

    def decline_folder(self, message_id: str) -> None:
        """Decline a whole folder and everything that arrives later."""
        key, _message = self._folder_key_of(message_id)
        if not key:
            raise ValueError("not-folder")
        with self._folder_lock:
            self._folder_accept.discard(key)
            self._folder_decline.add(key)
        for tid, transfer in list(self.transfers.items()):
            if transfer.get("messageId") == message_id and transfer.get("state") == "offered":
                self.decline_file(tid)

    def _incoming_path(self, peer_id: str, name: str, group: str = "", rel: str = "") -> Path:
        if group:
            folder = self._group_folder(peer_id, group)
        else:
            folder = self._transfer_folder(peer_id)
        parts = [self._safe_component(part, "folder")
                 for part in str(rel or "").replace("\\", "/").split("/")
                 if part not in ("", ".", "..")]
        if parts:
            safe = parts[-1]
            if len(parts) > 1:
                folder = folder.joinpath(*parts[:-1])
        else:
            safe = self._safe_component(os.path.basename(name), "file")
        folder.mkdir(parents=True, exist_ok=True)
        candidate = folder / safe
        stem, suffix = candidate.stem, candidate.suffix
        index = 1
        while candidate.exists():
            candidate = folder / ("%s (%d)%s" % (stem, index, suffix))
            index += 1
        return candidate

    def accept_file(self, tid: str) -> None:
        transfer = self.transfers.get(tid)
        if not transfer or transfer["state"] != "offered":
            return
        peer = self.peers.get(transfer["peerId"])
        if not peer or not self._is_online(peer) or not self.core:
            self._fail_transfer(tid, "peer-offline")
            return
        try:
            target = self._incoming_path(transfer["peerId"], transfer["name"],
                                         transfer.get("group") or "", transfer.get("rel") or "")
        except OSError:
            self._fail_transfer(tid, "download-dir-failed")
            return
        transfer["state"] = "active"
        transfer["savePath"] = str(target)
        self._emit_transfer(tid)
        self._spawn(self._receive(tid, peer, target))

    async def _receive(self, tid: str, peer: Dict[str, Any], target: Path) -> None:
        part = target.with_name(target.name + ".part")
        transfer = self.transfers.get(tid)
        if not transfer:
            return

        def progress(received: int) -> None:
            transfer["progress"] = received
            self._emit_transfer(tid)

        try:
            await self.core.receive_file(peer, tid, str(part), progress)
        except Exception as exc:
            with contextlib.suppress(OSError):
                part.unlink()
            self._fail_transfer(tid, str(exc)[:80] or "failed")
            return
        try:
            os.replace(part, target)
        except OSError as exc:
            self._fail_transfer(tid, "save-failed")
            return
        transfer["state"] = "done"
        transfer["progress"] = transfer["size"]
        transfer["path"] = str(target)
        self._emit_transfer(tid)
        if transfer.get("messageId"):
            if transfer.get("folder"):
                # The folder message opens the whole folder once every file
                # has landed, not the last file alone.
                self._folder_in_done(transfer)
            else:
                message = self.store.update_meta(transfer["messageId"], {"path": str(target)})
                if message:
                    self.bus.publish({"type": "message-meta", "message": message})
                self._set_state([transfer["messageId"]], "delivered")

    def decline_file(self, tid: str) -> None:
        transfer = self.transfers.get(tid)
        if not transfer or transfer["state"] != "offered":
            return
        peer = self.peers.get(transfer["peerId"])
        transfer["state"] = "declined"
        self._emit_transfer(tid)
        if peer and self.core:
            self._spawn(self.core.decline_file(peer, tid))
        if transfer.get("messageId"):
            if transfer.get("folder"):
                self._folder_in_state(transfer["messageId"])
            else:
                self._set_state([transfer["messageId"]], "declined")

    def file_declined(self, peer_id: str, tid: str) -> None:
        transfer = self.transfers.get(tid)
        if not transfer:
            return
        transfer["state"] = "declined"
        self._emit_transfer(tid)
        if transfer.get("messageId"):
            if transfer.get("folder"):
                message = self.store.get_message(transfer["messageId"]) or {}
                if message.get("direction") == "in":
                    self._folder_in_state(transfer["messageId"])
                else:
                    self._folder_out_state(transfer["messageId"])
            else:
                self._set_state([transfer["messageId"]], "declined")
        self._release_source(transfer)

    def _emit_transfer(self, tid: str) -> None:
        transfer = self.transfers.get(tid)
        if not transfer:
            return
        self.bus.publish({"type": "transfer", "transfer": self._public_transfer(transfer)})

    @staticmethod
    def _public_transfer(transfer: Dict[str, Any]) -> Dict[str, Any]:
        return {key: value for key, value in transfer.items() if key not in ("path", "savePath", "live")}

    def transfers_payload(self) -> List[Dict[str, Any]]:
        return [self._public_transfer(t) for t in self.transfers.values()]

    # -------------------------------------------------------------- settings

    def settings_public(self) -> Dict[str, Any]:
        settings = dict(self.cfg.data)
        settings.pop("user_id", None)
        settings.pop("org", None)
        if self.core:
            settings["active_port"] = self.core.port
            settings["interfaces"] = self.core.discovery.interface_count
        return settings

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        network_keys = ("channel", "discovery", "tcp_port", "discovery_port", "multicast_group")
        before = {key: self.cfg.get(key) for key in network_keys}
        self.cfg.update(patch)
        after = {key: self.cfg.get(key) for key in network_keys}
        if before != after:
            self._spawn(self._restart_network())
        elif self.core:
            self._spawn(self.core.announce_now())
        payload = self.settings_public()
        self.bus.publish({"type": "settings", "settings": payload})
        return payload

    async def _restart_network(self) -> None:
        if self.core:
            with contextlib.suppress(Exception):
                await self.core.stop()
        self.core = NetCore(self.cfg, self)
        with contextlib.suppress(Exception):
            await self.core.start()

    # -------------------------------------------------------------- queries

    def history(self, conv: str, limit: int = 60, before: float | None = None) -> List[Dict[str, Any]]:
        if conv == BROADCAST_CONV:
            items = self.store.broadcast_messages(limit)
        else:
            items = self.store.messages(conv, limit, before)
        return [self._decorate(message) for message in items]

    def _decorate(self, message: Dict[str, Any]) -> Dict[str, Any]:
        tid = (message.get("meta") or {}).get("tid")
        if tid and tid in self.transfers:
            message = dict(message)
            message["transfer"] = self._public_transfer(self.transfers[tid])
        return message

    def search(self, term: str) -> List[Dict[str, Any]]:
        return [self._decorate(message) for message in self.store.search(term)]

    def state(self) -> Dict[str, Any]:
        profile = self.cfg.profile()
        return {
            "me": {**profile, "port": self.core.port if self.core else 0, "version": APP_VERSION},
            "peers": self.peers_payload(),
            "conversations": self.store.conversations(),
            "transfers": self.transfers_payload(),
            "settings": self.settings_public(),
            "network": {
                "channel": self.cfg.get("channel"),
                "discovery": bool(self.cfg.get("discovery")),
                "port": self.core.port if self.core else 0,
                "error": self.last_error,
                "uptime": round(_now() - self.started_at),
            },
        }

    # -------------------------------------------------------------- misc

    def allowed_dirs(self) -> List[Path]:
        return [Path(self.cfg.get("download_dir")).resolve()]

    def is_allowed_path(self, path: str) -> bool:
        try:
            target = Path(path).resolve()
        except OSError:
            return False
        for base in self.allowed_dirs():
            try:
                target.relative_to(base)
                return True
            except ValueError:
                continue
        return False

    def open_path(self, path: str, reveal: bool = False) -> None:
        if not self.is_allowed_path(path):
            raise ValueError("forbidden")
        target = Path(path)
        if not target.exists():
            raise ValueError("missing")
        if os.name == "nt":
            if reveal and target.is_file():
                os.startfile(str(target.parent))
            else:
                os.startfile(str(target))
        else:
            import subprocess
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(target if not reveal else target.parent)])

