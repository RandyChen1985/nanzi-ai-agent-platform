import pytest
import os
import json
import shutil
import tempfile
import uuid
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.utils.fs_access import get_user_private_workspace_root, get_user_uploads_dir
from app.utils.fs_paths import get_data_base_dir
from app.api.v1.endpoints.fs import (
    WORKSPACE_BROWSER_PREFS_REDIS_PREFIX,
    WORKSPACE_RECENT_REDIS_PREFIX,
    WorkspaceRecentFileItem,
    _sanitize_workspace_browser_prefs,
    _sanitize_workspace_recent_files,
)


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None, nx=False):
        self.store[key] = value
        return True

@pytest.mark.asyncio
async def test_list_root_directory(db_session, valid_api_key):
    """
    测试获取文件系统默认根目录列表
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            headers={"X-API-Key": valid_api_key}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["code"] == 200
        assert data["message"] == "success"
        assert "current_path" in data["data"]
        assert "is_root" in data["data"]
        assert data["data"]["is_root"] is True
        assert data["data"]["scope"] == "user_scoped"
        assert isinstance(data["data"]["items"], list)
        item_paths = {item["path"] for item in data["data"]["items"]}
        base = get_data_base_dir()
        # 普通用户虚拟根不再暴露公共 uploads，应至少可见 skills 或本人工作区
        assert any("skills" in p or "agent_workspaces" in p for p in item_paths) or len(item_paths) >= 1

@pytest.mark.asyncio
async def test_regular_user_cannot_list_other_workspace(db_session, valid_api_key):
    base = get_data_base_dir()
    other_dir = os.path.join(base, "agent_workspaces", "other_user__999", "conv-a")
    os.makedirs(other_dir, exist_ok=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": other_dir},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 403
        assert "越权" in resp.json()["message"]

@pytest.mark.asyncio
async def test_regular_user_cannot_preview_other_workspace_file(db_session, valid_api_key):
    base = get_data_base_dir()
    other_file = os.path.join(base, "agent_workspaces", "other_user__999", "secret.txt")
    os.makedirs(os.path.dirname(other_file), exist_ok=True)
    with open(other_file, "w", encoding="utf-8") as handle:
        handle.write("secret")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": other_file},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 403

@pytest.mark.asyncio
async def test_list_traversal_interception(db_session, valid_api_key):
    """
    测试防路径穿越的安全防御拦截逻辑，应当返回 403
    """
    forbidden_paths = [
        "/app/data/../../../etc/passwd",
        "data/../../../etc/shadow",
        "../../",
        "data/.."
    ]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for fpath in forbidden_paths:
            resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": fpath},
                headers={"X-API-Key": valid_api_key}
            )
            assert resp.status_code == 403
            assert "安全越权拦截" in resp.json()["message"]

@pytest.mark.asyncio
async def test_list_nonexistent_directory(db_session, valid_api_key):
    """
    测试获取不存在的子目录，应当返回 404
    """
    base = get_data_base_dir()
    docs = os.path.join(base, "docs")
    os.makedirs(docs, exist_ok=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": os.path.join(docs, "nonexistent_folder_abc")},
            headers={"X-API-Key": valid_api_key}
        )
        assert resp.status_code == 404
        assert "不存在" in resp.json()["message"]

@pytest.mark.asyncio
async def test_write_own_workspace_text_file(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        assert me_resp.status_code == 200
        workspace_root_path = get_user_private_workspace_root(me_resp.json()["data"])
        assert workspace_root_path
        os.makedirs(workspace_root_path, exist_ok=True)

        list_resp = await client.get(
            "/api/v1/chat/fs/list",
            headers={"X-API-Key": valid_api_key},
        )
        assert list_resp.status_code == 200
        items = list_resp.json()["data"]["items"]
        workspace_root = next(
            (item["path"] for item in items if item.get("is_user_workspace")),
            None,
        )
        assert workspace_root, "expected user workspace root in virtual list"

        target = os.path.join(workspace_root, "conv-write-test", "editable.txt")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("before")

        write_resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": "after edit"},
            headers={"X-API-Key": valid_api_key},
        )
        assert write_resp.status_code == 200
        assert write_resp.json()["data"]["path"] == os.path.normpath(target)
        with open(target, encoding="utf-8") as handle:
            assert handle.read() == "after edit"


@pytest.mark.asyncio
async def test_regular_user_cannot_write_public_uploads(db_session, valid_api_key):
    base = get_data_base_dir()
    target = os.path.join(base, "uploads", "should-not-write.txt")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("public")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": "hack"},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 403
        with open(target, encoding="utf-8") as handle:
            assert handle.read() == "public"


@pytest.mark.asyncio
async def test_regular_user_cannot_write_other_workspace_file(db_session, valid_api_key):
    base = get_data_base_dir()
    target = os.path.join(base, "agent_workspaces", "other_user__999", "secret.txt")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("secret")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/v1/chat/fs/write",
            json={"path": target, "content": "hack"},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 403
        with open(target, encoding="utf-8") as handle:
            assert handle.read() == "secret"


@pytest.mark.asyncio
async def test_search_from_virtual_root_for_regular_user(db_session, valid_api_key):
    """非管理员在虚拟根（data 根路径）下搜索时不应 403。"""
    base = get_data_base_dir()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        assert me_resp.status_code == 200
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        assert workspace_root
        os.makedirs(workspace_root, exist_ok=True)

        sample = os.path.join(workspace_root, "conv-search", "notes.md")
        os.makedirs(os.path.dirname(sample), exist_ok=True)
        with open(sample, "w", encoding="utf-8") as handle:
            handle.write("# hello")

        resp = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "*md", "path": base},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        names = {item["name"] for item in data["items"]}
        assert "notes.md" in names


@pytest.mark.asyncio
async def test_create_file_in_workspace_root(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        os.makedirs(workspace_root, exist_ok=True)

        target_file = os.path.join(workspace_root, "root-note.md")
        if os.path.exists(target_file):
            os.remove(target_file)

        resp = await client.post(
            "/api/v1/chat/fs/create-entry",
            json={"parent_path": workspace_root, "name": "root-note.md", "kind": "file", "content": "root"},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 200
        assert os.path.isfile(target_file)


@pytest.mark.asyncio
async def test_create_entry_rejects_symlink_target_outside_workspace(db_session, valid_api_key, tmp_path):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        os.makedirs(workspace_root, exist_ok=True)

        link_name = f"escaped-{uuid.uuid4().hex}.md"
        link_path = os.path.join(workspace_root, link_name)
        external_target = tmp_path / "outside-created.md"
        os.symlink(external_target, link_path)
        try:
            resp = await client.post(
                "/api/v1/chat/fs/create-entry",
                json={"parent_path": workspace_root, "name": link_name, "kind": "file", "content": "blocked"},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 403
            assert not external_target.exists()
        finally:
            if os.path.lexists(link_path):
                os.unlink(link_path)


@pytest.mark.asyncio
async def test_list_user_workspace_is_writable(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        os.makedirs(workspace_root, exist_ok=True)

        list_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": workspace_root},
            headers={"X-API-Key": valid_api_key},
        )
        assert list_resp.status_code == 200
        data = list_resp.json()["data"]
        assert data["writable"] is True
        assert data["user_workspace_root"] == os.path.normpath(workspace_root)


@pytest.mark.asyncio
async def test_list_auto_creates_user_uploads_dir(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        user_info = me_resp.json()["data"]
        workspace_root = get_user_private_workspace_root(user_info)
        uploads_dir = get_user_uploads_dir(user_info)
        assert workspace_root and uploads_dir
        os.makedirs(workspace_root, exist_ok=True)
        if os.path.isdir(uploads_dir):
            # 用 rmtree 而不是 rmdir：uploads 是测试账号的历史产物堆积地（图表、种子
            # 数据等），几乎不可能是空的，rmdir 会直接抛 "Directory not empty"，
            # 让这条本该验证「list 自动建目录」的用例变成环境敏感用例。
            shutil.rmtree(uploads_dir, ignore_errors=True)
        assert not os.path.exists(uploads_dir)

        list_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": uploads_dir},
            headers={"X-API-Key": valid_api_key},
        )
        assert list_resp.status_code == 200
        data = list_resp.json()["data"]
        assert os.path.isdir(uploads_dir)
        assert data["current_path"] == os.path.normpath(uploads_dir)
        assert data["writable"] is True
        assert data["items"] == []


@pytest.mark.asyncio
async def test_create_file_and_folder_in_own_workspace(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        parent = os.path.join(workspace_root, "ctx-menu-test")
        if os.path.exists(parent):
            import shutil
            shutil.rmtree(parent, ignore_errors=True)
        os.makedirs(parent, exist_ok=True)

        dir_resp = await client.post(
            "/api/v1/chat/fs/create-entry",
            json={"parent_path": parent, "name": "nested-dir", "kind": "dir"},
            headers={"X-API-Key": valid_api_key},
        )
        assert dir_resp.status_code == 200
        assert dir_resp.json()["data"]["is_dir"] is True

        file_resp = await client.post(
            "/api/v1/chat/fs/create-entry",
            json={"parent_path": parent, "name": "draft.md", "kind": "file", "content": "# hi"},
            headers={"X-API-Key": valid_api_key},
        )
        assert file_resp.status_code == 200
        created = file_resp.json()["data"]["path"]
        with open(created, encoding="utf-8") as handle:
            assert handle.read() == "# hi"


@pytest.mark.asyncio
async def test_cannot_create_in_public_skills(db_session, valid_api_key):
    base = get_data_base_dir()
    skills = os.path.join(base, "skills")
    os.makedirs(skills, exist_ok=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/fs/create-entry",
            json={"parent_path": skills, "name": "hack.md", "kind": "file"},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_restore_and_purge_trash_entry(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        os.makedirs(workspace_root, exist_ok=True)
        original = os.path.join(workspace_root, "restore-me.txt")
        with open(original, "w", encoding="utf-8") as handle:
            handle.write("bye")

        delete_resp = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": original},
            headers={"X-API-Key": valid_api_key},
        )
        assert delete_resp.status_code == 200
        trashed_path = delete_resp.json()["data"]["trashed_path"]
        assert not os.path.exists(original)

        restore_resp = await client.post(
            "/api/v1/chat/fs/restore-entry",
            json={"path": trashed_path},
            headers={"X-API-Key": valid_api_key},
        )
        assert restore_resp.status_code == 200
        restored_path = restore_resp.json()["data"]["path"]
        assert os.path.isfile(restored_path)
        with open(restored_path, encoding="utf-8") as handle:
            assert handle.read() == "bye"

        delete_resp2 = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": restored_path},
            headers={"X-API-Key": valid_api_key},
        )
        trashed_path2 = delete_resp2.json()["data"]["trashed_path"]

        purge_resp = await client.post(
            "/api/v1/chat/fs/purge-entry",
            json={"path": trashed_path2},
            headers={"X-API-Key": valid_api_key},
        )
        assert purge_resp.status_code == 200
        assert not os.path.exists(trashed_path2)


@pytest.mark.asyncio
async def test_empty_trash_and_protect_trash_root(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        os.makedirs(workspace_root, exist_ok=True)
        trash_root = os.path.join(workspace_root, ".trash")
        os.makedirs(trash_root, exist_ok=True)

        for index in range(2):
            original = os.path.join(workspace_root, f"trash-item-{index}.txt")
            with open(original, "w", encoding="utf-8") as handle:
                handle.write("x")
            delete_resp = await client.post(
                "/api/v1/chat/fs/delete-entry",
                json={"path": original},
                headers={"X-API-Key": valid_api_key},
            )
            assert delete_resp.status_code == 200

        empty_resp = await client.post(
            "/api/v1/chat/fs/empty-trash",
            headers={"X-API-Key": valid_api_key},
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["data"]["deleted_count"] == 2
        assert os.path.isdir(trash_root)
        assert os.listdir(trash_root) == []

        rename_resp = await client.post(
            "/api/v1/chat/fs/rename-entry",
            json={"path": trash_root, "new_name": "old-trash"},
            headers={"X-API-Key": valid_api_key},
        )
        assert rename_resp.status_code == 400

        delete_root_resp = await client.post(
            "/api/v1/chat/fs/delete-entry",
            json={"path": trash_root},
            headers={"X-API-Key": valid_api_key},
        )
        assert delete_root_resp.status_code == 400


@pytest.mark.asyncio
async def test_search_glob_pattern(db_session, valid_api_key):
    base = get_data_base_dir()
    docs = os.path.join(base, "docs")
    os.makedirs(docs, exist_ok=True)
    sample = os.path.join(docs, "glob-test.md")
    with open(sample, "w", encoding="utf-8") as handle:
        handle.write("x")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "*.md", "path": docs},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 200
        names = {item["name"] for item in resp.json()["data"]["items"]}
        assert "glob-test.md" in names
        assert "glob-test.md".replace(".md", ".txt") not in names


@pytest.mark.no_infrastructure
def test_sanitize_workspace_recent_files_filters_invalid_paths():
    """保留项要求文件仍存在（本批新增的过滤），所以真实造一个文件再校验。"""
    base = get_data_base_dir()
    user_info = {"user_id": 42, "username": "alice", "is_admin": False}
    workspace = get_user_private_workspace_root(user_info)
    allowed_file = os.path.join(workspace, "notes.md")
    os.makedirs(workspace, exist_ok=True)
    created = not os.path.exists(allowed_file)
    if created:
        with open(allowed_file, "wb") as fh:
            fh.write(b"note")
    other_file = os.path.join(base, "agent_workspaces", "bob__99", "secret.txt")
    trash_file = os.path.join(workspace, ".trash", "old.md")

    items = [
        WorkspaceRecentFileItem(path=allowed_file, name="notes.md", mtime=100),
        WorkspaceRecentFileItem(path=other_file, name="secret.txt", mtime=200),
        WorkspaceRecentFileItem(path=trash_file, name="old.md", mtime=300),
        WorkspaceRecentFileItem(path=allowed_file, name="notes.md", mtime=400),
    ]
    try:
        cleaned = _sanitize_workspace_recent_files(items, user_info)
    finally:
        if created:
            os.remove(allowed_file)
    assert len(cleaned) == 1
    assert cleaned[0].path == os.path.normpath(allowed_file)
    assert cleaned[0].mtime == 100


@pytest.mark.asyncio
async def test_workspace_recent_files_save_and_get(db_session, valid_api_key, monkeypatch):
    fake = FakeRedis()

    async def _redis():
        return fake

    monkeypatch.setattr("app.api.v1.endpoints.fs.get_redis", _redis)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        user_info = me_resp.json()["data"]
        workspace_root = get_user_private_workspace_root(user_info)
        os.makedirs(workspace_root, exist_ok=True)
        sample = os.path.join(workspace_root, "recent-demo.txt")
        with open(sample, "w", encoding="utf-8") as handle:
            handle.write("demo")

        empty_resp = await client.get(
            "/api/v1/chat/fs/recent-files",
            headers={"X-API-Key": valid_api_key},
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["data"]["items"] == []

        save_resp = await client.put(
            "/api/v1/chat/fs/recent-files",
            json={
                "items": [
                    {"path": sample, "name": "recent-demo.txt", "mtime": 123.5},
                ]
            },
            headers={"X-API-Key": valid_api_key},
        )
        assert save_resp.status_code == 200
        saved_items = save_resp.json()["data"]["items"]
        assert len(saved_items) == 1
        assert saved_items[0]["name"] == "recent-demo.txt"
        assert saved_items[0]["mtime"] == 123.5

        user_id = int(user_info["user_id"])
        redis_key = f"{WORKSPACE_RECENT_REDIS_PREFIX}{user_id}"
        assert redis_key in fake.store

        get_resp = await client.get(
            "/api/v1/chat/fs/recent-files",
            headers={"X-API-Key": valid_api_key},
        )
        assert get_resp.status_code == 200
        got_items = get_resp.json()["data"]["items"]
        assert len(got_items) == 1
        assert got_items[0]["path"] == os.path.normpath(sample)


@pytest.mark.asyncio
async def test_workspace_recent_files_user_isolation(
    db_session, valid_api_key, admin_api_key, monkeypatch
):
    fake = FakeRedis()

    async def _redis():
        return fake

    monkeypatch.setattr("app.api.v1.endpoints.fs.get_redis", _redis)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        user_me = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        admin_me = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": admin_api_key},
        )
        user_info = user_me.json()["data"]
        admin_info = admin_me.json()["data"]
        user_workspace = get_user_private_workspace_root(user_info)
        admin_workspace = get_user_private_workspace_root(admin_info)
        os.makedirs(user_workspace, exist_ok=True)
        os.makedirs(admin_workspace, exist_ok=True)
        user_file = os.path.join(user_workspace, "user-only.txt")
        admin_file = os.path.join(admin_workspace, "admin-only.txt")
        with open(user_file, "w", encoding="utf-8") as handle:
            handle.write("user")
        with open(admin_file, "w", encoding="utf-8") as handle:
            handle.write("admin")

        await client.put(
            "/api/v1/chat/fs/recent-files",
            json={"items": [{"path": user_file, "name": "user-only.txt", "mtime": 1}]},
            headers={"X-API-Key": valid_api_key},
        )
        await client.put(
            "/api/v1/chat/fs/recent-files",
            json={"items": [{"path": admin_file, "name": "admin-only.txt", "mtime": 2}]},
            headers={"X-API-Key": admin_api_key},
        )

        user_key = f"{WORKSPACE_RECENT_REDIS_PREFIX}{int(user_info['user_id'])}"
        admin_key = f"{WORKSPACE_RECENT_REDIS_PREFIX}{int(admin_info['user_id'])}"
        assert user_key != admin_key
        assert json.loads(fake.store[user_key])["items"][0]["name"] == "user-only.txt"
        assert json.loads(fake.store[admin_key])["items"][0]["name"] == "admin-only.txt"

        user_recent = await client.get(
            "/api/v1/chat/fs/recent-files",
            headers={"X-API-Key": valid_api_key},
        )
        admin_recent = await client.get(
            "/api/v1/chat/fs/recent-files",
            headers={"X-API-Key": admin_api_key},
        )
        user_names = {item["name"] for item in user_recent.json()["data"]["items"]}
        admin_names = {item["name"] for item in admin_recent.json()["data"]["items"]}
        assert user_names == {"user-only.txt"}
        assert admin_names == {"admin-only.txt"}


@pytest.mark.asyncio
async def test_workspace_recent_files_put_filters_other_user_paths(
    db_session, valid_api_key, monkeypatch
):
    fake = FakeRedis()

    async def _redis():
        return fake

    monkeypatch.setattr("app.api.v1.endpoints.fs.get_redis", _redis)

    base = get_data_base_dir()
    other_file = os.path.join(base, "agent_workspaces", "other_user__999", "secret.txt")
    os.makedirs(os.path.dirname(other_file), exist_ok=True)
    with open(other_file, "w", encoding="utf-8") as handle:
        handle.write("secret")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/v1/chat/fs/recent-files",
            json={"items": [{"path": other_file, "name": "secret.txt", "mtime": 9}]},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["items"] == []


@pytest.mark.no_infrastructure
def test_sanitize_workspace_browser_prefs_normalizes_invalid_values():
    prefs = _sanitize_workspace_browser_prefs({
        "include_subdirs": "yes",
        "type_filter": "NOT_A_TYPE",
    })
    assert prefs.include_subdirs is True
    assert prefs.type_filter == "all"

    prefs = _sanitize_workspace_browser_prefs({
        "include_subdirs": False,
        "type_filter": "markdown",
    })
    assert prefs.include_subdirs is False
    assert prefs.type_filter == "markdown"


@pytest.mark.asyncio
async def test_workspace_browser_prefs_save_and_get(db_session, valid_api_key, monkeypatch):
    fake = FakeRedis()

    async def _redis():
        return fake

    monkeypatch.setattr("app.api.v1.endpoints.fs.get_redis", _redis)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        empty_resp = await client.get(
            "/api/v1/chat/fs/browser-prefs",
            headers={"X-API-Key": valid_api_key},
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["data"] == {
            "include_subdirs": True,
            "type_filter": "all",
            "show_hidden": False,
        }

        save_resp = await client.put(
            "/api/v1/chat/fs/browser-prefs",
            json={"include_subdirs": False, "type_filter": "markdown"},
            headers={"X-API-Key": valid_api_key},
        )
        assert save_resp.status_code == 200
        assert save_resp.json()["data"] == {
            "include_subdirs": False,
            "type_filter": "markdown",
            "show_hidden": False,
        }

        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        user_id = int(me_resp.json()["data"]["user_id"])
        redis_key = f"{WORKSPACE_BROWSER_PREFS_REDIS_PREFIX}{user_id}"
        assert redis_key in fake.store

        get_resp = await client.get(
            "/api/v1/chat/fs/browser-prefs",
            headers={"X-API-Key": valid_api_key},
        )
        assert get_resp.status_code == 200
        assert get_resp.json()["data"] == {
            "include_subdirs": False,
            "type_filter": "markdown",
            "show_hidden": False,
        }


@pytest.mark.asyncio
async def test_workspace_browser_prefs_user_isolation(
    db_session, valid_api_key, admin_api_key, monkeypatch
):
    fake = FakeRedis()

    async def _redis():
        return fake

    monkeypatch.setattr("app.core.redis.get_redis", _redis)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.put(
            "/api/v1/chat/fs/browser-prefs",
            json={"include_subdirs": False, "type_filter": "code"},
            headers={"X-API-Key": valid_api_key},
        )
        await client.put(
            "/api/v1/chat/fs/browser-prefs",
            json={"include_subdirs": True, "type_filter": "image"},
            headers={"X-API-Key": admin_api_key},
        )

        user_resp = await client.get(
            "/api/v1/chat/fs/browser-prefs",
            headers={"X-API-Key": valid_api_key},
        )
        admin_resp = await client.get(
            "/api/v1/chat/fs/browser-prefs",
            headers={"X-API-Key": admin_api_key},
        )
        assert user_resp.json()["data"]["type_filter"] == "code"
        assert admin_resp.json()["data"]["type_filter"] == "image"


@pytest.mark.asyncio
async def test_preview_and_write_docker_workspace_logical_path(
    db_session, valid_api_key
):
    """测试 /workspace/... 容器沙箱逻辑路径自动转义映射至宿主机对应用户工作区文件。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        assert me_resp.status_code == 200
        workspace_root_path = get_user_private_workspace_root(me_resp.json()["data"])
        assert workspace_root_path
        os.makedirs(workspace_root_path, exist_ok=True)

        session_id = "test-session-logical-path-123"
        session_file = os.path.join(workspace_root_path, "sessions", session_id, "output.txt")
        os.makedirs(os.path.dirname(session_file), exist_ok=True)
        with open(session_file, "w", encoding="utf-8") as handle:
            handle.write("hello from docker workspace container")

        # 1. 预览测试：传入容器内绝对路径 /workspace/sessions/...
        preview_resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={
                "path": f"/workspace/sessions/{session_id}/output.txt",
                "conversation_id": session_id,
            },
            headers={"X-API-Key": valid_api_key},
        )
        assert preview_resp.status_code == 200
        assert preview_resp.text == "hello from docker workspace container"

        # 2. 写入测试：传入容器内绝对路径 /workspace/sessions/...
        write_resp = await client.put(
            "/api/v1/chat/fs/write",
            json={
                "path": f"/workspace/sessions/{session_id}/output.txt",
                "content": "updated via docker logical path",
                "conversation_id": session_id,
            },
            headers={"X-API-Key": valid_api_key},
        )
        assert write_resp.status_code == 200
        with open(session_file, "r", encoding="utf-8") as handle:
            assert handle.read() == "updated via docker logical path"


