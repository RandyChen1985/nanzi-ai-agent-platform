"""团队空间 CRUD：建空间 = 建目录 + 写记录，列表只返回当前用户有权限的空间。

`db_session` 连的是真实开发库（见 conftest 护栏），所以本文件造的数据全部收在
`pytest-team-*` 命名空间，以及「本文件亲手创建过的 space id」注册表里；清理一律带
WHERE，既不清空整表，也不按 owner 批量删（测试账号名下可能有真实空间）。
"""
import os
import shutil
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, or_, select

from app.main import app
from app.models.fs_share import SPACE_STATUS_ENABLED, FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio

SLUG_PREFIX = "pytest-team-"

# 软删除把空间目录整体移进 `<team>/.deleted/<slug>-<epoch>`（绝不 rmtree），
# 清理时只碰本文件命名空间下自己造的那些目录。
DELETED_DIR_NAME = ".deleted"
FOREIGN_OWNER_ID = 999999

# 自动生成的 slug 是 `space-<8位hex>`，靠前缀收不到；只能按创建时拿到的 id 精确回收。
# 用「本文件注册表」而不是按 owner 删，避免误删测试账号名下真实空间。
_created_ids: list[str] = []
_created_slugs: list[str] = []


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
        await db_session.execute(
            delete(FsShareGrant).where(FsShareGrant.space_id.in_(ids))
        )
    await db_session.execute(delete(FsShareSpace).where(cond))
    await db_session.commit()
    _purge_dirs(set(slugs) | set(_created_slugs))


#: 用例里写死的 slug（不经 `_remember()` 登记）：软删除后目录会落在
#: `.deleted/<slug>-<epoch>`，不显式列出来就会在开发机上无限累积。
FIXED_SLUGS = ("pytest-team-reenable",)


def _purge_dirs(slugs) -> None:
    """只删空目录；非空或不存在都静默跳过（rmdir 不会递归删别人的文件）。

    软删除用例会把整个空间目录移到 `.deleted/<slug>-<epoch>`：这里按「本文件命名空间
    的精确 slug + 后缀」逐个清理，绝不遍历删除 `.deleted` 下的其它目录；目录里先逐项
    删（只删本文件写的文件），再 rmdir，不做递归删除。
    """
    team = get_team_root()
    deleted_root = os.path.join(team, DELETED_DIR_NAME)
    for slug in set(slugs) | set(FIXED_SLUGS):
        try:
            os.rmdir(os.path.join(team, slug))
        except OSError:
            pass
        if not os.path.isdir(deleted_root):
            continue
        try:
            names = os.listdir(deleted_root)
        except OSError:
            continue
        for name in names:
            if not name.startswith(f"{slug}-"):
                continue
            moved = os.path.join(deleted_root, name)
            # 防御：只动 `.deleted` 的直接子目录，绝不顺着 path 跑到别处
            if os.path.dirname(moved) != deleted_root or not os.path.isdir(moved):
                continue
            for entry_name in os.listdir(moved):
                entry = os.path.join(moved, entry_name)
                if os.path.dirname(entry) != moved:
                    continue
                try:
                    if os.path.isdir(entry) and not os.path.islink(entry):
                        os.rmdir(entry)
                    else:
                        os.remove(entry)
                except OSError:
                    pass
            try:
                os.rmdir(moved)
            except OSError:
                pass


def _deleted_entries(slug: str) -> list[str]:
    """`.deleted` 下属于该 slug 的目录（`<slug>-<epoch>`），按名字排序。"""
    root = os.path.join(get_team_root(), DELETED_DIR_NAME)
    if not os.path.isdir(root):
        return []
    found = []
    for name in os.listdir(root):
        if not name.startswith(f"{slug}-"):
            continue
        path = os.path.join(root, name)
        if os.path.dirname(path) == root and os.path.isdir(path):
            found.append(path)
    return sorted(found)


async def _space_status(db_session, space_id: str) -> int:
    """读端点刚刚 commit 的状态：先结束测试 session 里可能开着的只读事务。

    MySQL 默认 REPEATABLE READ，同一事务里重复读会拿到旧快照；端点用的是另一个
    session，不回滚就读不到它提交的 status。
    """
    await db_session.rollback()
    return int(
        (
            await db_session.execute(
                select(FsShareSpace.status).where(FsShareSpace.id == space_id)
            )
        ).scalar_one()
    )


@pytest.fixture(autouse=True)
async def _clean_team_spaces(db_session, valid_api_key):
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    # 认证层下发的字典用 `user_id`；老的 `id` 别名只在部分调用点存在。
    user_id = int(info.get("user_id") or info.get("id"))

    await _purge(db_session)
    # 快照有 TTL 缓存：清理掉库里的行之后必须失效，否则断言读到上一轮的快照。
    await invalidate_acl_snapshot([user_id])
    _created_ids.clear()
    _created_slugs.clear()
    yield
    await _purge(db_session)
    _created_ids.clear()
    _created_slugs.clear()
    await invalidate_acl_snapshot([user_id])


