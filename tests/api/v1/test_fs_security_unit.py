"""无外部基础设施依赖的 fs 端点单元测试：验证保留目录保护、被禁技能过滤与线程池路径。"""

from __future__ import annotations

import os
import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import fs as fs_module
from app.utils import fs_access, fs_trash


pytestmark = pytest.mark.no_infrastructure


def _setup_fake_fs(tmp_path, monkeypatch):
    data_base = tmp_path / "data"
    public_docs = data_base / "docs"
    public_branding = data_base / "branding"
    platform_uploads = data_base / "uploads"
    skills_root = tmp_path / "platform_skills"
    workspaces_root = data_base / "agent_workspaces"
    alice_root = workspaces_root / "u1_alice"
    bob_root = workspaces_root / "u2_bob"

    for d in (
        public_docs,
        public_branding,
        platform_uploads,
        skills_root / "alpha-skill",
        skills_root / "secret-skill",
        alice_root / "docs",
        alice_root / "uploads",
        alice_root / ".trash",
        alice_root / "my-proj" / "docs",
        bob_root,
    ):
        d.mkdir(parents=True, exist_ok=True)

    (skills_root / "alpha-skill" / "SKILL.md").write_text("# alpha", encoding="utf-8")
    (skills_root / "secret-skill" / "SKILL.md").write_text("# secret", encoding="utf-8")
    (public_docs / "guide.md").write_text("# guide", encoding="utf-8")
    (alice_root / "my-proj" / "docs" / "note.md").write_text("hi", encoding="utf-8")

    alice_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    admin_info = {"user_id": 99, "user_name": "admin", "role": "admin"}

    def fake_private_root(user_info):
        if not user_info:
            return None
        uid = user_info.get("user_id")
        if uid == 1:
            return str(alice_root)
        if uid == 99:
            return str(workspaces_root / "u99_admin")
        return None

    monkeypatch.setattr(fs_module, "get_base_dir", lambda: str(data_base))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_base))
    # `agent_workspaces` 归属推断已下沉到 `app/utils/fs_trash.py`，它自己持有 data 根函数
    # 引用，所以这条也要一起打补丁（否则会在真实 data 目录上判归属）。
    monkeypatch.setattr(fs_trash, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(fs_access, "get_platform_skills_root", lambda: str(skills_root))
    monkeypatch.setattr(fs_access, "get_user_private_workspace_root", fake_private_root)
    monkeypatch.setattr(fs_module, "get_user_private_workspace_root", fake_private_root)
    monkeypatch.setattr(fs_trash, "get_user_private_workspace_root", fake_private_root)

    def fake_forbidden(path, user_info):
        return (not fs_access.is_fs_admin(user_info)) and ("secret-skill" in str(path))

    monkeypatch.setattr(fs_access, "is_forbidden_platform_skill_path", fake_forbidden)
    monkeypatch.setattr(fs_module, "is_forbidden_platform_skill_path", fake_forbidden)

    return {
        "data_base": data_base,
        "public_docs": public_docs,
        "skills_root": skills_root,
        "workspaces_root": workspaces_root,
        "alice_root": alice_root,
        "bob_root": bob_root,
        "alice_info": alice_info,
        "admin_info": admin_info,
    }


@pytest.mark.asyncio
async def test_delete_and_rename_block_roots_and_reserved_dirs_but_allow_nested(tmp_path, monkeypatch):
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    admin = env["admin_info"]

    # 普通用户：工作区根目录与根级 docs / uploads / .trash 均被拦截
    for protected in (
        env["alice_root"],
        env["alice_root"] / "docs",
        env["alice_root"] / "uploads",
        env["alice_root"] / ".trash",
    ):
        with pytest.raises(HTTPException) as exc:
            await fs_module.delete_fs_entry(fs_module.FileDeleteRequest(path=str(protected)), user_info=alice)
        assert exc.value.status_code == 400

        with pytest.raises(HTTPException) as exc:
            await fs_module.rename_fs_entry(
                fs_module.FileRenameRequest(path=str(protected), new_name="renamed_x"),
                user_info=alice,
            )
        assert exc.value.status_code == 400

    # 管理员：公共根目录、agent_workspaces、任意用户根目录均被拦截
    for protected in (
        env["data_base"],
        # data 根下的平台级 uploads 与前端 WORKSPACE_ROOT_PROTECTED_NAMES 同口径保护
        env["data_base"] / "uploads",
        env["public_docs"],
        env["workspaces_root"],
        env["alice_root"],
        env["bob_root"],
        env["alice_root"] / "docs",
    ):
        with pytest.raises(HTTPException) as exc:
            await fs_module.delete_fs_entry(fs_module.FileDeleteRequest(path=str(protected)), user_info=admin)
        assert exc.value.status_code == 400

    # 子项目下的同名 docs 目录允许正常删除（不误伤）
    nested_docs = env["alice_root"] / "my-proj" / "docs"
    res = await fs_module.delete_fs_entry(fs_module.FileDeleteRequest(path=str(nested_docs)), user_info=alice)
    assert res.data.trashed_path
    assert not nested_docs.exists()
    assert os.path.isdir(res.data.trashed_path)

    # 清空回收站正常通过线程池执行
    emptied = await fs_module.empty_trash(user_info=alice)
    assert emptied.data.deleted_count >= 1
    assert not os.path.exists(res.data.trashed_path)


@pytest.mark.asyncio
async def test_list_and_search_hide_forbidden_platform_skills_for_regular_user(tmp_path, monkeypatch):
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    admin = env["admin_info"]
    skills_root = str(env["skills_root"])

    # 该函数返回 (items, hidden_count)；按 list 遍历会把 hidden_count 也当成条目
    alice_items, _ = fs_module._list_directory_entries(skills_root, alice)
    alice_names = [i.name for i in alice_items]
    assert "alpha-skill" in alice_names
    assert "secret-skill" not in alice_names

    admin_items, _ = fs_module._list_directory_entries(skills_root, admin)
    admin_names = [i.name for i in admin_items]
    assert "alpha-skill" in admin_names
    assert "secret-skill" in admin_names

    alice_search = await fs_module.search_files(q="secret", path=skills_root, max_results=50, user_info=alice)
    assert alice_search.data.items == []

    alice_search_alpha = await fs_module.search_files(q="alpha", path=skills_root, max_results=50, user_info=alice)
    assert any(i.name == "alpha-skill" for i in alice_search_alpha.data.items)

    admin_search = await fs_module.search_files(q="secret", path=skills_root, max_results=50, user_info=admin)
    assert any(i.name == "secret-skill" for i in admin_search.data.items)


@pytest.mark.asyncio
async def test_copy_to_workspace_runs_via_threadpool_and_preserves_content(tmp_path, monkeypatch):
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    src = env["public_docs"] / "guide.md"

    res = await fs_module.copy_to_workspace(
        fs_module.CopyToWorkspaceRequest(source_path=str(src)),
        user_info=alice,
    )
    assert res.data.name == "guide.md"
    assert os.path.isfile(res.data.path)
    with open(res.data.path, "r", encoding="utf-8") as fh:
        assert fh.read() == "# guide"


@pytest.mark.asyncio
async def test_trash_subtree_blocks_mutations_and_restores_to_original_dir(tmp_path, monkeypatch):
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    nested_dir = env["alice_root"] / "my-proj" / "docs"
    note_file = nested_dir / "note.md"
    assert note_file.is_file()

    # 删除后记录原目录元数据
    deleted = await fs_module.delete_fs_entry(
        fs_module.FileDeleteRequest(path=str(note_file)),
        user_info=alice,
    )
    trashed_path = deleted.data.trashed_path
    assert trashed_path and os.path.isfile(trashed_path)

    # 回收站子树禁止再次删除、重命名、移动、新建、复制到回收站
    with pytest.raises(HTTPException) as exc:
        await fs_module.delete_fs_entry(fs_module.FileDeleteRequest(path=trashed_path), user_info=alice)
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        await fs_module.rename_fs_entry(
            fs_module.FileRenameRequest(path=trashed_path, new_name="x.md"),
            user_info=alice,
        )
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        await fs_module.create_fs_entry(
            fs_module.FileEntryCreateRequest(parent_path=str(env["alice_root"] / ".trash"), name="bad.txt", kind="file"),
            user_info=alice,
        )
    assert exc.value.status_code == 403

    # 恢复应优先回到原目录 my-proj/docs
    restored = await fs_module.restore_fs_entry(
        fs_module.FileDeleteRequest(path=trashed_path),
        user_info=alice,
    )
    assert restored.data.restored_to_original_dir is True
    assert os.path.normpath(restored.data.path) == os.path.normpath(str(note_file))
    assert note_file.is_file()


@pytest.mark.asyncio
async def test_admin_delete_other_user_file_goes_to_owner_trash_and_restores_to_owner(tmp_path, monkeypatch):
    env = _setup_fake_fs(tmp_path, monkeypatch)
    admin = env["admin_info"]
    bob_file = env["bob_root"] / "bob-report.md"
    bob_file.write_text("# bob", encoding="utf-8")

    deleted = await fs_module.delete_fs_entry(
        fs_module.FileDeleteRequest(path=str(bob_file)),
        user_info=admin,
    )
    # 必须落在 bob 自己的 .trash，绝不能落进管理员的回收站
    assert str(env["bob_root"] / ".trash") in deleted.data.trashed_path
    assert "u99_admin" not in deleted.data.trashed_path

    restored = await fs_module.restore_fs_entry(
        fs_module.FileDeleteRequest(path=deleted.data.trashed_path),
        user_info=admin,
    )
    assert os.path.normpath(restored.data.path) == os.path.normpath(str(bob_file))
    assert bob_file.is_file()


@pytest.mark.asyncio
async def test_move_batch_download_usage_search_and_recent_cleanup(tmp_path, monkeypatch):
    import zipfile

    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    src_file = env["alice_root"] / "my-proj" / "docs" / "note.md"
    target_dir = env["alice_root"] / "docs"

    # 1. 移动文件
    moved = await fs_module.move_fs_entry(
        fs_module.FileMoveRequest(path=str(src_file), target_dir=str(target_dir)),
        user_info=alice,
    )
    moved_path = moved.data.path
    assert os.path.isfile(moved_path)
    assert not src_file.exists()

    # 禁止将目录移入自身子目录
    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(
                path=str(env["alice_root"] / "my-proj"),
                target_dir=str(env["alice_root"] / "my-proj" / "docs"),
            ),
            user_info=alice,
        )
    assert exc.value.status_code == 400

    # 2. 打包下载（含文件与目录）
    resp = await fs_module.batch_download_files(
        fs_module.BatchDownloadRequest(paths=[moved_path], archive_name="pack"),
        user_info=alice,
    )
    zip_path = resp.path
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            assert "note.md" in zf.namelist()
    finally:
        fs_module._cleanup_temp_file(zip_path)

    # 3. 工作区容量与上传上限统计
    usage = await fs_module.get_workspace_usage(refresh=True, user_info=alice)
    assert usage.data.file_count >= 1
    assert usage.data.total_bytes >= 2
    assert usage.data.upload_max_bytes > 0

    # 4. 搜索自动跳过 node_modules 等噪音目录
    nm_dir = env["alice_root"] / "my-proj" / "node_modules" / "pkg"
    nm_dir.mkdir(parents=True, exist_ok=True)
    (nm_dir / "noise_target.js").write_text("console.log(1)", encoding="utf-8")
    search_res = await fs_module.search_files(q="noise_target", path=str(env["alice_root"]), max_results=50, user_info=alice)
    assert search_res.data.items == []

    # 5. 最近文件自动剔除已不存在的僵尸条目
    cleaned = fs_module._sanitize_workspace_recent_files(
        [
            fs_module.WorkspaceRecentFileItem(path=moved_path, name="note.md", mtime=10.0),
            fs_module.WorkspaceRecentFileItem(path=str(env["alice_root"] / "deleted_ghost.md"), name="deleted_ghost.md", mtime=11.0),
        ],
        alice,
    )
    assert [item.name for item in cleaned] == ["note.md"]

    # 6. 公共技能目录里的 .py 脚本允许复制到本人工作区
    skill_py = env["skills_root"] / "alpha-skill" / "helper.py"
    skill_py.write_text("print('ok')", encoding="utf-8")
    copied = await fs_module.copy_to_workspace(
        fs_module.CopyToWorkspaceRequest(source_path=str(skill_py)),
        user_info=alice,
    )
    assert os.path.isfile(copied.data.path)
    assert copied.data.name.endswith(".py")

    # 7. 悬空符号链接可正常删除，不报 404
    dangling = env["alice_root"] / "dangling_link.txt"
    os.symlink(str(env["alice_root"] / "nonexistent_target.txt"), str(dangling))
    del_link = await fs_module.delete_fs_entry(
        fs_module.FileDeleteRequest(path=str(dangling)),
        user_info=alice,
    )
    assert del_link.data.trashed_path
    assert not os.path.lexists(str(dangling))


