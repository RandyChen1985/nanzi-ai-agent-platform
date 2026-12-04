"""团队空间列表的 `my_permission` 标记 + `scope=team` 目录内搜索。

`db_session` 连的是真实开发库、目录落在真实 `data/team`（见 conftest 护栏），所以本文件：
- 所有行收敛到 `pytest-team-*` 命名空间，清理一律带 WHERE；
- 目录只 `rmdir` 空目录，且只清理本文件亲手建的那几个路径（不递归、不按前缀扫）；
- 造完数据主动 `invalidate_acl_snapshot`，否则读到的是上一个用例残留的 60s 快照。
"""
import os
import shutil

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
SPACE_ID = "sp-team-perm"
SLUG = "pytest-team-perm"
WRITE_DIR = "2026预算"
READ_DIR = "归档"
FILE_NAME = "Q4预算汇总.txt"


def _target_dir() -> str:
    return os.path.join(get_team_root(), SLUG, WRITE_DIR)


def _readonly_dir() -> str:
    return os.path.join(get_team_root(), SLUG, WRITE_DIR, READ_DIR)


def _file_path() -> str:
    return os.path.join(_target_dir(), FILE_NAME)


async def _user_id_for_key(db_session, api_key) -> int:
    info = await AuthService.verify_api_key(api_key, db_session)
    assert info, "测试 API Key 未通过校验（test_user 需要存在于开发库，由 conftest.seed_data 维护）"
    # 认证层下发的字典用 `user_id`；老的 `id` 别名只在部分调用点存在。
    raw = info.get("user_id") or info.get("id")
    return int(raw)


async def _purge(db_session) -> None:
    """清掉本文件造的行（前置 + 收尾各一次），重复跑不会撞主键/唯一键。"""
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id == SPACE_ID))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id == SPACE_ID))
    await db_session.commit()


def _purge_dirs() -> None:
    """清理本文件亲手建的目录。

    先删本文件亲手写的**那一个**文件（精确路径，不匹配、不递归），再 `rmdir` 空目录；
    非空或不存在都静默跳过。绝不按前缀扫目录，也不会碰到别的空间。
    """
    file_path = _file_path()
    # 护栏：只可能删自己命名空间下的那个文件。
    assert os.path.dirname(os.path.dirname(file_path)).startswith(get_team_root() + os.sep)
    try:
        os.remove(file_path)
    except OSError:
        pass
    for directory in (_readonly_dir(), _target_dir(), os.path.join(get_team_root(), SLUG)):
        try:
            os.rmdir(directory)
        except OSError:
            pass


@pytest.fixture(autouse=True)
async def _clean_perm_rows(db_session, valid_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _purge(db_session)
    await invalidate_acl_snapshot([user_id])
    yield
    await _purge(db_session)
    await invalidate_acl_snapshot([user_id])
    _purge_dirs()


def _seed_dirs() -> None:
    os.makedirs(_readonly_dir(), exist_ok=True)
    # 空文件即可：搜索/列表只按名字与 stat 命中，不读内容。
    open(_file_path(), "w").close()


async def _seed(db_session, user_id: int) -> str:
    _seed_dirs()
    # 所有者刻意写成不存在的用户：本用例只验证「授权」这条路径，不接受所有者特权放行。
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name="权限标记", owner_user_id=999, status=1)
    )
    db_session.add(
        FsShareGrant(space_id=SPACE_ID, rel_path=WRITE_DIR, target_type="user",
                     target_id=user_id, permission="write")
    )
    # 更深一层收窄成只读：验证 my_permission 走的是「最深前缀说了算」。
    db_session.add(
        FsShareGrant(space_id=SPACE_ID, rel_path=f"{WRITE_DIR}/{READ_DIR}",
                     target_type="user", target_id=user_id, permission="read")
    )
    await db_session.commit()
    # 快照有 60s Redis 缓存：造完数据必须主动失效，否则读到的是空快照（团队路径直接 403）。
    await invalidate_acl_snapshot([user_id])
    return _target_dir()