@pytest.mark.asyncio
async def test_public_directory_metadata_and_readonly_protection(
    db_session, valid_api_key
):
    """测试公共目录在虚拟根目录与列表中的 is_public/readonly 标记，以及严格写拦截。"""
    base = get_data_base_dir()
    branding_dir = os.path.join(base, "branding")
    docs_dir = os.path.join(base, "docs")
    os.makedirs(branding_dir, exist_ok=True)
    os.makedirs(docs_dir, exist_ok=True)

    test_doc = os.path.join(docs_dir, "guidelines.md")
    with open(test_doc, "w", encoding="utf-8") as handle:
        handle.write("# Public Guidelines")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. 虚拟根目录：检查 is_public、readonly、is_user_workspace 标记
        root_resp = await client.get(
            "/api/v1/chat/fs/list",
            headers={"X-API-Key": valid_api_key},
        )
        assert root_resp.status_code == 200
        root_data = root_resp.json()["data"]
        assert root_data["is_virtual_root"] is True
        assert root_data["writable"] is False

        items_by_name = {item["name"]: item for item in root_data["items"]}
        if "docs" in items_by_name:
            assert items_by_name["docs"]["is_public"] is True
            assert items_by_name["docs"]["readonly"] is True
            assert items_by_name["docs"]["is_user_workspace"] is False
        if "branding" in items_by_name:
            assert items_by_name["branding"]["is_public"] is True
            assert items_by_name["branding"]["readonly"] is True
            assert items_by_name["branding"]["is_user_workspace"] is False

        user_item = next(
            (item for item in root_data["items"] if item.get("is_user_workspace")),
            None,
        )
        assert user_item is not None
        assert user_item["is_public"] is False
        assert user_item["readonly"] is False

        # 2. 进入公共 docs 目录
        docs_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": docs_dir},
            headers={"X-API-Key": valid_api_key},
        )
        assert docs_resp.status_code == 200
        docs_data = docs_resp.json()["data"]
        assert docs_data["writable"] is False
        doc_item = next((i for i in docs_data["items"] if i["name"] == "guidelines.md"), None)
        assert doc_item is not None
        assert doc_item["is_public"] is True
        assert doc_item["readonly"] is True

        # 3. 尝试向公共 docs 目录新建文件（应被 403 拦截）
        create_resp = await client.post(
            "/api/v1/chat/fs/create-entry",
            json={
                "parent_path": docs_dir,
                "name": "hacked.md",
                "kind": "file",
                "content": "test",
            },
            headers={"X-API-Key": valid_api_key},
        )
        assert create_resp.status_code == 403
        assert "仅允许写入本人" in create_resp.json()["message"]

        # 4. 尝试向公共文件直接写入覆盖（应被 403 拦截）
        write_resp = await client.put(
            "/api/v1/chat/fs/write",
            json={
                "path": test_doc,
                "content": "modified public doc",
            },
            headers={"X-API-Key": valid_api_key},
        )
        assert write_resp.status_code == 403
        assert "仅允许写入本人" in write_resp.json()["message"]

        # 5. 普通用户应能正常只读预览公共目录下的文件
        preview_resp = await client.get(
            "/api/v1/chat/fs/preview",
            params={"path": test_doc},
            headers={"X-API-Key": valid_api_key},
        )
        assert preview_resp.status_code == 200
        assert preview_resp.text == "# Public Guidelines"