@pytest.mark.asyncio
async def test_symlink_dir_target_cannot_escape_workspace_and_trash_meta_is_thread_safe(tmp_path, monkeypatch):
    import asyncio
    from io import BytesIO
    from fastapi import UploadFile

    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    outside_dir = tmp_path / "outside_secret"
    outside_dir.mkdir(parents=True, exist_ok=True)

    # 1. 工作区内的符号链接指向外部目录：upload / move target_dir 必须一律 403 拦截
    evil_link_dir = env["alice_root"] / "evil_dir"
    os.symlink(str(outside_dir), str(evil_link_dir))

    upload_file = UploadFile(filename="pwn.txt", file=BytesIO(b"nope"))
    with pytest.raises(HTTPException) as exc:
        await fs_module.upload_to_workspace(
            parent_path=str(evil_link_dir),
            file=upload_file,
            user_info=alice,
        )
    assert exc.value.status_code == 403
    assert not (outside_dir / "pwn.txt").exists()

    legit_file = env["alice_root"] / "docs" / "safe.txt"
    legit_file.write_text("safe", encoding="utf-8")
    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(legit_file), target_dir=str(evil_link_dir)),
            user_info=alice,
        )
    assert exc.value.status_code == 403
    assert legit_file.is_file()

    # 2. 并发删除多个文件，.trash_meta.json 加锁后所有原目录元数据必须完整不丢失
    sub_dir = env["alice_root"] / "docs" / "concurrent_batch"
    sub_dir.mkdir(parents=True, exist_ok=True)
    batch_files = []
    for idx in range(8):
        fp = sub_dir / f"item_{idx}.txt"
        fp.write_text(f"body-{idx}", encoding="utf-8")
        batch_files.append(fp)

    results = await asyncio.gather(
        *[
            fs_module.delete_fs_entry(fs_module.FileDeleteRequest(path=str(fp)), user_info=alice)
            for fp in batch_files
        ]
    )
    trashed_paths = [r.data.trashed_path for r in results]
    restored_list = await asyncio.gather(
        *[
            fs_module.restore_fs_entry(fs_module.FileDeleteRequest(path=tp), user_info=alice)
            for tp in trashed_paths
        ]
    )
    assert all(r.data.restored_to_original_dir for r in restored_list)
    assert all(fp.is_file() for fp in batch_files)


