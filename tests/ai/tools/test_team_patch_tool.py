"""宿主工具 `apply_team_patch`：沙箱草稿的 diff 提交入口。

钉住四件事：注册为 ask、路径翻译、写权限/禁写区复用、base 基线与版本备份。
"""
from __future__ import annotations

import hashlib
import os
import difflib

import pytest

from app.core.context import AgentContext, set_agent_context

pytestmark = pytest.mark.no_infrastructure

SLUG = "demo"
SPACE_ID = "sp-demo"
SPACE_NAME = "演示空间"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _diff(old_text: str, new_text: str) -> str:
    """用标准库生成 diff -u 风格的补丁（测试里的草稿编辑等价物）。"""
    return "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile="a/target",
            tofile="b/target",
        )
    )


@pytest.fixture
def patch_env(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.tools import document_paths
    from app.utils import fs_access, fs_trash

    data_root = tmp_path / "data"
    team_root = data_root / "team"
    team_space = team_root / SLUG
    reports = team_space / "reports"
    archive = team_space / "archive"
    reports.mkdir(parents=True)
    archive.mkdir(parents=True)
    (reports / "doc.md").write_text("line1\nline2\nline3\n", encoding="utf-8")
    (archive / "doc.md").write_text("locked\n", encoding="utf-8")

    private_root = data_root / "agent_workspaces" / "alice__1"
    private_root.mkdir(parents=True)

    monkeypatch.setattr(document_paths, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda base=None: str(data_root))
    monkeypatch.setattr(fs_trash, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(
        workspace_module,
        "default_workspace_root",
        lambda: str(data_root / "agent_workspaces"),
    )
    assert fs_access.get_team_root() == str(team_root)
    return {
        "data_root": data_root,
        "team_root": team_root,
        "team_space": team_space,
        "reports": reports,
        "archive": archive,
        "private_root": private_root,
    }


def _set_context(
    env,
    *,
    permission: str = "write",
    prefixes: dict[str, str] | None = None,
) -> dict:
    from app.utils.context import current_user_info

    set_agent_context(
        AgentContext(
            agent_id="agent",
            agent_name="Agent",
            user_id=1,
            conversation_id="conv-team-patch",
        )
    )
    acl = {
        "spaces": {
            SPACE_ID: {
                "slug": SLUG,
                "name": SPACE_NAME,
                "owner": False,
                "prefixes": prefixes or {"reports": permission, "archive": "read"},
            }
        }
    }
    info = {
        "user_id": "1",
        "user_name": "alice",
        "role": "user",
        "workspace_root": str(env["private_root"]),
        "fs_acl": acl,
    }
    current_user_info.set(info)
    return info


@pytest.mark.asyncio
async def test_tool_is_registered_as_ask():
    from app.services.ai.tools.registry import ToolRegistry

    specs = await ToolRegistry.get_runtime_tools(["apply_team_patch"])
    assert [spec.name for spec in specs] == ["apply_team_patch"]
    assert specs[0].permission_scope == "ask"


@pytest.mark.asyncio
async def test_applies_patch_and_backs_up_old_content(patch_env):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"/workspace/.team/{SPACE_ID}/reports/doc.md",
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha(before),
        }
    )

    assert result["status"] == "ok"
    assert result["hunks"] == 1
    assert result["added_lines"] == 1
    assert result["removed_lines"] == 1
    assert result["backup_created"] is True
    assert target.read_text(encoding="utf-8") == "line1\nLINE2\nline3\n"
    assert result["new_sha256"] == _sha(target.read_text(encoding="utf-8"))

    from app.utils.fs_versions import list_file_versions

    assert len(list_file_versions(str(target))) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("which", ["sandbox", "team_id", "team_name", "backend"])
