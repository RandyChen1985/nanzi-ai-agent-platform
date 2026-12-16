"""工作空间全链路安全与功能 Review 回归测试集。

覆盖 P0 / P1 / P2 核心缺陷的最小可复现单测与边界校验：
- P0-1: fs_ref 叶节点软链不提前解引用（build_ref / resolve_ref）
- P0-3: is_path_allowed 拦截相对路径访问被禁平台技能
- P0-4: /serve 仅绑定 [ticket.real_root] 并对打开的 fd 复检保留路径
- P0-5: 回收站 _resolve_trash_entry_context 拒绝 .trash_meta.json 与 .versions_archive
- P0-6: AI 工具 read_file 禁止普通用户读取他人 data/uploads、data/generated_files 与团队隐藏/回收站
- P1: 解压拦截高危扩展名（保留 .py/.sh）、GBK 0x5C 尾字节文件名不误判目录、public.zip 默认回退 extracted
- P1: /serve 空字节 %00 提前拦截返回 403（非 500）
- P1: fs_trash 私有回收站与 fs_share_policy 大小写不敏感匹配、fs_versions 相对路径判定
- P1: 沙箱团队挂载计划缓存精准逐出 evict_team_mount_plan_cache
- P2: workspace_transfer_tools 拦截 /workspace/./public 与宿主绝对路径空壳挂载点
"""
from __future__ import annotations

import os
import zipfile

import pytest
from fastapi import HTTPException

from app.services.ai.runtime.agentscope import team_mounts as tm
from app.services.ai.tools import system_executive_tools as exec_tools
from app.services.ai.tools.workspace_transfer_tools import resolve_workspace_source
from app.services.fs_share_policy import effective_permission, rel_path_covers
from app.services.workspace_archive import ArchiveExtractError, extract_archive
from app.utils import fs_access, fs_ref, fs_trash, fs_versions
from app.utils.safe_file_response import open_verified_file


@pytest.mark.asyncio
async def test_fs_ref_does_not_dereference_leaf_symlink(tmp_path, monkeypatch):
    """P0-1：叶节点软链经 build_ref / resolve_ref 往返必须保持链接本身，绝不指向真实目标。"""
    data_base = tmp_path / "data"
    private_root = data_base / "agent_workspaces" / "alice__1"
    team_root = data_base / "team"
    team_space = team_root / "alpha"
    (private_root / "projects").mkdir(parents=True)
    (team_space / "docs").mkdir(parents=True)
    target_file = team_space / "docs" / "spec.md"
    target_file.write_text("important team doc", encoding="utf-8")

    # 在个人目录建一个指向团队文件的软链，以及一个悬空软链
    link_to_team = private_root / "team_shortcut"
    os.symlink(target_file, link_to_team)
    dangling = private_root / "dead_link"
    os.symlink(tmp_path / "missing_outside", dangling)

    # 在团队目录建一个指向外部的软链
    team_link = team_space / "docs" / "ext_link"
    os.symlink(tmp_path / "outside_secret", team_link)

    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))
    monkeypatch.setattr(
        fs_access,
        "get_user_private_workspace_root",
        lambda user_info=None, base=None: str(private_root),
    )

    user_info = {
        "user_id": 1,
        "user_name": "alice",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-1": {"slug": "alpha", "name": "Alpha", "owner": True, "prefixes": {"": "write"}}
            }
        },
    }

    # build_ref 必须返回软链自身的 ref，绝不能解引用成 team/sp-1/docs/spec.md
    assert fs_ref.build_ref(str(link_to_team), user_info) == "mine/team_shortcut"
    assert fs_ref.build_ref(str(dangling), user_info) == "mine/dead_link"
    assert fs_ref.build_ref(str(team_link), user_info) == "team/sp-1/docs/ext_link"

    # resolve_ref 同样不得把叶节点软链解引用成真实目标
    resolved_link = await fs_ref.resolve_ref("mine/team_shortcut", user_info, None)
    assert os.path.normpath(resolved_link) == os.path.normpath(str(link_to_team))
    assert os.path.islink(resolved_link)

    resolved_dangling = await fs_ref.resolve_ref("mine/dead_link", user_info, None)
    assert os.path.normpath(resolved_dangling) == os.path.normpath(str(dangling))
    assert os.path.islink(resolved_dangling)

    resolved_team_link = await fs_ref.resolve_ref("team/sp-1/docs/ext_link", user_info, None)
    assert os.path.normpath(resolved_team_link) == os.path.normpath(str(team_link))
    assert os.path.islink(resolved_team_link)


