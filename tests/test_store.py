"""Storage: migrations, forward-only states, safe search, TOFU records."""

from __future__ import annotations

import time

from lanmessenger.store import SCHEMA_VERSION, Store


def make_store(tmp_path) -> Store:
    return Store(tmp_path / "history.sqlite")


def test_schema_version_is_current(tmp_path):
    store = make_store(tmp_path)
    version = store._db.execute("PRAGMA user_version").fetchone()[0]
    assert version == SCHEMA_VERSION


def test_message_roundtrip(tmp_path):
    store = make_store(tmp_path)
    message = store.add_message(
        {
            "conv": "peer1",
            "text": "hello",
            "direction": "out",
            "state": "pending",
            "meta": {"tid": "t1"},
        }
    )
    stored = store.get_message(message["id"])
    assert stored["text"] == "hello"
    assert stored["meta"]["tid"] == "t1"
    assert stored["read"] is False


def test_state_only_moves_forward(tmp_path):
    store = make_store(tmp_path)
    message = store.add_message(
        {"conv": "peer1", "text": "x", "direction": "out", "state": "pending"}
    )
    assert store.update_state([message["id"]], "sent") == [message["id"]]
    assert store.update_state([message["id"]], "pending") == []
    assert store.update_state([message["id"]], "read") == [message["id"]]
    assert store.update_state([message["id"]], "delivered") == []


def test_read_message_cannot_be_marked_failed(tmp_path):
    store = make_store(tmp_path)
    message = store.add_message(
        {"conv": "p", "text": "x", "direction": "out", "state": "read"}
    )
    assert store.update_state([message["id"]], "failed") == []


def test_edit_keeps_the_previous_text(tmp_path):
    store = make_store(tmp_path)
    message = store.add_message(
        {"conv": "p", "text": "first", "direction": "out", "kind": "text"}
    )
    updated = store.update_text(message["id"], "second", time.time(), "out")
    assert updated["text"] == "second"
    history = store.edit_history(message["id"])
    assert len(history) == 1 and history[0]["old_text"] == "first"


def test_edit_refuses_the_wrong_direction(tmp_path):
    store = make_store(tmp_path)
    message = store.add_message(
        {"conv": "p", "text": "first", "direction": "out", "kind": "text"}
    )
    assert store.update_text(message["id"], "hack", time.time(), "in") is None


def test_search_escapes_like_wildcards(tmp_path):
    store = make_store(tmp_path)
    store.add_message({"conv": "p", "text": "100% done", "direction": "in"})
    store.add_message({"conv": "p", "text": "100 done", "direction": "in"})
    hits = store.search("100%")
    assert len(hits) == 1 and hits[0]["text"] == "100% done"


def test_unread_counter_and_mark_read(tmp_path):
    store = make_store(tmp_path)
    store.add_message({"conv": "p", "text": "a", "direction": "in"})
    store.add_message({"conv": "p", "text": "b", "direction": "in"})
    assert store.conversations()[0]["unread"] == 2
    assert len(store.mark_read("p")) == 2
    assert store.conversations()[0]["unread"] == 0


def test_trust_record_lifecycle(tmp_path):
    store = make_store(tmp_path)
    store.remember_device("dev1", "aa" * 32, "pk-a", "Office PC", "host1", "trusted")
    record = store.get_trust("dev1")
    assert record["status"] == "trusted" and record["prev_fingerprint"] == ""

    store.remember_device("dev1", "bb" * 32, "pk-b", "Office PC", "host1", "changed")
    record = store.get_trust("dev1")
    assert record["fingerprint"] == "bb" * 32
    assert record["prev_fingerprint"] == "aa" * 32
    assert record["status"] == "changed"

    store.set_trust_status("dev1", "blocked")
    assert store.get_trust("dev1")["status"] == "blocked"
    assert len(store.trusted_devices()) == 1

    store.forget_device("dev1")
    assert store.get_trust("dev1") is None


def test_rekey_peer_moves_history(tmp_path):
    store = make_store(tmp_path)
    store.upsert_peer(
        {"id": "old", "name": "PC", "ip": "10.0.0.5", "status": "online", "port": 45900}
    )
    store.add_message({"conv": "old", "from_id": "old", "text": "hi", "direction": "in"})
    store.rekey_peer("old", "new")
    assert store.messages("old") == []
    moved = store.messages("new")
    assert len(moved) == 1 and moved[0]["from_id"] == "new"
    assert [p["id"] for p in store.peers()] == ["new"]


def test_prune_removes_only_old_messages(tmp_path):
    store = make_store(tmp_path)
    store.add_message(
        {"conv": "p", "text": "old", "direction": "in", "ts": time.time() - 400 * 86400}
    )
    store.add_message({"conv": "p", "text": "new", "direction": "in"})
    assert store.prune(365) == 1
    remaining = store.messages("p")
    assert len(remaining) == 1 and remaining[0]["text"] == "new"


def test_clear_history(tmp_path):
    store = make_store(tmp_path)
    store.add_message({"conv": "p", "text": "x", "direction": "in"})
    store.clear_history("p")
    assert store.messages("p") == []