# --------------------------------------------------------------------------- #
# 工作空间上传：分块流式落盘、可配置上限、失败不留残留
# --------------------------------------------------------------------------- #


async def _user_workspace_dir(client: AsyncClient, api_key: str) -> str:
    """经列表 API 取当前用户的私有工作目录路径，避免在测试里猜测 user_key 组成。"""
    root = await client.get("/api/v1/chat/fs/list", headers={"X-API-Key": api_key})
    assert root.status_code == 200, root.text
    for item in root.json()["data"]["items"]:
        if item.get("is_user_workspace"):
            return item["path"]

    workspaces = next(
        (i for i in root.json()["data"]["items"] if i["name"] == "agent_workspaces"),
        None,
    )
    assert workspaces is not None, "虚拟根未暴露 agent_workspaces，无法定位用户工作区"

    inner = await client.get(
        "/api/v1/chat/fs/list",
        params={"path": workspaces["path"]},
        headers={"X-API-Key": api_key},
    )
    assert inner.status_code == 200, inner.text
    user_dir = next((i for i in inner.json()["data"]["items"] if i.get("is_user_workspace")), None)
    assert user_dir is not None, "未找到当前用户的私有工作目录"
    return user_dir["path"]


@pytest.mark.asyncio
async def test_upload_writes_file_and_returns_original_and_stored_name(db_session, valid_api_key):
    """上传默认保留原文件名；同名再传才追加短后缀，且不覆盖已有文件。"""
    payload = b"%PDF-1.4 fake content"
    # 文件名带随机段：工作区是真实磁盘目录，避免历史残留让「首次上传」就被判成重名
    original_name = f"季度报告_{uuid.uuid4().hex[:8]}.pdf"
    stem = os.path.splitext(original_name)[0]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        target = await _user_workspace_dir(client, valid_api_key)

        first = await client.post(
            "/api/v1/chat/fs/upload",
            params={"parent_path": target},
            files={"file": (original_name, payload, "application/pdf")},
            headers={"X-API-Key": valid_api_key},
        )
        second = await client.post(
            "/api/v1/chat/fs/upload",
            params={"parent_path": target},
            files={"file": (original_name, b"%PDF-1.4 second", "application/pdf")},
            headers={"X-API-Key": valid_api_key},
        )

    assert first.status_code == 200, first.text
    first_data = first.json()["data"]
    # 首次上传不重名：原样落盘，name 与 stored_name 一致
    assert first_data["name"] == original_name
    assert first_data["stored_name"] == original_name
    assert os.path.isfile(os.path.join(target, original_name))
    assert first_data["size"] == len(payload)

    assert second.status_code == 200, second.text
    second_data = second.json()["data"]
    # 重名才改名：stored_name 追加短后缀，name 仍是原始文件名
    assert second_data["name"] == original_name
    assert second_data["stored_name"] != original_name
    assert second_data["stored_name"].startswith(stem)
    assert second_data["stored_name"].endswith(".pdf")
    assert os.path.isfile(os.path.join(target, second_data["stored_name"]))
    # 关键：原名文件内容没被覆盖
    with open(os.path.join(target, original_name), "rb") as fh:
        assert fh.read() == payload


