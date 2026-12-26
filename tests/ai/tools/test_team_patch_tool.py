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
