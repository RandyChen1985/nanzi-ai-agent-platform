"""团队空间授权/空间的生命周期解绑：删用户、删部门、删角色。

`ai_fs_share_spaces` / `ai_fs_share_grants` 与 `ai_agent_departments` 同一惯例——**不建
物理外键**。判定侧按 `target_id` 匹配，悬挂行永远不会命中任何人，安全上无影响；但两类
风险必须处置：

1. **id 复用让旧授权复活**：MySQL 自增 id 在表重建 / TRUNCATE 后可能被复用，新部门或
   新用户拿到旧 id 就继承了旧授权（对团队文件是读甚至写权限）。
2. **空间失去负责人**：所有者被删后空间仍在，但没人能改授权、还原回收站。

本文件验证 `fs_share_access.detach_*_from_fs_shares()` 的处置口径。
"""
import uuid

import pytest
from sqlalchemy import select

from app.models.department import Department
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.models.permission import Role
from app.services.fs_share_access import (
    detach_dept_from_fs_shares,
    detach_role_from_fs_shares,
    detach_user_from_fs_shares,
)

pytestmark = pytest.mark.asyncio

SPACE_ID = "sp-pytest-orphans"
SLUG = "pytest-team-orphans"
OWNER_ID = 987654
TARGET_USER_ID = 987655
AUTHOR_ID = 987656
DEPT_ID_MINE = 987657
DEPT_ID_OTHER = 987658
ROLE_ID_MINE = 987659
ROLE_ID_OTHER = 987660


async def _purge(db_session) -> None:
    from sqlalchemy import delete

    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    await db_session.commit()


@pytest.fixture(autouse=True)
async def _clean(db_session):
    await _purge(db_session)
    yield
    await _purge(db_session)


async def _seed(db_session) -> None:
    """三条授权：被删用户本人、同空间另一个用户、以及一个部门 + 一个角色授权。"""
    db_session.add(
        FsShareSpace(
            id=SPACE_ID, slug=SLUG, name="生命周期", owner_user_id=OWNER_ID, status=1
        )
    )
    db_session.add_all([
        FsShareGrant(
            space_id=SPACE_ID, rel_path="docs", target_type="user",
            target_id=TARGET_USER_ID, permission="write", created_by=AUTHOR_ID,
        ),
        FsShareGrant(
            space_id=SPACE_ID, rel_path="docs/子目录", target_type="user",
            target_id=OWNER_ID, permission="read",
        ),
        FsShareGrant(
            space_id=SPACE_ID, rel_path="", target_type="dept",
            target_id=DEPT_ID_MINE, permission="read", include_children=True,
        ),
        FsShareGrant(
            space_id=SPACE_ID, rel_path="", target_type="role",
            target_id=ROLE_ID_MINE, permission="write",
        ),
    ])
    await db_session.commit()


async def _grants(db_session) -> list[tuple[str, int, str | None]]:
    await db_session.rollback()
    rows = (
        await db_session.execute(
            select(
                FsShareGrant.target_type, FsShareGrant.target_id, FsShareGrant.created_by
            ).where(FsShareGrant.space_id == SPACE_ID)
        )
    ).all()
    return [(str(t), int(i), c) for t, i, c in rows]


async def test_detach_user_removes_grants_targeting_him(db_session):
    """他被授权的那几条必须物理删掉（人没了，留着只会在 id 复用时复活）。"""
    await _seed(db_session)

    result = await detach_user_from_fs_shares(db_session, TARGET_USER_ID)
    await db_session.commit()

    assert result["removed_user_grants"] == 1, result
    targets = {(t, i) for t, i, _ in await _grants(db_session)}
    assert ("user", TARGET_USER_ID) not in targets
    # 别人的授权一条都不能动
    assert ("user", OWNER_ID) in targets