@pytest.mark.asyncio
async def test_batch_download_blocks_symlink_escape_but_allows_normal_files(tmp_path, monkeypatch):
    """工作区内的软链不得把打包下载引到 data 之外（沙箱外逃）。"""
    import zipfile

    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("TOP-SECRET", encoding="utf-8")
    (outside / "od").mkdir()
    (outside / "od" / "p.txt").write_text("PWD", encoding="utf-8")

    link_file = env["alice_root"] / "innocent.txt"
    os.symlink(str(outside / "secret.txt"), str(link_file))
    link_dir = env["alice_root"] / "proj"
    os.symlink(str(outside / "od"), str(link_dir))

    for target in (link_file, link_dir):
        with pytest.raises(HTTPException) as exc:
            await fs_module.batch_download_files(
                fs_module.BatchDownloadRequest(paths=[str(target)]),
                user_info=alice,
            )
        assert exc.value.status_code == 403

    ok_file = env["alice_root"] / "my-proj" / "docs" / "note.md"
    resp = await fs_module.batch_download_files(
        fs_module.BatchDownloadRequest(paths=[str(ok_file)]),
        user_info=alice,
    )
    try:
        with zipfile.ZipFile(resp.path, "r") as zf:
            assert zf.namelist() == ["note.md"]
    finally:
        fs_module._cleanup_temp_file(resp.path)


