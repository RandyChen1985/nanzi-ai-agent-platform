"""本地开发登录预填：只读 `.local/credentials.json`，缺文件则静默关闭。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services import dev_login_prefill as mod


def test_load_returns_none_when_file_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mod, "_CREDENTIALS_PATH", tmp_path / "missing.json")
    assert mod.load_dev_login_prefill() is None


def test_load_returns_username_password_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "credentials.json"
    path.write_text(
        json.dumps(
            {
                "username": "admin",
                "password": "secret-local",
                "api_key": "nzi_should_not_leak",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "_CREDENTIALS_PATH", path)
    assert mod.load_dev_login_prefill() == {
        "username": "admin",
        "password": "secret-local",
    }


def test_load_rejects_empty_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps({"username": "admin", "password": ""}), encoding="utf-8")
    monkeypatch.setattr(mod, "_CREDENTIALS_PATH", path)
    assert mod.load_dev_login_prefill() is None


def test_load_rejects_corrupt_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "credentials.json"
    path.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(mod, "_CREDENTIALS_PATH", path)
    assert mod.load_dev_login_prefill() is None