@pytest.mark.asyncio
async def test_upload_returns_413_and_leaves_no_residue_when_oversized(
    db_session, valid_api_key, monkeypatch
):
    """超限必须返回 413 并在中止时删除半截文件，不能留下残骸。"""
    from app.core.config import settings as app_settings

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        target = await _user_workspace_dir(client, valid_api_key)
        before = set(os.listdir(target))

        # 把上限压到 1MB，避免测试真的构造 200MB 负载；同时确保确实触发分块累计路径
        monkeypatch.setattr(app_settings, "WORKSPACE_UPLOAD_MAX_MB", 1, raising=False)

        resp = await client.post(
            "/api/v1/chat/fs/upload",
            params={"parent_path": target},
            files={"file": ("huge.bin", b"x" * (2 * 1024 * 1024), "application/octet-stream")},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 413, resp.text
        assert "上限" in resp.json()["detail"]
        # 关键：失败不得留下半截文件
        assert set(os.listdir(target)) == before


@pytest.mark.asyncio
async def test_upload_limit_reads_from_config(db_session, valid_api_key, monkeypatch):
    """上限来自配置项：调大后 2MB 文件应能正常上传。"""
    from app.core.config import settings as app_settings

    monkeypatch.setattr(app_settings, "WORKSPACE_UPLOAD_MAX_MB", 4, raising=False)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        target = await _user_workspace_dir(client, valid_api_key)

        resp = await client.post(
            "/api/v1/chat/fs/upload",
            params={"parent_path": target},
            files={"file": ("ok.bin", b"y" * (2 * 1024 * 1024), "application/octet-stream")},
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["size"] == 2 * 1024 * 1024


@pytest.mark.asyncio
async def test_upload_rejects_forbidden_extension_without_residue(db_session, valid_api_key):
    """脚本类扩展名仍按现状禁传，且校验早于写盘，不得留下任何文件。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        target = await _user_workspace_dir(client, valid_api_key)
        before = set(os.listdir(target))

        resp = await client.post(
            "/api/v1/chat/fs/upload",
            params={"parent_path": target},
            files={"file": ("payload.py", b"print(1)", "text/x-python")},
            headers={"X-API-Key": valid_api_key},
        )

        assert resp.status_code == 403, resp.text
        assert set(os.listdir(target)) == before


@pytest.mark.asyncio
async def test_upload_into_other_users_workspace_is_rejected(db_session, valid_api_key):
    """普通用户向他人工作目录上传必须被拦截。"""
    base = get_data_base_dir()
    other_dir = os.path.join(base, "agent_workspaces", "other_user__999", "conv-upload")
    os.makedirs(other_dir, exist_ok=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/fs/upload",
            params={"parent_path": other_dir},
            files={"file": ("evil.txt", b"x", "text/plain")},
            headers={"X-API-Key": valid_api_key},
        )

    assert resp.status_code in (403, 404), resp.text
    assert not os.path.exists(os.path.join(other_dir, "evil.txt"))


@pytest.mark.asyncio
async def test_list_prefer_user_root_lands_on_private_workspace(db_session, valid_api_key):
    """工作空间页首屏：prefer=user_root + 空 path 直接落本人私有工作区，不返回虚拟根。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        assert workspace_root

        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "user_root"},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["is_virtual_root"] is False
        assert data["current_path"] == workspace_root
        assert data["user_workspace_root"] == workspace_root
        assert data["scope"] == "user_scoped"
        assert data["writable"] is True
        assert os.path.isdir(workspace_root), "首屏默认落点必须自动建好私有工作区"

        # 不传 prefer 时空 path 的语义保持不变（文件选择器 / 保存对话框仍依赖虚拟根）
        legacy_resp = await client.get(
            "/api/v1/chat/fs/list",
            headers={"X-API-Key": valid_api_key},
        )
        assert legacy_resp.status_code == 200, legacy_resp.text
        assert legacy_resp.json()["data"]["is_virtual_root"] is True

        # 显式给 path 时 prefer 不生效
        explicit_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": workspace_root, "prefer": "user_root"},
            headers={"X-API-Key": valid_api_key},
        )
        assert explicit_resp.json()["data"]["current_path"] == workspace_root

        # 非法取值被参数校验拦下（平台统一把校验错误映射成 400）
        bad_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "root"},
            headers={"X-API-Key": valid_api_key},
        )
        assert bad_resp.status_code in (400, 422)


