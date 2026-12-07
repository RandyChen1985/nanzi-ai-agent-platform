"""团队空间目录授权：PUT 整体替换、GET 回读、生效预览。

`db_session` 连的是真实开发库（见 conftest 护栏），所以本文件造的数据全部收在
`pytest-team-*` 命名空间 +「本文件亲手创建过的 space id」注册表里；清理一律带 WHERE，
既不清空整表，也不按 owner 批量删（测试账号名下可能有真实空间）。
"""
import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, or_, select

from app.main import app
from app.models.department import DEPARTMENT_STATUS_ENABLED, Department
from app.models.fs_share import SPACE_STATUS_ENABLED, FsShareGrant, FsShareSpace
from app.models.user import USER_STATUS_ENABLED, User
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.encryption import get_api_key_manager
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

SLUG_PREFIX = "pytest-team-"
SPACE_SLUG = "pytest-team-grants"
GRANT_USER_PREFIX = "pytest-team-grant-u-"
GRANT_DEPT_PREFIX = "pytest-team-grant-d-"

# 自动生成的 slug 靠前缀收不到；只能按创建时拿到的 id 精确回收。
_created_ids: list[str] = []
_created_slugs: list[str] = []
_created_user_ids: list[int] = []
_created_dept_ids: list[int] = []


async def _make_active_user(db_session) -> int:
    user = User(
        user_name=f"{GRANT_USER_PREFIX}{uuid.uuid4().hex[:8]}",
        real_name="授权测试用户",
        role="user",
        status=USER_STATUS_ENABLED,
        api_key_hash=get_api_key_manager().hash_api_key(f"k-{uuid.uuid4().hex}"),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    _created_user_ids.append(int(user.id))
    return int(user.id)


async def _make_active_dept(db_session) -> int:
    dept = Department(
        code=f"{GRANT_DEPT_PREFIX}{uuid.uuid4().hex[:8]}",
        name="授权测试部门",
        path="/1/",
        status=DEPARTMENT_STATUS_ENABLED,
    )
    db_session.add(dept)
    await db_session.commit()
    await db_session.refresh(dept)
    _created_dept_ids.append(int(dept.id))
    return int(dept.id)


def _remember(space: dict) -> dict:
    """登记本用例创建的空间；在断言之前调用，断言失败也还能被收尾清掉。"""
    _created_ids.append(space["id"])
    _created_slugs.append(space["slug"])
    return space


async def _purge(db_session) -> None:
    """清掉本文件命名空间内的行（前置 + 收尾各一次），重复跑不会撞唯一键。"""
    cond = FsShareSpace.slug.like(f"{SLUG_PREFIX}%")
    if _created_ids:
        cond = or_(cond, FsShareSpace.id.in_(list(_created_ids)))
    slugs = (await db_session.execute(select(FsShareSpace.slug).where(cond))).scalars().all()
    ids = (await db_session.execute(select(FsShareSpace.id).where(cond))).scalars().all()
    if ids:
        await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id.in_(ids)))
    await db_session.execute(delete(FsShareSpace).where(cond))
    if _created_user_ids:
        await db_session.execute(delete(User).where(User.id.in_(list(_created_user_ids))))
    await db_session.execute(delete(User).where(User.user_name.like(f"{GRANT_USER_PREFIX}%")))
    if _created_dept_ids:
        await db_session.execute(delete(Department).where(Department.id.in_(list(_created_dept_ids))))
    await db_session.execute(delete(Department).where(Department.code.like(f"{GRANT_DEPT_PREFIX}%")))
    await db_session.commit()
    _purge_dirs(set(slugs) | set(_created_slugs))


def _purge_dirs(slugs) -> None:
    """只删空目录；非空或不存在都静默跳过（rmdir 不会递归删别人的文件）。"""
    team = get_team_root()
    for slug in slugs:
        try:
            os.rmdir(os.path.join(team, slug))
        except OSError:
            pass