async def test_create_and_list_space(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/api/v1/chat/fs/team-spaces",
            json={
                "name": "财务共享",
                "description": "季度报表与预算",
                "slug": "pytest-team-finance",
            },
            headers={"X-API-Key": valid_api_key},
        )
        assert created.status_code == 200, created.text
        space = _remember(created.json()["data"])
        assert space["name"] == "财务共享"
        assert space["my_permission"] == "write"
        assert os.path.isdir(os.path.join(get_team_root(), space["slug"]))

        listed = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
        )
        assert listed.status_code == 200
        spaces = listed.json()["data"]["spaces"]
        assert [item["id"] for item in spaces] == [space["id"]]
        # 列表要带上创建时间：树行要靠它渲染「多久前建的」，而这个字段原来只有属性面板接口有。
        # 与 overview 同源取值，两处不一致会让人以为是两个不同的时间。
        item = spaces[0]
        assert item.get("created_at"), "列表条目缺少 created_at"
        overview = await client.get(
            f"/api/v1/chat/fs/team-spaces/{space['id']}/overview",
            headers={"X-API-Key": valid_api_key},
        )
        assert overview.status_code == 200, overview.text
        assert overview.json()["data"]["created_at"] == item["created_at"]


async def test_slug_is_unique_and_ascii_safe(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first_resp = await client.post(
            "/api/v1/chat/fs/team-spaces",
            json={"name": "财务共享"},
            headers={"X-API-Key": valid_api_key},
        )
        assert first_resp.status_code == 200, first_resp.text
        first = _remember(first_resp.json()["data"])
        second_resp = await client.post(
            "/api/v1/chat/fs/team-spaces",
            json={"name": "财务共享"},
            headers={"X-API-Key": valid_api_key},
        )
        assert second_resp.status_code == 200, second_resp.text
        second = _remember(second_resp.json()["data"])
    assert first["slug"] != second["slug"]
    assert first["slug"].isascii()


async def test_patch_renames_without_touching_slug_or_directory(db_session, valid_api_key):
    """改名只改展示名：slug 与磁盘目录冻结，否则所有旧路径与分享会一起失效。"""
    import os

    from app.utils.fs_access import get_team_root

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (
            await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "临时空间", "slug": "pytest-team-rename"},
                headers={"X-API-Key": valid_api_key},
            )
        ).json()["data"]

        patched = await client.patch(
            f"/api/v1/chat/fs/team-spaces/{created['id']}",
            json={"name": "改名后的空间", "description": "新描述"},
            headers={"X-API-Key": valid_api_key},
        )
    assert patched.status_code == 200, patched.text
    data = patched.json()["data"]
    assert data["name"] == "改名后的空间"
    assert data["description"] == "新描述"
    assert data["slug"] == "pytest-team-rename"
    assert os.path.isdir(os.path.join(get_team_root(), "pytest-team-rename"))


# --------------------------------------------------------------------------- #
# 空间删除（软删除：status=0 + 目录移入 `.deleted/`，绝不真删文件）
# --------------------------------------------------------------------------- #


async def test_delete_space_hides_it_and_moves_directory(db_session, valid_api_key):
    """owner 删除后：列表里消失、status=0、目录整体移进 `.deleted/` 且文件内容不丢。

    「keep.txt 还在」这条断言是刻意的：实现如果退化成 rmtree，团队资料就找不回来了。
    """
    slug = "pytest-team-delete"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = _remember(
            (
                await client.post(
                    "/api/v1/chat/fs/team-spaces",
                    json={"name": "待删空间", "slug": slug},
                    headers={"X-API-Key": valid_api_key},
                )
            ).json()["data"]
        )
        space_dir = os.path.join(get_team_root(), slug)
        with open(os.path.join(space_dir, "keep.txt"), "w", encoding="utf-8") as fh:
            fh.write("团队资料不能删")

        deleted = await client.delete(
            f"/api/v1/chat/fs/team-spaces/{created['id']}",
            headers={"X-API-Key": valid_api_key},
        )
        listed = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
        )

    assert deleted.status_code == 200, deleted.text
    result = deleted.json()["data"]
    assert result["id"] == created["id"]
    assert result["slug"] == slug
    assert result["deleted"] is True

    # 停用即对所有人不可见：列表走 ACL 快照，快照只取启用空间
    assert created["id"] not in [item["id"] for item in listed.json()["data"]["spaces"]]
    assert await _space_status(db_session, created["id"]) == 0

    # 原位置不再有目录；`.deleted/<slug>-<epoch>` 里能找到，且内容还在
    assert not os.path.exists(space_dir)
    moved = _deleted_entries(slug)
    assert len(moved) == 1, moved
    moved_file = os.path.join(moved[0], "keep.txt")
    assert os.path.isfile(moved_file)
    with open(moved_file, encoding="utf-8") as fh:
        assert fh.read() == "团队资料不能删"