async def test_list_marks_my_permission(db_session, valid_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    target = await _seed(db_session, user_id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": target},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text

    items = {item["name"]: item for item in resp.json()["data"]["items"]}
    # 授予 write 的目录里的文件：标记 write、且不是只读项。
    assert items[FILE_NAME]["my_permission"] == "write"
    assert items[FILE_NAME]["readonly"] is False
    # 更深一层只授予 read：标记 read、只读。
    assert items[READ_DIR]["my_permission"] == "read"
    assert items[READ_DIR]["readonly"] is True


async def test_search_scope_team(db_session, valid_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    target = await _seed(db_session, user_id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "Q4", "path": target, "scope": "team"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text

    data = resp.json()["data"]
    hits = [item for item in data["items"] if FILE_NAME in item["name"]]
    assert hits, data
    # 搜索命中项与列表项同口径：缺 my_permission 时前端搜索视图会丢徽标与权限门控
    assert hits[0]["my_permission"] == "write"
    # scope=team 只在该目录下搜，不会跑到团队根或别的空间去。
    assert os.path.realpath(data["search_root"]) == os.path.realpath(target)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. 不传 path：团队范围搜索必须指定具体空间目录。
        no_path = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "Q4", "scope": "team"},
            headers={"X-API-Key": valid_api_key},
        )
        assert no_path.status_code == 400, no_path.text

        # 2. path 是本人有权访问、但不在团队空间内：同样拒绝，不能借 team 绕过范围限制。
        info = await AuthService.verify_api_key(valid_api_key, db_session)
        private_root = get_user_private_workspace_root(info)
        assert private_root, "测试账号应有私有工作区根"
        outside = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "Q4", "path": private_root, "scope": "team"},
            headers={"X-API-Key": valid_api_key},
        )
        assert outside.status_code == 400, outside.text


async def test_hand_edited_path_to_ungranted_space_is_403(db_session, valid_api_key):
    """直接把 URL 里的 path 改成别的空间目录：必须是 403，不能靠"列不出所以看不到"。

    这是「URL 里带绝对路径」这个设计的安全底线——路径只是**请求参数**，权限永远由
    服务端按 `fs_acl` 快照逐请求重算，改参数拿不到任何额外权限。
    """
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, user_id)
    # 再建一个「存在、但没授权给当前用户」的空间目录
    other_slug = "pytest-team-perm-other"
    other_dir = os.path.join(get_team_root(), other_slug, "机密")
    os.makedirs(other_dir, exist_ok=True)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": other_dir},
                headers={"X-API-Key": valid_api_key},
            )
        assert resp.status_code == 403, resp.text
        # 也不能通过搜索绕过
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            search = await client.get(
                "/api/v1/chat/fs/search",
                params={"q": "a", "path": other_dir, "scope": "team"},
                headers={"X-API-Key": valid_api_key},
            )
        assert search.status_code == 403, search.text
    finally:
        try:
            os.rmdir(other_dir)
            os.rmdir(os.path.dirname(other_dir))
        except OSError:
            pass


