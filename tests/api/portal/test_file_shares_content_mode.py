"""所有者端点的行为契约：content_mode / viewer_options 透传、rel_path 过滤与源文件状态、切模式三分支。

**不打真实数据库**：``ai_file_shares`` 的两列要等迁移执行后才存在，直连开发库会在 SQL 层
报 1054（Unknown column），于是「没跑迁移的环境里这些用例永远红」。这里沿用
``tests/ai/services/test_file_share_service.py`` 的写法——假 session 顶掉数据库、
把 ``resolve_workspace_root`` 指到 ``tmp_path``、把对外地址打桩，然后直接调端点协程：

- 端点负责的事（参数怎么传下去、结果怎么拼）在这里断言；
- 判定本身（裁剪、live/snapshot、换指纹）在 service 层用例里断言，不重复一遍。
"""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.portal.endpoints import file_shares as ep
from app.models.file_share import FileShare

pytestmark = pytest.mark.no_infrastructure

#: 固定时间戳：同一用例里要多行比较，用 ``datetime.now()`` 会让毫秒差异变成假红
_FIXED_NOW = datetime(2026, 12, 10, 9, 0, 0)


# ---------------------------------------------------------------------------
# 夹具：临时工作区 + 假 session + 打桩的对外地址
# ---------------------------------------------------------------------------


def _owner_key() -> str:
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_user_key

    return resolve_workspace_user_key(user_id=1, user_name="admin")


def _fake_root(monkeypatch, root: Path) -> None:
    """把 ``resolve_workspace_root`` 指到临时目录。

    service 内部是延迟 import，所以必须打在 workspace 模块上（照抄 AI services 侧的写法）。
    """
    import app.services.ai.runtime.agentscope.workspace as ws_mod

    async def fake_resolve(ensure_exists: bool = True) -> str:  # noqa: ARG001
        return str(root)

    monkeypatch.setattr(ws_mod, "resolve_workspace_root", fake_resolve)


def _fake_db():
    """add / commit / refresh / execute 全给假实现：本文件不碰数据库。"""
    from unittest.mock import AsyncMock, MagicMock

    db = MagicMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.execute = AsyncMock()
    return db


def _request():
    """够用的 Request 替身：端点只读 ``base_url``，且只在没配公开地址时才用。"""
    return SimpleNamespace(base_url="http://testserver/")


def _patch_public_url(monkeypatch, base: str = "https://portal.example.test") -> None:
    """对外地址来自系统配置（要查库），这里直接打桩，避免用例被 DB 依赖拖住。"""

    async def fake_public_url() -> str:
        return base

    monkeypatch.setattr(ep, "get_app_public_url", fake_public_url)


def _seed_file(tmp_path: Path, monkeypatch, *, name: str = "docs/报表.md", content: str = "hello") -> Path:
    """在临时工作区造一个「本人的」文件，并把工作区根指过去。"""
    root = tmp_path / "ws"
    target = root / _owner_key() / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _fake_root(monkeypatch, root)
    return target


def _row(**overrides) -> FileShare:
    """一条内存里的分享行（真实模型，不用 SimpleNamespace：断言的正是模型字段）。"""
    base = {
        "share_id": "sid-share-1",
        "owner_user_id": "1",
        "owner_username": "admin",
        "workspace_key": _owner_key(),
        "rel_path": "docs/报表.md",
        "file_name": "报表.md",
        "file_ext": ".md",
        "file_size": 5,
        "content_sha256": None,
        "mime_type": "text/plain; charset=utf-8",
        "access_mode": "public",
        "watermark_enabled": True,
        "content_mode": "snapshot",
        "viewer_options": None,
        "expires_at": None,
        "status": "active",
        "view_count": 0,
        "download_count": 0,
        "created_at": _FIXED_NOW,
    }
    base.update(overrides)
    return FileShare(**base)


def _user(user_id: int = 1) -> dict:
    return {"user_id": user_id, "username": "admin"}


# ---------------------------------------------------------------------------
# 创建：content_mode / viewer_options 必须透传到落库对象上
# ---------------------------------------------------------------------------


async def test_create_share_passes_content_mode_and_viewer_options(tmp_path: Path, monkeypatch):
    """映射漏一环就等于新字段永远是默认值：前端点了「实时跟随」也不会有任何变化。"""
    _seed_file(tmp_path, monkeypatch)
    _patch_public_url(monkeypatch)

    payload = ep.CreateFileSharePayload(
        path="docs/报表.md",
        content_mode="live",
        viewer_options={"hide_name": True, "allow_download": False, "unknown_key": True},
    )
    resp = await ep.create_share(
        payload=payload, request=_request(), user_info=_user(), db=_fake_db()
    )

    data = resp.data
    assert data["content_mode"] == "live"
    assert data["viewer_options"]["hide_name"] is True
    assert data["viewer_options"]["allow_download"] is False
    # 未知键丢弃、缺键补默认：响应里的 viewer_options 恒为完整 7 项
    assert "unknown_key" not in data["viewer_options"]
    assert data["viewer_options"]["hide_meta"] is False
    assert data["rel_path"] == "docs/报表.md"
    assert data["url"].endswith(f"/s/{data['share_id']}")