@pytest.mark.asyncio
async def test_list_prefer_user_root_applies_to_admin(db_session, admin_api_key):
    """管理员也默认落自己的「我的目录」，而不是 data 根；权限范围仍是 admin_all。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": admin_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        assert workspace_root

        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "user_root"},
            headers={"X-API-Key": admin_api_key},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["is_virtual_root"] is False
        assert data["current_path"] == workspace_root
        assert data["scope"] == "admin_all"
        assert data["writable"] is True

        # 管理员仍可显式浏览 data 根（首屏默认值不影响越权范围）
        base = get_data_base_dir()
        base_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": base},
            headers={"X-API-Key": admin_api_key},
        )
        assert base_resp.status_code == 200, base_resp.text
        assert base_resp.json()["data"]["current_path"] == os.path.normpath(base)



@pytest.mark.asyncio
async def test_upload_rejects_when_target_dir_file_count_reached_limit(
    db_session, valid_api_key, monkeypatch
):
    """目标目录文件数达到上限后，单文件上传必须被拒（不能无限往上堆）。"""
    from app.api.v1.endpoints import fs as fs_module

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace = await _user_workspace_dir(client, valid_api_key)
        # 用一次性子目录当靶子：工作区根里会累积历史测试产物与 docs/.trash 等子目录，
        # 直接拿根目录当靶子会让「顶层条目数」与「递归文件数」两个口径错位（假失败）。
        target = os.path.join(workspace, f"limit_test_{uuid.uuid4().hex[:8]}")
        os.makedirs(target, exist_ok=True)
        try:
            with open(os.path.join(target, "existing.txt"), "w", encoding="utf-8") as fh:
                fh.write("x")
            before = set(os.listdir(target))
            monkeypatch.setattr(
                fs_module, "MAX_FILES_PER_DIRECTORY", len(before), raising=False
            )

            resp = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": target},
                files={"file": ("one.bin", b"payload", "application/octet-stream")},
                headers={"X-API-Key": valid_api_key},
            )
            after = set(os.listdir(target))
        finally:
            shutil.rmtree(target, ignore_errors=True)

    assert resp.status_code == 413, resp.text
    assert "文件数" in resp.json()["detail"]
    assert after == before


@pytest.mark.asyncio
async def test_create_entry_rejects_when_target_dir_file_count_reached_limit(
    db_session, valid_api_key, monkeypatch
):
    """「新建文件」同样是往目录里加文件，受同一份个数预算约束。"""
    from app.api.v1.endpoints import fs as fs_module

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        workspace = await _user_workspace_dir(client, valid_api_key)
        # 与上传用例同理：用一次性子目录，避免工作区根里的历史产物把计数口径搅乱
        target = os.path.join(workspace, f"limit_test_{uuid.uuid4().hex[:8]}")
        os.makedirs(target, exist_ok=True)
        try:
            with open(os.path.join(target, "existing.txt"), "w", encoding="utf-8") as fh:
                fh.write("x")
            before = set(os.listdir(target))
            # 以当前文件数作为上限：再新建一个就必然超限
            monkeypatch.setattr(
                fs_module, "MAX_FILES_PER_DIRECTORY", len(before), raising=False
            )

            resp = await client.post(
                "/api/v1/chat/fs/create-entry",
                json={
                    "parent_path": target,
                    "name": f"note_{uuid.uuid4().hex[:8]}.txt",
                    "kind": "file",
                    "content": "hi",
                },
                headers={"X-API-Key": valid_api_key},
            )
            after = set(os.listdir(target))
        finally:
            shutil.rmtree(target, ignore_errors=True)

    assert resp.status_code == 413, resp.text
    assert "文件数" in resp.json()["detail"]
    assert after == before


@pytest.mark.asyncio
async def test_reserved_workspace_dirs_and_roots_cannot_be_deleted_or_renamed(
    db_session, valid_api_key, admin_api_key
):
    """用户私有根、根级系统保留目录（docs/uploads 等）及公共根不可删改，但项目子目录同名放行。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        user_root = await _user_workspace_dir(client, valid_api_key)
        docs_dir = os.path.join(user_root, "docs")
        os.makedirs(docs_dir, exist_ok=True)
        # 在子项目里自建同名 docs 目录，应当允许正常重命名/删除
        nested_project = os.path.join(user_root, f"proj_{uuid.uuid4().hex[:8]}")
        nested_docs = os.path.join(nested_project, "docs")
        os.makedirs(nested_docs, exist_ok=True)

        try:
            # 1. 普通用户不能删/改自己的工作区根目录与根级保留 docs 目录
            del_root = await client.post(
                "/api/v1/chat/fs/delete-entry",
                json={"path": user_root},
                headers={"X-API-Key": valid_api_key},
            )
            assert del_root.status_code == 400, del_root.text

            rename_docs = await client.post(
                "/api/v1/chat/fs/rename-entry",
                json={"path": docs_dir, "new_name": "docs_renamed"},
                headers={"X-API-Key": valid_api_key},
            )
            assert rename_docs.status_code == 400, rename_docs.text

            del_docs = await client.post(
                "/api/v1/chat/fs/delete-entry",
                json={"path": docs_dir},
                headers={"X-API-Key": valid_api_key},
            )
            assert del_docs.status_code == 400, del_docs.text

            # 2. 管理员也不能删掉用户工作区根目录或平台 data 根下的 agent_workspaces / docs
            admin_del_user_root = await client.post(
                "/api/v1/chat/fs/delete-entry",
                json={"path": user_root},
                headers={"X-API-Key": admin_api_key},
            )
            assert admin_del_user_root.status_code == 400, admin_del_user_root.text

            data_base = get_data_base_dir()
            workspaces_root = os.path.join(data_base, "agent_workspaces")
            admin_del_ws_root = await client.post(
                "/api/v1/chat/fs/delete-entry",
                json={"path": workspaces_root},
                headers={"X-API-Key": admin_api_key},
            )
            assert admin_del_ws_root.status_code == 400, admin_del_ws_root.text

            # 3. 项目子目录下的同名 docs 目录可以正常删除（不误伤）
            del_nested = await client.post(
                "/api/v1/chat/fs/delete-entry",
                json={"path": nested_docs},
                headers={"X-API-Key": valid_api_key},
            )
            assert del_nested.status_code == 200, del_nested.text
            trashed = del_nested.json()["data"]["trashed_path"]
            if trashed and os.path.exists(trashed):
                shutil.rmtree(trashed, ignore_errors=True)
        finally:
            shutil.rmtree(nested_project, ignore_errors=True)


