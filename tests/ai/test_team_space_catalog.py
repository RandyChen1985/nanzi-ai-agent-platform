"""AI 目录清单工具（list_accessible_directories）必须能看到团队空间。

模型在对话里被问「我的目录有哪些」时，答案完全来自这个工具。团队空间按目录授权，
但它是用户能读到的重要资料区：工具不返回它，模型就不知道有这些目录，只会盲猜路径或
回答「你没有团队空间」。
"""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete

from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.services.ai.tools.resource_catalog_tools import list_accessible_directories
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

SPACE_ID = "sp-pytest-catalog"
SLUG = "pytest-team-catalog"
SPACE_NAME = "预算共享"
GRANT_DIR = "2026预算"


async def _purge(db_session) -> None:
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    await db_session.commit()


async def _uid(db_session, api_key) -> int:
    info = await AuthService.verify_api_key(api_key, db_session)
    return int(info.get("user_id") or info.get("id"))


@pytest.fixture(autouse=True)
async def _clean(db_session, valid_api_key):
    uid = await _uid(db_session, valid_api_key)
    await _purge(db_session)
    await invalidate_acl_snapshot([uid])
    yield
    await _purge(db_session)
    await invalidate_acl_snapshot([uid])


def _catalog_ctx(user_id: int) -> SimpleNamespace:
    return SimpleNamespace(
        user_id=user_id,
        is_admin=False,
        conversation_id="test-team-catalog",
        user_dimensions={"username": "catalog_tester"},
    )


async def _invoke(ctx) -> dict:
    with (
        patch(
            "app.services.ai.tools.resource_catalog_tools.get_current_agent_context",
            return_value=ctx,
        ),
        patch("app.services.config_service.ConfigService.get", AsyncMock(return_value="local")),
    ):
        return json.loads(await list_accessible_directories.ainvoke({}))


async def test_catalog_lists_granted_team_space(db_session, valid_api_key):
    """被授权的空间出现在 team_directories 里，并标明读写档位。"""
    uid = await _uid(db_session, valid_api_key)
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name=SPACE_NAME, owner_user_id=999, status=1)
    )
    db_session.add(
        FsShareGrant(
            space_id=SPACE_ID,
            rel_path=GRANT_DIR,
            target_type="user",
            target_id=uid,
            permission="read",
        )
    )
    await db_session.commit()
    await invalidate_acl_snapshot([uid])

    data = await _invoke(_catalog_ctx(uid))

    team = data["team_directories"]
    # 顶层 access 表达「按授权决定」；每个空间各自标 read_only / read_write
    assert team["access"] == "read_write_by_grant"
    assert team["count"] >= 1
    ids = {item["space_id"]: item for item in team["spaces"]}
    assert SPACE_ID in ids, data["team_directories"]

    entry = ids[SPACE_ID]
    assert entry["name"] == SPACE_NAME
    # 路径必须是后端真实路径（文件工具直接用），且沙箱 Bash 空串（未挂载）
    assert entry["backend_service_path"] == f"{get_team_root()}/{SLUG}"
    assert entry["paths"]["bash"] == ""
    assert GRANT_DIR in entry["readable_prefixes"]
    # 本例只给了 read：空间仍是只读，且 writable_prefixes 为空
    assert entry["access"] == "read_only", entry
    assert entry["writable_prefixes"] == [], entry

    # 使用规范必须说清「只在写前缀内写、.versions 不可写」，否则模型会到处试写
    guidelines = " ".join(data["usage_guidelines"])
    assert "team_directories" in guidelines
    assert "只读" in guidelines


async def test_catalog_hides_ungranted_team_space(db_session, valid_api_key):
    """没授权的空间不得出现：这个清单是「我有什么权限」的权威来源。"""
    uid = await _uid(db_session, valid_api_key)
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name=SPACE_NAME, owner_user_id=999, status=1)
    )
    await db_session.commit()
    await invalidate_acl_snapshot([uid])

    data = await _invoke(_catalog_ctx(uid))

    team = data["team_directories"]
    ids = {item["space_id"] for item in team["spaces"]}
    assert SPACE_ID not in ids, data["team_directories"]
    assert team["count"] == len(team["spaces"])


async def test_catalog_reports_deep_read_narrowing(db_session, valid_api_key):
    """「根上 write + 深层 read」必须在清单里如实表达。

    `writable_prefixes` 若只按原始 perm 过滤，`archive`（被深层 read 收窄成只读）
    会被算进「可写」，模型照清单去写必然被拒——正是规格 §14.2 点名的「归档后只许看」。
    """
    uid = await _uid(db_session, valid_api_key)
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name=SPACE_NAME, owner_user_id=999, status=1)
    )
    db_session.add(
        FsShareGrant(
            space_id=SPACE_ID, rel_path="", target_type="user", target_id=uid,
            permission="write",
        )
    )
    db_session.add(
        FsShareGrant(
            space_id=SPACE_ID, rel_path="archive", target_type="user", target_id=uid,
            permission="read",
        )
    )
    await db_session.commit()
    await invalidate_acl_snapshot([uid])

    data = await _invoke(_catalog_ctx(uid))
    entry = {item["space_id"]: item for item in data["team_directories"]["spaces"]}[SPACE_ID]

    assert entry["access"] == "read_write"
    # 根前缀仍是可写
    assert "（整个空间）" in entry["writable_prefixes"], entry
    # archive 被更深的 read 收窄：必须显式列出来，不能靠「整个空间」把话说满
    assert "archive" in entry.get("readonly_overrides", []), entry
    assert "archive" not in entry["writable_prefixes"], entry
    assert "readonly_overrides" in data["team_directories"]["description"]


async def test_admin_catalog_entry_is_not_marked_as_owner(db_session, admin_api_key):
    """管理员列出的空间不能标成 `is_owner: true`。

    `is_owner` 是「这个人就是空间所有者」，与 `can_manage` 是两件事（规格 §8）。
    标成 owner 会让模型以为可以替所有者做转让一类的操作，而真实所有者另有其人。
    """
    info = await AuthService.verify_api_key(admin_api_key, db_session)
    admin_id = int(info.get("user_id") or info.get("id"))
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name=SPACE_NAME, owner_user_id=999, status=1)
    )
    await db_session.commit()
    await invalidate_acl_snapshot([admin_id])

    ctx = SimpleNamespace(
        user_id=admin_id,
        is_admin=True,
        conversation_id="test-team-catalog-admin",
        user_dimensions={"username": "catalog_admin"},
    )
    data = await _invoke(ctx)
    entry = {item["space_id"]: item for item in data["team_directories"]["spaces"]}[SPACE_ID]

    assert entry["is_owner"] is False, entry
    # 但管理员的读写能力要如实表达（与 HTTP 侧同口径）
    assert entry["access"] == "read_write", entry
    assert entry.get("admin_access") == "write", entry