def test_batch_download_cleans_temp_zip_even_on_unsatisfiable_range():
    """416 / 客户端断连不会执行 background 任务，临时 ZIP 仍必须被清理。"""
    import tempfile

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    holder: dict[str, str] = {}

    @app.get("/dl")
    def _download():  # pragma: no cover - 仅用于驱动响应对象
        fd, path = tempfile.mkstemp(prefix="workspace_dl_probe_", suffix=".zip")
        os.write(fd, b"x" * 128)
        os.close(fd)
        holder["path"] = path
        return fs_module._CleanupFileResponse(path, media_type="application/zip", filename="probe.zip")

    client = TestClient(app)
    ranged = client.get("/dl", headers={"Range": "bytes=999999-1000000"})
    assert ranged.status_code == 416
    assert not os.path.exists(holder["path"]), "416 后临时 ZIP 残留"

    normal = client.get("/dl")
    assert normal.status_code == 200
    assert not os.path.exists(holder["path"]), "正常下载后临时 ZIP 残留"


@pytest.mark.asyncio
async def test_restore_keeps_trash_meta_when_move_fails(tmp_path, monkeypatch):
    """恢复失败时不得丢掉原目录记录，否则该条目永久无法回到原目录。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    note = env["alice_root"] / "my-proj" / "docs" / "note.md"

    deleted = await fs_module.delete_fs_entry(
        fs_module.FileDeleteRequest(path=str(note)), user_info=alice
    )
    trashed_path = deleted.data.trashed_path
    trash_root = str(env["alice_root"] / ".trash")
    trashed_name = os.path.basename(trashed_path)
    assert fs_module._peek_trash_meta(trash_root, trashed_name)

    real_move = fs_module._move_entry_exclusive_sync

    def _boom(*args, **kwargs):
        raise OSError("simulated move failure")

    monkeypatch.setattr(fs_module, "_move_entry_exclusive_sync", _boom)
    with pytest.raises(HTTPException) as exc:
        await fs_module.restore_fs_entry(fs_module.FileDeleteRequest(path=trashed_path), user_info=alice)
    assert exc.value.status_code == 500
    monkeypatch.setattr(fs_module, "_move_entry_exclusive_sync", real_move)

    assert fs_module._peek_trash_meta(trash_root, trashed_name), "恢复失败后元数据被误删"

    restored = await fs_module.restore_fs_entry(
        fs_module.FileDeleteRequest(path=trashed_path), user_info=alice
    )
    assert restored.data.restored_to_original_dir is True
    assert os.path.normpath(restored.data.path) == os.path.normpath(str(note))
    assert not fs_module._peek_trash_meta(trash_root, trashed_name)


@pytest.mark.asyncio
async def test_move_entry_never_overwrites_and_blocks_public_source(tmp_path, monkeypatch):
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    admin = env["admin_info"]
    dst_dir = env["alice_root"] / "uploads"
    src = env["alice_root"] / "docs" / "same.txt"
    src.write_text("SRC", encoding="utf-8")
    existing = dst_dir / "same.txt"
    existing.write_text("EXISTING", encoding="utf-8")

    # 底层同步移动：同名即 FileExistsError，绝不静默替换
    with pytest.raises(FileExistsError):
        fs_module._move_entry_exclusive_sync(str(src), str(dst_dir), "same.txt")
    assert existing.read_text(encoding="utf-8") == "EXISTING"
    assert src.is_file()

    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(src), target_dir=str(dst_dir)), user_info=alice
        )
    assert exc.value.status_code == 409
    assert existing.read_text(encoding="utf-8") == "EXISTING"

    # 公共目录是只读资源：admin 也不能把它移进私有工作区
    admin_root = env["workspaces_root"] / "u99_admin"
    admin_root.mkdir(parents=True, exist_ok=True)
    public_file = env["public_docs"] / "guide.md"
    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(public_file), target_dir=str(admin_root)),
            user_info=admin,
        )
    assert exc.value.status_code == 403
    assert public_file.is_file()


@pytest.mark.asyncio
async def test_owner_resolution_and_empty_trash_survive_symlinked_data_base(tmp_path, monkeypatch):
    """data 基础目录是软链时，归属推断 / 回收站保护 / 按归属清空仍必须正确。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alias = tmp_path / "alias"
    os.symlink(str(tmp_path), str(alias))
    monkeypatch.setattr(fs_module, "get_base_dir", lambda: str(alias / "data"))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(alias / "data"))
    # 归属推断住在 `app/utils/fs_trash.py`，它自己持有 data 根函数引用；不给它一起换成
    # 软链路径的话，本用例就测不到「data 根是软链」这个前提（会静默退化成普通路径）。
    monkeypatch.setattr(fs_trash, "get_data_base_dir", lambda: str(alias / "data"))

    user_keys = {1: "u1_alice", 2: "u2_bob", 99: "u99_admin"}

    def alias_private_root(user_info):
        return str(alias / "data" / "agent_workspaces" / user_keys[user_info["user_id"]])

    monkeypatch.setattr(fs_access, "get_user_private_workspace_root", alias_private_root)
    monkeypatch.setattr(fs_module, "get_user_private_workspace_root", alias_private_root)
    # 回收站判定的私有根也下沉了（`fs_trash`），不打这一处，本用例的前提（data 根是软链）
    # 会在回收站那条分支上静默退化。
    monkeypatch.setattr(fs_trash, "get_user_private_workspace_root", alias_private_root)

    admin = env["admin_info"]
    alice = env["alice_info"]
    bob_root = env["bob_root"]
    bob_file = bob_root / "bob-report.md"
    bob_file.write_text("# bob", encoding="utf-8")

    deleted = await fs_module.delete_fs_entry(
        fs_module.FileDeleteRequest(path=str(bob_file)), user_info=admin
    )
    real_trashed = os.path.realpath(deleted.data.trashed_path)
    assert real_trashed.startswith(os.path.realpath(str(bob_root / ".trash")) + os.sep)
    assert "u99_admin" not in real_trashed
    assert fs_module._is_any_trash_path(deleted.data.trashed_path, admin) is True

    # 按归属清空：admin 清他人回收站不会误清自己的
    admin_root = env["workspaces_root"] / "u99_admin"
    admin_root.mkdir(parents=True, exist_ok=True)
    emptied = await fs_module.empty_trash(path=str(bob_root / ".trash"), user_info=admin)
    assert emptied.data.deleted_count == 1
    assert not os.path.exists(real_trashed)

    (bob_root / ".trash").mkdir(parents=True, exist_ok=True)
    (bob_root / ".trash" / "y.txt").write_text("y", encoding="utf-8")
    with pytest.raises(HTTPException) as exc:
        await fs_module.empty_trash(path=str(bob_root / ".trash"), user_info=alice)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_move_entry_checks_team_boundary_before_touching_files(tmp_path, monkeypatch):
    """团队双向边界校验必须在**搬运之前**（review P0 复核的回归用例）。

    历史缺陷：`_assert_team_entry_mutable` 排在 `_move_entry_exclusive_sync` 之后，
    而且 `is_dir=os.path.isdir(norm_source)` 在移动后求值恒为 False —— 结果是
    「子树有只读授权就不许整棵搬走」对目录移动从未生效，且先搬后拒会跳过
    `.versions` 迁移与授权重映射，静默丢权。
    """
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    src = env["alice_root"] / "docs" / "note.md"
    src.write_text("DATA", encoding="utf-8")
    dst_dir = env["alice_root"] / "uploads"

    moved: list[tuple] = []

    def _record_move(*args, **kwargs):
        moved.append(args)
        raise AssertionError("边界校验未通过时不应动到文件")

    async def _deny(*args, **kwargs):
        raise HTTPException(status_code=403, detail="denied by boundary check")

    monkeypatch.setattr(fs_module, "_move_entry_exclusive_sync", _record_move)
    monkeypatch.setattr(fs_module, "_assert_team_entry_mutable", _deny)

    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(src), target_dir=str(dst_dir)),
            user_info=alice,
        )

    assert exc.value.status_code == 403
    assert moved == [], "物理移动发生在边界校验之前"
    assert src.is_file(), "被拒绝的移动不应改变源文件位置"