@pytest.mark.asyncio
async def test_forbidden_platform_skill_hidden_in_list_and_search(
    db_session, valid_api_key, admin_api_key, tmp_path, monkeypatch
):
    """被禁用的平台技能目录在 /fs/list 与 /fs/search 中不应对普通用户暴露目录名。"""
    from app.utils import fs_access

    skills_root = tmp_path / "skills"
    allowed_dir = skills_root / "public-alpha-skill"
    blocked_dir = skills_root / "secret-beta-skill"
    allowed_dir.mkdir(parents=True)
    blocked_dir.mkdir(parents=True)
    (allowed_dir / "SKILL.md").write_text("# alpha", encoding="utf-8")
    (blocked_dir / "SKILL.md").write_text("# beta", encoding="utf-8")

    monkeypatch.setattr(fs_access, "get_platform_skills_root", lambda: str(skills_root))
    monkeypatch.setattr(
        fs_access,
        "is_forbidden_platform_skill_path",
        lambda path, user_info: (not fs_access.is_fs_admin(user_info)) and ("secret-beta-skill" in str(path)),
    )
    from app.api.v1.endpoints import fs as fs_module

    monkeypatch.setattr(
        fs_module,
        "is_forbidden_platform_skill_path",
        lambda path, user_info: (not fs_access.is_fs_admin(user_info)) and ("secret-beta-skill" in str(path)),
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 普通用户 list skills/：只见 public-alpha-skill，不见 secret-beta-skill
        list_resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": str(skills_root)},
            headers={"X-API-Key": valid_api_key},
        )
        assert list_resp.status_code == 200, list_resp.text
        names = [item["name"] for item in list_resp.json()["data"]["items"]]
        assert "public-alpha-skill" in names
        assert "secret-beta-skill" not in names

        # 普通用户 search：搜不到 secret-beta-skill 目录或内部文件
        search_resp = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "secret-beta", "path": str(skills_root)},
            headers={"X-API-Key": valid_api_key},
        )
        assert search_resp.status_code == 200, search_resp.text
        assert search_resp.json()["data"]["items"] == []

        # 管理员 list skills/：两个技能都可见
        admin_list = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": str(skills_root)},
            headers={"X-API-Key": admin_api_key},
        )
        assert admin_list.status_code == 200, admin_list.text
        admin_names = [item["name"] for item in admin_list.json()["data"]["items"]]
        assert "public-alpha-skill" in admin_names
        assert "secret-beta-skill" in admin_names


@pytest.mark.asyncio
async def test_list_prefer_public_root_returns_only_public_roots(db_session, valid_api_key):
    """「公共资源」只列平台公共根：本人私有工作区不能混进只读公共视图。

    回归点：该入口以前复用空 path 的「授权根汇总」，普通用户会在公共资源里
    看到自己的 `demo2__8`，管理员则看到整个 data 根。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        private_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        assert private_root

        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "public_root"},
            headers={"X-API-Key": valid_api_key},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["is_virtual_root"] is True
        assert data["is_public_dir"] is True
        assert data["writable"] is False
        assert data["items"], "公共资源至少应返回一个公共根目录"

        item_paths = [os.path.normpath(item["path"]) for item in data["items"]]
        assert private_root not in item_paths, "公共资源里不能出现本人私有工作区根"
        assert all(item["is_public"] for item in data["items"])
        assert all(item["is_user_workspace"] is False for item in data["items"])

        # 空 path 的历史语义（授权根汇总）必须保持不变：文件选择器 / 聊天抽屉仍在用
        legacy_resp = await client.get(
            "/api/v1/chat/fs/list",
            headers={"X-API-Key": valid_api_key},
        )
        assert legacy_resp.status_code == 200, legacy_resp.text
        legacy_data = legacy_resp.json()["data"]
        assert legacy_data["is_virtual_root"] is True
        assert legacy_data["is_public_dir"] is False
        legacy_paths = [os.path.normpath(item["path"]) for item in legacy_data["items"]]
        assert private_root in legacy_paths


@pytest.mark.asyncio
async def test_list_prefer_public_root_applies_to_admin(db_session, admin_api_key):
    """管理员公共资源视图同样只含公共根，不再顺带把 data 根（含 agent_workspaces）列出来。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"prefer": "public_root"},
            headers={"X-API-Key": admin_api_key},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["is_virtual_root"] is True
        assert data["is_public_dir"] is True
        assert data["scope"] == "admin_all"

        names = [item["name"] for item in data["items"]]
        assert "agent_workspaces" not in names
        assert all(item["is_public"] for item in data["items"])


@pytest.mark.asyncio
async def test_list_marks_public_dir_and_search_scope_public(db_session, valid_api_key):
    """进入公共根子目录仍标记 is_public_dir；scope=public 的搜索不返回私有目录命中。"""
    base = get_data_base_dir()
    docs_dir = os.path.join(base, "docs")
    os.makedirs(docs_dir, exist_ok=True)
    marker = f"public-scope-{uuid.uuid4().hex[:8]}"
    public_file = os.path.join(docs_dir, f"{marker}.md")
    private_file = ""
    with open(public_file, "w", encoding="utf-8") as handle:
        handle.write("public")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            me_resp = await client.get(
                "/api/portal/auth/me",
                headers={"X-API-Key": valid_api_key},
            )
            private_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
            os.makedirs(private_root, exist_ok=True)
            private_file = os.path.join(private_root, f"{marker}.md")
            with open(private_file, "w", encoding="utf-8") as handle:
                handle.write("private")

            public_resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": docs_dir},
                headers={"X-API-Key": valid_api_key},
            )
            assert public_resp.status_code == 200, public_resp.text
            assert public_resp.json()["data"]["is_public_dir"] is True

            own_resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": private_root},
                headers={"X-API-Key": valid_api_key},
            )
            assert own_resp.status_code == 200, own_resp.text
            assert own_resp.json()["data"]["is_public_dir"] is False

            searched = await client.get(
                "/api/v1/chat/fs/search",
                params={"q": marker, "scope": "public"},
                headers={"X-API-Key": valid_api_key},
            )
            assert searched.status_code == 200, searched.text
            found_paths = [
                os.path.normpath(item["path"]) for item in searched.json()["data"]["items"]
            ]
            assert os.path.normpath(public_file) in found_paths
            assert os.path.normpath(private_file) not in found_paths

            # 公共范围搜索只认公共根：拿私有目录当搜索起点必须被拒（不能变成"搜他人私有目录"）
            denied = await client.get(
                "/api/v1/chat/fs/search",
                params={"q": marker, "path": private_root, "scope": "public"},
                headers={"X-API-Key": valid_api_key},
            )
            assert denied.status_code == 400, denied.text
    finally:
        # 测试连的是真实 data 目录：写进去的文件必须清掉，否则会污染「公共资源 → docs」
        for path in (public_file, private_file):
            if path and os.path.exists(path):
                os.remove(path)