async def test_accepts_the_same_path_spellings_as_copy_tool(patch_env, which):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    env = patch_env
    target = env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    file_path = {
        "sandbox": f"/workspace/.team/{SPACE_ID}/reports/doc.md",
        "team_id": f"team/{SPACE_ID}/reports/doc.md",
        "team_name": "演示空间/reports/doc.md",
        "backend": str(target),
    }[which]

    result = await apply_team_patch.ainvoke(
        {
            "file_path": file_path,
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha(before),
        }
    )

    assert result["status"] == "ok"
    assert target.read_text(encoding="utf-8") == "line1\nLINE2\nline3\n"


@pytest.mark.asyncio
async def test_read_only_target_is_rejected_and_file_is_unchanged(patch_env):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["archive"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="无权写入"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/archive/doc.md",
                "patch": _diff(before, before.replace("locked", "OPENED")),
                "base_sha256": _sha(before),
            }
        )
    assert target.read_text(encoding="utf-8") == before
    assert not (patch_env["team_space"] / ".versions").exists()


@pytest.mark.asyncio
async def test_deeper_read_narrowing_overrides_write_root(patch_env):
    """根 write + 更深 read 的收窄必须生效（与 is_runtime_path_writable 同口径）。"""
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(
        patch_env,
        prefixes={"reports": "write", "reports/archive": "read"},
    )
    inner = patch_env["reports"] / "archive"
    inner.mkdir()
    target = inner / "doc.md"
    target.write_text("old\n", encoding="utf-8")
    with pytest.raises(ValueError, match="无权写入"):
        await apply_team_patch.ainvoke(
            {
                "file_path": "team/sp-demo/reports/archive/doc.md",
                "patch": _diff("old\n", "new\n"),
                "base_sha256": _sha("old\n"),
            }
        )
    assert target.read_text(encoding="utf-8") == "old\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rel",
    [".versions/reports/doc.md", ".trash/reports/doc.md", "reports/.hidden.md"],
)
async def test_protected_team_entries_are_rejected(patch_env, rel):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["team_space"] / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old\n", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/{rel}",
                "patch": _diff("old\n", "new\n"),
                "base_sha256": _sha("old\n"),
            }
        )
    assert "拒绝" in str(excinfo.value) or "禁止" in str(excinfo.value)
    assert target.read_text(encoding="utf-8") == "old\n"


@pytest.mark.asyncio
async def test_base_mismatch_returns_conflict_without_writing(patch_env):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"team/{SPACE_ID}/reports/doc.md",
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha("something else\n"),
        }
    )
    assert result["status"] == "conflict"
    assert result["current_sha256"] == _sha(before)
    assert target.read_text(encoding="utf-8") == before
    assert not (patch_env["team_space"] / ".versions").exists()


@pytest.mark.asyncio
async def test_noop_patch_does_not_write_or_back_up(patch_env):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"team/{SPACE_ID}/reports/doc.md",
            "patch": (
                "--- a/target\n+++ b/target\n@@ -1,3 +1,3 @@\n"
                " line1\n-line2\n+line2\n line3\n"
            ),
            "base_sha256": _sha(before),
        }
    )
    assert result["status"] == "noop"
    assert result["backup_created"] is False
    assert target.read_text(encoding="utf-8") == before
    assert not (patch_env["team_space"] / ".versions").exists()


@pytest.mark.asyncio
async def test_context_mismatch_does_not_write(patch_env):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="上下文"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": (
                    "--- a/target\n+++ b/target\n@@ -1,3 +1,3 @@\n"
                    " line1\n-lineX\n+LINE2\n line3\n"
                ),
                "base_sha256": _sha(before),
            }
        )
    assert target.read_text(encoding="utf-8") == before
    assert not (patch_env["team_space"] / ".versions").exists()