async def test_delete_space_is_idempotent(db_session, valid_api_key):
    """重复删除（目录已经移走）必须幂等成功，而不是 500。"""
    slug = "pytest-team-delete-twice"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = _remember(
            (
                await client.post(
                    "/api/v1/chat/fs/team-spaces",
                    json={"name": "重复删除空间", "slug": slug},
                    headers={"X-API-Key": valid_api_key},
                )
            ).json()["data"]
        )
        url = f"/api/v1/chat/fs/team-spaces/{created['id']}"
        first = await client.delete(url, headers={"X-API-Key": valid_api_key})
        second = await client.delete(url, headers={"X-API-Key": valid_api_key})

    for resp in (first, second):
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"] == {
            "id": created["id"],
            "slug": slug,
            "deleted": True,
        }
    assert await _space_status(db_session, created["id"]) == 0
    # 第二次没有源目录可移，不该在 `.deleted` 里多出一份
    assert len(_deleted_entries(slug)) == 1


async def test_delete_space_requires_owner_or_admin(db_session, valid_api_key):
    """非所有者 / 非平台管理员删除：403，且空间状态与目录都不动。"""
    slug = "pytest-team-delete-foreign"
    foreign = FsShareSpace(
        id=str(uuid.uuid4()),
        slug=slug,
        name="他人空间",
        owner_user_id=FOREIGN_OWNER_ID,
        status=SPACE_STATUS_ENABLED,
    )
    db_session.add(foreign)
    await db_session.commit()
    # 先取出来：`_space_status` 里的 rollback 会让 ORM 对象过期，之后读属性会触发隐式 IO
    foreign_id = str(foreign.id)
    _created_ids.append(foreign_id)
    _created_slugs.append(slug)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.delete(
            f"/api/v1/chat/fs/team-spaces/{foreign_id}",
            headers={"X-API-Key": valid_api_key},
        )
    assert denied.status_code == 403
    # 全局 http_exception_handler 把 detail 放进 message
    assert denied.json()["message"] == "只有空间所有者或平台管理员可以管理该空间。"
    assert await _space_status(db_session, foreign_id) == SPACE_STATUS_ENABLED
    assert _deleted_entries(slug) == []


async def test_delete_space_restores_status_when_move_fails(
    db_session, valid_api_key, monkeypatch
):
    """目录移动失败：返回 500 并说明原因，status 回滚成启用（不留下「删了一半」）。"""
    slug = "pytest-team-delete-movefail"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = _remember(
            (
                await client.post(
                    "/api/v1/chat/fs/team-spaces",
                    json={"name": "移动失败空间", "slug": slug},
                    headers={"X-API-Key": valid_api_key},
                )
            ).json()["data"]
        )
        space_dir = os.path.join(get_team_root(), slug)

        # 只打断「算出目标路径」这一步：走的是与真实磁盘错误同一个 except 分支，
        # 又不真的往 os 上打补丁（os 是全局模块，改了会影响整条请求链路）。
        def _boom(_slug: str) -> str:
            raise OSError("模拟磁盘不可写")

        monkeypatch.setattr(
            "app.api.v1.endpoints.fs_team._unique_deleted_target", _boom
        )
        resp = await client.delete(
            f"/api/v1/chat/fs/team-spaces/{created['id']}",
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code == 500
    # 全局 http_exception_handler 把 detail 放进 message：必须说明失败原因
    assert "模拟磁盘不可写" in resp.json()["message"]
    assert await _space_status(db_session, created["id"]) == SPACE_STATUS_ENABLED
    # 目录没被移走、也没被删掉
    assert os.path.isdir(space_dir)
    assert _deleted_entries(slug) == []


async def test_create_refuses_to_adopt_an_existing_non_empty_directory(db_session, valid_api_key):
    """盘上已有非空目录时不能「认领」：否则新空间会把别人的文件直接交到新所有者手里。"""
    import os

    from app.utils.fs_access import get_team_root

    leftover = os.path.join(get_team_root(), "pytest-team-leftover")
    os.makedirs(leftover, exist_ok=True)
    open(os.path.join(leftover, "别人的资料.txt"), "w").write("x")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "左撇子空间", "slug": "pytest-team-leftover"},
                headers={"X-API-Key": valid_api_key},
            )
        assert resp.status_code == 409, resp.text
        assert "磁盘上已被占用" in resp.json()["detail"]
    finally:
        try:
            os.remove(os.path.join(leftover, "别人的资料.txt"))
        except OSError:
            pass
        try:
            os.rmdir(leftover)
        except OSError:
            pass