async def test_detach_user_only_nullifies_audit_author(db_session):
    """他作为授权人（created_by）留下的授权只解绑审计字段，授权本身保留。"""
    await _seed(db_session)

    result = await detach_user_from_fs_shares(db_session, AUTHOR_ID)
    await db_session.commit()

    assert result["detached_grant_authors"] == 1, result
    row = [g for g in await _grants(db_session) if (g[0], g[1]) == ("user", TARGET_USER_ID)]
    assert row, "授权不该被删——它属于空间所有者的决策"
    assert row[0][2] is None, "created_by 应被解绑"


async def test_detach_user_orphans_owned_space_but_keeps_it_enabled(db_session):
    """所有者被删：空间置为无主（owner=0）并保持启用，不停用也不删除。

    停用会让整个团队立刻失去资料（成员权限还在、却谁都进不去），删除更会丢数据；
    置无主后平台管理员仍能在 GET /team-spaces 里看到并指派新负责人。
    """
    await _seed(db_session)

    result = await detach_user_from_fs_shares(db_session, OWNER_ID)
    await db_session.commit()

    assert result["orphaned_spaces"] == 1, result
    await db_session.rollback()
    space = (
        await db_session.execute(select(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    ).scalar_one()
    assert int(space.owner_user_id or 0) == 0
    assert int(space.status) == 1, "不能顺手停用：团队可能还在用"
    assert space.slug == SLUG


async def test_detach_dept_removes_only_that_dept_grants(db_session):
    await _seed(db_session)

    result = await detach_dept_from_fs_shares(db_session, DEPT_ID_MINE)
    await db_session.commit()

    assert result["removed_dept_grants"] == 1, result
    types = {t for t, _, _ in await _grants(db_session)}
    assert "dept" not in types
    assert "role" in types and "user" in types


async def test_detach_role_removes_only_that_role_grants(db_session):
    await _seed(db_session)

    result = await detach_role_from_fs_shares(db_session, ROLE_ID_MINE)
    await db_session.commit()

    assert result["removed_role_grants"] == 1, result
    types = {t for t, _, _ in await _grants(db_session)}
    assert "role" not in types
    assert "dept" in types and "user" in types


async def test_detach_is_noop_when_nothing_matches(db_session):
    """没命中时不能报错、也不能顺手清空整表。"""
    await _seed(db_session)
    before = await _grants(db_session)

    for result in (
        await detach_user_from_fs_shares(db_session, 111111),
        await detach_dept_from_fs_shares(db_session, 222222),
        await detach_role_from_fs_shares(db_session, 333333),
    ):
        assert all(value == 0 for value in result.values()), result
    await db_session.commit()

    # 无 ORDER BY：比集合，不比顺序
    assert set(await _grants(db_session)) == set(before)


async def test_duplicate_dept_path_is_logged_once(db_session, caplog):
    """部门物化路径重复必须告警，且每条路径在进程内只报一次（快照按用户构建，会刷屏）。"""
    import logging

    from app.services.fs_share_access import (
        _WARNED_DUPLICATE_DEPT_PATHS,
        _warn_on_duplicate_dept_paths,
    )

    duplicate_path = f"/dup-{uuid.uuid4().hex[:6]}/"
    _WARNED_DUPLICATE_DEPT_PATHS.discard(duplicate_path)
    try:
        with caplog.at_level(logging.WARNING, logger="app.services.fs_share_access"):
            _warn_on_duplicate_dept_paths({101: duplicate_path, 102: duplicate_path})
            _warn_on_duplicate_dept_paths({101: duplicate_path, 102: duplicate_path})
        hits = [r for r in caplog.records if duplicate_path in r.getMessage()]
        assert len(hits) == 1, [r.getMessage() for r in caplog.records]
        assert "互相命中" in hits[0].getMessage()

        # 唯一路径与根路径都不告警
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="app.services.fs_share_access"):
            _warn_on_duplicate_dept_paths({101: "/a/", 102: "/b/"})
            _warn_on_duplicate_dept_paths({101: "/", 102: "/"})
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    finally:
        _WARNED_DUPLICATE_DEPT_PATHS.discard(duplicate_path)