@pytest.mark.asyncio
async def test_backup_failure_aborts_write_and_leaves_no_temp_file(patch_env, monkeypatch):
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    files_before = sorted(p.name for p in target.parent.iterdir())

    def fail_backup(*args, **kwargs):
        raise fs_versions.VersionsIOError("disk full")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", fail_backup)
    with pytest.raises(ValueError, match="历史副本"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff(before, before.replace("line2", "LINE2")),
                "base_sha256": _sha(before),
            }
        )
    assert target.read_text(encoding="utf-8") == before
    assert sorted(p.name for p in target.parent.iterdir()) == files_before


@pytest.mark.asyncio
async def test_missing_identity_fails_closed(patch_env):
    from app.utils.context import current_user_info
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    current_user_info.set(None)
    with pytest.raises(ValueError, match="缺少用户身份"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff("line1\nline2\nline3\n", "line1\nLINE2\nline3\n"),
                "base_sha256": _sha("line1\nline2\nline3\n"),
            }
        )


@pytest.mark.asyncio
async def test_bad_base_sha_format_is_rejected(patch_env):
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    with pytest.raises(ValueError, match="64"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff("line1\nline2\nline3\n", "line1\nLINE2\nline3\n"),
                "base_sha256": "not-a-hash",
            }
        )


def _version_ids(path) -> list[str]:
    from app.utils.fs_versions import list_file_versions

    return [item["version_id"] for item in list_file_versions(str(path), limit=100)]


def _seed_history(path, count: int) -> None:
    from app.utils.fs_versions import backup_team_file_before_overwrite

    for _ in range(count):
        assert backup_team_file_before_overwrite(str(path)) is not None


@pytest.mark.asyncio
async def test_second_base_conflict_discards_new_backup_and_keeps_old_history(
    patch_env, monkeypatch
):
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    _seed_history(target, fs_versions.DEFAULT_MAX_VERSIONS_PER_FILE)
    versions_before = _version_ids(target)
    original_backup = fs_versions.backup_team_file_before_overwrite
    calls = []
    prune_calls = []

    def racing_backup(path, **kwargs):
        calls.append(kwargs)
        backup_path = original_backup(path, **kwargs)
        target.write_text("changed concurrently\n", encoding="utf-8")
        return backup_path

    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", racing_backup
    )
    monkeypatch.setattr(
        fs_versions,
        "prune_team_file_versions",
        lambda *args, **kwargs: prune_calls.append((args, kwargs)),
    )
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"team/{SPACE_ID}/reports/doc.md",
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha(before),
        }
    )

    assert result["status"] == "conflict"
    assert result["current_sha256"] == _sha("changed concurrently\n")
    assert calls and calls[0].get("prune") is False
    assert target.read_text(encoding="utf-8") == "changed concurrently\n"
    assert _version_ids(target) == versions_before
    assert prune_calls == []


@pytest.mark.asyncio
async def test_write_error_discards_new_backup_and_keeps_old_history(
    patch_env, monkeypatch
):
    from app.services.ai.tools import team_patch_tools
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    _seed_history(target, fs_versions.DEFAULT_MAX_VERSIONS_PER_FILE)
    versions_before = _version_ids(target)

    def fail_write(dir_fd, tmp_name, base_name, mode):
        raise OSError("disk full")

    monkeypatch.setattr(team_patch_tools, "_replace_staged_patch_file", fail_write)
    with pytest.raises(ValueError, match="写入团队文件失败.*disk full"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff(before, before.replace("line2", "LINE2")),
                "base_sha256": _sha(before),
            }
        )

    assert target.read_text(encoding="utf-8") == before
    assert _version_ids(target) == versions_before
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".team-patch-")]


@pytest.mark.asyncio
async def test_backup_returning_none_fails_closed_with_readable_error(
    patch_env, monkeypatch
):
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", lambda *a, **k: None
    )
    with pytest.raises(ValueError, match="无法保留覆盖前的历史副本"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff(before, before.replace("line2", "LINE2")),
                "base_sha256": _sha(before),
            }
        )

    assert target.read_text(encoding="utf-8") == before
    assert not (patch_env["team_space"] / ".versions").exists()