@pytest.fixture(autouse=True)
async def _clean_grants(db_session, valid_api_key):
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    user_id = int(info.get("user_id") or info.get("id"))

    await _purge(db_session)
    # 快照有 TTL 缓存：清理掉库里的行之后必须失效，否则断言读到上一轮的快照。
    await invalidate_acl_snapshot([user_id])
    _created_ids.clear()
    _created_slugs.clear()
    _created_user_ids.clear()
    _created_dept_ids.clear()
    yield
    await _purge(db_session)
    _created_ids.clear()
    _created_slugs.clear()
    _created_user_ids.clear()
    _created_dept_ids.clear()
    await invalidate_acl_snapshot([user_id])


@pytest.fixture
async def my_user_id(db_session, valid_api_key) -> int:
    """当前测试账号的真实 id：验证「我的生效权限」必须授权给真正的自己。"""
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    assert info
    return int(info.get("user_id") or info.get("id"))


async def _create_space(client: AsyncClient, key: str) -> dict:
    resp = await client.post(
        "/api/v1/chat/fs/team-spaces",
        json={"name": "财务共享", "slug": SPACE_SLUG},
        headers={"X-API-Key": key},
    )
    assert resp.status_code == 200, resp.text
    return _remember(resp.json()["data"])


def _grants_url(space_id: str) -> str:
    return f"/api/v1/chat/fs/team-spaces/{space_id}/grants"


async def test_put_grants_replaces_directory_set(db_session, valid_api_key, admin_api_key,
                                                my_user_id):
    # 先造一个「他人空间」：非所有者、非平台管理员调用授权接口一律 403，文案沿用
    # `_assert_space_admin`；平台管理员不是所有者，但可以管理。
    foreign = FsShareSpace(
        id=str(uuid.uuid4()), slug=f"{SPACE_SLUG}-foreign", name="他人空间",
        owner_user_id=999999, status=SPACE_STATUS_ENABLED,
    )
    db_session.add(foreign)
    await db_session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        denied = await client.get(_grants_url(foreign.id), headers=headers)
        assert denied.status_code == 403
        # 全局 http_exception_handler 把 detail 放进 message
        assert denied.json()["message"] == "只有空间所有者或平台管理员可以管理该空间。"
        as_admin = await client.get(
            _grants_url(foreign.id), headers={"X-API-Key": admin_api_key}
        )
        assert as_admin.status_code == 200, as_admin.text

        space = await _create_space(client, valid_api_key)
        target_uid = await _make_active_user(db_session)
        target_did = await _make_active_dept(db_session)
        body = {
            "rel_path": "2026预算",
            "grants": [
                {"target_type": "user", "target_id": target_uid, "permission": "write"},
                {"target_type": "dept", "target_id": target_did, "permission": "read",
                 "include_children": True},
            ],
        }
        saved = await client.put(_grants_url(space["id"]), json=body, headers=headers)
        assert saved.status_code == 200, saved.text
        assert len(saved.json()["data"]["grants"]) == 2

        fetched = await client.get(
            _grants_url(space["id"]), params={"rel_path": "2026预算"}, headers=headers
        )
        assert fetched.status_code == 200, fetched.text
        assert {g["target_id"] for g in fetched.json()["data"]["grants"]} == {target_uid, target_did}

        # 整体替换：旧的两条必须真的消失，只剩这次提交的
        replaced = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "2026预算",
                  "grants": [{"target_type": "user", "target_id": target_uid, "permission": "read"}]},
            headers=headers,
        )
        assert replaced.status_code == 200, replaced.text
        after = await client.get(
            _grants_url(space["id"]), params={"rel_path": "2026预算"}, headers=headers
        )
        assert [
            (g["target_type"], g["target_id"], g["permission"])
            for g in after.json()["data"]["grants"]
        ] == [("user", target_uid, "read")]

        # 生效预览：根上给 write、子目录给 read（都授权给「我自己」）。
        # 注意 `my_permission` 的口径是「所有者/管理员恒 write」——调用方就是这个空间的
        # 所有者（空间由本用例通过 API 创建），所以深层 read **不会**把他降级成只读
        # （与 `test_fs_access_team.py::test_owner_is_never_downgraded_by_a_deep_read_grant`
        # 同一口径：一次误授权不能把所有者锁在自己的空间外）。
        # 深层覆盖浅层这件事由 `chain`（继承来源）与 `fs_share_policy` 的用例保证。
        for rel, permission in (("", "write"), ("2026预算", "read")):
            resp = await client.put(
                _grants_url(space["id"]),
                json={"rel_path": rel,
                      "grants": [{"target_type": "user", "target_id": my_user_id,
                                  "permission": permission}]},
                headers=headers,
            )
            assert resp.status_code == 200, resp.text

        effective = await client.get(
            f"/api/v1/chat/fs/team-spaces/{space['id']}/effective",
            params={"rel_path": "2026预算"},
            headers=headers,
        )
        assert effective.status_code == 200, effective.text
        data = effective.json()["data"]
        assert data["rel_path"] == "2026预算"
        assert data["my_permission"] == "write"
        chain = {(item["rel_path"], item["permission"], item["inherited"]) for item in data["chain"]}
        assert ("", "write", True) in chain
        assert ("2026预算", "read", False) in chain