async def test_moving_team_file_out_of_space_is_403(db_session, valid_api_key):
    """团队文件不能被「移出」到私有工作区。

    move 是搬走不是复制：有写权限的成员把共享文件移进自己目录后，其他成员就再也看不到它了。
    移出必须走「复制到我的目录」，由用户自己决定留不留原件。
    """
    user_id = await _user_id_for_key(db_session, valid_api_key)
    target = await _seed(db_session, user_id)
    victim = _file_path()
    assert os.path.exists(victim)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        mine = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "user_root"},
            headers={"X-API-Key": valid_api_key},
        )
        private_root = mine.json()["data"]["user_workspace_root"]
        resp = await client.post(
            "/api/v1/chat/fs/move-entry",
            json={"path": victim, "target_dir": private_root},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 403, resp.text
    # 原文件必须还在，不能被"先移再拒"弄丢
    assert os.path.exists(victim)


# --------------------------------------------------------------------------- #
# I2：只授权子目录的成员必须能进空间根（目录级授权主流程）
# --------------------------------------------------------------------------- #

SUBDIR_SPACE_ID = "pytest-team-subdir-space"
SUBDIR_SLUG = "pytest-team-subdir"


def _rm(*files: str) -> None:
    for path in files:
        try:
            os.remove(path)
        except OSError:
            pass


def _rmdirs(*dirs: str) -> None:
    """只 rmdir 空目录（由深到浅的顺序由调用方给），非空或不存在都静默跳过。"""
    for directory in dirs:
        try:
            os.rmdir(directory)
        except OSError:
            pass


async def _purge_space_rows(db_session, *space_ids: str) -> None:
    await db_session.execute(delete(FsShareGrant).where(FsShareGrant.space_id.in_(space_ids)))
    await db_session.execute(delete(FsShareSpace).where(FsShareSpace.id.in_(space_ids)))
    await db_session.commit()


async def test_member_with_only_subdir_grant_can_enter_space(db_session, valid_api_key):
    """只授权 `docs` 的成员：空间根 200（只列 docs）、docs 200、兄弟目录 403。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    root = os.path.join(get_team_root(), SUBDIR_SLUG)
    docs = os.path.join(root, "docs")
    sibling = os.path.join(root, "sibling")
    file_path = os.path.join(docs, "A计划.txt")

    os.makedirs(docs, exist_ok=True)
    os.makedirs(sibling, exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as handle:
        handle.write("A计划正文")
    try:
        db_session.add(FsShareSpace(
            id=SUBDIR_SPACE_ID, slug=SUBDIR_SLUG, name="子目录授权",
            owner_user_id=999, status=1,
        ))
        db_session.add(FsShareGrant(
            space_id=SUBDIR_SPACE_ID, rel_path="docs", target_type="user",
            target_id=user_id, permission="read",
        ))
        await db_session.commit()
        await invalidate_acl_snapshot([user_id])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"X-API-Key": valid_api_key}
            root_resp = await client.get(
                "/api/v1/chat/fs/list", params={"path": root}, headers=headers
            )
            docs_resp = await client.get(
                "/api/v1/chat/fs/list", params={"path": docs}, headers=headers
            )
            sibling_resp = await client.get(
                "/api/v1/chat/fs/list", params={"path": sibling}, headers=headers
            )
            spaces_resp = await client.get(
                "/api/v1/chat/fs/team-spaces", headers=headers
            )
            content = await client.get(
                "/api/v1/chat/fs/download", params={"path": file_path}, headers=headers
            )

        # 空间根：遍历放行（否则「只读」的空间点进去就是 403）
        assert root_resp.status_code == 200, root_resp.text
        assert [item["name"] for item in root_resp.json()["data"]["items"]] == ["docs"]

        # 空间列表里的徽标：根上没权限就不下发 my_permission（前端显示「未知」），
        # 不能回落成 "read"——那会让用户以为整个空间只读。
        assert spaces_resp.status_code == 200, spaces_resp.text
        listed = {item["id"]: item for item in spaces_resp.json()["data"]["spaces"]}
        assert listed[SUBDIR_SPACE_ID]["my_permission"] is None

        # 授权目录：能列、能读，且带 read 徽标
        assert docs_resp.status_code == 200, docs_resp.text
        docs_items = {item["name"]: item for item in docs_resp.json()["data"]["items"]}
        assert docs_items["A计划.txt"]["my_permission"] == "read"
        assert docs_items["A计划.txt"]["readonly"] is True

        # 真能读正文（不只是列表里显示得出来）
        assert content.status_code == 200, content.text
        assert content.text == "A计划正文"

        # 兄弟目录：既没权限也不是祖先 → 403
        assert sibling_resp.status_code == 403, sibling_resp.text
    finally:
        await _purge_space_rows(db_session, SUBDIR_SPACE_ID)
        await invalidate_acl_snapshot([user_id])
        _rm(file_path)
        _rmdirs(docs, sibling, root)


# --------------------------------------------------------------------------- #
# I4：团队根下搜索不得泄露未授权空间名与 mtime
# --------------------------------------------------------------------------- #

SEARCH_A_ID = "pytest-team-search-a-space"
SEARCH_B_ID = "pytest-team-search-b-space"
SEARCH_A_SLUG = "pytest-team-search-a"
SEARCH_B_SLUG = "pytest-team-search-b"


async def test_search_at_team_root_hides_ungranted_space_names(db_session, valid_api_key):
    """在团队根搜索：只返回有授权的空间目录，未授权空间的名字与 mtime 不能出现。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    a_root = os.path.join(get_team_root(), SEARCH_A_SLUG)
    b_root = os.path.join(get_team_root(), SEARCH_B_SLUG)
    b_inner = os.path.join(b_root, "机密资料")
    b_file = os.path.join(b_inner, "机密.txt")

    os.makedirs(a_root, exist_ok=True)
    os.makedirs(b_inner, exist_ok=True)
    open(b_file, "w").close()
    try:
        db_session.add(FsShareSpace(
            id=SEARCH_A_ID, slug=SEARCH_A_SLUG, name="有授权空间",
            owner_user_id=999, status=1,
        ))
        db_session.add(FsShareSpace(
            id=SEARCH_B_ID, slug=SEARCH_B_SLUG, name="未授权空间",
            owner_user_id=999, status=1,
        ))
        db_session.add(FsShareGrant(
            space_id=SEARCH_A_ID, rel_path="", target_type="user",
            target_id=user_id, permission="read",
        ))
        await db_session.commit()
        await invalidate_acl_snapshot([user_id])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/chat/fs/search",
                # 关键词同时命中两个空间目录名：只有被授权的那一个能出现在结果里
                params={"q": SEARCH_A_SLUG.rsplit("-", 1)[0], "path": get_team_root()},
                headers={"X-API-Key": valid_api_key},
            )
        assert resp.status_code == 200, resp.text
        items = resp.json()["data"]["items"]
        names = [item["name"] for item in items]
        paths = [item["path"] for item in items]

        assert SEARCH_A_SLUG in names, items
        assert SEARCH_B_SLUG not in names, items
        assert "机密资料" not in names, items
        assert all(SEARCH_B_SLUG not in path for path in paths), items
    finally:
        await _purge_space_rows(db_session, SEARCH_A_ID, SEARCH_B_ID)
        await invalidate_acl_snapshot([user_id])
        _rm(b_file)
        _rmdirs(b_inner, b_root, a_root)