@pytest.mark.asyncio
async def test_prune_runs_only_after_success_and_failure_is_only_a_warning(
    patch_env, monkeypatch, caplog
):
    from app.services.ai.tools import team_patch_tools
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    original_backup = fs_versions.backup_team_file_before_overwrite
    backup_paths = []

    def capture_backup(path, **kwargs):
        backup_path = original_backup(path, **kwargs)
        backup_paths.append(backup_path)
        return backup_path

    prune_calls = []
    events = []
    original_write = team_patch_tools._replace_staged_patch_file

    def record_write(dir_fd, tmp_name, base_name, mode):
        events.append("write")
        return original_write(dir_fd, tmp_name, base_name, mode)

    def fail_prune(path, **kwargs):
        events.append("prune")
        prune_calls.append((path, kwargs))
        raise OSError("prune failed")

    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", capture_backup
    )
    monkeypatch.setattr(fs_versions, "prune_team_file_versions", fail_prune)
    monkeypatch.setattr(team_patch_tools, "_replace_staged_patch_file", record_write)
    caplog.set_level("WARNING")
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"team/{SPACE_ID}/reports/doc.md",
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha(before),
        }
    )

    assert result["status"] == "ok"
    assert target.read_text(encoding="utf-8") == "line1\nLINE2\nline3\n"
    assert backup_paths and backup_paths[0]
    assert prune_calls and prune_calls[0][0] == os.path.realpath(str(target))
    assert prune_calls[0][1]["protect"] == {os.path.basename(backup_paths[0])}
    assert events == ["write", "prune"]
    assert "清理" in caplog.text


@pytest.mark.asyncio
async def test_conflict_backup_cleanup_failure_keeps_conflict_readable(
    patch_env, monkeypatch
):
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    original_backup = fs_versions.backup_team_file_before_overwrite
    original_unlink = os.unlink

    def racing_backup(path, **kwargs):
        backup_path = original_backup(path, **kwargs)
        target.write_text("changed concurrently\n", encoding="utf-8")
        return backup_path

    def fail_versions_unlink(path, *args, **kwargs):
        if ".versions" in str(path):
            raise PermissionError("cleanup denied")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", racing_backup
    )
    monkeypatch.setattr(os, "unlink", fail_versions_unlink)
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"team/{SPACE_ID}/reports/doc.md",
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha(before),
        }
    )

    assert result["status"] == "conflict"
    assert "cleanup denied" in result["message"]
    assert "清理" in result["message"]


def test_concurrent_apply_team_patch_serializes_without_lost_update(
    patch_env, monkeypatch
):
    """两个并发提交持有同一 base_sha256：写互斥确保恰好一个成功、一个返回真实 conflict。"""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.services.ai.tools import team_patch_tools
    from app.utils import team_write_guard

    info = _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    base_sha = _sha(before)

    barrier = threading.Barrier(2)
    original_stage = team_patch_tools._stage_temp_bytes_in_dir

    def synced_stage(dir_fd, data):
        tmp_name = original_stage(dir_fd, data)
        # 两个线程同时写完临时文件后再同时争抢路径写锁，构造最大并发竞态窗口。
        barrier.wait(timeout=5)
        return tmp_name

    monkeypatch.setattr(team_patch_tools, "_stage_temp_bytes_in_dir", synced_stage)

    patch_a = _diff(before, before.replace("line2", "LINE2_A"))
    patch_b = _diff(before, before.replace("line2", "LINE2_B"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(
            team_patch_tools._apply_team_patch_sync,
            str(target),
            patch_a,
            base_sha,
            info,
        )
        fut_b = pool.submit(
            team_patch_tools._apply_team_patch_sync,
            str(target),
            patch_b,
            base_sha,
            info,
        )
        results = [fut_a.result(), fut_b.result()]

    statuses = sorted(item["status"] for item in results)
    assert statuses == ["conflict", "ok"], results
    winner = next(item for item in results if item["status"] == "ok")
    loser = next(item for item in results if item["status"] == "conflict")
    final_content = target.read_text(encoding="utf-8")
    assert final_content in ("line1\nLINE2_A\nline3\n", "line1\nLINE2_B\nline3\n")
    assert winner["new_sha256"] == _sha(final_content)
    assert loser["current_sha256"] == _sha(final_content)
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".team-patch-")]
    assert len(_version_ids(target)) == 1
    assert team_write_guard._TEAM_WRITE_LOCKS == {}