async def test_create_share_defaults_to_snapshot_standard_page(tmp_path: Path, monkeypatch):
    """不传新字段 = 改造前的行为：快照 + 标准页（这是「历史前端不改也能用」的依据）。"""
    _seed_file(tmp_path, monkeypatch)
    _patch_public_url(monkeypatch)

    payload = ep.CreateFileSharePayload(path="docs/报表.md")
    resp = await ep.create_share(
        payload=payload, request=_request(), user_info=_user(), db=_fake_db()
    )

    data = resp.data
    assert data["content_mode"] == "snapshot"
    assert data["viewer_options"] == {
        "hide_owner": False,
        "hide_brand": False,
        "hide_name": False,
        "hide_meta": False,
        "hide_expiry": False,
        "allow_download": True,
        "header_folded": False,
    }


async def test_create_payload_rejects_unknown_content_mode():
    """拼错的模式在 422 阶段就被拦下，而不是落库成一个被悄悄归一成 snapshot 的默认值。"""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ep.CreateFileSharePayload(path="docs/报表.md", content_mode="liver")


# ---------------------------------------------------------------------------
# 列表：rel_path 出现（且只在这里出现）+ 源文件状态打标
# ---------------------------------------------------------------------------


async def test_list_shares_returns_rel_path_and_source_state(tmp_path: Path, monkeypatch):
    """工作空间要靠 rel_path 把分享对回文件行；源文件状态决定行上打什么标。"""
    _seed_file(tmp_path, monkeypatch)  # docs/报表.md，5 字节
    _patch_public_url(monkeypatch)

    # created_at 取「写完文件之后」的现在：mtime 早于创建时间，才是不该打标的状态。
    # 用固定的过去时间会让每一行都因为「mtime 晚于 created_at」被判成已更新。
    just_now = datetime.now()
    changed_row = _row(share_id="sid-changed", file_size=999, created_at=just_now)  # 大小对不上
    missing_row = _row(share_id="sid-missing", rel_path="docs/gone.md", created_at=just_now)
    fresh_row = _row(share_id="sid-fresh", file_size=5, created_at=just_now)

    async def fake_list(*_args, **_kwargs):
        return [fresh_row, changed_row, missing_row]

    monkeypatch.setattr(ep.share_service, "list_shares", fake_list)

    resp = await ep.list_shares(
        request=_request(),
        include_revoked=False,
        rel_path=None,
        user_info=_user(),
        db=_fake_db(),
    )
    items = {item["share_id"]: item for item in resp.data["items"]}

    assert items["sid-fresh"]["rel_path"] == "docs/报表.md"
    assert items["sid-fresh"]["source_changed"] is False
    assert items["sid-fresh"]["source_missing"] is False
    assert items["sid-changed"]["source_changed"] is True
    assert items["sid-changed"]["source_missing"] is False
    assert items["sid-missing"]["source_missing"] is True
    # 访客侧字段不能混进所有者响应以外的语义：这里只确认路径与状态都在
    assert items["sid-fresh"]["content_mode"] == "snapshot"