@pytest.mark.asyncio
async def test_move_entry_computes_is_dir_before_moving(tmp_path, monkeypatch):
    """目录移动要把真实的 `is_dir` 传给边界校验（移动之后求值恒 False）。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    alice = env["alice_info"]
    src_dir = env["alice_root"] / "docs" / "proj"
    src_dir.mkdir(parents=True)
    (src_dir / "a.txt").write_text("A", encoding="utf-8")
    dst_dir = env["alice_root"] / "uploads"

    seen: dict[str, bool] = {}

    async def _capture(source, user_info, db, *, is_dir):
        seen["is_dir"] = is_dir
        raise HTTPException(status_code=403, detail="stop here")

    monkeypatch.setattr(fs_module, "_assert_team_entry_mutable", _capture)

    with pytest.raises(HTTPException):
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(src_dir), target_dir=str(dst_dir)),
            user_info=alice,
        )

    assert seen["is_dir"] is True, "目录移动必须把 is_dir=True 交给边界校验"


def test_write_guard_only_enforces_team_paths(tmp_path, monkeypatch):
    """逐条写权限守卫只对团队路径生效。

    非团队落点由入口 `assert_path_writable(父目录)` 覆盖；若守卫也对私有路径
    逐条判，没有 `role`/`user_id` 的调用方（脚本、单测）会因为解析不出私有根
    被误判成不可写 —— 加固变成误伤（review P0 复核）。
    """
    calls: list[str] = []

    def _fake_writable(path, user_info):
        calls.append(path)
        return False

    monkeypatch.setattr(fs_module, "is_path_writable", _fake_writable)
    guard = fs_module._make_write_guard({"user_id": 1})

    assert guard(str(tmp_path / "docs" / "a.txt")) is True
    assert calls == [], "非团队路径不应进入逐条判定"

    team_like = fs_module.get_team_root()
    assert guard(os.path.join(team_like, "demo-space", "docs", "a.txt")) is False
    assert calls, "团队路径必须逐条走写权限判定"


def _make_team_space(env, slug: str = "demo"):
    """在 fake data 根下造一个团队空间目录，返回 (空间根, space_id)。"""
    team_dir = env["data_base"] / "team" / slug
    (team_dir / "docs").mkdir(parents=True, exist_ok=True)
    (team_dir / "docs" / "a.txt").write_text("A", encoding="utf-8")
    return team_dir, f"space-{slug}"


def _team_user_info(env, space_id: str, slug: str, prefixes: dict[str, str]):
    """带团队 ACL 快照的普通成员（非所有者、非管理员）。"""
    info = dict(env["alice_info"])
    info["fs_acl"] = {
        "spaces": {
            space_id: {
                "slug": slug,
                "name": slug,
                "owner": False,
                "prefixes": prefixes,
            }
        }
    }
    return info


@pytest.mark.asyncio
async def test_team_boundary_allows_exact_write_grant(tmp_path, monkeypatch):
    """被**精确授权** write 的条目，父目录只读也要允许改名/删除/移动。

    授权粒度支持「直接把某个文件/子目录 write 给某人」：这时父目录对他只剩「可进入」，
    若「向上」检查一律要求父目录 write，被授权者连自己那份文件都删不掉（review P1-4）。
    搬动这一条只摘/迁它自己的授权行，不会牵连父目录上别人的授权。
    """
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"docs/a.txt": "write"})
    source = str(space_dir / "docs" / "a.txt")

    # 不抛异常即通过（is_dir=False，走不到需要 DB 的「向下」检查）
    await fs_module._assert_team_entry_mutable(source, member, None, is_dir=False)


@pytest.mark.asyncio
async def test_team_boundary_still_blocks_when_item_itself_is_readonly(tmp_path, monkeypatch):
    """父目录只读、条目本身也只读时仍然 403（H2 原意保持不变）。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"docs/a.txt": "read"})
    source = str(space_dir / "docs" / "a.txt")

    with pytest.raises(HTTPException) as exc:
        await fs_module._assert_team_entry_mutable(source, member, None, is_dir=False)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_team_boundary_allows_when_parent_is_writable(tmp_path, monkeypatch):
    """父目录可写（根 write 授权）时照旧放行，不依赖「条目自身被精确授权」。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"": "write", "docs/a.txt": "read"})
    source = str(space_dir / "docs" / "a.txt")

    await fs_module._assert_team_entry_mutable(source, member, None, is_dir=False)


@pytest.mark.asyncio
async def test_move_rejects_private_file_into_team_space(tmp_path, monkeypatch):
    """私有工作区 → 团队空间：必须 403 且原文件不动（review C3 的正方向）。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"": "write"})
    src = env["alice_root"] / "docs" / "note.md"
    src.write_text("private", encoding="utf-8")

    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(src), target_dir=str(space_dir / "docs")),
            user_info=member,
        )

    assert exc.value.status_code == 403
    assert "个人工作区的文件不能直接移入团队空间" in exc.value.detail
    assert src.is_file(), "被拒绝的移动不得改变源文件位置"