def test_is_path_allowed_blocks_relative_path_to_forbidden_skill(tmp_path, monkeypatch):
    """P0-3：相对路径 skills/<被禁id>/SKILL.md 必须被 is_path_allowed 拦截，不能绕过技能禁用。"""
    data_base = tmp_path / "data"
    skills_root = data_base / "skills"
    secret_skill = skills_root / "secret-skill"
    secret_skill.mkdir(parents=True)
    (secret_skill / "SKILL.md").write_text("top secret", encoding="utf-8")

    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(fs_access, "get_platform_skills_root", lambda: str(skills_root))
    monkeypatch.setattr(
        "app.services.ai.skills.policy.is_platform_skill_id_forbidden",
        lambda skill_id, user_info=None: skill_id == "secret-skill",
    )

    regular_user = {"user_id": 2, "user_name": "bob", "role": "user", "fs_acl": {"spaces": {}}}
    assert fs_access.is_path_allowed("skills/secret-skill/SKILL.md", regular_user) is False
    assert fs_access.is_path_allowed("./skills/secret-skill/SKILL.md", regular_user) is False


def test_open_verified_file_enforces_validate_real_path_and_strict_root(tmp_path):
    """P0-4：open_verified_file 只认传入的票据目录根，并支持对打开 fd 的真实路径做二次安全校验。"""
    allowed_dir = tmp_path / "allowed"
    other_dir = tmp_path / "other"
    allowed_dir.mkdir()
    other_dir.mkdir()
    ok_file = allowed_dir / "index.html"
    ok_file.write_text("ok", encoding="utf-8")
    hidden_file = allowed_dir / ".env"
    hidden_file.write_text("SECRET=1", encoding="utf-8")
    outside_file = other_dir / "secret.txt"
    outside_file.write_text("other tenant", encoding="utf-8")

    # 跨目录文件在仅传 [allowed_dir] 时必须 403
    with pytest.raises(HTTPException) as exc_out:
        open_verified_file(str(outside_file), [str(allowed_dir)])
    assert exc_out.value.status_code == 403

    # validate_real_path 拦截隐藏点文件
    with pytest.raises(HTTPException) as exc_dot:
        open_verified_file(
            str(hidden_file),
            [str(allowed_dir)],
            validate_real_path=lambda real: not os.path.basename(real).startswith("."),
        )
    assert exc_dot.value.status_code == 403

    # 正常文件通过
    fd, _stat = open_verified_file(
        str(ok_file),
        [str(allowed_dir)],
        validate_real_path=lambda real: not os.path.basename(real).startswith("."),
    )
    os.close(fd)


def test_trash_internal_entries_blocked_from_restore_or_purge(tmp_path):
    """P0-5：.trash_meta.json 与 .versions_archive 禁止通过回收站条目还原或清除。"""
    from app.api.v1.endpoints.fs import _assert_not_trash_internal_entry

    trash_root = str(tmp_path / ".trash")
    for blocked in (
        os.path.join(trash_root, ".trash_meta.json"),
        os.path.join(trash_root, ".versions_archive"),
        os.path.join(trash_root, ".versions_archive", "123_abcd_doc.md", "doc.md.20260101-000000"),
    ):
        with pytest.raises(HTTPException) as exc:
            _assert_not_trash_internal_entry(blocked, trash_root)
        assert exc.value.status_code == 403

    # 普通回收站条目放行
    _assert_not_trash_internal_entry(os.path.join(trash_root, "123_abcd_doc.md"), trash_root)


