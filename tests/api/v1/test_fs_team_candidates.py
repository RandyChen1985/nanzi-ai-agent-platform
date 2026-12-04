"""团队空间授权对象候选：空间所有者可用、非成员 403、只给最小字段、q 过滤生效。

`db_session` 连的是真实开发库（见 conftest 护栏），所以本文件：
- 空间收敛在 `pytest-team-cand-*` 命名空间，清理一律带 WHERE；
- 用户也只造 `pytest-team-cand-*` 账号，收尾按账号名前缀 + 本次 id 精确删除（含部门关系行）；
- 部门 / 角色**只读不造**：断言用「与库里同口径」的方式核对，不依赖固定种子数据。

为什么这个接口必须自己实现而不能复用 `/api/portal/management/*`：那几个接口要求菜单级
权限，普通空间所有者调不通；本文件的 owner 用例正是用（非管理员的）test_user 验证这一点。
"""
import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, or_, select

from app.main import app
from app.models.department import Department, UserDepartment
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.models.permission import Role
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

# 行与目录都带这个前缀：绝不碰真实空间与真实账号。
SLUG_PREFIX = "pytest-team-cand-"
USER_PREFIX = "pytest-team-cand-"
# 刻意写成不存在的用户：把「所有者」与「平台管理员」两条特权路径分开验证。
FOREIGN_OWNER_ID = 999999
# 哨兵邮箱：只要它出现在响应里，就说明字段没收敛到「授权需要的最小集」。
CANARY_EMAIL = "leak-canary-pytest-team-cand@example.invalid"

_created_ids: list[str] = []
_created_slugs: list[str] = []
_created_user_ids: list[int] = []


def _remember_space(space: dict) -> dict:
    """登记本用例创建的空间；在断言之前调用，断言失败也还能被收尾清掉。"""
    _created_ids.append(space["id"])
    _created_slugs.append(space["slug"])
    return space


async def _purge(db_session) -> None:
    """清掉本文件命名空间内的行（前置 + 收尾各一次），重复跑不会撞唯一键。"""
    cond = FsShareSpace.slug.like(f"{SLUG_PREFIX}%")
    if _created_ids:
        cond = or_(cond, FsShareSpace.id.in_(list(_created_ids)))
    ids = (await db_session.execute(select(FsShareSpace.id).where(cond))).scalars().all()
    slugs = (await db_session.execute(select(FsShareSpace.slug).where(cond))).scalars().all()
    if ids:
        await db_session.execute(
            delete(FsShareGrant).where(FsShareGrant.space_id.in_(list(ids)))
        )
    await db_session.execute(delete(FsShareSpace).where(cond))

    user_cond = User.user_name.like(f"{USER_PREFIX}%")
    if _created_user_ids:
        user_cond = or_(user_cond, User.id.in_(list(_created_user_ids)))
    user_ids = (await db_session.execute(select(User.id).where(user_cond))).scalars().all()
    if user_ids:
        await db_session.execute(
            delete(UserDepartment).where(UserDepartment.user_id.in_(list(user_ids)))
        )
    await db_session.execute(delete(User).where(user_cond))

    await db_session.commit()
    _purge_dirs(set(slugs) | set(_created_slugs))


def _purge_dirs(slugs) -> None:
    """只删本文件命名空间下的空目录；非空或不存在都静默跳过（rmdir 不会递归删别人的文件）。"""
    team = get_team_root()
    for slug in slugs:
        try:
            os.rmdir(os.path.join(team, slug))
        except OSError:
            pass


@pytest.fixture(autouse=True)
async def _clean_candidates(db_session, valid_api_key):
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    user_id = int(info.get("user_id") or info.get("id"))

    await _purge(db_session)
    # 快照有 60s Redis 缓存：清理掉库里的行之后必须失效，否则断言读到上一轮的快照。
    await invalidate_acl_snapshot([user_id, FOREIGN_OWNER_ID])
    _created_ids.clear()
    _created_slugs.clear()
    _created_user_ids.clear()
    yield
    await _purge(db_session)
    _created_ids.clear()
    _created_slugs.clear()
    _created_user_ids.clear()
    await invalidate_acl_snapshot([user_id, FOREIGN_OWNER_ID])