async def test_cannot_reenable_a_space_whose_directory_was_moved_away(db_session, valid_api_key):
    """软删除后目录已移走，直接 PATCH status=1 会得到一个空空间，必须拦住。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        space = (
            await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "待删空间", "slug": "pytest-team-reenable"},
                headers=headers,
            )
        ).json()["data"]
        deleted = await client.delete(
            f"/api/v1/chat/fs/team-spaces/{space['id']}", headers=headers
        )
        assert deleted.status_code == 200, deleted.text
        patched = await client.patch(
            f"/api/v1/chat/fs/team-spaces/{space['id']}",
            json={"status": 1},
            headers=headers,
        )
    # 软删后 slug 已带 `~d` 后缀（目录也搬进了 `.deleted/`）：这类墓碑行对写接口
    # 一律按「空间不存在」处理（review P2#1），而不是 400「目录已被移走」。
    assert patched.status_code == 404, patched.text
    assert "已被移除" in patched.json()["detail"]


# --------------------------------------------------------------------------- #
# I3：平台管理员在 GET /team-spaces 里能看到全部启用空间（UI 的「管理员兜底」）
# --------------------------------------------------------------------------- #


async def test_admin_lists_all_enabled_spaces(db_session, admin_api_key, valid_api_key):
    """管理员看不到自己未参与的空间时，成员遇到问题就没有人能在界面上兜底。"""
    slug = "pytest-team-admin-visible"
    foreign = FsShareSpace(
        id=str(uuid.uuid4()),
        slug=slug,
        name="管理员兜底空间",
        owner_user_id=FOREIGN_OWNER_ID,
        status=SPACE_STATUS_ENABLED,
    )
    db_session.add(foreign)
    await db_session.commit()
    foreign_id = str(foreign.id)
    _created_ids.append(foreign_id)
    _created_slugs.append(slug)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        as_admin = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": admin_api_key}
        )
        as_user = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
        )

    assert as_admin.status_code == 200, as_admin.text
    admin_items = {item["id"]: item for item in as_admin.json()["data"]["spaces"]}
    assert foreign_id in admin_items
    # 管理员恒可读写整片团队空间；`is_owner` 仍按真实 owner 算
    assert admin_items[foreign_id]["my_permission"] == "write"
    assert admin_items[foreign_id]["is_owner"] is False

    assert as_user.status_code == 200, as_user.text
    assert foreign_id not in [item["id"] for item in as_user.json()["data"]["spaces"]]


# --------------------------------------------------------------------------- #
# I6：并发删除把目录先移走时，不能把已删空间「复活」
# --------------------------------------------------------------------------- #


async def test_delete_keeps_disabled_when_directory_vanished(
    db_session, valid_api_key, monkeypatch
):
    """rename 抛 FileNotFoundError 且源目录已不在：视为删除完成，status 保持 0。

    并发删除（另一个请求 / 运维手工清理）赢了竞态时，照旧回滚 status 会造出
    「启用但目录不存在」的空壳：成员点进去是空的，还可能被重新创建「认领」。
    """
    slug = "pytest-team-delete-vanish"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = _remember(
            (
                await client.post(
                    "/api/v1/chat/fs/team-spaces",
                    json={"name": "已被并发删除的空间", "slug": slug},
                    headers={"X-API-Key": valid_api_key},
                )
            ).json()["data"]
        )
        space_dir = os.path.join(get_team_root(), slug)

        def _vanish(_slug: str) -> str:
            # 模拟「另一个请求已经把目录移走」，然后本次 rename 才失败
            os.rmdir(space_dir)
            raise FileNotFoundError(2, "No such file or directory")

        monkeypatch.setattr(
            "app.api.v1.endpoints.fs_team._unique_deleted_target", _vanish
        )
        resp = await client.delete(
            f"/api/v1/chat/fs/team-spaces/{created['id']}",
            headers={"X-API-Key": valid_api_key},
        )

    # 删除目标（空间不可见 + 目录不在）已经达成，按幂等成功返回
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["deleted"] is True
    assert await _space_status(db_session, created["id"]) == 0
    assert not os.path.exists(space_dir)
    assert _deleted_entries(slug) == []


# --------------------------------------------------------------------------- #
# Minor 6：建空间的入参/磁盘异常要给可读错误
# --------------------------------------------------------------------------- #


async def test_create_space_rejects_blank_name(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/fs/team-spaces",
            json={"name": "   "},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 400, resp.text
    assert "空间名称不能为空" in resp.json()["detail"]


async def test_create_space_reports_unreadable_directory(
    db_session, valid_api_key, monkeypatch
):
    """目录读不了（EACCES）时不能当成「空目录」放过去，否则会认领别人的数据。"""
    slug = "pytest-team-unreadable"
    leftover = os.path.join(get_team_root(), slug)
    os.makedirs(leftover, exist_ok=True)

    real_listdir = os.listdir

    def _deny(path="."):
        if os.path.abspath(path) == os.path.abspath(leftover):
            raise PermissionError(13, "Permission denied")
        return real_listdir(path)

    monkeypatch.setattr("app.api.v1.endpoints.fs_team.os.listdir", _deny)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "不可读目录空间", "slug": slug},
                headers={"X-API-Key": valid_api_key},
            )
    finally:
        try:
            os.rmdir(leftover)
        except OSError:
            pass
    assert resp.status_code == 500, resp.text
    assert "无法读取空间目录" in resp.json()["detail"]


# --------------------------------------------------------------------------- #
# Minor 5：团队根 `<data>/team` 是受保护目录，禁止 rename / delete
# --------------------------------------------------------------------------- #


async def test_team_root_cannot_be_renamed_or_deleted(db_session, admin_api_key):
    """管理员也不行：团队根是所有空间目录与授权的容器，搬走它等于全部空间失联。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": admin_api_key}
        deleted = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": get_team_root()},
            headers=headers,
        )
        renamed = await client.post(
            "/api/v1/chat/fs/rename-entry",
            json={"path": get_team_root(), "new_name": "team-renamed"},
            headers=headers,
        )

    for resp in (deleted, renamed):
        assert resp.status_code == 400, resp.text
        assert "系统保留目录" in resp.json()["detail"]
    # 目录仍在原处
    assert os.path.isdir(get_team_root())