@pytest.mark.asyncio
async def test_move_rejects_into_public_directory(tmp_path, monkeypatch):
    """公共目录是只读资源：管理员也不能把文件移进去（C3 反方向）。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    admin = env["admin_info"]
    src = env["public_docs"] / "guide.md"  # 有现成文件，先复制一份到可移动位置
    movable = env["alice_root"] / "docs" / "movable.md"
    movable.write_text("m", encoding="utf-8")

    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(movable), target_dir=str(env["public_docs"])),
            user_info=admin,
        )

    assert exc.value.status_code == 403
    assert "公共目录" in exc.value.detail
    assert movable.is_file()
    assert src.is_file()


@pytest.mark.asyncio
async def test_move_rejects_cross_team_space(tmp_path, monkeypatch):
    """团队文件只能在**同一个空间内**移动：跨空间一律 403。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_a, space_a_id = _make_team_space(env, "demo-a")
    space_b, space_b_id = _make_team_space(env, "demo-b")
    member = _team_user_info(
        env, space_a_id, space_a.name, {"": "write"}
    )
    member["fs_acl"]["spaces"][space_b_id] = {
        "slug": space_b.name,
        "name": space_b.name,
        "owner": False,
        "prefixes": {"": "write"},
    }

    async def _fake_scope(db, path, user_info):
        norm = os.path.normpath(str(path))
        for slug, sid in ((space_a.name, space_a_id), (space_b.name, space_b_id)):
            marker = os.sep + "team" + os.sep + slug + os.sep
            if marker in norm:
                return sid, norm.split(marker, 1)[1], 1
        return None

    monkeypatch.setattr(fs_module, "_resolve_team_grant_scope", _fake_scope)

    src = space_a / "docs" / "a.txt"
    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(src), target_dir=str(space_b / "docs")),
            user_info=member,
        )

    assert exc.value.status_code == 403
    assert "同一个空间内移动" in exc.value.detail
    assert src.is_file()