@pytest.mark.asyncio
async def test_empty_file_deleted_concurrently_does_not_bypass_conflict(
    patch_env, monkeypatch
):
    """空文件在提交过程中被并发删除：绝不把 OSError 当成 b'' 绕过冲突并复活文件。"""
    from app.services.ai.tools import team_patch_tools
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    target = patch_env["reports"] / "empty.md"
    target.write_text("", encoding="utf-8")
    empty_sha = _sha("")
    patch = "--- a/empty.md\n+++ b/empty.md\n@@ -0,0 +1,1 @@\n+revived\n"

    original_stage = team_patch_tools._stage_temp_bytes_in_dir

    def delete_after_stage(dir_fd, data):
        tmp_name = original_stage(dir_fd, data)
        target.unlink()
        return tmp_name

    monkeypatch.setattr(team_patch_tools, "_stage_temp_bytes_in_dir", delete_after_stage)
    with pytest.raises(ValueError, match="已不存在|不可读取|已被替换"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/empty.md",
                "patch": patch,
                "base_sha256": empty_sha,
            }
        )

    assert not target.exists(), "并发被删除的空文件绝不能被复活"
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".team-patch-")]
    assert not (patch_env["team_space"] / ".versions").exists()


@pytest.mark.asyncio
async def test_oversized_concurrent_file_raises_instead_of_fake_truncated_sha(
    patch_env, monkeypatch
):
    """并发写入使目标文件超过补丁上限时，应抛超限 ValueError 而非返回截断内容的伪哈希。"""
    from app.services.ai.tools import team_patch_tools
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")
    monkeypatch.setattr(team_patch_tools, "TEAM_PATCH_MAX_FILE_BYTES", 64)

    original_backup = fs_versions.backup_team_file_before_overwrite

    def bloat_after_backup(path, **kwargs):
        backup_path = original_backup(path, **kwargs)
        target.write_text("X" * 200, encoding="utf-8")
        return backup_path

    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", bloat_after_backup
    )
    with pytest.raises(ValueError, match="超过补丁工具上限"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff(before, before.replace("line2", "LINE2")),
                "base_sha256": _sha(before),
            }
        )

    assert target.read_text(encoding="utf-8") == "X" * 200
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".team-patch-")]
    assert _version_ids(target) == []


@pytest.mark.asyncio
async def test_parent_dir_swapped_for_symlink_before_commit_is_blocked(
    patch_env, monkeypatch
):
    """临时文件写入后父目录被替换成指向只读目录的软链：dir_fd 校验必须中止写入。"""
    from app.services.ai.tools import team_patch_tools
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    _set_context(patch_env)
    sub = patch_env["reports"] / "sub"
    sub.mkdir()
    target = sub / "doc.md"
    before = "line1\nline2\nline3\n"
    target.write_text(before, encoding="utf-8")
    moved = patch_env["reports"] / "sub-moved"
    readonly_doc = patch_env["archive"] / "doc.md"
    readonly_before = readonly_doc.read_text(encoding="utf-8")

    original_stage = team_patch_tools._stage_temp_bytes_in_dir

    def swap_parent_after_stage(dir_fd, data):
        tmp_name = original_stage(dir_fd, data)
        sub.rename(moved)
        sub.symlink_to(patch_env["archive"], target_is_directory=True)
        return tmp_name

    monkeypatch.setattr(
        team_patch_tools, "_stage_temp_bytes_in_dir", swap_parent_after_stage
    )
    with pytest.raises(ValueError, match="父目录"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/sub/doc.md",
                "patch": _diff(before, before.replace("line2", "LINE2")),
                "base_sha256": _sha(before),
            }
        )

    assert readonly_doc.read_text(encoding="utf-8") == readonly_before
    assert not [p for p in moved.iterdir() if p.name.startswith(".team-patch-")]