@pytest.mark.asyncio
async def test_upload_relative_path_keeps_folder_structure(db_session, valid_api_key):
    """文件夹上传：relative_path 逐级建目录，文件落在对应层级，响应回真实路径。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"folder-upload-{uuid.uuid4().hex[:8]}"
        try:
            resp = await client.post(
                "/api/v1/chat/fs/upload",
                params={
                    "parent_path": workspace_root,
                    "relative_path": f"{folder}/src",
                },
                files={"file": ("app.ts", b"console.log(1)\n", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            expected = os.path.join(workspace_root, folder, "src", "app.ts")
            assert os.path.normpath(data["path"]) == os.path.normpath(expected)
            assert os.path.isfile(expected)
            assert data["name"] == "app.ts"

            # 不传 relative_path 时行为与之前完全一致（扁平落盘）
            flat = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": os.path.join(workspace_root, folder)},
                files={"file": ("flat.txt", b"flat", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert flat.status_code == 200, flat.text
            assert os.path.isfile(os.path.join(workspace_root, folder, "flat.txt"))
        finally:
            shutil.rmtree(os.path.join(workspace_root, folder), ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_relative_path_strips_webkit_relative_prefix_from_filename(
    db_session, valid_api_key
):
    """兼容 webkitdirectory：multipart filename 带匹配 relative_path 前缀时不重命名为 文件夹名_原文件名。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"webkit-folder-{uuid.uuid4().hex[:8]}"
        try:
            # 1) 一级文件夹：filename="folder/report.txt" + relative_path="folder"
            resp_top = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": folder},
                files={"file": (f"{folder}/report.txt", b"top", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp_top.status_code == 200, resp_top.text
            top_data = resp_top.json()["data"]
            expected_top = os.path.join(workspace_root, folder, "report.txt")
            assert os.path.normpath(top_data["path"]) == os.path.normpath(expected_top)
            assert top_data["name"] == "report.txt"
            assert top_data["stored_name"] == "report.txt"
            assert os.path.isfile(expected_top)

            # 2) 多级嵌套目录：filename="folder/sub/deep/notes.md" + relative_path="folder/sub/deep"
            resp_nested = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/sub/deep"},
                files={"file": (f"{folder}/sub/deep/notes.md", b"nested", "text/markdown")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp_nested.status_code == 200, resp_nested.text
            nested_data = resp_nested.json()["data"]
            expected_nested = os.path.join(workspace_root, folder, "sub", "deep", "notes.md")
            assert os.path.normpath(nested_data["path"]) == os.path.normpath(expected_nested)
            assert nested_data["name"] == "notes.md"
            assert nested_data["stored_name"] == "notes.md"
            assert os.path.isfile(expected_nested)

            # 3) 前缀不匹配时保持原清洗语义（不静默丢弃不匹配路径）
            resp_mismatch = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/sub"},
                files={"file": ("other/raw.txt", b"mismatch", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp_mismatch.status_code == 200, resp_mismatch.text
            assert resp_mismatch.json()["data"]["stored_name"] == "other_raw.txt"

            # 4) POSIX 文件名自身含反斜杠时，仍能正确剥离 `/` 目录前缀（仅把文件名里的 `\` 清洗为 `_`）
            resp_backslash_name = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/sub"},
                files={"file": (f"{folder}/sub/Q1\\Q2.pdf", b"bs", "application/pdf")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp_backslash_name.status_code == 200, resp_backslash_name.text
            assert resp_backslash_name.json()["data"]["stored_name"] == "Q1_Q2.pdf"

            # 5) 兼容 Windows 反斜杠风格目录前缀
            resp_win_prefix = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/sub"},
                files={"file": (f"{folder}\\sub\\win.txt", b"win", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp_win_prefix.status_code == 200, resp_win_prefix.text
            assert resp_win_prefix.json()["data"]["stored_name"] == "win.txt"

            # 6) 剥离前缀后仍走扩展名黑名单（含尾随空格绕过防护）
            resp_forbidden = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/sub"},
                files={"file": (f"{folder}/sub/evil.php ", b"<?php", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp_forbidden.status_code == 403, resp_forbidden.text
        finally:
            shutil.rmtree(os.path.join(workspace_root, folder), ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_relative_path_rejects_escape_symlink_and_too_deep(db_session, valid_api_key):
    """relative_path 的边界：穿越 / 绝对路径 / 隐藏目录 / 层级过深 / 软链目录一律拒绝。"""
    outside_dir = tempfile.mkdtemp(prefix="upload-escape-")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        link_name = f"escape-{uuid.uuid4().hex[:8]}"
        os.symlink(outside_dir, os.path.join(workspace_root, link_name))
        try:
            cases = [
                ("../../evil", 400),
                ("/etc/evil", 400),
                (".hidden/evil", 400),
                ("/".join(["deep"] * 21), 400),
                ("bad\x00name", 400),
                ("x" * 256, 400),
                ("/".join(["p" * 60] * 20), 400),
                (link_name, 409),
                # 系统保留目录不能当上传目标：它们在工作区列表里本来就是隐藏的，
                # 写进 public/docs 还会被容器内的只读挂载遮住（等于丢文件）
                ("public", 400),
                ("public/docs", 400),
                ("personal-skills", 400),
            ]
            for relative_path, expected_status in cases:
                resp = await client.post(
                    "/api/v1/chat/fs/upload",
                    params={"parent_path": workspace_root, "relative_path": relative_path},
                    files={"file": ("evil.txt", b"evil", "text/plain")},
                    headers={"X-API-Key": valid_api_key},
                )
                assert resp.status_code == expected_status, (relative_path, resp.text)
            # 软链目标目录里绝不能出现文件
            assert os.listdir(outside_dir) == []
        finally:
            link_path = os.path.join(workspace_root, link_name)
            if os.path.islink(link_path):
                os.unlink(link_path)
            shutil.rmtree(outside_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_rejected_request_leaves_no_empty_dir(db_session, valid_api_key):
    """被拒绝的上传不能在工作区留空目录（403/413 必须在建目录之前判掉）。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"noleak-{uuid.uuid4().hex[:8]}"
        try:
            resp = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/scripts"},
                files={"file": ("build.sh", b"#!/bin/sh\n", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 403, resp.text
            assert not os.path.exists(os.path.join(workspace_root, folder)), (
                "被扩展名校验拒绝的上传仍创建了目录"
            )
        finally:
            shutil.rmtree(os.path.join(workspace_root, folder), ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_oversize_file_leaves_no_empty_dir(db_session, valid_api_key, monkeypatch):
    """落盘阶段才失败的 413（单文件超限）也不能留下这次新建的空目录。"""
    from app.api.v1.endpoints import fs as fs_module

    monkeypatch.setattr(fs_module, "_workspace_upload_max_bytes", lambda: 16)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"oversize-{uuid.uuid4().hex[:8]}"
        try:
            resp = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": f"{folder}/assets"},
                files={"file": ("big.bin", b"x" * 64, "application/octet-stream")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 413, resp.text
            assert not os.path.exists(os.path.join(workspace_root, folder)), (
                "单文件超限被拒后仍留下了空目录"
            )
        finally:
            shutil.rmtree(os.path.join(workspace_root, folder), ignore_errors=True)


@pytest.mark.asyncio
async def test_list_hides_internal_sandbox_dirs_in_private_root(db_session, valid_api_key):
    """私有根下的 public / personal-skills 是沙箱内部目录，列表里隐藏但 URL 直达仍可用。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        created = []
        try:
            for name in ("public", "personal-skills"):
                path = os.path.join(workspace_root, name)
                if not os.path.isdir(path):
                    os.makedirs(path, exist_ok=True)
                    created.append(path)
            marker = f"keep-{uuid.uuid4().hex[:8]}"
            os.makedirs(os.path.join(workspace_root, marker), exist_ok=True)
            created.append(os.path.join(workspace_root, marker))

            resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": workspace_root},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 200, resp.text
            names = {item["name"] for item in resp.json()["data"]["items"]}
            assert "public" not in names, "public 是空挂载点，不该出现在「我的目录」"
            assert "personal-skills" not in names, "personal-skills 是历史布局，不该出现"
            assert marker in names, "正常目录不能被误过滤"

            # 隐藏只作用于列表：直接按路径浏览仍然可用（AI 会在容器里用到 public/docs）
            direct = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": os.path.join(workspace_root, "public")},
                headers={"X-API-Key": valid_api_key},
            )
            assert direct.status_code == 200, direct.text
        finally:
            for path in created:
                shutil.rmtree(path, ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_failure_keeps_preexisting_empty_dirs(db_session, valid_api_key, monkeypatch):
    """上传失败只回滚本次新建的目录，用户原有的空目录一个都不能删。"""
    from app.api.v1.endpoints import fs as fs_module

    monkeypatch.setattr(fs_module, "_workspace_upload_max_bytes", lambda: 16)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        top_dir = os.path.join(workspace_root, f"pre-{uuid.uuid4().hex[:8]}")
        preexisting = os.path.join(top_dir, "assets")
        os.makedirs(preexisting, exist_ok=True)
        try:
            resp = await client.post(
                "/api/v1/chat/fs/upload",
                # 复用用户已经建好的空目录：上传失败后它必须还在
                params={
                    "parent_path": workspace_root,
                    "relative_path": os.path.relpath(preexisting, workspace_root),
                },
                files={"file": ("big.bin", b"x" * 64, "application/octet-stream")},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 413, resp.text
            assert os.path.isdir(preexisting), "上传失败把用户原有的空目录删掉了"
        finally:
            shutil.rmtree(top_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_segment_length_matches_create_entry(db_session, valid_api_key):
    """段长口径必须与 create-entry 一致：建得出来的目录名，文件夹上传也必须传得进去。

    回归的背景：create-entry 曾按**字符**判 200，文件夹上传按**字节**判 200，
    70 个中文字的目录名（210 字节）能建出来却传不进去，中文用户必踩。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        name70 = "文" * 70  # 70 字符 / 210 字节：NAME_MAX(255 字节) 之内，两边都必须放行
        too_long = "文" * 90  # 270 字节：NAME_MAX 之外，两边都必须 400（而不是 500）
        created = []
        try:
            create_ok = await client.post(
                "/api/v1/chat/fs/create-entry",
                json={"parent_path": workspace_root, "name": name70, "kind": "dir"},
                headers={"X-API-Key": valid_api_key},
            )
            assert create_ok.status_code == 200, create_ok.text
            created.append(os.path.join(workspace_root, name70))

            upload_ok = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": name70},
                files={"file": ("a.txt", b"hi", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert upload_ok.status_code == 200, (
                "create-entry 能建出来的目录名，文件夹上传却被拒：" + upload_ok.text
            )
            assert os.path.isfile(os.path.join(workspace_root, name70, "a.txt"))

            create_too_long = await client.post(
                "/api/v1/chat/fs/create-entry",
                json={"parent_path": workspace_root, "name": too_long, "kind": "dir"},
                headers={"X-API-Key": valid_api_key},
            )
            assert create_too_long.status_code == 400, create_too_long.text

            upload_too_long = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": too_long},
                files={"file": ("a.txt", b"hi", "text/plain")},
                headers={"X-API-Key": valid_api_key},
            )
            assert upload_too_long.status_code == 400, upload_too_long.text
        finally:
            for path in created:
                shutil.rmtree(path, ignore_errors=True)


@pytest.mark.asyncio
async def test_upload_reserved_top_dir_only_blocked_at_private_root(db_session, valid_api_key):
    """保留名只拦「工作区根的直接子目录」：用户自己的 `<项目>/public/` 必须放行。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        project = f"proj-{uuid.uuid4().hex[:8]}"
        project_dir = os.path.join(workspace_root, project)
        os.makedirs(project_dir, exist_ok=True)
        try:
            # 根下的 public：拒绝（列表里也看不到，写进 public/docs 还会被容器只读挂载遮住）
            at_root = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": workspace_root, "relative_path": "public"},
                files={"file": ("index.html", b"<html/>", "text/html")},
                headers={"X-API-Key": valid_api_key},
            )
            assert at_root.status_code == 400, at_root.text

            # 项目目录下的 public：是用户自己的目录，必须能传
            nested = await client.post(
                "/api/v1/chat/fs/upload",
                params={"parent_path": project_dir, "relative_path": "public"},
                files={"file": ("index.html", b"<html/>", "text/html")},
                headers={"X-API-Key": valid_api_key},
            )
            assert nested.status_code == 200, nested.text
            assert os.path.isfile(os.path.join(project_dir, "public", "index.html"))
        finally:
            shutil.rmtree(project_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_admin_view_hides_internal_dirs_in_other_user_root(
    db_session, valid_api_key, admin_api_key
):
    """管理员浏览他人工作区时也要隐藏沙箱内部目录，两边看到的东西必须一致。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        created = []
        try:
            for name in ("public", "personal-skills"):
                path = os.path.join(workspace_root, name)
                if not os.path.isdir(path):
                    os.makedirs(path, exist_ok=True)
                    created.append(path)
            marker = f"admin-look-{uuid.uuid4().hex[:8]}"
            os.makedirs(os.path.join(workspace_root, marker), exist_ok=True)
            created.append(os.path.join(workspace_root, marker))

            resp = await client.get(
                "/api/v1/chat/fs/list",
                params={"path": workspace_root},
                headers={"X-API-Key": admin_api_key},
            )
            assert resp.status_code == 200, resp.text
            names = {item["name"] for item in resp.json()["data"]["items"]}
            assert "public" not in names, "管理员在普通用户根下仍看到了 public"
            assert "personal-skills" not in names
            assert marker in names
        finally:
            for path in created:
                shutil.rmtree(path, ignore_errors=True)


@pytest.mark.asyncio
async def test_search_skips_hidden_internal_dirs_in_private_root(db_session, valid_api_key):
    """列表里隐藏的内部目录，搜索也不能命中（否则「搜得到、列不出」）。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        marker = f"hiddenprobe{uuid.uuid4().hex[:8]}"
        inside = os.path.join(workspace_root, "personal-skills")
        created_dir = not os.path.isdir(inside)
        target = os.path.join(inside, marker)
        try:
            os.makedirs(inside, exist_ok=True)
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("probe")
            resp = await client.get(
                "/api/v1/chat/fs/search",
                params={"q": marker, "path": workspace_root},
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 200, resp.text
            paths = [item["path"] for item in resp.json()["data"]["items"]]
            assert all("personal-skills" not in path for path in paths), paths
        finally:
            try:
                os.remove(target)
            except OSError:
                pass
            if created_dir:
                shutil.rmtree(inside, ignore_errors=True)


def test_dir_file_count_is_cached_for_a_second(monkeypatch):
    """同一目录的文件数在 1 秒内复用：文件夹上传的 N 个请求不该各扫一遍子树。

    口径不变（仍是父目录累计、不跟随软链、stop_above 提前返回），只是把「多久重算一次」
    从「每个请求」放宽到「每秒一次」；代价是刚删完大量文件后最多 1 秒内仍可能拒 413。
    """
    # 计数与短缓存已下沉到 `app/core/upload_limits.py`（HTTP 端点与 AI 工具共用），
    # 所以这里直接对那个模块打补丁，而不是对 endpoint 模块。
    from app.core import upload_limits as limits_module

    calls = []

    def fake_count(directory, *, stop_above=None):
        calls.append(directory)
        return 7

    limits_module._count_files_cache.clear()
    monkeypatch.setattr(limits_module, "count_files_under", fake_count)
    target = tempfile.mkdtemp(prefix="count-cache-")
    other = os.path.join(target, "sub")
    os.makedirs(other)
    try:
        assert limits_module.count_files_for_limit(target) == 7
        assert limits_module.count_files_for_limit(target) == 7
        assert len(calls) == 1, "同一目录 1 秒内应复用缓存，而不是每个文件重扫一遍"

        assert limits_module.count_files_for_limit(other) == 7
        assert len(calls) == 2, "不同目录必须各算各的"

        monkeypatch.setattr(limits_module, "COUNT_FILES_CACHE_TTL_SECONDS", 0.0)
        assert limits_module.count_files_for_limit(target) == 7
        assert len(calls) == 3, "TTL 过期后必须重新计数（否则删完文件会一直拒上传）"
    finally:
        limits_module._count_files_cache.clear()
        shutil.rmtree(target, ignore_errors=True)


@pytest.mark.asyncio
async def test_folder_upload_scans_dir_count_once_per_second(db_session, valid_api_key, monkeypatch):
    """端到端：文件夹上传 3 个文件只触发一次目录计数（O(N²) → O(N)）。"""
    from app.core import upload_limits as limits_module

    calls = []
    real_count = limits_module.count_files_under

    def counting(directory, *, stop_above=None):
        calls.append(directory)
        return real_count(directory, stop_above=stop_above)

    limits_module._count_files_cache.clear()
    monkeypatch.setattr(limits_module, "count_files_under", counting)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"count-once-{uuid.uuid4().hex[:8]}"
        try:
            for name in ("a.txt", "b.txt", "c.txt"):
                resp = await client.post(
                    "/api/v1/chat/fs/upload",
                    params={"parent_path": workspace_root, "relative_path": folder},
                    files={"file": (name, b"x", "text/plain")},
                    headers={"X-API-Key": valid_api_key},
                )
                assert resp.status_code == 200, resp.text
            assert len(calls) == 1, f"同一目录被重复扫描 {len(calls)} 次（应为 1）"
        finally:
            limits_module._count_files_cache.clear()
            shutil.rmtree(os.path.join(workspace_root, folder), ignore_errors=True)


@pytest.mark.asyncio
async def test_concurrent_folder_upload_to_same_new_dir(db_session, valid_api_key):
    """并发上传到同一个「还不存在」的目录：全部成功、文件齐全、不留半成品目录。

    真实场景是前端队列并发 3 往同一个新文件夹里写。这里断言两件事：
    ① 并发的 makedirs 不会互相踩（一个建、另一个看到已存在）；
    ② 计数缓存在并发下不会让上限判定崩掉，也不会把目录建乱。
    """
    import asyncio

    from app.core import upload_limits as limits_module

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        workspace_root = os.path.normpath(get_user_private_workspace_root(me_resp.json()["data"]))
        os.makedirs(workspace_root, exist_ok=True)
        folder = f"concurrent-{uuid.uuid4().hex[:8]}"
        names = [f"part{i}.txt" for i in range(6)]
        limits_module._count_files_cache.clear()
        try:
            responses = await asyncio.gather(
                *[
                    client.post(
                        "/api/v1/chat/fs/upload",
                        params={
                            "parent_path": workspace_root,
                            "relative_path": f"{folder}/assets",
                        },
                        files={"file": (name, b"x", "text/plain")},
                        headers={"X-API-Key": valid_api_key},
                    )
                    for name in names
                ]
            )
            assert [r.status_code for r in responses] == [200] * len(names), [
                (r.status_code, r.text) for r in responses
            ]
            landed = os.path.join(workspace_root, folder, "assets")
            assert sorted(os.listdir(landed)) == sorted(names)
        finally:
            limits_module._count_files_cache.clear()
            shutil.rmtree(os.path.join(workspace_root, folder), ignore_errors=True)