async def test_list_shares_passes_rel_path_filter_and_keeps_owner(monkeypatch):
    """``?rel_path=`` 只透传，不替代本人过滤（service 里 owner 恒在 where 中）。"""
    captured = {}

    async def fake_list(*_args, **kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(ep.share_service, "list_shares", fake_list)
    _patch_public_url(monkeypatch)

    resp = await ep.list_shares(
        request=_request(),
        include_revoked=True,
        rel_path="docs/报表.md",
        user_info=_user(),
        db=_fake_db(),
    )

    assert captured["rel_path"] == "docs/报表.md"
    assert captured["user_id"] == "1"
    assert captured["include_revoked"] is True
    assert resp.data["total"] == 0


async def test_list_shares_rejects_escaping_rel_path():
    """非法路径回 400，而不是「查不到」——后者会让前端拼错路径时无从排查。"""
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        await ep.list_shares(
            request=_request(),
            include_revoked=False,
            rel_path="../secret.txt",
            user_info=_user(),
            db=_fake_db(),
        )
    assert excinfo.value.status_code == 400


# ---------------------------------------------------------------------------
# 切模式：200 / 404 / 409 三档必须分清楚
# ---------------------------------------------------------------------------


def _patch_get_share(monkeypatch, row):
    """替掉 service 里按 share_id 取记录的那一步（本文件不碰数据库）。"""

    async def fake_get_share(_db, _share_id):
        return row

    monkeypatch.setattr(ep.share_service, "get_share", fake_get_share)


async def test_content_mode_endpoint_switches_to_live(tmp_path: Path, monkeypatch):
    """snapshot → live：链接不变，只改判定方式，所以响应里 share_id 必须还是原来那条。"""
    _seed_file(tmp_path, monkeypatch)
    row = _row(share_id="sid-switch", content_mode="snapshot")
    _patch_get_share(monkeypatch, row)

    resp = await ep.update_content_mode(
        share_id="sid-switch",
        payload=ep.UpdateContentModePayload(content_mode="live"),
        user_info=_user(),
        db=_fake_db(),
    )

    assert resp.data["share_id"] == "sid-switch"
    assert resp.data["content_mode"] == "live"
    assert resp.data["viewer_options"]["allow_download"] is True


async def test_content_mode_endpoint_refreezes_when_switching_back(tmp_path: Path, monkeypatch):
    """live → snapshot 200：以此刻内容重新冻结，响应里的大小/指纹跟着更新。"""
    target = _seed_file(tmp_path, monkeypatch, content="v1")
    row = _row(share_id="sid-back", content_mode="live", file_size=2)
    _patch_get_share(monkeypatch, row)
    target.write_text("v1-updated-longer", encoding="utf-8")

    resp = await ep.update_content_mode(
        share_id="sid-back",
        payload=ep.UpdateContentModePayload(content_mode="snapshot"),
        user_info=_user(),
        db=_fake_db(),
    )

    assert resp.data["content_mode"] == "snapshot"
    assert resp.data["file_size"] == len("v1-updated-longer")


async def test_content_mode_endpoint_returns_404_for_foreign_share(monkeypatch):
    """非本人一律 404：与「不存在」同一响应，不能让人拿 share_id 试探归属。"""
    from fastapi import HTTPException

    _patch_get_share(monkeypatch, _row(owner_user_id="2"))

    with pytest.raises(HTTPException) as excinfo:
        await ep.update_content_mode(
            share_id="sid-share-1",
            payload=ep.UpdateContentModePayload(content_mode="live"),
            user_info=_user(1),
            db=_fake_db(),
        )
    assert excinfo.value.status_code == 404


async def test_content_mode_endpoint_returns_404_for_unknown_share(monkeypatch):
    from fastapi import HTTPException

    _patch_get_share(monkeypatch, None)

    with pytest.raises(HTTPException) as excinfo:
        await ep.update_content_mode(
            share_id="sid-not-exist",
            payload=ep.UpdateContentModePayload(content_mode="snapshot"),
            user_info=_user(),
            db=_fake_db(),
        )
    assert excinfo.value.status_code == 404


async def test_content_mode_endpoint_returns_409_when_file_is_gone(tmp_path: Path, monkeypatch):
    """409 与 404 的区别就在于「是你的，但文件没了」——前端据此给可行动的提示。"""
    from fastapi import HTTPException

    _seed_file(tmp_path, monkeypatch)
    row = _row(share_id="sid-gone", rel_path="docs/deleted.md", content_mode="live")
    _patch_get_share(monkeypatch, row)

    with pytest.raises(HTTPException) as excinfo:
        await ep.update_content_mode(
            share_id="sid-gone",
            payload=ep.UpdateContentModePayload(content_mode="snapshot"),
            user_info=_user(),
            db=_fake_db(),
        )
    assert excinfo.value.status_code == 409
    assert "无法切回快照" in str(excinfo.value.detail)


async def test_content_mode_payload_rejects_unknown_mode():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ep.UpdateContentModePayload(content_mode="frozen")


# ---------------------------------------------------------------------------
# 列表行上的会话过期判定不受 hide_expiry 影响
# ---------------------------------------------------------------------------


def test_serialize_reports_status_independently_of_hidden_expiry():
    """``hide_expiry`` 只作用于访客 meta；所有者接口照常给出真实有效期与状态。"""
    row = _row(expires_at=datetime.now() - timedelta(minutes=1), viewer_options={"hide_expiry": True})
    data = ep._serialize(row, None)
    assert data["status"] == "expired"
    assert data["expires_at"] is not None
    assert data["viewer_options"]["hide_expiry"] is True


# ---------------------------------------------------------------------------
# 团队 / 目录分享：序列化字段与列表过滤透传
# ---------------------------------------------------------------------------


def test_serialize_carries_source_scope_team_space_and_share_kind():
    data = ep._serialize(
        _row(source_scope="team", team_space_id="sp-1", share_kind="directory"), None
    )
    assert data["source_scope"] == "team"
    assert data["team_space_id"] == "sp-1"
    assert data["share_kind"] == "directory"


def test_serialize_defaults_to_personal_file_for_legacy_rows():
    data = ep._serialize(_row(), None)
    assert data["source_scope"] == "personal"
    assert data["team_space_id"] is None
    assert data["share_kind"] == "file"


async def test_list_shares_passes_scope_filters(monkeypatch):
    captured = {}

    async def fake_list(*_args, **kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(ep.share_service, "list_shares", fake_list)
    _patch_public_url(monkeypatch)

    await ep.list_shares(
        request=_request(),
        include_revoked=False,
        rel_path="docs/报表.md",
        source_scope="team",
        team_space_id="sp-1",
        user_info=_user(),
        db=_fake_db(),
    )

    assert captured["source_scope"] == "team"
    assert captured["team_space_id"] == "sp-1"