async def test_deleted_slug_can_be_reused(db_session, valid_api_key):
    """软删除必须释放 slug，否则同名空间永远建不回来（目录其实已移到 .deleted/）。

    早期实现只置 `status=0` 不改 slug，同名重建会一直 409「目录名已被占用」。
    """
    slug = f"{SLUG_PREFIX}reuse-{uuid.uuid4().hex[:6]}"
    # 先自己建目录 + 落行，保证 slug 由本用例控制（create 接口会自动派生 slug）
    os.makedirs(os.path.join(get_team_root(), slug), exist_ok=True)
    payload = {"name": "重新使用", "slug": slug}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"X-API-Key": valid_api_key}
            created = await client.post(
                "/api/v1/chat/fs/team-spaces", json=payload, headers=headers
            )
            assert created.status_code == 200, created.text
            space = _remember(created.json()["data"])
            assert space["slug"] == slug

            deleted = await client.delete(
                f"/api/v1/chat/fs/team-spaces/{space['id']}", headers=headers
            )
            assert deleted.status_code == 200, deleted.text
            # 对外仍报原始 slug（内部已加 `~d<epoch>` 释放后缀）
            assert deleted.json()["data"]["slug"] == slug

            again = await client.post(
                "/api/v1/chat/fs/team-spaces", json=payload, headers=headers
            )
            assert again.status_code == 200, again.text
            rebuilt = _remember(again.json()["data"])
            assert rebuilt["slug"] == slug
            assert rebuilt["id"] != space["id"]
    finally:
        # 目录由本用例自己建，收尾时点对点清掉（软删除可能已把它移进 .deleted/）
        shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


async def test_list_reports_members_and_usage(db_session, valid_api_key):
    """§8：空间列表要能回答「几个人在用、占了多少盘」。"""
    slug = f"{SLUG_PREFIX}stats-{uuid.uuid4().hex[:6]}"
    space_dir = os.path.join(get_team_root(), slug)
    os.makedirs(space_dir, exist_ok=True)
    with open(os.path.join(space_dir, "a.txt"), "w", encoding="utf-8") as handle:
        handle.write("0123456789")  # 10 字节
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    user_id = int(info.get("user_id") or info.get("id"))
    other_id = user_id + 1
    space_id = f"sp-pytest-stats-{uuid.uuid4().hex[:6]}"
    try:
        db_session.add(
            FsShareSpace(id=space_id, slug=slug, name="统计空间", owner_user_id=user_id, status=1)
        )
        db_session.add(
            FsShareGrant(space_id=space_id, rel_path="docs", target_type="user",
                         target_id=other_id, permission="read")
        )
        await db_session.commit()
        await invalidate_acl_snapshot([user_id])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
            )
        assert resp.status_code == 200, resp.text
        items = {item["id"]: item for item in resp.json()["data"]["spaces"]}
        assert space_id in items, items
        item = items[space_id]
        # owner + 被授权的个人用户 = 2
        assert item["member_count"] == 2, item
        assert item["usage_bytes"] == 10, item
        assert item["file_count"] == 1, item
        # 所有者可管理；但「能否指派负责人」只有平台管理员为真
        assert item["can_manage"] is True, item
        assert item["can_assign_owner"] is False, item
        # 负责人展示名：界面要显示人名而不是 id
        assert item["owner_user_name"], item
    finally:
        shutil.rmtree(space_dir, ignore_errors=True)


async def test_admin_gets_can_manage_on_foreign_space(db_session, admin_api_key, valid_api_key):
    """平台管理员在别人的空间也要拿到 can_manage：否则「找管理员救」在界面上是断的。"""
    slug = f"{SLUG_PREFIX}admin-can-{uuid.uuid4().hex[:6]}"
    os.makedirs(os.path.join(get_team_root(), slug), exist_ok=True)
    space_id = f"sp-pytest-admincan-{uuid.uuid4().hex[:6]}"
    try:
        db_session.add(
            FsShareSpace(id=space_id, slug=slug, name="别人的空间",
                         owner_user_id=FOREIGN_OWNER_ID, status=1)
        )
        await db_session.commit()
        admin_info = await AuthService.verify_api_key(admin_api_key, db_session)
        admin_id = int(admin_info.get("user_id") or admin_info.get("id"))
        await invalidate_acl_snapshot([admin_id])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": admin_api_key}
            )
        assert resp.status_code == 200, resp.text
        items = {item["id"]: item for item in resp.json()["data"]["spaces"]}
        item = items[space_id]
        assert item["is_owner"] is False, item
        assert item["can_manage"] is True, item
        # 管理员才拿得到「变更负责人」的能力
        assert item["can_assign_owner"] is True, item
    finally:
        shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