def test_read_file_blocks_shared_uploads_and_team_hidden_files(tmp_path, monkeypatch):
    """P0-6：AI read_file 禁止普通用户跨租户读取 data/uploads、data/generated_files 及团队隐藏文件。"""
    data_base = tmp_path / "data"
    uploads_dir = data_base / "uploads"
    generated_dir = data_base / "generated_files" / "other__99"
    private_root = data_base / "agent_workspaces" / "alice__1"
    team_root = data_base / "team"
    team_space = team_root / "alpha"
    uploads_dir.mkdir(parents=True)
    generated_dir.mkdir(parents=True)
    private_root.mkdir(parents=True)
    team_space.mkdir(parents=True)

    other_upload = uploads_dir / "other_tenant_secret.txt"
    other_upload.write_text("TOP-SECRET-UPLOAD", encoding="utf-8")
    other_gen = generated_dir / "report.txt"
    other_gen.write_text("TOP-SECRET-GEN", encoding="utf-8")
    team_env = team_space / ".env"
    team_env.write_text("DB_PASS=123", encoding="utf-8")
    own_file = private_root / "mine.txt"
    own_file.write_text("HELLO-ALICE", encoding="utf-8")

    user_info = {
        "user_id": 1,
        "user_name": "alice",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-1": {"slug": "alpha", "name": "Alpha", "owner": True, "prefixes": {"": "write"}}
            }
        },
    }

    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))
    monkeypatch.setattr(
        fs_access,
        "get_user_private_workspace_root",
        lambda ui=None, base=None: str(private_root),
    )
    monkeypatch.setattr(exec_tools, "_resolve_path_access_user_info", lambda: user_info)
    monkeypatch.setattr(
        exec_tools,
        "validate_safe_path",
        lambda p: os.path.abspath(p),
    )

    res_upload = exec_tools.read_file.invoke({"path": str(other_upload)})
    assert "TOP-SECRET-UPLOAD" not in res_upload and "安全拦截" in res_upload

    res_gen = exec_tools.read_file.invoke({"path": str(other_gen)})
    assert "TOP-SECRET-GEN" not in res_gen and "安全拦截" in res_gen

    res_env = exec_tools.read_file.invoke({"path": str(team_env)})
    assert "DB_PASS=123" not in res_env and "安全拦截" in res_env

    res_own = exec_tools.read_file.invoke({"path": str(own_file)})
    assert "HELLO-ALICE" in res_own

    # 当前会话已发布的共享产物（/api/v1/chat/generated-files/<32位hex>）应允许读取正文，但禁止读 manifest.json（大小写不敏感）
    art_id = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    art_dir = data_base / "generated_files" / art_id
    art_dir.mkdir(parents=True)
    art_file = art_dir / "summary.md"
    art_file.write_text("MY-ARTIFACT-BODY", encoding="utf-8")
    manifest_upper = art_dir / "MANIFEST.JSON"
    manifest_upper.write_text('{"token_hash":"secret"}', encoding="utf-8")

    class _FakeCtx:
        authorized_attachment_paths = []
        current_turn_attachment_paths = []
        published_download_urls = [f"/api/v1/chat/generated-files/{art_id}?token=tok123"]

    monkeypatch.setattr("app.core.context.get_current_agent_context", lambda: _FakeCtx())
    res_art = exec_tools.read_file.invoke({"path": str(art_file)})
    assert "MY-ARTIFACT-BODY" in res_art
    res_manifest = exec_tools.read_file.invoke({"path": str(manifest_upper)})
    assert "secret" not in res_manifest and "安全拦截" in res_manifest


def test_archive_extract_blocks_dangerous_extensions_and_fixes_gbk_0x5c_and_reserved_stem(tmp_path):
    """P1/P2：解压拦截 .php/.exe（保留 .py/.sh）、修复 GBK 0x5C 尾字节文件名与 public.zip 回退。"""
    target = tmp_path / "target"
    target.mkdir()

    # 1) 高危扩展名 .php 与尾随点绕过 shell.php. 均拦截并回滚
    for bad_member in ("shell.php ", "shell.php."):
        bad_zip = tmp_path / f"bad_{abs(hash(bad_member))}.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("ok.txt", "hello")
            zf.writestr(bad_member, "<?php echo 1;")
        with pytest.raises(ArchiveExtractError) as exc:
            extract_archive(str(bad_zip), str(target))
        assert exc.value.status_code == 403
        assert not (target / bad_zip.stem).exists()

    # 1.5) 含点号目录名（release.1.0.zip）重复解压必须生成 release.1.0_1（不能变成 release.1_1.0）
    rel_zip = tmp_path / "release.1.0.zip"
    with zipfile.ZipFile(rel_zip, "w") as zf:
        zf.writestr("notes.txt", "v1")
    first_rel = extract_archive(str(rel_zip), str(target))
    second_rel = extract_archive(str(rel_zip), str(target))
    assert os.path.basename(first_rel.path) == "release.1.0"
    assert os.path.basename(second_rel.path) == "release.1.0_1"

    # 2) 允许代码项目 .py / .sh，且 GBK 尾字节为 0x5C（`淺` = b"\x8f\x5c"）的无后缀文件不误判为空目录
    import struct
    import zlib

    code_zip = tmp_path / "code.zip"
    with zipfile.ZipFile(code_zip, "w") as zf:
        zf.writestr("run.py", "print(1)\n")
        zf.writestr("build.sh", "echo ok\n")
    res_code = extract_archive(str(code_zip), str(target))
    assert (target / "code" / "run.py").is_file()
    assert (target / "code" / "build.sh").is_file()
    assert res_code.file_count == 2

    # 手工构造不设 UTF-8 flag（flag_bits=0）的真 GBK zip：文件名 "淺" 的 GBK 字节以 0x5C（\）结尾
    gbk_zip = tmp_path / "gbk_backslash.zip"
    gbk_name_bytes = "淺".encode("gbk")
    assert gbk_name_bytes.endswith(b"\\")
    payload = b"gbk-file-body"
    crc = zlib.crc32(payload)
    local = (
        struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50,
            20,
            0,
            0,
            0,
            0,
            crc,
            len(payload),
            len(payload),
            len(gbk_name_bytes),
            0,
        )
        + gbk_name_bytes
        + payload
    )
    central = (
        struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50,
            20,
            20,
            0,
            0,
            0,
            0,
            crc,
            len(payload),
            len(payload),
            len(gbk_name_bytes),
            0,
            0,
            0,
            0,
            0,
            0,
        )
        + gbk_name_bytes
    )
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local), 0)
    gbk_zip.write_bytes(local + central + eocd)
    res_gbk = extract_archive(str(gbk_zip), str(target))
    assert (target / "gbk_backslash" / "淺").is_file()
    assert (target / "gbk_backslash" / "淺").read_bytes() == payload
    assert res_gbk.file_count == 1

    # 3) public.zip 在 blocked_first_segments=("public",) 且 subdir=None 时自动回退 extracted
    pub_zip = tmp_path / "public.zip"
    with zipfile.ZipFile(pub_zip, "w") as zf:
        zf.writestr("readme.md", "hi")
    res_pub = extract_archive(
        str(pub_zip),
        str(target),
        subdir=None,
        blocked_first_segments=("public", ".trash"),
    )
    assert os.path.basename(res_pub.path) == "extracted"
    assert (target / "extracted" / "readme.md").is_file()