async def test_invalid_permission_rejected(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        resp = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "", "grants": [{"target_type": "user", "target_id": 1,
                                              "permission": "owner"}]},
            headers=headers,
        )
    # 计划写的是 422，但本项目 `validation_exception_handler` 把 RequestValidationError
    # 统一转成 400（见 app/main.py），这里按项目实际断言。
    assert resp.status_code == 400


async def test_put_grants_dedupes_same_target(db_session, valid_api_key):
    """同一 (target_type, target_id) 重复提交：200 且只留一条，权限取最后一次。

    不去重的话第二条 INSERT 会撞唯一键 `ux_fs_share_grants_target`，接口直接 500。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        target_uid = await _make_active_user(db_session)
        resp = await client.put(
            _grants_url(space["id"]),
            json={
                "rel_path": "2026预算",
                "grants": [
                    {"target_type": "user", "target_id": target_uid, "permission": "read"},
                    {"target_type": "user", "target_id": target_uid, "permission": "write"},
                ],
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        # 只比较授权语义字段：`target_name` 是回显用的展示信息（对象可能已被删除），
        # 不该参与"名字变了就算失败"的判定。
        returned = resp.json()["data"]["grants"]
        assert [
            {k: item[k] for k in ("target_type", "target_id", "permission", "include_children")}
            for item in returned
        ] == [
            {"target_type": "user", "target_id": target_uid, "permission": "write",
             "include_children": False}
        ]

        fetched = await client.get(
            _grants_url(space["id"]), params={"rel_path": "2026预算"}, headers=headers
        )
        assert fetched.status_code == 200, fetched.text
        grants = fetched.json()["data"]["grants"]
        assert len(grants) == 1
        assert grants[0]["permission"] == "write"


# --------------------------------------------------------------------------- #
# I1：撤销授权必须让「被移除者」的快照缓存立刻失效
# --------------------------------------------------------------------------- #

REMOVED_USER_ID = 987654


async def test_revoking_grant_invalidates_removed_user_snapshot(db_session, valid_api_key):
    """给 U write → PUT 空名单：U 的缓存 key 必须被删，且重新算出来没有权限。

    失效名单以前只取「本次提交名单里的 user」，整体替换时被移除的人只存在于旧名单里，
    于是撤销授权后他的缓存快照仍有写权限，最迟 60s（快照 TTL）内还能真的写进去。
    """
    import json

    from app.core.redis import get_redis
    from app.services.fs_share_access import acl_cache_key, build_acl_snapshot, current_acl_version

    redis = await get_redis()
    if redis is None:
        pytest.skip("Redis 不可用：本用例验证的是主动失效，没有缓存就无从验证")

    removed_uid = await _make_active_user(db_session)
    key = ""
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"X-API-Key": valid_api_key}
            space = await _create_space(client, valid_api_key)
            granted = await client.put(
                _grants_url(space["id"]),
                json={"rel_path": "docs",
                      "grants": [{"target_type": "user", "target_id": removed_uid,
                                  "permission": "write"}]},
                headers=headers,
            )
            assert granted.status_code == 200, granted.text

            # 模拟「被授权人此前已经访问过」：缓存里存一份含该空间写权限的快照。
            # key 必须按**当前**版本算：上面两次 PUT 都会 INCR 全局版本，
            # 在用例开头算好的 key 早已过期。
            key = acl_cache_key(removed_uid, await current_acl_version())
            await redis.set(
                key,
                json.dumps(
                    {"spaces": {space["id"]: {"slug": space["slug"], "name": space["name"],
                                              "owner": False, "prefixes": {"docs": "write"}}}},
                    ensure_ascii=False,
                ),
                ex=60,
            )
            assert await redis.get(key), "前置条件：缓存里应有被移除者的快照"
            version_before_revoke = await current_acl_version()

            revoked = await client.put(
                _grants_url(space["id"]),
                json={"rel_path": "docs", "grants": []},
                headers=headers,
            )
            assert revoked.status_code == 200, revoked.text

        # 主动失效采用的是「用户局部版本号换代」（review H8）：旧 key 即便还躺在
        # Redis 里也不再被命中，靠 TTL 自然回收，因此这里不要求字符串 key 被删掉。
        # 真正的验收口径是：撤权后立刻重新加载快照，写权限必须消失。
        from app.services.fs_share_access import load_acl_snapshot

        assert await current_acl_version() > version_before_revoke, (
            "撤销授权必须换代快照版本号（全局或该用户局部），否则并发回填的旧快照仍会命中"
        )
        reloaded = await load_acl_snapshot(db_session, {"id": removed_uid, "role": "user"})
        entry = (reloaded.get("spaces") or {}).get(space["id"]) or {}
        assert (entry.get("prefixes") or {}).get("docs") != "write", (
            "撤权后重新加载的快照不得再带写权限"
        )

        # 兜底口径：就算缓存命不中，重新算出来的快照也不该再包含这个空间
        fresh = await build_acl_snapshot(db_session, {"user_id": str(removed_uid)})
        assert space["id"] not in (fresh.get("spaces") or {})
    finally:
        if key:
            await redis.delete(key)


# --------------------------------------------------------------------------- #
# Minor：空白 rel_path 不能静默变成「空间根」；名单条数有上限
# --------------------------------------------------------------------------- #


async def test_blank_rel_path_is_rejected(db_session, valid_api_key):
    """`"   "` 不能当成空串（空间根）：否则在某个目录的抽屉里输入空白，改的是整个空间。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        resp = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "   ", "grants": []},
            headers=headers,
        )
    assert resp.status_code == 400, resp.text
    assert "空白" in resp.json()["detail"]