async def test_admin_can_assign_new_owner_to_orphaned_space(
    db_session, admin_api_key, valid_api_key
):
    """所有者被删后空间变「无主」，管理员必须能在界面上指派新负责人。

    `detach_user_from_fs_shares()` 把 owner 置 0（不停用、不删数据）。没有这条指派
    能力，无主空间就只能改库救——管理员「能看不能管」，兜底等于不存在。
    """
    slug = f"{SLUG_PREFIX}assign-{uuid.uuid4().hex[:6]}"
    os.makedirs(os.path.join(get_team_root(), slug), exist_ok=True)
    space_id = f"sp-pytest-assign-{uuid.uuid4().hex[:6]}"
    try:
        db_session.add(
            FsShareSpace(id=space_id, slug=slug, name="无主空间", owner_user_id=0, status=1)
        )
        await db_session.commit()
        admin_info = await AuthService.verify_api_key(admin_api_key, db_session)
        admin_id = int(admin_info.get("user_id") or admin_info.get("id"))
        user_info = await AuthService.verify_api_key(valid_api_key, db_session)
        new_owner_id = int(user_info.get("user_id") or user_info.get("id"))
        await invalidate_acl_snapshot([admin_id, new_owner_id])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.patch(
                f"/api/v1/chat/fs/team-spaces/{space_id}",
                json={"owner_user_id": new_owner_id},
                headers={"X-API-Key": admin_api_key},
            )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["owner_user_id"] == new_owner_id
        assert data["is_owner"] is False, "执行人是管理员，不是新所有者"
        assert data["can_manage"] is True

        # 新所有者拿到所有者特权：快照里 owner=True
        await invalidate_acl_snapshot([new_owner_id])
        from app.services.fs_share_access import build_acl_snapshot

        snapshot = await build_acl_snapshot(db_session, user_info)
        entry = (snapshot.get("spaces") or {}).get(space_id) or {}
        assert entry.get("owner") is True, entry
    finally:
        shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


async def test_non_admin_cannot_reassign_owner(db_session, valid_api_key):
    """普通所有者不能顺手把空间转给别人（那是越权授予内容权限的入口）。"""
    slug = f"{SLUG_PREFIX}noassign-{uuid.uuid4().hex[:6]}"
    os.makedirs(os.path.join(get_team_root(), slug), exist_ok=True)
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    owner_id = int(info.get("user_id") or info.get("id"))
    space_id = f"sp-pytest-noassign-{uuid.uuid4().hex[:6]}"
    try:
        db_session.add(
            FsShareSpace(id=space_id, slug=slug, name="不可转授", owner_user_id=owner_id, status=1)
        )
        await db_session.commit()
        await invalidate_acl_snapshot([owner_id])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.patch(
                f"/api/v1/chat/fs/team-spaces/{space_id}",
                json={"owner_user_id": owner_id + 1},
                headers={"X-API-Key": valid_api_key},
            )
        assert resp.status_code == 403, resp.text
        assert "平台管理员" in resp.json()["detail"]
    finally:
        shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


async def test_admin_sees_disabled_space_so_it_can_be_reenabled(
    db_session, admin_api_key, valid_api_key
):
    """停用（status=0）后成员视图里彻底消失——管理员必须还能看到并重新启用。

    没有这条兜底，一次 `PATCH status=0` 就让空间「人间蒸发」：快照只取启用中的空间，
    普通用户的列表里没有它，管理员列表原来也按 `status=1` 过滤，界面上再不出现，
    只能改库恢复（与软删除把目录留在 `.deleted/` 同一条理由）。
    """
    slug = "pytest-team-disabled-visible"
    disabled = FsShareSpace(
        id=str(uuid.uuid4()),
        slug=slug,
        name="已停用空间",
        owner_user_id=FOREIGN_OWNER_ID,
        status=0,
    )
    db_session.add(disabled)
    await db_session.commit()
    disabled_id = str(disabled.id)
    _created_ids.append(disabled_id)
    _created_slugs.append(slug)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        as_admin = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": admin_api_key}
        )
        as_user = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
        )

    assert as_admin.status_code == 200, as_admin.text
    admin_items = {item["id"]: item for item in as_admin.json()["data"]["spaces"]}
    assert disabled_id in admin_items, "管理员必须能看到已停用空间，否则无从恢复"
    assert admin_items[disabled_id]["status"] == 0
    assert admin_items[disabled_id]["can_manage"] is True

    # 普通用户（含所有者之外的任何人）看不到停用空间
    assert as_user.status_code == 200, as_user.text
    assert disabled_id not in {item["id"] for item in as_user.json()["data"]["spaces"]}