# --------------------------------------------------------------------------- #
# Minor 4：rename-entry 重命名空间内目录时，同步迁移该子树的授权 rel_path
# --------------------------------------------------------------------------- #

RENAME_SLUG = "pytest-team-rename-grants"


def _rm_deleted_copies(slug: str) -> None:
    """清掉软删除留下的 `.deleted/<slug>-<epoch>` 副本。

    用例在 finally 里调 DELETE（软删除），目录会被整体移到 `.deleted/`；只 rmdir
    `data/team/<slug>` 的话副本会在开发机上一直堆着。这里只动「本文件命名空间的
    精确 slug + 后缀」的直接子目录，不遍历删除其它条目。
    """
    deleted_root = os.path.join(get_team_root(), ".deleted")
    if not os.path.isdir(deleted_root):
        return
    try:
        names = os.listdir(deleted_root)
    except OSError:
        return
    for name in names:
        if not name.startswith(f"{slug}-"):
            continue
        moved = os.path.join(deleted_root, name)
        if os.path.dirname(moved) != deleted_root or not os.path.isdir(moved):
            continue
        shutil.rmtree(moved, ignore_errors=True)


async def test_rename_entry_migrates_subtree_grants(db_session, valid_api_key):
    """`旧目录` → `新目录`：授权行必须跟着搬，否则成员当场失去访问且界面看不出原因。"""
    info = await AuthService.verify_api_key(valid_api_key, db_session)
    assert info
    my_user_id = int(info.get("user_id") or info.get("id"))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-API-Key": valid_api_key}
        created = (
            await client.post(
                "/api/v1/chat/fs/team-spaces",
                json={"name": "改名迁移授权", "slug": RENAME_SLUG},
                headers=headers,
            )
        ).json()["data"]
        root = os.path.join(get_team_root(), RENAME_SLUG)
        old_dir = os.path.join(root, "旧目录")
        new_dir = os.path.join(root, "新目录")
        sub_dir = os.path.join(old_dir, "子目录")
        file_path = os.path.join(sub_dir, "a.txt")
        os.makedirs(sub_dir, exist_ok=True)
        open(file_path, "w").close()
        try:
            url = f"/api/v1/chat/fs/team-spaces/{created['id']}/grants"
            saved = await client.put(
                url,
                json={"rel_path": "旧目录/子目录",
                      "grants": [{"target_type": "user", "target_id": my_user_id,
                                  "permission": "read"}]},
                headers=headers,
            )
            assert saved.status_code == 200, saved.text

            renamed = await client.post(
                "/api/v1/chat/fs/rename-entry",
                json={"path": old_dir, "new_name": "新目录"},
                headers=headers,
            )
            assert renamed.status_code == 200, renamed.text
            assert os.path.isdir(new_dir) and not os.path.exists(old_dir)

            moved = await client.get(url, params={"rel_path": "新目录/子目录"}, headers=headers)
            assert moved.status_code == 200, moved.text
            assert [(g["target_type"], g["target_id"]) for g in moved.json()["data"]["grants"]] == [
                ("user", my_user_id)
            ]

            stale = await client.get(url, params={"rel_path": "旧目录/子目录"}, headers=headers)
            assert stale.status_code == 200, stale.text
            assert stale.json()["data"]["grants"] == []
        finally:
            await client.delete(
                f"/api/v1/chat/fs/team-spaces/{created['id']}", headers=headers
            )
            new_sub = os.path.join(new_dir, "子目录")
            _rm(os.path.join(new_sub, "a.txt"))
            await _purge_space_rows(db_session, created["id"])
            _rmdirs(new_sub, new_dir, sub_dir, old_dir, root)
            _rm_deleted_copies(RENAME_SLUG)


