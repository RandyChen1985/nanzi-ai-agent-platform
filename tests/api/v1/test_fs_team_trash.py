"""团队空间回收站：删除落进**空间自己的** `.trash`，只有所有者 / 管理员能看、能还原。

老行为是「谁删就进谁的私有回收站」：团队文件会从所有人视野里消失（等于删除），
只有删它的人能在自己回收站里还原——跨用户可见性错乱。本文件钉住修复后的三条不变量：

- 团队条目删除后落在 `<data>/team/<slug>/.trash`，不进个人回收站；
- 空间根列表只对所有者 / 平台管理员追加 `.trash`（点号过滤会挡掉它）；
- 还原 / 清空团队回收站只放给所有者与平台管理员，普通成员 403。

`db_session` 连的是真实开发库、目录落在真实 `data/team`（见 conftest 护栏），所以本文件：
- 所有行收敛到 `pytest-team-trash-*` 命名空间，清理一律带 WHERE；
- 目录只清理本文件亲手建的精确路径（先删文件再 `rmdir` 空目录，不递归、不按前缀扫）；
- 造完数据主动 `invalidate_acl_snapshot`，否则读到的是上一个用例残留的 60s 快照。
"""
import os
import time

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.services.auth_service import AuthService
from app.services.fs_share_access import invalidate_acl_snapshot
from app.utils.fs_access import get_team_root, get_user_private_workspace_root

pytestmark = pytest.mark.asyncio

# 命名空间：行与目录都带这个前缀，绝不碰真实空间数据。
SPACE_ID_OWNER = "sp-pytest-team-trash-own"
SLUG_OWNER = "pytest-team-trash-own"
SPACE_ID_MEMBER = "sp-pytest-team-trash-mem"
SLUG_MEMBER = "pytest-team-trash-mem"
TEST_SPACE_IDS = (SPACE_ID_OWNER, SPACE_ID_MEMBER)
TEST_SLUGS = (SLUG_OWNER, SLUG_MEMBER)

# 成员用例的空间所有者刻意写成不存在的用户：把「所有者」与「平台管理员」两条特权路径分开验证。
FOREIGN_OWNER_ID = 999

TRASH = ".trash"
DIR_NAME = "2026预算"
FILE_NAME = "Q4.txt"


def _space_dir(slug: str) -> str:
    return os.path.join(get_team_root(), slug)


def _trash_dir(slug: str) -> str:
    return os.path.join(_space_dir(slug), TRASH)


def _data_dir(slug: str) -> str:
    return os.path.join(_space_dir(slug), DIR_NAME)


def _victim(slug: str) -> str:
    return os.path.join(_data_dir(slug), FILE_NAME)