async def _seed_users(db_session) -> dict:
    """造两个候选账号：alpha 启用（带哨兵邮箱）、beta 停用。

    返回 `{"alpha": id, "beta": id, "dept_name": 主部门名或 None}`；主部门关系只在库里
    确实有部门时才挂，这样 `dept_name` 的取值逻辑在有/无组织数据的开发库上都能被覆盖。
    """
    alpha = User(
        user_name=f"{USER_PREFIX}alpha",
        real_name="候选甲",
        role="user",
        status=1,
        email=CANARY_EMAIL,
        # 开发库这一列是 NOT NULL（库里有过历史 API Key 数据），测试账号给个一次性占位值；
        # 不用真实格式的 key，避免看起来像可用凭证。
        api_key_hash=f"{USER_PREFIX}{uuid.uuid4().hex}",
    )
    beta = User(
        user_name=f"{USER_PREFIX}beta",
        real_name="候选乙",
        role="user",
        status=0,
        api_key_hash=f"{USER_PREFIX}{uuid.uuid4().hex}",
    )
    db_session.add_all([alpha, beta])
    await db_session.commit()
    await db_session.refresh(alpha)
    await db_session.refresh(beta)
    _created_user_ids.extend([int(alpha.id), int(beta.id)])

    dept = (
        await db_session.execute(
            select(Department).order_by(Department.path.asc()).limit(1)
        )
    ).scalar_one_or_none()
    dept_name = None
    if dept is not None:
        db_session.add(
            UserDepartment(user_id=int(alpha.id), dept_id=int(dept.id), is_primary=1)
        )
        await db_session.commit()
        dept_name = dept.name

    return {"alpha": int(alpha.id), "beta": int(beta.id), "dept_name": dept_name}


async def _create_own_space(client: AsyncClient, key: str) -> dict:
    """当前测试账号（非管理员）自己建的空间：所有者视角。"""
    resp = await client.post(
        "/api/v1/chat/fs/team-spaces",
        json={"name": "候选空间", "slug": f"{SLUG_PREFIX}owner"},
        headers={"X-API-Key": key},
    )
    assert resp.status_code == 200, resp.text
    return _remember_space(resp.json()["data"])


def _candidates_url(space_id: str) -> str:
    return f"/api/v1/chat/fs/team-spaces/{space_id}/grant-candidates"