async def test_too_many_grants_rejected(db_session, valid_api_key):
    """单目录一次最多 200 条：超过直接 400，别让一次 PUT 在事务里插几万行。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        resp = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "docs",
                  "grants": [{"target_type": "user", "target_id": 100000 + index,
                              "permission": "read"} for index in range(201)]},
            headers=headers,
        )
    assert resp.status_code == 400, resp.text
    assert "200" in resp.json()["detail"]


async def test_grant_change_bumps_global_acl_version(db_session, valid_api_key):
    """授权变更要让**部门 / 角色成员**也立即收敛，而不只是本次提交里的个人用户。

    部门 / 角色成员 id 在保存时必须递归部门树、扫角色关系才能算出来（一次保存变 N+1）。
    全局版本号让一次 INCR 就作废所有用户的缓存：任何人的 key 都带上版本，版本一变
    旧 key 不再命中，下一次请求直接重算。
    """
    from app.core.redis import get_redis
    from app.services.fs_share_access import current_acl_version

    redis = await get_redis()
    if redis is None:
        pytest.skip("Redis 不可用：本用例验证的是缓存版本号")

    before = await current_acl_version()
    dept_id = await _make_active_dept(db_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        resp = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "docs",
                  "grants": [{"target_type": "dept", "target_id": dept_id,
                              "permission": "read", "include_children": True}]},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

    after = await current_acl_version()
    assert after > before, "授权变更必须 INCR 全局版本号（部门/角色成员靠它收敛）"
    # 版本变了 → 旧版本的 key 不再被读取；新版本 key 与旧的不同
    from app.services.fs_share_access import acl_cache_key

    assert acl_cache_key(123, before) != acl_cache_key(123, after)


async def test_overview_reports_ownership_stats_and_all_grants(db_session, valid_api_key):
    """属性详情：归属 / 统计 / 全空间授权汇总。

    这一屏是用户确认「刚才那次授权生效了没」的地方，所以必须是实时快照（不缓存），
    并且把**所有** rel_path 的授权都汇总出来，而不是只看某一层。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        space_dir = os.path.join(get_team_root(), space["slug"])
        # 造两个文件 + 一个子目录来验统计，用完必须删干净：
        # 「建空间不许认领非空目录」那道保护会让残留目录把后续用例全卡成 409。
        made: list[str] = []
        try:
            os.makedirs(os.path.join(space_dir, "子目录"), exist_ok=True)
            made.append(os.path.join(space_dir, "子目录", "b.txt"))
            made.append(os.path.join(space_dir, "a.txt"))
            open(made[0], "w").write("world!")
            open(made[1], "w").write("hello")

            target_uid = await _make_active_user(db_session)
            put = await client.put(
                _grants_url(space["id"]),
                json={"rel_path": "子目录", "grants": [{"target_type": "user", "target_id": target_uid,
                                                       "permission": "write"}]},
                headers=headers,
            )
            assert put.status_code == 200, put.text

            resp = await client.get(
                f"/api/v1/chat/fs/team-spaces/{space['id']}/overview", headers=headers
            )
        finally:
            for path in made:
                try:
                    os.remove(path)
                except OSError:
                    pass
            for directory in (os.path.join(space_dir, "子目录"), space_dir):
                try:
                    os.rmdir(directory)
                except OSError:
                    pass
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    # 归属与时间
    assert data["owner_user_id"] > 0
    assert data["created_at"], "属性面板要显示创建时间"
    assert data["status"] == 1

    # 统计：2 个文件、1 个目录、字节数对得上
    assert data["stats"]["files"] == 2
    assert data["stats"]["dirs"] == 1
    assert data["stats"]["usage_bytes"] == len("hello") + len("world!")
    assert data["stats"]["truncated"] is False

    # 授权汇总：带上 rel_path 与对象名解析
    assert len(data["grants"]) == 1
    grant = data["grants"][0]
    assert grant["target_type"] == "user"
    assert grant["target_id"] == target_uid
    assert grant["rel_path"] == "子目录"
    assert grant["permission"] == "write"
    assert data["stats"]["grant_targets"] == 1