@pytest.mark.asyncio
async def test_admin_cannot_write_directly_under_team_root_and_trailing_dot_ext_rejected(
    patch_env,
):
    """管理员不能向团队总根直接写文件；尾随点高危扩展名同样被写守卫拦截。"""
    from app.utils import fs_access
    from app.utils.team_write_guard import assert_team_write_target_allowed

    admin = {"user_id": "1", "user_name": "admin", "role": "admin"}
    root_direct_file = patch_env["team_root"] / "root-file.md"
    root_direct_file.write_text("x\n", encoding="utf-8")

    assert fs_access.is_runtime_path_writable(str(root_direct_file), admin) is False
    with pytest.raises(PermissionError, match="具体团队空间子目录内"):
        assert_team_write_target_allowed(str(root_direct_file))

    trailing_dot_exe = patch_env["reports"] / "payload.exe."
    with pytest.raises(PermissionError, match="高危类型"):
        assert_team_write_target_allowed(str(trailing_dot_exe))


@pytest.mark.asyncio
async def test_backup_source_changed_returns_structured_conflict_or_explicit_error(
    patch_env, monkeypatch
):
    """备份阶段抛出 VersionSourceChangedError：文件尚在则返回标准 conflict，已删则明确报错并清理临时文件。"""
    from app.services.ai.tools.team_patch_tools import apply_team_patch
    from app.utils import fs_versions

    _set_context(patch_env)
    target = patch_env["reports"] / "doc.md"
    before = target.read_text(encoding="utf-8")

    # 场景 1：备份前被其他写者改写 -> 返回标准 conflict 含真实最新 sha256
    def modify_and_raise(path, **kwargs):
        target.write_text("concurrently modified before backup\n", encoding="utf-8")
        raise fs_versions.VersionSourceChangedError("源文件发生变化")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", modify_and_raise)
    result = await apply_team_patch.ainvoke(
        {
            "file_path": f"team/{SPACE_ID}/reports/doc.md",
            "patch": _diff(before, before.replace("line2", "LINE2")),
            "base_sha256": _sha(before),
        }
    )
    assert result["status"] == "conflict"
    assert result["current_sha256"] == _sha("concurrently modified before backup\n")
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".team-patch-")]

    # 场景 2：备份前文件被删除 -> 明确报错并清理临时文件
    current = target.read_text(encoding="utf-8")

    def delete_and_raise(path, **kwargs):
        target.unlink()
        raise fs_versions.VersionSourceChangedError("源文件已不存在")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", delete_and_raise)
    with pytest.raises(ValueError, match="已不存在|不可读取|非普通文件|不是普通文件"):
        await apply_team_patch.ainvoke(
            {
                "file_path": f"team/{SPACE_ID}/reports/doc.md",
                "patch": _diff(current, current + "extra\n"),
                "base_sha256": _sha(current),
            }
        )
    assert not [p for p in target.parent.iterdir() if p.name.startswith(".team-patch-")]


def test_apply_team_patch_schema_does_not_require_shell_or_unbound_tools():
    """工具自身的说明不能在无 Bash 智能体上仍硬要求 sed / diff / 未绑定工具。"""
    from app.services.ai.tools.team_patch_tools import apply_team_patch

    description = apply_team_patch.description
    assert "``sed``" not in description
    assert "用非交互的" not in description
    assert "``diff -u``" not in description
    assert "请继续用现有的 Write / Edit / Office / 复制工具" not in description
    assert "若当前绑定了 Write / Edit / Office / 复制工具" in description