@pytest.mark.asyncio
async def test_private_symlink_to_team_cannot_cross_space_or_resolve_team_scope(
    tmp_path, monkeypatch
):
    """私有目录软链指向团队空间目录时：绝不解析成团队 scope，也不得绕过 C3 移入团队空间。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"": "write"})

    link = env["alice_root"] / "docs" / "link_to_team"
    os.symlink(str(space_dir / "docs"), str(link))

    # 1) _resolve_team_grant_scope 对软链一律返回 None
    assert await fs_module._resolve_team_grant_scope(None, str(link), member) is None

    # 2) move_fs_entry 试图把该私有软链移入团队空间必须 403
    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(path=str(link), target_dir=str(space_dir / "docs")),
            user_info=member,
            db=None,
        )
    assert exc.value.status_code == 403
    assert os.path.islink(link)

    # 3) _trash_dir_for 把私有软链归属到个人回收站而不是团队回收站
    trash_dir = fs_module._trash_dir_for(member, source_path=str(link))
    assert os.path.normpath(trash_dir) == os.path.normpath(
        os.path.join(os.path.realpath(str(env["alice_root"])), ".trash")
    )


def test_team_trash_dangling_symlink_context_resolves_by_parent(tmp_path, monkeypatch):
    """团队回收站内的悬空软链必须按父目录解析出团队回收站上下文，不得误报 403。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    owner = _team_user_info(env, space_id, space_dir.name, {"": "write"})
    owner["fs_acl"]["spaces"][space_id]["owner"] = True

    trash_dir = space_dir / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    dangling = trash_dir / "1700000000_deadbeef_broken"
    os.symlink("/nonexistent/target/outside", str(dangling))

    src, owner_root, resolved_trash = fs_module._resolve_trash_entry_context(
        str(dangling), owner
    )
    assert os.path.normpath(src) == os.path.normpath(str(dangling))
    assert os.path.normpath(owner_root) == os.path.normpath(str(space_dir))
    assert os.path.normpath(resolved_trash) == os.path.normpath(str(trash_dir))