async def test_overview_requires_a_valid_identity():
    """无效凭证一律拒绝：属性里有完整授权名单，是敏感信息。

    这里不建真实空间——鉴权在依赖层就拦下了，建了反而会污染后续用例的固定 slug。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/team-spaces/any-space-id/overview",
            headers={"X-API-Key": "pk_invalid_overview_probe"},
        )
    assert resp.status_code in (401, 403), resp.text


async def test_reserved_directories_cannot_be_granted(db_session, valid_api_key):
    """`.trash` / `.versions` 不接受授权。

    前者判定层只给 owner/admin（授权上去也不生效，名单里只会多一条看不懂的记录）；
    后者是覆盖写的历史副本——授权等于把**所有文件**的历史正文交出去，
    包括他其实读不到的那些文件。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        for rel in (".trash", ".versions", ".versions/reports", ".trash/20260101_x"):
            resp = await client.put(
                _grants_url(space["id"]),
                json={"rel_path": rel,
                      "grants": [{"target_type": "user", "target_id": 123, "permission": "read"}]},
                headers=headers,
            )
            assert resp.status_code == 400, (rel, resp.status_code, resp.text)
            assert "保留目录" in resp.json()["message"], resp.text
        # 普通目录仍然可以授权
        ok = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "reports", "grants": []},
            headers=headers,
        )
        assert ok.status_code == 200, ok.text


