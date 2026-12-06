"""SQLite persistence for LAN Messenger Pro: messages, peers and trusted devices.

Changes from the old store:

* schema is versioned with ``PRAGMA user_version`` and migrated step by step,
  so future changes are safe and ordered instead of ad-hoc ALTERs;
* a ``trusted_devices`` table backs trust-on-first-use (TOFU): each peer's
  certificate fingerprint and public key are pinned, and a later change is
  recorded so the service can refuse or ask;
* search escapes the LIKE wildcards ``%`` and ``_`` and uses an index;
* an edit keeps the previous text in ``message_edits`` (audit trail);
* ``prune`` trims very old history so the database never grows forever.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_VERSION = 3

BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conv TEXT NOT NULL,
    from_id TEXT,
    from_name TEXT,
    to_id TEXT,
    kind TEXT,
    text TEXT,
    ts REAL,
    state TEXT,
    meta TEXT,
    read INTEGER DEFAULT 0,
    direction TEXT,
    broadcast INTEGER DEFAULT 0,
    edited_at REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conv, ts);
CREATE INDEX IF NOT EXISTS idx_messages_state ON messages(direction, kind, state);

CREATE TABLE IF NOT EXISTS peers (
    id TEXT PRIMARY KEY,
    name TEXT,
    org TEXT,
    ip TEXT,
    status TEXT,
    message TEXT,
    last_seen REAL,
    host TEXT,
    port INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS trusted_devices (
    device_id TEXT PRIMARY KEY,
    fingerprint TEXT,
    public_key TEXT,
    name TEXT,
    host TEXT,
    status TEXT DEFAULT 'trusted',   -- trusted | pending | changed | blocked
    first_seen REAL,
    last_seen REAL,
    prev_fingerprint TEXT
);

CREATE TABLE IF NOT EXISTS message_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT,
    old_text TEXT,
    edited_at REAL
);
"""