async def test_owner_still_sees_own_disabled_space(db_session, valid_api_key):
    """所有者点「停用」后必须还能在列表里看到它，否则连自己都没法启用回来。

    停用后快照里没有这个空间（`build_acl_snapshot` 只取启用空间），如果列表也按
    `status=1` 过滤，所有者会立刻失去左栏 / 胶囊 / 移动端面板里的全部入口——
    而「停用」正是他自己刚做的操作，恢复入口不该比操作入口更难找。
    """
    uid = await _user_id_for_key(db_session, valid_api_key) if "_user_id_for_key" in globals() else None
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    uid = int(info.get("user_id") or info.get("id"))
    slug = "pytest-team-owner-disabled"
    space = FsShareSpace(
        id=str(uuid.uuid4()), slug=slug, name="我的停用空间",
        owner_user_id=uid, status=0,
    )
    db_session.add(space)
    await db_session.commit()
    _created_ids.append(str(space.id))
    _created_slugs.append(slug)
    await invalidate_acl_snapshot([uid])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
        )

    assert resp.status_code == 200, resp.text
    item = {it["id"]: it for it in resp.json()["data"]["spaces"]}[str(space.id)]
    assert item["status"] == 0
    # 内容不可访问：不能报 read/write，否则界面显示可写、点进去 403
    assert item["my_permission"] is None, item
    # 但管理入口要在（能改回启用）
    assert item["can_manage"] is True, item
    assert item["is_owner"] is True, item


# --------------------------------------------------------------------------- #
# 软删墓碑：管理员能拿到可行动提示，并在目录移回后恢复
# --------------------------------------------------------------------------- #


async def test_admin_restores_soft_deleted_space_after_directory_is_moved_back(
    db_session, admin_api_key
):
    """软删空间的墓碑对管理员不再一律 404：先给可行动提示，目录移回后能真正恢复。

    过去墓碑行对**所有人**都按「空间不存在」处理，运维只能凭 slug 进机器翻
    `.deleted/`；现在管理员 PATCH status=1 会得到「请把目录移回 <绝对路径>」的 400，
    把目录移回后再 PATCH 即可恢复（目录名与 slug 一起回到原值）。
    """
    slug = f"{SLUG_PREFIX}restore-{uuid.uuid4().hex[:6]}"
    headers = {"X-API-Key": admin_api_key}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "可恢复空间", "slug": slug},
                headers=headers,
            )
            assert created.status_code == 200, created.text
            space = _remember(created.json()["data"])

            assert (
                await client.delete(f"/api/v1/chat/fs/team-spaces/{space['id']}", headers=headers)
            ).status_code == 200

            # 目录还在 `.deleted/`：给可行动提示（400 + 目标绝对路径），而不是「不存在」
            first = await client.patch(
                f"/api/v1/chat/fs/team-spaces/{space['id']}",
                json={"status": 1},
                headers=headers,
            )
            assert first.status_code == 400, first.text
            detail = first.json()["detail"]
            # 提示里必须给出相对路径 `data/team/<slug>`，不得暴露宿主机绝对路径
            assert f"移回 data/team/{slug}" in detail
            assert get_team_root() not in detail

            # 模拟运维按提示把目录移回原 slug 路径
            expected_dir = os.path.join(get_team_root(), slug)
            moved_back = _deleted_entries(slug)
            assert moved_back, "软删除后 `.deleted/` 下应有该空间的目录"
            os.rename(moved_back[0], expected_dir)

            restored = await client.patch(
                f"/api/v1/chat/fs/team-spaces/{space['id']}",
                json={"status": 1},
                headers=headers,
            )
            assert restored.status_code == 200, restored.text
            assert restored.json()["data"]["slug"] == slug, "恢复后 slug 必须回到原值"
            assert restored.json()["data"]["status"] == 1

            listed = await client.get("/api/v1/chat/fs/team-spaces", headers=headers)
            assert space["id"] in {item["id"] for item in listed.json()["data"]["spaces"]}
    finally:
        # 兜底：无论断言是否失败，都别把空间/目录留在开发库与 data/team 下
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            try:
                await client.delete(f"/api/v1/chat/fs/team-spaces/{space['id']}", headers=headers)
            except Exception:
                pass


async def test_full_slug_from_deleted_dir_matches_epoch_and_avoids_prefix_collision(
    tmp_path, monkeypatch
):
    """墓碑恢复还原 slug：精确匹配 epoch，短 slug 不串成 foo-bar，34 字符截断能还原完整 slug。"""
    from app.api.v1.endpoints import fs_team

    team_root = tmp_path / "team"
    deleted = team_root / ".deleted"
    deleted.mkdir(parents=True)
    # 场景 1：存在 foo-bar-1730000000 和 foo-1730000000，短 slug `foo` 绝不能串成 `foo-bar`
    (deleted / "foo-bar-1730000000").mkdir()
    (deleted / "foo-1730000000").mkdir()
    # 场景 2：超长 slug（>34 字符）截断后的墓碑，需还原完整 slug 并剥离 -epoch-2
    long_slug = "a" * 34 + "-extra-part"
    (deleted / f"{long_slug}-1730000001-2").mkdir()

    monkeypatch.setattr(fs_team, "get_team_root", lambda: str(team_root))

    assert (
        fs_team._full_slug_from_deleted_dir("foo", tombstone_slug="foo~d1730000000a1b2c3")
        == "foo"
    )
    assert (
        fs_team._full_slug_from_deleted_dir(
            "a" * 34, tombstone_slug=f"{'a' * 34}~d1730000001deadbe"
        )
        == long_slug
    )