async def test_moving_a_directory_migrates_its_grants(db_session, valid_api_key, my_user_id):
    """空间内**移动**目录必须像改名一样迁移授权路径。

    授权是按路径字符串挂在目录上的：移动本质也是一次 rename，不迁移的话授权还留在
    旧路径上，被授权者当场静默失去访问（界面上没有任何异常，名单在另一个已不存在的
    目录下）。`/rename-entry` 早就做了迁移，移动这条一直漏着。
    """
    import shutil

    team_root = get_team_root()
    # 本用例会在空间里建子目录，而收尾的 `_purge_dirs()` 只 rmdir（非空即跳过）——
    # 残留的非空目录会让**后续**用例建同名空间时 409「目录名已被占用」。
    # 所以自己在开头/结尾各清一次（slug 是本文件命名空间内的，删得安全）。
    space_dir = os.path.join(team_root, SPACE_SLUG)
    shutil.rmtree(space_dir, ignore_errors=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        assert os.path.join(team_root, space["slug"]) == space_dir

        for name in ("预算", "归档"):
            created = await client.post(
                "/api/v1/chat/fs/create-entry",
                json={"parent_path": space_dir, "name": name, "kind": "dir"},
                headers=headers,
            )
            assert created.status_code == 200, created.text
        seeded = await client.post(
            "/api/v1/chat/fs/create-entry",
            json={"parent_path": os.path.join(space_dir, "预算"), "name": "a.txt",
                  "kind": "file", "content": "预算表"},
            headers=headers,
        )
        assert seeded.status_code == 200, seeded.text

        saved = await client.put(
            _grants_url(space["id"]),
            json={"rel_path": "预算",
                  "grants": [{"target_type": "user", "target_id": my_user_id,
                              "permission": "write"}]},
            headers=headers,
        )
        assert saved.status_code == 200, saved.text

        moved = await client.post(
            "/api/v1/chat/fs/move-entry",
            json={"path": os.path.join(space_dir, "预算"),
                  "target_dir": os.path.join(space_dir, "归档")},
            headers=headers,
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["data"]["path"] == os.path.join(space_dir, "归档", "预算")

        migrated = await client.get(
            _grants_url(space["id"]), params={"rel_path": "归档/预算"}, headers=headers
        )
        assert migrated.status_code == 200, migrated.text
        assert [
            (g["target_type"], g["target_id"], g["permission"])
            for g in migrated.json()["data"]["grants"]
        ] == [("user", my_user_id, "write")]

        # 旧路径上不能再留着授权（否则重名目录会凭空继承权限）
        stale = await client.get(
            _grants_url(space["id"]), params={"rel_path": "预算"}, headers=headers
        )
        assert stale.status_code == 200, stale.text
        assert stale.json()["data"]["grants"] == []
    shutil.rmtree(space_dir, ignore_errors=True)


async def test_put_grants_rejects_nonexistent_targets(db_session, valid_api_key):
    """新增不存在的 user / dept / role ID 必须返回 400。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = await _create_space(client, valid_api_key)
        for target_type in ("user", "dept", "role"):
            resp = await client.put(
                _grants_url(space["id"]),
                json={
                    "rel_path": "docs",
                    "grants": [
                        {"target_type": target_type, "target_id": 987654321, "permission": "read"}
                    ],
                },
                headers=headers,
            )
            assert resp.status_code == 400, (target_type, resp.status_code, resp.text)
            assert "不存在" in resp.text
