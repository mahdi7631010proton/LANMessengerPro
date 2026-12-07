"""Shared test setup: every test runs against a throw-away home folder."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Keep tests away from the real %APPDATA% and Downloads folders."""
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True, exist_ok=True)
    (home / "AppData").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData"))
    monkeypatch.setenv("LMP_HOME", str(tmp_path / "data"))
    for legacy in ("LANMESSENGERPRO_HOME", "LANMSGR_HOME", "SOFTROSE_HOME"):
        monkeypatch.delenv(legacy, raising=False)
    return home