async def _user_id_for_key(db_session, api_key) -> int:
    info = await AuthService.verify_api_key(api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user / test_admin 需要存在于开发库，由 conftest.seed_data 维护）"
    # 认证层下发的字典用 `user_id`；老的 `id` 别名只在部分调用点存在。
    raw = info.get("user_id") or info.get("id")
    return int(raw)


async def _purge_rows(db_session) -> None:
    """清掉本文件造的行（前置 + 收尾各一次），重复跑不会撞主键/唯一键。"""
    await db_session.execute(
        delete(FsShareGrant).where(FsShareGrant.space_id.in_(list(TEST_SPACE_IDS)))
    )
    await db_session.execute(
        delete(FsShareSpace).where(FsShareSpace.id.in_(list(TEST_SPACE_IDS)))
    )
    await db_session.commit()


def _purge_dirs() -> None:
    """只清本文件命名空间下亲手建的精确路径：先删文件，再 `rmdir` 空目录。

    不递归、不按前缀扫：`.trash` 里只会出现本文件删进去的那个条目（外加元数据文件），
    非空/不存在都静默跳过，绝不碰别的空间。
    """
    for slug in TEST_SLUGS:
        trash = _trash_dir(slug)
        if os.path.dirname(trash) != _space_dir(slug):
            continue
        if os.path.isdir(trash):
            for name in os.listdir(trash):
                entry = os.path.join(trash, name)
                if os.path.dirname(entry) != trash:
                    continue
                try:
                    if os.path.isdir(entry) and not os.path.islink(entry):
                        os.rmdir(entry)
                    else:
                        os.remove(entry)
                except OSError:
                    pass
            try:
                os.rmdir(trash)
            except OSError:
                pass
        victim = _victim(slug)
        if os.path.dirname(victim) == _data_dir(slug):
            try:
                os.remove(victim)
            except OSError:
                pass
        for directory in (_data_dir(slug), _space_dir(slug)):
            try:
                os.rmdir(directory)
            except OSError:
                pass


@pytest.fixture(autouse=True)
async def _clean_team_trash(db_session, valid_api_key, admin_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    admin_id = await _user_id_for_key(db_session, admin_api_key)
    await _purge_rows(db_session)
    await invalidate_acl_snapshot([user_id, admin_id, FOREIGN_OWNER_ID])
    yield
    await _purge_rows(db_session)
    await invalidate_acl_snapshot([user_id, admin_id, FOREIGN_OWNER_ID])
    _purge_dirs()


async def _seed(
    db_session,
    *,
    space_id: str,
    slug: str,
    owner_user_id: int,
    member_user_id: int | None = None,
) -> None:
    """造一个空间 + 空间根下的一个文件；`member_user_id` 有值时给该成员整空间写权限。"""
    os.makedirs(_data_dir(slug), exist_ok=True)
    open(_victim(slug), "w").close()
    db_session.add(
        FsShareSpace(id=space_id, slug=slug, name="团队回收站", owner_user_id=owner_user_id, status=1)
    )
    if member_user_id is not None:
        db_session.add(
            FsShareGrant(space_id=space_id, rel_path="", target_type="user",
                         target_id=member_user_id, permission="write")
        )
    await db_session.commit()
    # 快照有 60s Redis 缓存：造完数据必须主动失效，否则读到的是空快照（团队路径直接 403）。
    await invalidate_acl_snapshot([owner_user_id, member_user_id])


async def test_delete_team_file_goes_to_space_trash(db_session, valid_api_key):
    """删团队文件 → 落空间自己的 `.trash`，不进删它的人的个人回收站。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, space_id=SPACE_ID_OWNER, slug=SLUG_OWNER, owner_user_id=user_id)
    victim = _victim(SLUG_OWNER)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": victim},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    trashed_path = resp.json()["data"]["trashed_path"]
    assert os.path.dirname(os.path.normpath(trashed_path)) == os.path.normpath(_trash_dir(SLUG_OWNER)), trashed_path
    assert os.path.isfile(trashed_path)
    assert FILE_NAME in os.path.basename(trashed_path)
    assert not os.path.exists(victim)

    # 个人回收站里不能出现这个条目：这正是老的跨用户可见性错乱。
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    private_root = get_user_private_workspace_root(info)
    if private_root:
        personal_trash = os.path.join(private_root, TRASH)
        assert not os.path.exists(os.path.join(personal_trash, os.path.basename(trashed_path)))


async def test_space_root_lists_trash_only_for_owner(db_session, valid_api_key):
    """空间根列表：所有者看得到 `.trash`，普通成员看不到（点号过滤之外还得显式追加）。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, space_id=SPACE_ID_OWNER, slug=SLUG_OWNER, owner_user_id=user_id)
    await _seed(
        db_session,
        space_id=SPACE_ID_MEMBER,
        slug=SLUG_MEMBER,
        owner_user_id=FOREIGN_OWNER_ID,
        member_user_id=user_id,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        owner_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": _space_dir(SLUG_OWNER)},
            headers={"X-API-Key": valid_api_key},
        )
        assert owner_resp.status_code == 200, owner_resp.text
        owner_items = {item["name"]: item for item in owner_resp.json()["data"]["items"]}
        assert TRASH in owner_items
        assert owner_items[TRASH]["is_dir"] is True
        assert owner_items[TRASH]["path"] == _trash_dir(SLUG_OWNER)
        assert owner_items[TRASH]["my_permission"] == "write"

        member_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": _space_dir(SLUG_MEMBER)},
            headers={"X-API-Key": valid_api_key},
        )
        assert member_resp.status_code == 200, member_resp.text
        member_names = {item["name"] for item in member_resp.json()["data"]["items"]}
        assert TRASH not in member_names

    # 成员浏览不该顺手把空间回收站建出来。
    assert not os.path.exists(_trash_dir(SLUG_MEMBER))