async def test_update_space_validates_before_renaming_tombstone_dir(
    db_session, admin_api_key
):
    """恢复墓碑时若 body 校验失败（如空白名），不得提前把磁盘目录改名造成磁盘与 DB 错位。"""
    slug = f"{SLUG_PREFIX}val-pre-{uuid.uuid4().hex[:6]}"
    headers = {"X-API-Key": admin_api_key}
    tombstone_dir = None
    target_dir = os.path.join(get_team_root(), slug)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "校验前置空间", "slug": slug},
                headers=headers,
            )
            assert created.status_code == 200, created.text
            space = _remember(created.json()["data"])

            assert (
                await client.delete(f"/api/v1/chat/fs/team-spaces/{space['id']}", headers=headers)
            ).status_code == 200

            await db_session.rollback()
            tombstone_slug = (
                await db_session.execute(
                    select(FsShareSpace.slug).where(FsShareSpace.id == space["id"])
                )
            ).scalar_one()
            tombstone_dir = os.path.join(get_team_root(), tombstone_slug)
            moved = _deleted_entries(slug)
            assert moved
            os.rename(moved[0], tombstone_dir)

            # 传空白名：必须在 os.rename(tombstone_dir, target_dir) 之前被 400 拦下
            bad = await client.patch(
                f"/api/v1/chat/fs/team-spaces/{space['id']}",
                json={"status": 1, "name": "   "},
                headers=headers,
            )
            assert bad.status_code == 400, bad.text
            assert os.path.isdir(tombstone_dir), "校验失败时墓碑目录不得被提前改名"
            assert not os.path.exists(target_dir)
    finally:
        for d in (tombstone_dir, target_dir):
            if d and os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)


async def test_space_member_counts_excludes_disabled_owner_and_direct_users(db_session):
    """_space_member_counts 必须排除已停用的 owner_user_id 和直授停用 user。"""
    from app.api.v1.endpoints.fs_team import _space_member_counts
    from app.models.user import USER_STATUS_DISABLED, USER_STATUS_ENABLED, User
    from app.utils.encryption import get_api_key_manager

    manager = get_api_key_manager()
    owner_name = f"pytest-team-dis-owner-{uuid.uuid4().hex[:6]}"
    active_name = f"pytest-team-act-mem-{uuid.uuid4().hex[:6]}"
    disabled_name = f"pytest-team-dis-mem-{uuid.uuid4().hex[:6]}"
    created_uids: list[int] = []
    sp_id = str(uuid.uuid4())
    try:
        u_owner = User(
            user_name=owner_name,
            real_name="停用所有者",
            role="user",
            status=USER_STATUS_DISABLED,
            api_key_hash=manager.hash_api_key(f"k-{uuid.uuid4().hex}"),
        )
        u_active = User(
            user_name=active_name,
            real_name="启用成员",
            role="user",
            status=USER_STATUS_ENABLED,
            api_key_hash=manager.hash_api_key(f"k-{uuid.uuid4().hex}"),
        )
        u_disabled = User(
            user_name=disabled_name,
            real_name="停用成员",
            role="user",
            status=USER_STATUS_DISABLED,
            api_key_hash=manager.hash_api_key(f"k-{uuid.uuid4().hex}"),
        )
        db_session.add_all([u_owner, u_active, u_disabled])
        await db_session.commit()
        for u in (u_owner, u_active, u_disabled):
            await db_session.refresh(u)
            created_uids.append(int(u.id))

        space = FsShareSpace(
            id=sp_id,
            slug=f"{SLUG_PREFIX}cnt-{uuid.uuid4().hex[:6]}",
            name="统计空间",
            owner_user_id=int(u_owner.id),
            status=SPACE_STATUS_ENABLED,
        )
        _created_ids.append(sp_id)
        db_session.add(space)
        db_session.add_all(
            [
                FsShareGrant(
                    space_id=sp_id,
                    rel_path="",
                    target_type="user",
                    target_id=int(u_active.id),
                    permission="read",
                ),
                FsShareGrant(
                    space_id=sp_id,
                    rel_path="",
                    target_type="user",
                    target_id=int(u_disabled.id),
                    permission="read",
                ),
            ]
        )
        await db_session.commit()

        counts = await _space_member_counts(db_session, [space])
        assert counts[sp_id] == 1, "停用 owner 与停用直授成员不得计入有效成员数"
    finally:
        await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == sp_id))
        await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == sp_id))
        if created_uids:
            await db_session.execute(delete(User).where(User.id.in_(created_uids)))
        await db_session.commit()
