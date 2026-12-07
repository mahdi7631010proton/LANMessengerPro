"""Configuration: branding, validation and persistence."""

from __future__ import annotations

from lanmessenger.config import (
    APP_NAME,
    APP_SLUG,
    APP_VERSION,
    PROTOCOL_VERSION,
    Config,
    data_dir,
    identity_dir,
)


def test_branding_is_lan_messenger_pro():
    assert APP_NAME == "LAN Messenger Pro"
    assert APP_SLUG == "LANMessengerPro"
    assert APP_VERSION == "2.0.0"
    assert PROTOCOL_VERSION == 2


def test_data_and_identity_folders_exist():
    assert data_dir().is_dir()
    assert identity_dir().is_dir()
    assert identity_dir().parent == data_dir()


def test_secure_defaults(tmp_path):
    cfg = Config(tmp_path / "config.json")
    assert cfg.get("require_secure") is True
    assert cfg.get("block_executables") is True
    assert cfg.get("trust_mode") == "prompt"
    assert cfg.get("max_file_mb") == 2048
    assert cfg.get("auto_accept_files") is False


def test_identity_fields_are_filled(tmp_path):
    cfg = Config(tmp_path / "config.json")
    assert cfg.get("user_id")
    assert cfg.get("display_name")
    assert cfg.get("download_dir")


def test_user_id_survives_a_restart(tmp_path):
    first = Config(tmp_path / "config.json")
    user_id = first.get("user_id")
    second = Config(tmp_path / "config.json")
    assert second.get("user_id") == user_id


def test_port_validation(tmp_path):
    cfg = Config(tmp_path / "config.json")
    assert cfg.set("tcp_port", 80) == 45900
    assert cfg.set("tcp_port", 50000) == 50000
    assert cfg.set("discovery_port", 70000) == 45911


def test_file_limit_is_clamped(tmp_path):
    cfg = Config(tmp_path / "config.json")
    assert cfg.set("max_file_mb", 1) == 16
    assert cfg.set("max_file_mb", 999999) == 65536


def test_enumerations_fall_back_safely(tmp_path):
    cfg = Config(tmp_path / "config.json")
    assert cfg.set("trust_mode", "whatever") == "prompt"
    assert cfg.set("status", "dancing") == "online"
    assert cfg.set("lang", "de") == "fa"
    assert cfg.set("theme", "neon") == "dark"
    assert cfg.set("channel", "") == "default"


def test_update_cannot_change_the_user_id(tmp_path):
    cfg = Config(tmp_path / "config.json")
    user_id = cfg.get("user_id")
    cfg.update({"user_id": "attacker", "display_name": "Mahdi"})
    assert cfg.get("user_id") == user_id
    assert cfg.get("display_name") == "Mahdi"


def test_broken_file_is_replaced_not_fatal(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ not json", encoding="utf-8")
    cfg = Config(path)
    assert cfg.get("tcp_port") == 45900
    assert (tmp_path / "config.broken.json").is_file()