@pytest.mark.asyncio
async def test_team_boundary_blocks_dir_under_readonly_parent(tmp_path, monkeypatch):
    """父目录只读/无权时，即使对子目录有 write，目录改名/移动/删除也必须 403（H2）。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"docs/sub": "write"})
    sub = space_dir / "docs" / "sub"
    sub.mkdir(parents=True, exist_ok=True)

    with pytest.raises(HTTPException) as exc:
        await fs_module._assert_team_entry_mutable(str(sub), member, None, is_dir=True)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_team_destination_writable_blocks_preconfigured_readonly_target(
    tmp_path, monkeypatch
):
    """重命名/移动的目标落点若命中预配的只读前缀，必须 403。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(
        env, space_id, space_dir.name, {"": "write", "locked.txt": "read"}
    )
    target = str(space_dir / "locked.txt")

    with pytest.raises(HTTPException) as exc:
        await fs_module._assert_team_destination_writable(
            target, member, None, is_dir=False
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_invalidate_team_grant_caches_distinguishes_non_user_and_user_only(
    monkeypatch,
):
    """部门/角色授权变更必须走全局版本号失效，纯个人授权走按用户失效，无变更跳过。"""
    global_calls: list[Any] = []
    user_calls: list[Any] = []

    async def _fake_global(uids=None):
        global_calls.append(set(uids) if uids else None)

    async def _fake_users(uids):
        user_calls.append(set(uids))

    monkeypatch.setattr(fs_module, "invalidate_acl_snapshot", _fake_global)
    monkeypatch.setattr(fs_module, "invalidate_user_acl_snapshots", _fake_users)

    # 1) 无变更不刷缓存
    await fs_module._invalidate_team_grant_caches({1}, 0, False, owner_user_id=9)
    assert global_calls == [] and user_calls == []

    # 2) 纯个人授权仅失效个人键
    await fs_module._invalidate_team_grant_caches({2}, 1, False, owner_user_id=9)
    assert global_calls == [] and user_calls == [{2, 9}]

    # 3) 含部门/角色授权（即使 affected_user_ids 为空）必须推高全局版本
    await fs_module._invalidate_team_grant_caches(set(), 1, True, owner_user_id=9)
    assert global_calls == [{9}]


def test_sanitize_recent_files_rejects_case_variant_trash_and_versions(
    tmp_path, monkeypatch
):
    """最近文件清洗必须过滤大小写变体回收站路径及团队 .versions 路径。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    space_dir, space_id = _make_team_space(env)
    member = _team_user_info(env, space_id, space_dir.name, {"": "write"})

    ver_dir = space_dir / ".versions" / "docs"
    ver_dir.mkdir(parents=True, exist_ok=True)
    ver_file = ver_dir / "a.txt.20261207-101010"
    ver_file.write_text("old", encoding="utf-8")

    trash_dir = env["alice_root"] / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    trash_file = trash_dir / "1700000000_abcd1234_a.txt"
    trash_file.write_text("del", encoding="utf-8")

    good = env["alice_root"] / "docs" / "ok.txt"
    good.write_text("ok", encoding="utf-8")

    items = [
        fs_module.WorkspaceRecentFileItem(path=str(ver_file), name="v", mtime=1.0),
        fs_module.WorkspaceRecentFileItem(
            path=str(trash_file).replace("/.trash/", "/.TRASH/"), name="t", mtime=1.0
        ),
        fs_module.WorkspaceRecentFileItem(path=str(good), name="ok.txt", mtime=1.0),
    ]
    cleaned = fs_module._sanitize_workspace_recent_files(items, member)
    assert [os.path.basename(i.path) for i in cleaned] == ["ok.txt"]


def test_open_upload_storage_file_truncates_over_255_utf8_bytes(tmp_path):
    """超过 255 UTF-8 字节的中文文件名首次上传自动截断，不报 ENAMETOOLONG。"""
    from app.utils.fs_access import open_upload_storage_file

    huge_name = "财" * 90 + ".pdf"  # 274 UTF-8 字节
    assert len(huge_name.encode("utf-8")) > 255
    path, handle = open_upload_storage_file(str(tmp_path), huge_name)
    try:
        handle.write(b"ok")
    finally:
        handle.close()
    assert os.path.isfile(path)
    assert len(os.path.basename(path).encode("utf-8")) <= 255
    assert path.endswith(".pdf")


def test_move_entry_exclusive_sync_never_overwrites_existing_file_or_symlink(tmp_path):
    """排他搬移对普通文件和软链遇已存在目标必须抛 FileExistsError，且不破坏原目标。"""
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("new-content", encoding="utf-8")
    dst.write_text("existing-content", encoding="utf-8")

    with pytest.raises(FileExistsError):
        fs_module._move_entry_exclusive_sync(str(src), str(tmp_path), "dst.txt")
    assert src.read_text(encoding="utf-8") == "new-content"
    assert dst.read_text(encoding="utf-8") == "existing-content"

    # 目标不存在时正常移位
    moved = fs_module._move_entry_exclusive_sync(str(src), str(tmp_path), "moved.txt")
    assert not src.exists()
    assert os.path.isfile(moved)
    assert open(moved, encoding="utf-8").read() == "new-content"

    # 软链目标已存在也不覆盖
    slink = tmp_path / "link_a"
    os.symlink("nowhere", str(slink))
    with pytest.raises(FileExistsError):
        fs_module._move_entry_exclusive_sync(str(slink), str(tmp_path), "moved.txt")
    assert os.path.islink(slink)


@pytest.mark.asyncio
async def test_upload_rejects_overlong_filename_truncating_into_forbidden_extension(
    tmp_path, monkeypatch
):
    """超长伪后缀截断后若暴露黑名单扩展名（如 .php），必须在落盘前 403 拦截。"""
    from fastapi import UploadFile
    import io

    env = _setup_fake_fs(tmp_path, monkeypatch)
    evil_name = ("a" * 251) + ".php." + ("x" * 260)
    upload = UploadFile(file=io.BytesIO(b"<?php echo 1;"), filename=evil_name)

    with pytest.raises(HTTPException) as exc:
        await fs_module.upload_to_workspace(
            file=upload,
            parent_path=str(env["alice_root"] / "docs"),
            parent_ref=None,
            relative_path=None,
            user_info=env["alice_info"],
            db=None,
        )
    assert exc.value.status_code == 403
    assert ".php" in exc.value.detail
    assert list((env["alice_root"] / "docs").iterdir()) == []


def test_sanitize_upload_storage_name_rejects_dot_entries():
    """`.` / `..` 清洗后必须回落为 upload，不得指向目录自身或父目录。"""
    from app.utils.fs_access import sanitize_upload_storage_name

    assert sanitize_upload_storage_name(".") == "upload"
    assert sanitize_upload_storage_name("..") == "upload"
    assert sanitize_upload_storage_name("  ..  ") == "upload"


@pytest.mark.asyncio
async def test_move_blocks_admin_moving_symlink_inside_public_dir(tmp_path, monkeypatch):
    """公共目录内的运维软链同样属于公共只读资源，管理员也不得直接移进私有目录。"""
    env = _setup_fake_fs(tmp_path, monkeypatch)
    external = tmp_path / "external_doc.md"
    external.write_text("ext", encoding="utf-8")
    pub_link = env["public_docs"] / "official_link.md"
    os.symlink(str(external), str(pub_link))

    with pytest.raises(HTTPException) as exc:
        await fs_module.move_fs_entry(
            fs_module.FileMoveRequest(
                path=str(pub_link), target_dir=str(env["alice_root"] / "docs")
            ),
            user_info=env["admin_info"],
            db=None,
        )
    assert exc.value.status_code == 403
    assert os.path.islink(pub_link)