async def test_owner_can_list_candidates(db_session, valid_api_key):
    """空间所有者必须能调通：test_user 是 `role=user` 的普通账号，不是平台管理员。"""
    await _seed_users(db_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_own_space(client, valid_api_key)
        resp = await client.get(_candidates_url(space["id"]), headers={"X-API-Key": valid_api_key})
    assert resp.status_code == 200, resp.text

    data = resp.json()["data"]
    assert set(data) == {"users", "depts", "roles"}
    assert isinstance(data["users"], list) and len(data["users"]) <= 30
    assert isinstance(data["depts"], list) and len(data["depts"]) <= 1000
    assert isinstance(data["roles"], list)


async def test_non_member_forbidden(db_session, valid_api_key):
    """不是空间所有者、也不是平台管理员：403，文案沿用 `_assert_space_admin`。"""
    foreign = FsShareSpace(
        id=f"{SLUG_PREFIX}foreign",
        slug=f"{SLUG_PREFIX}foreign",
        name="他人空间",
        owner_user_id=FOREIGN_OWNER_ID,
        status=1,
    )
    db_session.add(foreign)
    await db_session.commit()
    _created_ids.append(foreign.id)
    _created_slugs.append(foreign.slug)
    foreign_id = str(foreign.id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(_candidates_url(foreign_id), headers={"X-API-Key": valid_api_key})
    assert resp.status_code == 403
    # 全局 http_exception_handler 把 detail 放进 message
    assert resp.json()["message"] == "只有空间所有者或平台管理员可以管理该空间。"


async def test_candidates_do_not_leak_sensitive_fields(db_session, valid_api_key):
    """用户只给 `id/name/user_name/dept_name`：邮箱、手机号、openid 等一律不出响应。"""
    users = await _seed_users(db_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_own_space(client, valid_api_key)
        resp = await client.get(
            _candidates_url(space["id"]),
            params={"q": f"{USER_PREFIX}alpha"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    assert "leak-canary" not in resp.text.lower(), "哨兵邮箱被返回了，字段没收敛"

    items = resp.json()["data"]["users"]
    mine = [item for item in items if item["id"] == users["alpha"]]
    assert len(mine) == 1, items
    assert set(mine[0]) == {"id", "name", "user_name", "dept_name"}
    assert mine[0]["name"] == "候选甲"
    assert mine[0]["user_name"] == f"{USER_PREFIX}alpha"
    if users["dept_name"] is not None:
        assert mine[0]["dept_name"] == users["dept_name"]

    # 整个用户列表都不许夹带敏感键（哪怕某行还没有部门信息）
    for item in items:
        assert set(item) == {"id", "name", "user_name", "dept_name"}
        for forbidden in ("email", "phone", "mobile", "openid", "unionid", "api_key"):
            assert forbidden not in item


async def test_q_matches_user_name_and_real_name(db_session, valid_api_key):
    """q 以**前缀**匹配账号名与真名；停用账号即便匹配也不出现。

    前缀而非包含匹配是刻意的：任何登录用户都能建空间并调这个接口，包含匹配 + `q=%`
    或逐字母枚举就能把全公司账号名 / 真名 / 主部门拉下来。
    """
    users = await _seed_users(db_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_own_space(client, valid_api_key)
        url = _candidates_url(space["id"])
        headers = {"X-API-Key": valid_api_key}

        by_user_name = await client.get(
            url, params={"q": f"{USER_PREFIX}alph"}, headers=headers
        )
        by_real_name = await client.get(url, params={"q": "候选甲"}, headers=headers)
        disabled = await client.get(
            url, params={"q": f"{USER_PREFIX}beta"}, headers=headers
        )

    for resp in (by_user_name, by_real_name, disabled):
        assert resp.status_code == 200, resp.text

    name_ids = [item["id"] for item in by_user_name.json()["data"]["users"]]
    assert users["alpha"] in name_ids
    assert users["beta"] not in name_ids

    real_name_ids = [item["id"] for item in by_real_name.json()["data"]["users"]]
    assert users["alpha"] in real_name_ids
    assert users["beta"] not in real_name_ids

    # status=0 的账号：名字匹配也不该作为授权候选出现
    assert disabled.json()["data"]["users"] == []


async def test_depts_and_roles_match_database(db_session, valid_api_key):
    """部门/角色是「全量下发」：口径必须与库里一致，depth 由 path 段数推出。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_own_space(client, valid_api_key)
        resp = await client.get(
            _candidates_url(space["id"]), headers={"X-API-Key": valid_api_key}
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    depts = data["depts"]
    for dept in depts:
        assert set(dept) == {"id", "name", "path", "depth"}
        assert dept["depth"] == len([part for part in dept["path"].split("/") if part])
    # 排序口径：按 path 升序（前端可直接顺序渲染成树）
    assert [dept["path"] for dept in depts] == sorted(dept["path"] for dept in depts)

    enabled_dept_ids = {
        int(i)
        for i in (
            await db_session.execute(
                select(Department.id).where(Department.status == 1)
            )
        ).scalars().all()
    }
    returned_dept_ids = {int(dept["id"]) for dept in depts}
    assert returned_dept_ids <= enabled_dept_ids
    if len(enabled_dept_ids) <= 1000:
        assert returned_dept_ids == enabled_dept_ids

    role_ids = {
        int(i) for i in (await db_session.execute(select(Role.id))).scalars().all()
    }
    returned_roles = data["roles"]
    assert {int(role["id"]) for role in returned_roles} == role_ids
    for role in returned_roles:
        assert set(role) == {"id", "name"}


async def test_short_query_returns_no_users(db_session, valid_api_key):
    """`q` 少于 2 个字符不查用户：防「逐字母枚举全公司通讯录」。

    这个接口对任何能建空间的登录用户开放，不做下限的话单字符 `q=a` 就能把
    账号名 / 真名 / 主部门一页页拉下来。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_own_space(client, valid_api_key)
        url = _candidates_url(space["id"])
        headers = {"X-API-Key": valid_api_key}
        empty = await client.get(url, headers=headers)
        single = await client.get(url, params={"q": "a"}, headers=headers)
        wildcard = await client.get(url, params={"q": "%%"}, headers=headers)

    for resp in (empty, single, wildcard):
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["users"] == [], resp.text
    # 部门与角色不受影响：它们是授权对象树，前端本地筛选
    assert empty.json()["data"]["depts"] is not None