async def test_batch_download_space_root_excludes_ungranted_siblings(db_session, valid_api_key):
    """只授权 `2026预算` 的成员，从空间根打包下载不能带出未授权的兄弟目录。

    `assert_path_allowed` 对「授权前缀的祖先目录」是放行的（可进入语义），
    递归打包若拿它当门槛，等于把目录级授权整体击穿。
    """
    import io
    import zipfile

    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, user_id)
    ungranted_dir = os.path.join(get_team_root(), SLUG, "pytest-ungranted")
    ungranted_file = os.path.join(ungranted_dir, "leak.txt")
    os.makedirs(ungranted_dir, exist_ok=True)
    open(ungranted_file, "w").close()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/chat/fs/batch-download",
                json={"refs": [f"team/{SPACE_ID}"]},
                headers={"X-API-Key": valid_api_key},
            )
        assert resp.status_code == 200, resp.text
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        assert not any("pytest-ungranted" in name for name in names), names
    finally:
        try:
            os.remove(ungranted_file)
        except OSError:
            pass
        try:
            os.rmdir(ungranted_dir)
        except OSError:
            pass


async def test_space_root_has_no_parent(db_session, valid_api_key):
    """空间根视为一级根：上一级是 `data/team`（容器、表达不成 ref），不应返回 parent。"""
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, user_id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"ref": f"team/{SPACE_ID}"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["is_root"] is True
    assert data["parent_path"] is None
    assert data["current_ref"] == f"team/{SPACE_ID}"


async def test_ancestor_dir_has_no_permission_badge(db_session, valid_api_key):
    """只授权 `a/b` 时，祖先目录 `a` 的 `my_permission` 必须是 null（而不是 read）。

    `is_team_path_allowed` 为了让成员能点进空间根，对「授权前缀的祖先目录」是放行的
    （可进入语义）。列表徽标若照它标成只读，用户会以为 `a` 下的兄弟文件也能读，
    点进去才发现一个都读不到。徽标只认「这条路径本身被授权覆盖」。
    """
    uid = await _user_id_for_key(db_session, valid_api_key)
    outer = os.path.join(get_team_root(), SLUG, "outer")
    inner = os.path.join(outer, "inner")
    os.makedirs(inner, exist_ok=True)
    open(os.path.join(inner, "leaf.txt"), "w").close()
    db_session.add(
        FsShareSpace(id=SPACE_ID, slug=SLUG, name="祖先目录", owner_user_id=999, status=1)
    )
    db_session.add(
        FsShareGrant(space_id=SPACE_ID, rel_path="outer/inner", target_type="user",
                     target_id=uid, permission="read")
    )
    await db_session.commit()
    await invalidate_acl_snapshot([uid])
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 空间根：可进入（能列出 outer），但 outer 本身没有内容权限
            root_resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"ref": f"team/{SPACE_ID}"},
                headers={"X-API-Key": valid_api_key},
            )
            assert root_resp.status_code == 200, root_resp.text
            outer_item = {i["name"]: i for i in root_resp.json()["data"]["items"]}["outer"]
            assert outer_item["my_permission"] is None, outer_item
            # 空间归属要下发，前端据此渲染徽标（不再靠路径猜）
            assert outer_item["team_space_id"] == SPACE_ID, outer_item

            # 进 outer：inner 是被授权目录，有 read
            outer_resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"ref": f"team/{SPACE_ID}/outer"},
                headers={"X-API-Key": valid_api_key},
            )
            assert outer_resp.status_code == 200, outer_resp.text
            inner_item = {i["name"]: i for i in outer_resp.json()["data"]["items"]}["inner"]
            assert inner_item["my_permission"] == "read", inner_item
    finally:
        try:
            os.remove(os.path.join(inner, "leaf.txt"))
        except OSError:
            pass
        for directory in (inner, outer):
            try:
                os.rmdir(directory)
            except OSError:
                pass