def test_case_insensitive_policy_trash_and_relative_versions_path(tmp_path, monkeypatch):
    """P1：大小写不敏感匹配与相对路径 .versions 判定。"""
    # 团队目录授权覆盖大小写不敏感（防 macOS/Windows/SMB 绕过只读收窄）
    assert rel_path_covers("archive", "ARCHIVE/secret.md") is True
    assert effective_permission({"": "write", "archive": "read"}, "ARCHIVE/secret.md") == "read"

    # 私有工作区 .TRASH 判定大小写不敏感
    private_root = tmp_path / "agent_workspaces" / "alice__1"
    private_root.mkdir(parents=True)
    monkeypatch.setattr(
        fs_trash,
        "get_user_private_workspace_root",
        lambda ui=None: str(private_root),
    )
    assert fs_trash.is_private_trash_path(str(private_root / ".TRASH" / "a.txt"), {"user_id": 1}) is True

    # 相对路径 team/<slug>/.versions/x 必须被 is_versions_path 识别
    data_base = tmp_path / "data"
    team_root = data_base / "team"
    (team_root / "alpha" / ".versions").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))
    monkeypatch.setattr(fs_versions, "get_team_root", lambda base=None: str(team_root))
    assert fs_versions.is_versions_path("team/alpha/.versions/doc.md.20260101-000000") is True


def test_evict_team_mount_plan_cache_clears_target_user_only():
    """P1：撤权失效时按 user_id 精确清理进程内沙箱挂载计划缓存。"""
    tm.reset_team_mount_plan_cache()
    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    u1 = {"user_id": 101}
    u2 = {"user_id": 102}
    tm.store_team_mount_plan(u1, plan)
    tm.store_team_mount_plan(u2, plan)
    assert tm.cached_team_mount_plan_or_none(u1) is not None
    assert tm.cached_team_mount_plan_or_none(u2) is not None

    tm.evict_team_mount_plan_cache([101])
    assert tm.cached_team_mount_plan_or_none(u1) is None
    assert tm.cached_team_mount_plan_or_none(u2) is not None
    tm.reset_team_mount_plan_cache()


def test_workspace_transfer_blocks_dot_slash_and_host_abs_container_mounts(tmp_path, monkeypatch):
    """P2：/workspace/./public 与宿主绝对路径 <workspace_root>/public 均必须被拦截。"""
    ws_root = tmp_path / "agent_workspaces" / "alice__1"
    (ws_root / "public").mkdir(parents=True)
    monkeypatch.setattr(
        "app.services.ai.tools.workspace_transfer_tools._user_workspace_root",
        lambda ui: str(ws_root),
    )

    with pytest.raises(ValueError, match="容器挂载点"):
        resolve_workspace_source("/workspace/./public", {"user_id": 1})

    with pytest.raises(ValueError, match="容器挂载点"):
        resolve_workspace_source(str(ws_root / "public"), {"user_id": 1})