async def test_member_cannot_restore_or_empty_team_trash(db_session, valid_api_key):
    """普通成员（有整空间写权限）也不能还原 / 彻底删除 / 清空团队回收站。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(
        db_session,
        space_id=SPACE_ID_MEMBER,
        slug=SLUG_MEMBER,
        owner_user_id=FOREIGN_OWNER_ID,
        member_user_id=user_id,
    )
    trash = _trash_dir(SLUG_MEMBER)
    os.makedirs(trash, mode=0o770, exist_ok=True)
    entry = os.path.join(trash, f"{int(time.time())}_deadbeef_{FILE_NAME}")
    with open(entry, "w") as handle:
        handle.write("x")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        restore = await client.post(
            "/api/v1/chat/fs/restore-entry",
            json={"path": entry},
            headers={"X-API-Key": valid_api_key},
        )
        assert restore.status_code == 403, restore.text
        purge = await client.post(
            "/api/v1/chat/fs/purge-entry",
            json={"path": entry},
            headers={"X-API-Key": valid_api_key},
        )
        assert purge.status_code == 403, purge.text
        empty = await client.post(
            "/api/v1/chat/fs/empty-trash",
            params={"path": trash},
            headers={"X-API-Key": valid_api_key},
        )
        assert empty.status_code == 403, empty.text

    # 403 必须是「什么都没动」，不能先删后报错。
    assert os.path.isfile(entry)


async def test_owner_can_restore_and_empty_team_trash(db_session, valid_api_key):
    """所有者能还原到原目录、能清空空间回收站；回收站目录本身不是普通条目。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, space_id=SPACE_ID_OWNER, slug=SLUG_OWNER, owner_user_id=user_id)
    victim = _victim(SLUG_OWNER)
    trash = _trash_dir(SLUG_OWNER)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": victim},
            headers={"X-API-Key": valid_api_key},
        )
        assert first.status_code == 200, first.text
        trashed_path = first.json()["data"]["trashed_path"]

        restore = await client.post(
            "/api/v1/chat/fs/restore-entry",
            json={"path": trashed_path},
            headers={"X-API-Key": valid_api_key},
        )
        assert restore.status_code == 200, restore.text
        restored = restore.json()["data"]
        assert restored["restored_to_original_dir"] is True
        assert os.path.realpath(restored["path"]) == os.path.realpath(victim)
        assert os.path.isfile(victim)

        second = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": victim},
            headers={"X-API-Key": valid_api_key},
        )
        assert second.status_code == 200, second.text
        assert os.path.isfile(second.json()["data"]["trashed_path"])

        empty = await client.post(
            "/api/v1/chat/fs/empty-trash",
            params={"path": trash},
            headers={"X-API-Key": valid_api_key},
        )
        assert empty.status_code == 200, empty.text
        assert empty.json()["data"]["deleted_count"] >= 1
        assert os.path.isdir(trash)
        assert [name for name in os.listdir(trash) if not name.startswith(".")] == []

        # 回收站目录本身不可当普通条目删除：走到这里说明 `_is_any_trash_path` 覆盖了团队回收站。
        delete_trash = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": trash},
            headers={"X-API-Key": valid_api_key},
        )
        assert delete_trash.status_code == 400, delete_trash.text
        assert os.path.isdir(trash)

        # 空间根本身也不可当普通条目删除（否则会把它挪进自己的 `.trash`）。
        delete_space = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": _space_dir(SLUG_OWNER)},
            headers={"X-API-Key": valid_api_key},
        )
        assert delete_space.status_code == 400, delete_space.text
        assert os.path.isdir(_space_dir(SLUG_OWNER))


async def test_admin_sees_and_can_restore_team_trash(db_session, admin_api_key):
    """平台管理员即使不是所有者、也没有该空间的授权快照，也要能看到并还原空间回收站。"""
    await _seed(
        db_session,
        space_id=SPACE_ID_MEMBER,
        slug=SLUG_MEMBER,
        owner_user_id=FOREIGN_OWNER_ID,
    )
    victim = _victim(SLUG_MEMBER)
    trash = _trash_dir(SLUG_MEMBER)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        listing = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": _space_dir(SLUG_MEMBER)},
            headers={"X-API-Key": admin_api_key},
        )
        assert listing.status_code == 200, listing.text
        assert TRASH in {item["name"] for item in listing.json()["data"]["items"]}

        deleted = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": victim},
            headers={"X-API-Key": admin_api_key},
        )
        assert deleted.status_code == 200, deleted.text
        trashed_path = deleted.json()["data"]["trashed_path"]
        # 管理员删团队文件也必须落空间回收站，而不是自己的个人回收站。
        assert os.path.dirname(os.path.normpath(trashed_path)) == os.path.normpath(trash)

        admin_info = await AuthService.verify_api_key(admin_api_key, db_session)
        admin_private = get_user_private_workspace_root(admin_info)
        if admin_private:
            assert not os.path.exists(
                os.path.join(admin_private, TRASH, os.path.basename(trashed_path))
            )

        restore = await client.post(
            "/api/v1/chat/fs/restore-entry",
            json={"path": trashed_path},
            headers={"X-API-Key": admin_api_key},
        )
        assert restore.status_code == 200, restore.text
        assert os.path.realpath(restore.json()["data"]["path"]) == os.path.realpath(victim)


async def test_member_cannot_open_trash_by_direct_path(db_session, valid_api_key):
    """成员（即使根上有 write）直接拼 `.trash` 路径也必须 403。

    规格 §7 写的是「仅 owner/admin 可见可还原」：列表里不追加 `.trash` 只是不展示，
    成员只要手拼一次路径就能列出、预览别人删掉的文件——判定层必须自己收口。
    """
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(
        db_session,
        space_id=SPACE_ID_MEMBER,
        slug=SLUG_MEMBER,
        owner_user_id=FOREIGN_OWNER_ID,
        member_user_id=user_id,
    )
    victim = _victim(SLUG_MEMBER)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        deleted = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": victim},
            headers={"X-API-Key": valid_api_key},
        )
        assert deleted.status_code == 200, deleted.text
        trashed_path = deleted.json()["data"]["trashed_path"]

        listing = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": _trash_dir(SLUG_MEMBER)},
            headers={"X-API-Key": valid_api_key},
        )
        assert listing.status_code == 403, listing.text

        preview = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": trashed_path},
            headers={"X-API-Key": valid_api_key},
        )
        assert preview.status_code == 403, preview.text