def _escape_like(term: str) -> str:
    """Escape LIKE wildcards so a user's % or _ is matched literally."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Store:
    # Receipts can arrive out of order, so states only ever move forward.
    STATE_RANK = {"pending": 0, "queued": 1, "sent": 2, "delivered": 3, "read": 4}

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._migrate()

    # ------------------------------------------------------------- migration

    def _migrate(self) -> None:
        version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
        # Fresh database: create everything and jump to the latest version.
        if version == 0 and not self._table_exists("messages"):
            self._db.executescript(BASE_SCHEMA)
            self._set_version(SCHEMA_VERSION)
            self._db.commit()
            return
        # Legacy database from protocol 1 (no user_version): bring it forward.
        if version == 0:
            self._db.executescript(BASE_SCHEMA)  # adds new tables/indexes if missing
            self._ensure_column("messages", "broadcast", "INTEGER DEFAULT 0")
            self._ensure_column("messages", "edited_at", "REAL DEFAULT 0")
            self._ensure_column("peers", "port", "INTEGER DEFAULT 0")
            version = 1
            self._set_version(version)
        if version < 2:
            # v2 introduced the trusted_devices table (already in BASE_SCHEMA).
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS trusted_devices ("
                "device_id TEXT PRIMARY KEY, fingerprint TEXT, public_key TEXT,"
                "name TEXT, host TEXT, status TEXT DEFAULT 'trusted',"
                "first_seen REAL, last_seen REAL, prev_fingerprint TEXT);"
            )
            version = 2
            self._set_version(version)
        if version < 3:
            # v3 introduced the edit audit trail and the state index.
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS message_edits ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT,"
                "old_text TEXT, edited_at REAL);"
                "CREATE INDEX IF NOT EXISTS idx_messages_state"
                " ON messages(direction, kind, state);"
            )
            version = 3
            self._set_version(version)
        self._db.commit()

    def _table_exists(self, name: str) -> bool:
        row = self._db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        return row is not None

    def _ensure_column(self, table: str, column: str, decl: str) -> None:
        cols = {row["name"] for row in self._db.execute("PRAGMA table_info(%s)" % table)}
        if column not in cols:
            self._db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, decl))

    def _set_version(self, version: int) -> None:
        self._db.execute("PRAGMA user_version = %d" % int(version))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:16]

    @staticmethod
    def _row(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        try:
            item["meta"] = json.loads(item.get("meta") or "{}")
        except Exception:
            item["meta"] = {}
        item["read"] = bool(item.get("read"))
        item["broadcast"] = bool(item.get("broadcast"))
        item["edited_at"] = float(item.get("edited_at") or 0)
        return item

    # ------------------------------------------------------------- messages

    def add_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        record = {
            "id": message.get("id") or self.new_id(),
            "conv": message.get("conv") or "",
            "from_id": message.get("from_id") or "",
            "from_name": message.get("from_name") or "",
            "to_id": message.get("to_id") or "",
            "kind": message.get("kind") or "text",
            "text": message.get("text") or "",
            "ts": float(message.get("ts") or time.time()),
            "state": message.get("state") or "sent",
            "meta": json.dumps(message.get("meta") or {}, ensure_ascii=False),
            "read": 1 if message.get("read") else 0,
            "direction": message.get("direction") or "out",
            "broadcast": 1 if message.get("broadcast") else 0,
            "edited_at": float(message.get("edited_at") or 0),
        }
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO messages (id, conv, from_id, from_name, to_id, kind, text, ts, state, meta, read, direction, broadcast, edited_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record["id"], record["conv"], record["from_id"], record["from_name"], record["to_id"],
                 record["kind"], record["text"], record["ts"], record["state"], record["meta"],
                 record["read"], record["direction"], record["broadcast"], record["edited_at"]),
            )
            self._db.commit()
        return self.get_message(record["id"]) or {}

    def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._db.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return self._row(row) if row else None

    def update_state(self, ids: Iterable[str], state: str) -> List[str]:
        items = [str(i) for i in ids if i]
        if not items:
            return []
        rank = self.STATE_RANK.get(state)
        placeholders = ",".join("?" for _ in items)
        with self._lock:
            rows = self._db.execute(
                "SELECT id, state FROM messages WHERE id IN (" + placeholders + ")", items,
            ).fetchall()
            changed = []
            for row in rows:
                current = self.STATE_RANK.get(str(row["state"] or ""))
                if state in ("failed", "declined"):
                    if current is not None and current >= self.STATE_RANK["read"]:
                        continue
                elif rank is not None and current is not None and rank <= current:
                    continue
                changed.append(row["id"])
            if changed:
                marks = ",".join("?" for _ in changed)
                self._db.execute("UPDATE messages SET state = ? WHERE id IN (" + marks + ")", [state] + changed)
                self._db.commit()
        return changed

    def update_text(self, message_id: str, text: str, edited_at: float,
                    direction: str = "") -> Optional[Dict[str, Any]]:
        """Change a text message, keeping its id, place and previous version."""
        with self._lock:
            row = self._db.execute("SELECT kind, direction, text FROM messages WHERE id = ?",
                                   (message_id,)).fetchone()
            if not row or row["kind"] != "text":
                return None
            if direction and row["direction"] != direction:
                return None
            self._db.execute(
                "INSERT INTO message_edits (message_id, old_text, edited_at) VALUES (?, ?, ?)",
                (message_id, row["text"], float(edited_at)),
            )
            self._db.execute("UPDATE messages SET text = ?, edited_at = ? WHERE id = ?",
                             (text, float(edited_at), message_id))
            self._db.commit()
        return self.get_message(message_id)

    def edit_history(self, message_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT old_text, edited_at FROM message_edits WHERE message_id = ? ORDER BY edited_at",
                (message_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_meta(self, message_id: str, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        row = self.get_message(message_id)
        if not row:
            return None
        meta = dict(row.get("meta") or {})
        meta.update(patch)
        with self._lock:
            self._db.execute("UPDATE messages SET meta = ? WHERE id = ?",
                             (json.dumps(meta, ensure_ascii=False), message_id))
            self._db.commit()
        return self.get_message(message_id)

    def mark_read(self, conv: str) -> List[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM messages WHERE conv = ? AND direction = ? AND read = 0", (conv, "in")
            ).fetchall()
            ids = [row["id"] for row in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                self._db.execute("UPDATE messages SET read = 1 WHERE id IN (" + placeholders + ")", ids)
                self._db.commit()
        return ids

    def messages(self, conv: str, limit: int = 60, before: float | None = None) -> List[Dict[str, Any]]:
        query = "SELECT * FROM messages WHERE conv = ?"
        params: List[Any] = [conv]
        if before:
            query += " AND ts < ?"
            params.append(float(before))
        query += " ORDER BY ts DESC LIMIT ?"
        params.append(max(1, min(400, int(limit))))
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [self._row(row) for row in reversed(rows)]

    def broadcast_messages(self, limit: int = 60) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM messages WHERE conv = ? AND broadcast = 1 ORDER BY ts DESC LIMIT ?",
                ("broadcast", max(1, min(400, int(limit)))),
            ).fetchall()
        return [self._row(row) for row in reversed(rows)]

    def conversations(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT m.* FROM messages m JOIN (SELECT conv, MAX(ts) AS ts FROM messages GROUP BY conv) latest"
                " ON m.conv = latest.conv AND m.ts = latest.ts ORDER BY m.ts DESC"
            ).fetchall()
            counts = self._db.execute(
                "SELECT conv, COUNT(*) AS n FROM messages WHERE read = 0 AND direction = ? GROUP BY conv", ("in",)
            ).fetchall()
        unread = {row["conv"]: row["n"] for row in counts}
        result = []
        for row in rows:
            item = self._row(row)
            item["unread"] = int(unread.get(item["conv"], 0))
            result.append(item)
        return result

    def queued_messages(self, since: float) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM messages WHERE direction = ? AND kind = ? AND state IN (?, ?) AND ts > ? ORDER BY ts",
                ("out", "text", "queued", "pending", since),
            ).fetchall()
        return [self._row(row) for row in rows]

    def search(self, term: str, limit: int = 40) -> List[Dict[str, Any]]:
        clean = str(term).strip()
        if not clean:
            return []
        needle = "%" + _escape_like(clean) + "%"
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM messages WHERE text LIKE ? ESCAPE '\\' ORDER BY ts DESC LIMIT ?",
                (needle, max(1, min(200, int(limit)))),
            ).fetchall()
        return [self._row(row) for row in rows]

    def clear_history(self, conv: str) -> None:
        if not conv:
            return
        with self._lock:
            self._db.execute(
                "DELETE FROM message_edits WHERE message_id IN (SELECT id FROM messages WHERE conv = ?)",
                (conv,),
            )
            self._db.execute("DELETE FROM messages WHERE conv = ?", (conv,))
            self._db.commit()

    def prune(self, max_age_days: int = 365) -> int:
        """Remove messages older than ``max_age_days``; returns the count removed."""
        if max_age_days <= 0:
            return 0
        cutoff = time.time() - max_age_days * 24 * 3600
        with self._lock:
            cur = self._db.execute("DELETE FROM messages WHERE ts < ?", (cutoff,))
            self._db.execute(
                "DELETE FROM message_edits WHERE message_id NOT IN (SELECT id FROM messages)"
            )
            self._db.commit()
            return cur.rowcount or 0

    # ------------------------------------------------------------- peers

    def upsert_peer(self, peer: Dict[str, Any]) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO peers (id, name, org, ip, status, message, last_seen, host, port)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET name=excluded.name, org=excluded.org, ip=excluded.ip,"
                " status=excluded.status, message=excluded.message, last_seen=excluded.last_seen,"
                " host=excluded.host, port=excluded.port",
                (peer.get("id"), peer.get("name"), peer.get("org"), peer.get("ip"), peer.get("status"),
                 peer.get("message"), float(peer.get("last_seen") or time.time()), peer.get("host"),
                 int(peer.get("port") or 0)),
            )
            self._db.commit()

    def peers(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM peers ORDER BY last_seen DESC").fetchall()
        return [dict(row) for row in rows]

    def rekey_peer(self, old_id: str, new_id: str) -> None:
        """Move a contact and its whole history to a new conversation id."""
        if not old_id or not new_id or old_id == new_id:
            return
        with self._lock:
            self._db.execute("UPDATE messages SET conv = ? WHERE conv = ?", (new_id, old_id))
            self._db.execute("UPDATE messages SET from_id = ? WHERE from_id = ?", (new_id, old_id))
            self._db.execute("UPDATE messages SET to_id = ? WHERE to_id = ?", (new_id, old_id))
            self._db.execute("DELETE FROM peers WHERE id = ?", (new_id,))
            self._db.execute("UPDATE peers SET id = ? WHERE id = ?", (new_id, old_id))
            self._db.commit()

    # ------------------------------------------------------------- trusted devices (TOFU)

    def get_trust(self, device_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM trusted_devices WHERE device_id = ?", (device_id,)
            ).fetchone()
        return dict(row) if row else None

    def remember_device(self, device_id: str, fingerprint: str, public_key: str,
                        name: str, host: str, status: str) -> None:
        """Create or refresh a device record. The status is set by the service."""
        now = time.time()
        with self._lock:
            existing = self._db.execute(
                "SELECT fingerprint, first_seen FROM trusted_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if existing is None:
                self._db.execute(
                    "INSERT INTO trusted_devices (device_id, fingerprint, public_key, name, host,"
                    " status, first_seen, last_seen, prev_fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (device_id, fingerprint, public_key, name, host, status, now, now, ""),
                )
            else:
                prev = existing["fingerprint"] if existing["fingerprint"] != fingerprint else ""
                self._db.execute(
                    "UPDATE trusted_devices SET fingerprint = ?, public_key = ?, name = ?, host = ?,"
                    " status = ?, last_seen = ?, prev_fingerprint = CASE WHEN ? != '' THEN ? ELSE prev_fingerprint END"
                    " WHERE device_id = ?",
                    (fingerprint, public_key, name, host, status, now, prev, prev, device_id),
                )
            self._db.commit()

    def set_trust_status(self, device_id: str, status: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE trusted_devices SET status = ? WHERE device_id = ?", (status, device_id)
            )
            self._db.commit()

    def trusted_devices(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM trusted_devices ORDER BY last_seen DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def forget_device(self, device_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM trusted_devices WHERE device_id = ?", (device_id,))
            self._db.commit()