import json

import pytest
from sqlalchemy import delete, select

from app.models.department import Department, UserDepartment
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.models.permission import UserRoleRelation
from app.services.fs_share_access import (
    build_acl_snapshot,
    invalidate_acl_snapshot,
    load_acl_snapshot,
)

pytestmark = pytest.mark.asyncio

# 测试造的数据全部收敛到这几个命名空间里：`db_session` 连的是真实开发库（见 conftest 护栏），
# 用例之间没有事务隔离，所以自己的行自己清，且清理一律带 WHERE，绝不整表 delete。
TEST_SPACE_ID = "sp-1"
TEST_DEPT_CODE = "pytest-fs-share-fin"


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value
        return True

    async def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)
        return len(keys)

    async def incr(self, key, amount=1):
        """版本号失效依赖 `INCR`（review H8）：旧实现用 DELETE，夹具里没有这个方法。"""
        current = int(self.store.get(key) or 0)
        self.store[key] = str(current + int(amount))
        return current + int(amount)


async def _purge(db_session) -> None:
    """清掉本文件造的行（前置 + 收尾各一次），保证重复跑不会撞主键/唯一键。"""
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == TEST_SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == TEST_SPACE_ID))
    dept_ids = (
        await db_session.execute(select(Department.id).where(Department.code == TEST_DEPT_CODE))
    ).scalars().all()
    if dept_ids:
        await db_session.execute(
            delete(UserDepartment).where(UserDepartment.dept_id.in_(list(dept_ids)))
        )
        await db_session.execute(delete(Department).where(Department.id.in_(list(dept_ids))))
    await db_session.commit()


@pytest.fixture(autouse=True)
async def _clean_share_rows(db_session):
    await _purge(db_session)
    yield
    await _purge(db_session)


async def _seed_space(db_session, *, space_id="sp-1", slug="finance", owner=1):
    db_session.add(FsShareSpace(id=space_id, slug=slug, name="财务共享", owner_user_id=owner, status=1))
    await db_session.commit()


async def test_build_snapshot_expands_dept_and_user_grants(db_session):
    await _seed_space(db_session)
    dept = Department(code=TEST_DEPT_CODE, name="财务部", path="/1/7/")
    db_session.add(dept)
    await db_session.flush()
    # 授权按真实自增主键挂到部门上（计划里写死的 7 只有该库 dept.id 恰好为 7 才成立）
    db_session.add(FsShareGrant(space_id="sp-1", rel_path="", target_type="dept", target_id=dept.id,
                                include_children=True, permission="read"))
    db_session.add(FsShareGrant(space_id="sp-1", rel_path="2026预算", target_type="user",
                                target_id=42, permission="write"))
    db_session.add(UserDepartment(user_id=42, dept_id=dept.id, is_primary=True))
    await db_session.commit()

    snapshot = await build_acl_snapshot(db_session, {"id": 42, "role": "user"})
    entry = snapshot["spaces"]["sp-1"]
    assert entry["slug"] == "finance"
    assert entry["prefixes"] == {"": "read", "2026预算": "write"}


async def test_owner_always_gets_write(db_session):
    """所有者不受任何授权影响：否则一次误授权就能把空间锁死。"""
    await _seed_space(db_session, owner=99)
    snapshot = await build_acl_snapshot(db_session, {"id": 99, "role": "user"})
    assert snapshot["spaces"]["sp-1"]["prefixes"] == {"": "write"}


async def test_cache_roundtrip_and_active_invalidate(db_session, monkeypatch):
    await _seed_space(db_session, owner=99)
    db_session.add(FsShareGrant(space_id="sp-1", rel_path="", target_type="user",
                                target_id=42, permission="read"))
    await db_session.commit()
    redis = FakeRedis()
    monkeypatch.setattr("app.services.fs_share_access.get_redis", lambda: _async(redis))

    first = await load_acl_snapshot(db_session, {"id": 42, "role": "user"})
    assert first["spaces"]["sp-1"]["prefixes"] == {"": "read"}

    # 缓存生效：把库里的授权删光，第二次仍返回缓存值。
    # 必须带 WHERE：conftest 的护栏禁止无 WHERE 的批量删除（测试连的是真实开发库）。
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == "sp-1"))
    await db_session.commit()
    assert await load_acl_snapshot(db_session, {"id": 42, "role": "user"}) == first

    # 主动失效后必须回源，新状态立刻可见
    await invalidate_acl_snapshot([42])
    assert await load_acl_snapshot(db_session, {"id": 42, "role": "user"}) == {"spaces": {}}


async def _async(value):
    return value
