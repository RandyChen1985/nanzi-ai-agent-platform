"""`GET /chat/fs/path-permission`：给画布这种「只有绝对路径」的入口补团队内容权限。"""

from pathlib import Path

import pytest

from app.api.v1.endpoints.fs import get_path_permission

pytestmark = pytest.mark.no_infrastructure


def _user_info(prefixes=None):
    return {
        "user_id": "1",
        "username": "admin",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-1": {
                    "slug": "team-a",
                    "name": "团队A",
                    "owner": False,
                    "prefixes": prefixes or {},
                }
            }
        },
    }


def _patch_roots(monkeypatch, tmp_path: Path):
    from app.utils import fs_access

    team_root = tmp_path / "team"
    (team_root / "team-a" / "docs").mkdir(parents=True)
    target = team_root / "team-a" / "docs" / "report.md"
    target.write_text("x", encoding="utf-8")
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))
    return target


@pytest.mark.asyncio
async def test_path_permission_returns_read_for_team_file(tmp_path, monkeypatch):
    target = _patch_roots(monkeypatch, tmp_path)

    res = await get_path_permission(str(target), user_info=_user_info({"docs": "read"}))

    assert res.data["is_team"] is True
    assert res.data["my_permission"] == "read"
    assert res.data["team_space_id"] == "sp-1"
    assert res.data["team_rel_path"] == "docs/report.md"


@pytest.mark.asyncio
async def test_path_permission_null_for_ancestor_only(tmp_path, monkeypatch):
    target = _patch_roots(monkeypatch, tmp_path)

    res = await get_path_permission(str(target), user_info=_user_info({"other": "read"}))

    assert res.data["is_team"] is True
    assert res.data["my_permission"] is None


@pytest.mark.asyncio
async def test_path_permission_admin_with_empty_acl_resolves_space_by_slug(tmp_path, monkeypatch):
    """全局管理员没有 ACL 快照项：permission=write，但 id/rel 不能为空（否则分享弹窗串链）。"""
    from unittest.mock import AsyncMock, MagicMock

    target = _patch_roots(monkeypatch, tmp_path)
    result = MagicMock()
    result.scalar_one_or_none.return_value = "sp-admin"
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    user = {
        "user_id": "9",
        "username": "admin",
        "role": "admin",
        "fs_acl": {"spaces": {}},
    }

    res = await get_path_permission(str(target), user_info=user, db=db)

    assert res.data["is_team"] is True
    assert res.data["my_permission"] == "write"
    assert res.data["team_space_id"] == "sp-admin"
    assert res.data["team_rel_path"] == "docs/report.md"


@pytest.mark.asyncio
async def test_path_permission_admin_disabled_or_missing_space_is_not_shareable(
    tmp_path, monkeypatch
):
    """停用/缺失空间：admin 的 team_path_permission 短路不能冒成可分享 write。"""
    from unittest.mock import AsyncMock, MagicMock

    target = _patch_roots(monkeypatch, tmp_path)
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    user = {
        "user_id": "9",
        "username": "admin",
        "role": "admin",
        "fs_acl": {"spaces": {}},
    }

    res = await get_path_permission(str(target), user_info=user, db=db)

    assert res.data["is_team"] is True
    assert res.data["my_permission"] is None
    assert res.data["team_space_id"] is None
