"""AI 工具 `copy_to_team_space`：把本人工作区的东西整体推进团队空间。

为什么不走沙箱 Bash
------------------
团队目录在沙箱里是**只读 bind**（`2026-12-10-team-space-readonly-sandbox-mount-design.md`），
`git clone` 到 `/workspace/.team/...` 一定失败；写到未挂载的新路径只会落进容器私有的
4MB tmpfs，容器一销毁就没了（幽灵写入）。所以「整目录进团队」必须是宿主侧的一次受控写。

本文件验证三件事：

1. **档位**：工具注册为 ``ask``（要用用户确认），不是静默执行；
2. **路径翻译**：沙箱路径 / 平台简写都要落到正确的宿主路径，团队侧要做 space_id → slug；
3. **判权复用**：判权与复制口径全部走 `fs_team_copy_service`（与 HTTP 端点同一份），
   所以「只读目录 / 同名目录 / 超限」这些拒绝在这里同样成立。
"""
from __future__ import annotations

import os

import pytest

from app.core.context import AgentContext, set_agent_context

pytestmark = pytest.mark.no_infrastructure

SLUG = "demo"
SPACE_ID = "sp-demo"


@pytest.fixture
def copy_env(tmp_path, monkeypatch):
    """把 data 根搬到 tmp_path，造一个团队空间（reports 可写 / archive 只读）。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.tools import document_paths
    from app.utils import fs_access, fs_trash

    data_root = tmp_path / "data"
    team_root = data_root / "team"
    team_space = team_root / SLUG
    reports = team_space / "reports"
    readonly_dir = team_space / "archive"
    reports.mkdir(parents=True)
    readonly_dir.mkdir(parents=True)

    # user_key 的规则是 `<user_name>__<user_id>`（见 resolve_workspace_user_key）；
    # 私有工作区必须放在 `<data>/agent_workspaces` 下，否则 `normalize_fs_path()` 会把
    # 路径判成「data 之外」而整片 403（生产结构就是这样）。
    private_root = data_root / "agent_workspaces" / "alice__1"
    project = private_root / "projects" / "demo"
    project.mkdir(parents=True)
    (project / "README.md").write_text("# demo\n", encoding="utf-8")
    (project / "src").mkdir()
    (project / "src" / "main.py").write_text("print(1)\n", encoding="utf-8")
    # 点开头目录必须被跳过（git 仓库复制进团队 = 工作树快照，不是可 clone 的仓库）
    (project / ".git").mkdir()
    (project / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    monkeypatch.setattr(document_paths, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda base=None: str(data_root))
    # `fs_trash` 自己持有 data 根函数引用（回收站归属推断），也要一起搬
    monkeypatch.setattr(fs_trash, "get_data_base_dir", lambda: str(data_root))
    # 私有工作区根 = `default_workspace_root()/user_key`，默认指向仓库里的 `data/`；
    # 不搬走的话源路径会被解析到真实 data 目录（测试就变成在真人工作区里操作了）。
    monkeypatch.setattr(
        workspace_module,
        "default_workspace_root",
        lambda: str(data_root / "agent_workspaces"),
    )
    assert fs_access.get_team_root() == str(team_root), fs_access.get_team_root()

    return {
        "data_root": data_root,
        "team_root": team_root,
        "team_space": team_space,
        "reports": reports,
        "readonly_dir": readonly_dir,
        "private_root": private_root,
        "project": project,
    }


def _set_context(
    env,
    *,
    permission: str = "write",
    with_identity: bool = True,
    prefixes: dict[str, str] | None = None,
) -> dict:
    """装好工具上下文 + ACL 快照（ContextVar 只能在 async 用例体内 set）。"""
    from app.utils.context import current_user_info

    set_agent_context(
        AgentContext(
            agent_id="agent",
            agent_name="Agent",
            user_id=1,
            conversation_id="conv-team-copy",
        )
    )
    acl = {
        "spaces": {
            SPACE_ID: {
                "slug": SLUG,
                "name": "演示空间",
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
    if with_identity:
        current_user_info.set(info)
    return info


@pytest.mark.asyncio
async def test_tool_is_registered_as_ask():
    """注册为 ask：模型不能悄悄把文件推进全团队可见的空间。"""
    from app.services.ai.tools.registry import ToolRegistry

    specs = await ToolRegistry.get_runtime_tools(["copy_to_team_space"])
    assert [spec.name for spec in specs] == ["copy_to_team_space"]
    assert specs[0].permission_scope == "ask"
    assert specs[0].is_read_only is False


def test_workspace_source_translation(copy_env):
    """`/workspace/...` 与相对路径都按「本人工作区根」解析。"""
    from app.services.ai.tools.workspace_transfer_tools import resolve_workspace_source

    user_info = {
        "user_id": "1",
        "user_name": "alice",
        "workspace_root": str(copy_env["private_root"]),
    }
    expected = os.path.normpath(str(copy_env["project"]))
    assert resolve_workspace_source("/workspace/projects/demo", user_info) == expected
    assert resolve_workspace_source("projects/demo", user_info) == expected
    assert resolve_workspace_source(str(copy_env["project"]), user_info) == expected


def test_team_path_cannot_be_the_source(copy_env):
    """团队目录是只读视图：当源既读不到容器里那份 tmpfs，也绕开人工确认。"""
    from app.services.ai.tools.workspace_transfer_tools import resolve_workspace_source

    user_info = {
        "user_id": "1",
        "user_name": "alice",
        "workspace_root": str(copy_env["private_root"]),
    }
    for raw in (
        f"/workspace/.team/{SPACE_ID}/reports",
        "/workspace/.team",
        "team/demo/reports",
    ):
        with pytest.raises(ValueError):
            resolve_workspace_source(raw, user_info)


def test_team_target_translation(copy_env):
    """容器用 space_id、磁盘用 slug：三种写法都要翻到同一个宿主路径。"""
    from app.services.ai.tools.workspace_transfer_tools import resolve_team_target

    user_info = {
        "user_id": "1",
        "user_name": "alice",
        "workspace_root": str(copy_env["private_root"]),
        "fs_acl": {
            "spaces": {
                SPACE_ID: {"slug": SLUG, "name": "演示空间", "prefixes": {"reports": "write"}}
            }
        },
    }
    expected = os.path.normpath(str(copy_env["reports"]))
    # 真实挂载根是点开头的 `/workspace/.team`（tmpfs 遮罩）；写成 `/workspace/team` 会让
    # 模型在真机上 404，所以旧写法必须报错而不是被当成工作区子目录静默翻译。
    assert resolve_team_target(f"/workspace/.team/{SPACE_ID}/reports", user_info) == expected
    with pytest.raises(ValueError):
        resolve_team_target(f"/workspace/team/{SPACE_ID}/reports", user_info)
    assert resolve_team_target(f"team/{SPACE_ID}/reports", user_info) == expected
    assert resolve_team_target(f"team/{SLUG}/reports", user_info) == expected
    assert resolve_team_target(str(copy_env["reports"]), user_info) == expected


def test_workspace_path_cannot_be_the_target(copy_env):
    """目标是 `ask` 语义里的写：不能悄悄写回自己工作区（那是写文件工具的活）。"""
    from app.services.ai.tools.workspace_transfer_tools import resolve_team_target

    with pytest.raises(ValueError):
        resolve_team_target("/workspace/projects/demo", {"user_id": "1"})


@pytest.mark.asyncio
async def test_copy_directory_into_team_space(copy_env):
    """整目录复制：内容齐全、跳过 `.git`、源保留。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    result = await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo",
            "target_dir": f"team/{SPACE_ID}/reports",
        }
    )

    assert result["status"] == "ok", result
    assert result["is_dir"] is True
    landed = copy_env["reports"] / "demo"
    assert landed.is_dir()
    assert (landed / "README.md").read_text(encoding="utf-8") == "# demo\n"
    assert (landed / "src" / "main.py").is_file()
    assert not (landed / ".git").exists(), "点开头目录（含 .git）必须跳过"
    assert copy_env["project"].is_dir(), "只复制不移动：源必须保留"
    assert result["copied_files"] == 2


@pytest.mark.asyncio
async def test_readonly_target_is_rejected(copy_env):
    """只读目录 → 明确拒绝（判权来自 service，与网页端点同口径）。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="read")
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
            }
        )
    assert "没有可编辑权限" in str(excinfo.value)
    assert not (copy_env["reports"] / "demo").exists()


@pytest.mark.asyncio
async def test_same_name_directory_conflict_is_rejected(copy_env):
    """目标已有同名目录 → 拒绝，不静默合并。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    (copy_env["reports"] / "demo").mkdir()
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
            }
        )
    assert "已存在同名" in str(excinfo.value)


@pytest.mark.asyncio
async def test_missing_identity_fails_closed(copy_env):
    """没有身份上下文（定时任务 / 内部自调用）→ 一律拒绝。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    current = _set_context(copy_env, with_identity=False)
    assert current
    from app.utils.context import current_user_info

    current_user_info.set(None)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
            }
        )
    assert "缺少用户身份" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# 行为级护栏（源码级断言锁不住这些：把逻辑挪进走不到的分支也照样绿）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_narrowed_subdirectory_blocks_copy_and_cleans_partial_result(copy_env):
    """「空间前缀 write + 更深子目录 read 收窄」必须逐子路径生效，且不留半成品。

    这是本次改动最核心的安全承诺：只判目标目录是不够的，一次 copytree 会把
    `reports/demo/archive` 一起写进去。
    """
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    project = copy_env["project"]
    (project / "archive").mkdir()
    (project / "archive" / "secret.md").write_text("不该被写进去", encoding="utf-8")

    _set_context(
        copy_env,
        prefixes={"reports": "write", "reports/demo/archive": "read"},
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
            }
        )
    # 断言必须是**子路径**那一层拒的：顶层「目标路径在团队空间内无写权限」用的是另一个
    # 文案，混在一句里会让「逐子路径复验被人挪走」这种情况也照样绿。
    assert "目标子路径" in str(excinfo.value), str(excinfo.value)
    assert not (copy_env["reports"] / "demo").exists(), "被拒时必须删掉已建的半个目录"


@pytest.mark.asyncio
async def test_dot_prefixed_top_level_entry_is_rejected(copy_env):
    """顶层就是 `.git` / `.env` 时也要拒——递归里的点目录过滤管不到被复制条目本身。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    project = copy_env["project"]
    (project / ".env").write_text("SECRET=1\\n", encoding="utf-8")

    _set_context(copy_env, permission="write")
    for hidden in (".git", ".env"):
        with pytest.raises(ValueError) as excinfo:
            await copy_to_team_space.ainvoke(
                {
                    "source_path": f"/workspace/projects/demo/{hidden}",
                    "target_dir": f"team/{SPACE_ID}/reports",
                }
            )
        assert "以点开头" in str(excinfo.value), hidden
    assert not (copy_env["reports"] / ".git").exists()
    assert not (copy_env["reports"] / ".env").exists()


@pytest.mark.asyncio
async def test_trash_source_and_versions_target_are_rejected(copy_env):
    """回收站内容不能一步共享；目标不能是历史副本目录。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    private_root = copy_env["private_root"]
    (private_root / ".trash").mkdir(exist_ok=True)
    (private_root / ".trash" / "old.md").write_text("x", encoding="utf-8")
    versions_dir = copy_env["team_space"] / ".versions"
    versions_dir.mkdir(exist_ok=True)

    _set_context(copy_env, permission="write")
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {"source_path": "/workspace/.trash/old.md", "target_dir": f"team/{SPACE_ID}/reports"}
        )
    assert "回收站" in str(excinfo.value)

    # 目标落到 `.versions`：`assert_path_allowed` 先把它当「AI 不可见的内部目录」拒掉，
    # 所以文案是「安全越权拦截」而不是「历史副本」。这里只断言**确实被拒且没写进去**，
    # 不去钉死是哪一层拒的（两层拒都对，钉文案反而会随判权层调整而假红）。
    with pytest.raises(ValueError):
        await copy_to_team_space.ainvoke(
            {"source_path": "/workspace/projects/demo", "target_dir": f"team/{SPACE_ID}/.versions"}
        )
    assert not (versions_dir / "demo").exists()


def test_container_only_mounts_are_not_translated_as_workspace_children(copy_env):
    """容器私有的子挂载不能按「工作区子目录」硬拼。

    `/workspace/.team` 是团队只读视图、`/workspace/skills` 是 tmpfs 合并视图——两者在宿主
    都没有等价路径，硬拼会读到另一份内容或复制一个空壳目录。
    """
    from app.services.ai.tools.workspace_transfer_tools import resolve_workspace_source

    user_info = {
        "user_id": "1",
        "user_name": "alice",
        "fs_acl": {"spaces": {SPACE_ID: {"slug": SLUG, "name": "演示空间", "prefixes": {}}}},
    }
    for raw in (
        "/workspace/.team",
        f"/workspace/.team/{SPACE_ID}/reports",
        "/workspace/skills/any",
        # 宿主上真实存在的空挂载点：裸拼会「成功」把空目录推进团队空间
        "/workspace/public",
        "/workspace/public/somefile.txt",
        # 挂载根本身：整根复制等于一次共享全部个人技能
        "/workspace/personal-skills",
        # 相对写法必须与容器路径同口径（模型常写 `projects/demo` 这种相对路径）
        "public",
        "personal-skills",
        "skills/any",
    ):
        with pytest.raises(ValueError):
            resolve_workspace_source(raw, user_info)

    # 有确定宿主对应路径的两个前缀仍要正确翻译
    assert resolve_workspace_source(
        "/workspace/personal-skills/my-skill", user_info
    ) == os.path.normpath(os.path.join(str(copy_env["private_root"]), "skills", "my-skill"))
    # 同一语义的两种写法必须落到同一位置（相对写法曾翻译到 <私有根>/personal-skills 空壳）
    assert resolve_workspace_source(
        "personal-skills/my-skill", user_info
    ) == resolve_workspace_source("/workspace/personal-skills/my-skill", user_info)
    # 必须精确等于「公共 docs 根」下的路径：只写 endswith("docs/a.md") 的话，
    # 错译成 <工作区>/public/docs/a.md 也能通过——那正好是这条用例要防的回归。
    assert resolve_workspace_source("/workspace/public/docs/a.md", user_info) == os.path.normpath(
        os.path.join(str(copy_env["data_root"]), "docs", "a.md")
    )


def test_parent_segments_are_rejected_at_the_translation_layer(copy_env):
    """`..` 在翻译层就拒，别把「格式错误」留成下游的「权限错误」。"""
    from app.services.ai.tools.workspace_transfer_tools import (
        resolve_team_target,
        resolve_workspace_source,
    )

    user_info = {"user_id": "1", "user_name": "alice"}
    with pytest.raises(ValueError):
        resolve_workspace_source("/workspace/../etc/passwd", user_info)
    with pytest.raises(ValueError):
        resolve_team_target("team/x/../../../etc", user_info)


# --------------------------------------------------------------------------- #
# overwrite 开关：默认不覆盖；显式 overwrite=true 时同名文件覆盖、同名目录合并
# --------------------------------------------------------------------------- #


def _version_contents(env, rel: str) -> list[str]:
    """读取 `.versions/<rel>.<时间戳>` 的历史副本正文。"""
    target = env["team_space"] / ".versions" / rel
    if not target.parent.is_dir():
        return []
    return [
        path.read_text(encoding="utf-8")
        for path in sorted(target.parent.glob(target.name + ".*"))
        if path.is_file()
    ]


def test_overwrite_parameter_defaults_to_false_in_tool_schema():
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    schema = copy_to_team_space.args_schema.model_json_schema()
    assert schema["properties"]["overwrite"]["default"] is False
    assert "overwrite" not in schema.get("required", [])
    assert "覆盖" in schema["properties"]["overwrite"]["description"]


@pytest.mark.asyncio
async def test_default_copy_keeps_existing_file_and_appends_suffix(copy_env):
    """不传 overwrite 时保持旧行为：同名文件追加短后缀，不覆盖。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    existing = copy_env["reports"] / "README.md"
    existing.write_text("旧内容", encoding="utf-8")
    result = await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo/README.md",
            "target_dir": f"team/{SPACE_ID}/reports",
        }
    )
    assert result["overwritten_files"] == 0
    assert result["target_path"] != str(existing)
    assert existing.read_text(encoding="utf-8") == "旧内容"
    assert os.path.basename(result["target_path"]).startswith("README_")
    assert _version_contents(copy_env, "reports/README.md") == []


@pytest.mark.asyncio
async def test_overwrite_true_replaces_file_and_keeps_version_backup(copy_env):
    """overwrite=true：覆盖同名文件、不再产生带后缀的第二份，旧内容进 .versions。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    existing = copy_env["reports"] / "README.md"
    existing.write_text("旧内容", encoding="utf-8")
    result = await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo/README.md",
            "target_dir": f"team/{SPACE_ID}/reports",
            "overwrite": True,
        }
    )
    assert result["overwritten_files"] == 1
    assert result["target_path"] == str(existing)
    assert existing.read_text(encoding="utf-8") == "# demo\n"
    assert sorted(p.name for p in copy_env["reports"].iterdir()) == ["README.md"]
    assert _version_contents(copy_env, "reports/README.md") == ["旧内容"]
    assert copy_env["project"].joinpath("README.md").is_file(), "只复制不移动：源保留"


@pytest.mark.asyncio
async def test_overwrite_true_merges_directory_and_keeps_target_only_files(copy_env):
    """overwrite=true：同名目录逐层合并，源里没有的旧文件保留。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    (dest / "README.md").write_text("旧 README", encoding="utf-8")
    (dest / "src").mkdir()
    (dest / "src" / "main.py").write_text("旧 main", encoding="utf-8")
    (dest / "keep.txt").write_text("目标独有", encoding="utf-8")
    (dest / "legacy").mkdir()
    (dest / "legacy" / "old.txt").write_text("旧文件", encoding="utf-8")
    (copy_env["project"] / "new.md").write_text("新增", encoding="utf-8")

    result = await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo",
            "target_dir": f"team/{SPACE_ID}/reports",
            "overwrite": True,
        }
    )

    assert result["overwritten_files"] == 2
    assert result["copied_files"] == 3
    assert (dest / "README.md").read_text(encoding="utf-8") == "# demo\n"
    assert (dest / "src" / "main.py").read_text(encoding="utf-8") == "print(1)\n"
    assert (dest / "new.md").read_text(encoding="utf-8") == "新增"
    assert (dest / "keep.txt").read_text(encoding="utf-8") == "目标独有"
    assert (dest / "legacy" / "old.txt").read_text(encoding="utf-8") == "旧文件"
    assert not (dest / ".git").exists()
    assert _version_contents(copy_env, "reports/demo/README.md") == ["旧 README"]
    assert _version_contents(copy_env, "reports/demo/src/main.py") == ["旧 main"]
    assert _version_contents(copy_env, "reports/demo/keep.txt") == []


@pytest.mark.asyncio
async def test_overwrite_merge_checks_every_subpath_before_writing(copy_env):
    """合并前先做完全部逐子路径判权；深层只读时原有内容与新增文件都不许动。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    project = copy_env["project"]
    (project / "archive").mkdir()
    (project / "archive" / "secret.md").write_text("新内容", encoding="utf-8")
    dest = copy_env["reports"] / "demo"
    (dest / "archive").mkdir(parents=True)
    (dest / "archive" / "secret.md").write_text("旧内容", encoding="utf-8")
    (dest / "README.md").write_text("旧 README", encoding="utf-8")

    _set_context(
        copy_env,
        prefixes={"reports": "write", "reports/demo/archive": "read"},
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "目标子路径" in str(excinfo.value), str(excinfo.value)
    assert (dest / "README.md").read_text(encoding="utf-8") == "旧 README"
    assert (dest / "archive" / "secret.md").read_text(encoding="utf-8") == "旧内容"
    assert not (dest / "new.md").exists()


@pytest.mark.asyncio
async def test_overwrite_backup_failure_aborts_without_touching_existing_file(
    copy_env, monkeypatch
):
    """保留旧版本失败就放弃覆盖（fail-closed），不能留下无法回滚的覆盖。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space
    from app.utils import fs_versions

    _set_context(copy_env, permission="write")
    existing = copy_env["reports"] / "README.md"
    existing.write_text("旧内容", encoding="utf-8")

    def fail_backup(path, **kwargs):
        raise OSError("模拟磁盘满")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", fail_backup)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo/README.md",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "历史副本" in str(excinfo.value), str(excinfo.value)
    assert existing.read_text(encoding="utf-8") == "旧内容"


@pytest.mark.asyncio
async def test_overwrite_refuses_file_directory_type_mismatch(copy_env):
    """同名但类型不同不能强替：文件不覆盖目录，目录也不覆盖文件。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")

    as_dir = copy_env["reports"] / "README.md"
    as_dir.mkdir()
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo/README.md",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "同名目录" in str(excinfo.value), str(excinfo.value)
    assert as_dir.is_dir()

    as_file = copy_env["reports"] / "demo"
    as_file.write_text("同名文件", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "同名文件" in str(excinfo.value), str(excinfo.value)
    assert as_file.read_text(encoding="utf-8") == "同名文件"


@pytest.mark.asyncio
async def test_overwrite_merge_midwrite_failure_restores_overwritten_files(
    copy_env, monkeypatch
):
    """合并中途写盘失败：已覆盖文件从 .versions 还原，并清掉本次新产生的重复备份。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    (dest / "README.md").write_text("旧 README", encoding="utf-8")
    (dest / "src").mkdir()
    (dest / "src" / "main.py").write_text("旧 main", encoding="utf-8")
    (dest / "keep.txt").write_text("目标独有", encoding="utf-8")

    real_replace = service._replace_file_atomically
    calls: list[str] = []

    def flaky_replace(source_path: str, destination: str, **kwargs) -> None:
        calls.append(destination)
        if len(calls) == 2:
            raise OSError("模拟磁盘满")
        return real_replace(source_path, destination, **kwargs)

    monkeypatch.setattr(service, "_replace_file_atomically", flaky_replace)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "磁盘满" in str(excinfo.value), str(excinfo.value)
    assert (dest / "README.md").read_text(encoding="utf-8") == "旧 README"
    assert (dest / "src" / "main.py").read_text(encoding="utf-8") == "旧 main"
    assert (dest / "keep.txt").read_text(encoding="utf-8") == "目标独有"
    assert _version_contents(copy_env, "reports/demo/README.md") == []
    assert _version_contents(copy_env, "reports/demo/src/main.py") == []


def _history_ids(env, rel: str) -> list[str]:
    from app.utils.fs_versions import list_file_versions

    return [
        item["version_id"]
        for item in list_file_versions(str(env["team_space"] / rel), limit=100)
    ]


def _fill_history(env, rel: str) -> list[str]:
    """把目标文件的历史填到默认上限，返回填充后的版本 id（新 → 旧）。"""
    from app.utils.fs_versions import DEFAULT_MAX_VERSIONS_PER_FILE, backup_team_file_before_overwrite

    target = env["team_space"] / rel
    for index in range(DEFAULT_MAX_VERSIONS_PER_FILE):
        target.write_text(f"历史 {index}", encoding="utf-8")
        backup_team_file_before_overwrite(str(target))
    return _history_ids(env, rel)


@pytest.mark.asyncio
async def test_overwrite_refuses_symlink_destinations(copy_env):
    """目标软链不是普通文件：无论指向目录还是文件都必须拒绝，而不是把链接替换掉。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")

    real_dir = copy_env["reports"] / "real_dir"
    real_dir.mkdir()
    (real_dir / "keep.txt").write_text("目录里的内容", encoding="utf-8")
    dir_link = copy_env["reports"] / "README.md"
    dir_link.symlink_to(real_dir, target_is_directory=True)

    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo/README.md",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "符号链接" in str(excinfo.value), str(excinfo.value)
    assert dir_link.is_symlink(), "不能把指向目录的软链替换成普通文件"
    assert (real_dir / "keep.txt").read_text(encoding="utf-8") == "目录里的内容"

    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    (dest / "README.md").write_text("旧 README", encoding="utf-8")
    (copy_env["project"] / "extra.md").write_text("新内容", encoding="utf-8")
    other = copy_env["reports"] / "other.md"
    other.write_text("别人的文件", encoding="utf-8")
    file_link = dest / "extra.md"
    file_link.symlink_to(other)

    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "符号链接" in str(excinfo.value), str(excinfo.value)
    assert file_link.is_symlink(), "不能把指文件软链替换成普通文件"
    assert other.read_text(encoding="utf-8") == "别人的文件"
    assert (dest / "README.md").read_text(encoding="utf-8") == "旧 README", "失败前不能已覆盖其它文件"


@pytest.mark.asyncio
async def test_overwrite_merge_backup_failure_does_not_prune_old_history(
    copy_env, monkeypatch
):
    """合并被放弃时，之前文件的 20 份旧历史一份都不能少。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space
    from app.utils import fs_versions

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    (dest / "src").mkdir(parents=True)
    for rel, old in (("README.md", "旧 README"), ("src/main.py", "旧 main")):
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(old, encoding="utf-8")
        _fill_history(copy_env, f"reports/demo/{rel}")
        path.write_text(old, encoding="utf-8")

    original = {
        rel: _history_ids(copy_env, f"reports/demo/{rel}")
        for rel in ("README.md", "src/main.py")
    }
    assert all(len(ids) == 20 for ids in original.values())

    real_backup = fs_versions.backup_team_file_before_overwrite
    calls = {"n": 0}

    def flaky_backup(path, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("模拟磁盘满")
        return real_backup(path, **kwargs)

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", flaky_backup)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "磁盘满" in str(excinfo.value), str(excinfo.value)
    for rel, ids in original.items():
        after = _history_ids(copy_env, f"reports/demo/{rel}")
        assert after == ids, "失败后历史必须仍恰好是原来的 20 份（不能 prune，也不能多出本次备份）"
        assert (dest / rel).read_text(encoding="utf-8") == (
            "旧 README" if rel == "README.md" else "旧 main"
        )


@pytest.mark.asyncio
async def test_overwrite_merge_detects_source_swapped_for_symlink_after_preflight(
    copy_env, monkeypatch
):
    """preflight 之后源文件被换成软链：必须中止，不能把软链目标内容拷进团队。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    (dest / "README.md").write_text("旧 README", encoding="utf-8")
    (dest / "src").mkdir()
    (dest / "src" / "main.py").write_text("旧 main", encoding="utf-8")

    secret = copy_env["data_root"] / "secret.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")
    real_backup = service._backup_team_file_before_overwrite

    def swap_source_after_backup(path, **kwargs):
        backup_path = real_backup(path, **kwargs)
        source_readme = copy_env["project"] / "README.md"
        source_readme.unlink()
        source_readme.symlink_to(secret)
        return backup_path

    monkeypatch.setattr(
        service, "_backup_team_file_before_overwrite", swap_source_after_backup
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "源文件在复制过程中" in str(excinfo.value), str(excinfo.value)
    assert (dest / "README.md").read_text(encoding="utf-8") == "旧 README"
    assert (dest / "src" / "main.py").read_text(encoding="utf-8") == "旧 main"
    assert not (dest / "secret.txt").exists()


@pytest.mark.asyncio
async def test_overwrite_merge_failure_removes_files_created_this_run(
    copy_env, monkeypatch
):
    """中途失败只清本次新建的文件/目录，既有目标文件与目录保持原样。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    (copy_env["project"] / "new_root.txt").write_text("新增顶层", encoding="utf-8")
    (copy_env["project"] / "newdir").mkdir()
    (copy_env["project"] / "newdir" / "child.txt").write_text("新增子文件", encoding="utf-8")
    dest = copy_env["reports"] / "demo"
    (dest / "src").mkdir(parents=True)
    (dest / "src" / "main.py").write_text("旧 main", encoding="utf-8")

    def fail_replace(*args, **kwargs):
        raise OSError("模拟磁盘满")

    monkeypatch.setattr(service, "_replace_file_atomically", fail_replace)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "磁盘满" in str(excinfo.value), str(excinfo.value)
    assert not (dest / "README.md").exists(), "本次新建的文件要清理掉"
    assert not (dest / "new_root.txt").exists()
    assert not (dest / "newdir").exists(), "本次新建的目录要清理掉"
    assert (dest / "src" / "main.py").read_text(encoding="utf-8") == "旧 main", "既有目录不能被误删"


@pytest.mark.asyncio
async def test_overwrite_merge_restore_failure_is_reported(copy_env, monkeypatch):
    """还原本身再失败时不能只打 warning：错误要明确告知备份在哪。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    (dest / "README.md").write_text("旧 README", encoding="utf-8")
    (dest / "src").mkdir()
    (dest / "src" / "main.py").write_text("旧 main", encoding="utf-8")

    real_replace = service._replace_file_atomically
    calls = {"n": 0}

    def flaky_replace(source_path, destination, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # 第 2 次写盘失败
            raise OSError("模拟磁盘满")
        real_replace(source_path, destination, **kwargs)

    def fail_restore(*args, **kwargs):
        raise OSError("还原也失败")

    monkeypatch.setattr(service, "_replace_file_atomically", flaky_replace)
    monkeypatch.setattr(service, "_restore_overwritten_file", fail_restore)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    message = str(excinfo.value)
    assert "未能自动还原" in message, message
    assert ".versions" in message, message
    remaining = [
        _version_contents(copy_env, "reports/demo/README.md"),
        _version_contents(copy_env, "reports/demo/src/main.py"),
    ]
    assert any(remaining), "还原失败的文件必须保留 .versions 备份"
    assert sum(1 for contents in remaining if contents) == 1


@pytest.mark.asyncio
async def test_overwrite_success_prunes_history_back_to_limit(copy_env):
    """成功后要补做本应延迟的 prune：历史回到 20 份且最新一份是本次覆盖前的旧内容。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    target = copy_env["reports"] / "README.md"
    target.write_text("旧内容", encoding="utf-8")
    _fill_history(copy_env, "reports/README.md")
    target.write_text("旧内容", encoding="utf-8")
    before = _history_ids(copy_env, "reports/README.md")
    assert len(before) == 20

    result = await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo/README.md",
            "target_dir": f"team/{SPACE_ID}/reports",
            "overwrite": True,
        }
    )
    assert result["overwritten_files"] == 1
    after = _history_ids(copy_env, "reports/README.md")
    assert len(after) == 20
    assert len(set(before) - set(after)) == 1, "成功后才按上限淘汰最旧的一份额"
    assert "旧内容" in _version_contents(copy_env, "reports/README.md")


@pytest.mark.asyncio
async def test_overwrite_single_file_failure_removes_new_backup(copy_env, monkeypatch):
    """单文件覆盖写盘失败：目标不动，本次新建的备份也要清掉（历史仍为原 20 份）。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    target = copy_env["reports"] / "README.md"
    target.write_text("旧内容", encoding="utf-8")
    _fill_history(copy_env, "reports/README.md")
    target.write_text("旧内容", encoding="utf-8")
    before = _history_ids(copy_env, "reports/README.md")
    assert len(before) == 20

    def fail_replace(*args, **kwargs):
        raise OSError("模拟磁盘满")

    monkeypatch.setattr(service, "_replace_file_atomically", fail_replace)
    for _ in range(2):  # 重试同样失败，历史不能在失败路径累积
        with pytest.raises(ValueError) as excinfo:
            await copy_to_team_space.ainvoke(
                {
                    "source_path": "/workspace/projects/demo/README.md",
                    "target_dir": f"team/{SPACE_ID}/reports",
                    "overwrite": True,
                }
            )
        assert "磁盘满" in str(excinfo.value), str(excinfo.value)
        assert target.read_text(encoding="utf-8") == "旧内容"
        assert _history_ids(copy_env, "reports/README.md") == before


@pytest.mark.asyncio
async def test_overwrite_merge_aborts_when_target_subdir_swapped_for_symlink(
    copy_env, monkeypatch
):
    """预检后目标子目录被换成软链：不能沿软链把新文件写进只读目录。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    (dest / "README.md").write_text("旧 README", encoding="utf-8")
    (dest / "sub").mkdir()
    (copy_env["project"] / "sub").mkdir()
    (copy_env["project"] / "sub" / "new.txt").write_text("新内容", encoding="utf-8")
    archive = copy_env["readonly_dir"]

    real_backup = service._backup_team_file_before_overwrite
    swapped = {"done": False}

    def swap_target_subdir_after_backup(path, **kwargs):
        backup_path = real_backup(path, **kwargs)
        if not swapped["done"]:
            (dest / "sub").rmdir()
            (dest / "sub").symlink_to(archive, target_is_directory=True)
            swapped["done"] = True
        return backup_path

    monkeypatch.setattr(
        service, "_backup_team_file_before_overwrite", swap_target_subdir_after_backup
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "目标" in str(excinfo.value), str(excinfo.value)
    assert not (archive / "new.txt").exists(), "不能沿目标子目录软链写到只读目录"
    assert (dest / "sub").is_symlink()
    assert (dest / "README.md").read_text(encoding="utf-8") == "旧 README"
    assert not (dest / "src").exists(), "失败时本次新建的目录要清理掉"
    assert _version_contents(copy_env, "reports/demo/README.md") == [], "失败不能留污染历史"


@pytest.mark.asyncio
async def test_overwrite_single_file_aborts_when_target_dir_swapped_for_symlink(
    copy_env, monkeypatch
):
    """单文件覆盖也要从团队根开始逐段校验目标父目录，不能沿父目录软链落盘。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    reports = copy_env["reports"]
    writable = reports / "writable"
    writable.mkdir()
    (writable / "README.md").write_text("旧内容", encoding="utf-8")
    moved = reports / "writable-moved"
    archive = copy_env["readonly_dir"]

    real_backup = service._backup_team_file_before_overwrite
    swapped = {"done": False}

    def swap_target_dir_after_backup(path, **kwargs):
        backup_path = real_backup(path, **kwargs)
        if not swapped["done"]:
            writable.rename(moved)
            writable.symlink_to(archive, target_is_directory=True)
            swapped["done"] = True
        return backup_path

    monkeypatch.setattr(
        service, "_backup_team_file_before_overwrite", swap_target_dir_after_backup
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo/README.md",
                "target_dir": f"team/{SPACE_ID}/reports/writable",
                "overwrite": True,
            }
        )
    assert "目标" in str(excinfo.value), str(excinfo.value)
    assert not (archive / "README.md").exists(), "不能沿目标父目录软链写到只读目录"
    assert writable.is_symlink()
    assert (moved / "README.md").read_text(encoding="utf-8") == "旧内容"
    assert _version_contents(copy_env, "reports/writable/README.md") == []


@pytest.mark.asyncio
async def test_overwrite_single_file_aborts_when_target_changed_after_backup(
    copy_env, monkeypatch
):
    """备份后目标被另一写者修改：返回冲突，不覆盖新内容，也不留下本次重复备份。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    target = copy_env["reports"] / "README.md"
    target.write_text("旧内容", encoding="utf-8")

    real_backup = service._backup_team_file_before_overwrite
    changed = {"done": False}

    def change_target_after_backup(path, **kwargs):
        backup_path = real_backup(path, **kwargs)
        if not changed["done"]:
            target.write_text("并发写入的新内容", encoding="utf-8")
            changed["done"] = True
        return backup_path

    monkeypatch.setattr(
        service, "_backup_team_file_before_overwrite", change_target_after_backup
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo/README.md",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "目标" in str(excinfo.value), str(excinfo.value)
    assert target.read_text(encoding="utf-8") == "并发写入的新内容"
    assert _version_contents(copy_env, "reports/README.md") == []


@pytest.mark.asyncio
async def test_overwrite_merge_aborts_when_target_file_changed_after_backup(
    copy_env, monkeypatch
):
    """目录合并的备份后目标文件被改：整轮中止，不写入旧源内容。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    dest.mkdir()
    target = dest / "README.md"
    target.write_text("旧 README", encoding="utf-8")

    real_backup = service._backup_team_file_before_overwrite
    changed = {"done": False}

    def change_target_after_backup(path, **kwargs):
        backup_path = real_backup(path, **kwargs)
        if not changed["done"]:
            target.write_text("并发写入的新内容", encoding="utf-8")
            changed["done"] = True
        return backup_path

    monkeypatch.setattr(
        service, "_backup_team_file_before_overwrite", change_target_after_backup
    )
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert "目标" in str(excinfo.value), str(excinfo.value)
    assert target.read_text(encoding="utf-8") == "并发写入的新内容"
    assert _version_contents(copy_env, "reports/demo/README.md") == []


@pytest.mark.asyncio
async def test_overwrite_merge_rollback_keeps_concurrent_edit_and_backup(
    copy_env, monkeypatch
):
    """中途失败时目标已被别人修改：不能用旧备份无条件覆盖，且要保留备份并报告。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    dest = copy_env["reports"] / "demo"
    (dest / "src").mkdir(parents=True)
    original = {
        dest / "README.md": "旧 README",
        dest / "src" / "main.py": "旧 main",
    }
    for path, text in original.items():
        path.write_text(text, encoding="utf-8")

    real_replace = service._replace_file_atomically
    calls = {"n": 0}

    def flaky_replace(source_path, destination, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            # 最后一笔失败前，另一个写者更新了刚才已经被覆盖的第一份文件。
            (dest / "README.md").write_text("别人的新编辑", encoding="utf-8")
            raise OSError("模拟磁盘满")
        return real_replace(source_path, destination, **kwargs)

    monkeypatch.setattr(service, "_replace_file_atomically", flaky_replace)
    with pytest.raises(ValueError) as excinfo:
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    message = str(excinfo.value)
    assert "未能自动还原" in message, message
    assert "模拟磁盘满" in message, message
    assert (dest / "README.md").read_text(encoding="utf-8") == "别人的新编辑"
    assert (dest / "src" / "main.py").read_text(encoding="utf-8") == "旧 main"
    rel = "reports/demo/README.md"
    assert "旧 README" in _version_contents(copy_env, rel), "没还原就必须保留旧备份"


@pytest.mark.asyncio
@pytest.mark.parametrize("overwrite", [False, True])
async def test_trailing_dot_forbidden_extensions_blocked_for_single_file_and_dir(
    copy_env, overwrite
):
    """单文件/覆盖单文件/目录复制/目录合并四处口径统一拦截尾随点高危扩展名。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")

    # 1. 单文件（新写 / 覆盖）
    bad_file = copy_env["private_root"] / "payload.exe."
    bad_file.write_text("MZ", encoding="utf-8")
    if overwrite:
        (copy_env["reports"] / "payload.exe.").write_text("old", encoding="utf-8")
    with pytest.raises(ValueError, match="禁止复制该类型文件"):
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/payload.exe.",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": overwrite,
            }
        )

    # 2. 目录复制 / 目录合并
    bad_dir = copy_env["private_root"] / "projects" / "bad_ext_dir"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "shell.php .").write_text("<?php echo 1;", encoding="utf-8")
    if overwrite:
        (copy_env["reports"] / "bad_ext_dir").mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="禁止复制的文件类型"):
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/bad_ext_dir",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": overwrite,
            }
        )
    if not overwrite:
        assert not (copy_env["reports"] / "bad_ext_dir").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("overwrite", [False, True])
async def test_control_chars_in_dir_entries_are_rejected(copy_env, overwrite):
    """源目录含控制字符文件名（含 evil.exe\\n）或目录名时，必须直接拒绝且不落盘。"""
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")

    # 控制字符文件名（同时试图绕过 .exe 黑名单）
    ctrl_file_dir = copy_env["private_root"] / "projects" / "ctrl_file_dir"
    ctrl_file_dir.mkdir(parents=True, exist_ok=True)
    (ctrl_file_dir / "evil.exe\n").write_text("bad", encoding="utf-8")
    if overwrite:
        (copy_env["reports"] / "ctrl_file_dir").mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="非法控制字符"):
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/ctrl_file_dir",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": overwrite,
            }
        )
    assert not (copy_env["reports"] / "ctrl_file_dir" / "evil.exe\n").exists()

    # 控制字符子目录名
    ctrl_subdir = copy_env["private_root"] / "projects" / "ctrl_subdir"
    (ctrl_subdir / "sub\x07dir").mkdir(parents=True, exist_ok=True)
    (ctrl_subdir / "sub\x07dir" / "ok.txt").write_text("hi", encoding="utf-8")
    if overwrite:
        (copy_env["reports"] / "ctrl_subdir").mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="非法控制字符"):
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/ctrl_subdir",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": overwrite,
            }
        )
    assert not (copy_env["reports"] / "ctrl_subdir" / "sub\x07dir").exists()


@pytest.mark.asyncio
async def test_overwrite_single_file_backup_detects_target_swapped_for_symlink_before_backup(
    copy_env, monkeypatch
):
    """preflight 与备份之间目标文件被替换成软链：备份层 O_NOFOLLOW + expected_stat 拦截为 409。"""
    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    target = copy_env["reports"] / "README.md"
    target.write_text("旧内容", encoding="utf-8")
    secret = copy_env["data_root"] / "secret.txt"
    secret.write_text("HOST-SECRET", encoding="utf-8")

    real_open_root = service._open_team_root_fd

    def swap_target_to_symlink(team_root):
        target.unlink()
        target.symlink_to(secret)
        return real_open_root(team_root)

    monkeypatch.setattr(service, "_open_team_root_fd", swap_target_to_symlink)
    with pytest.raises(ValueError, match="目标路径在复制过程中发生了变化"):
        await copy_to_team_space.ainvoke(
            {
                "source_path": "/workspace/projects/demo/README.md",
                "target_dir": f"team/{SPACE_ID}/reports",
                "overwrite": True,
            }
        )
    assert _version_contents(copy_env, "reports/README.md") == []
    assert secret.read_text(encoding="utf-8") == "HOST-SECRET"


@pytest.mark.asyncio
async def test_special_permission_bits_are_stripped_on_copy(copy_env):
    """复制带有 SUID/SGID/Sticky 特殊权限位的源文件时，落盘文件必须剥离特殊位。"""
    import stat

    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space

    _set_context(copy_env, permission="write")
    special_file = copy_env["project"] / "script.sh"
    special_file.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    try:
        os.chmod(special_file, 0o1755)
    except OSError:
        pytest.skip("当前文件系统不支持设置 sticky 权限位")

    # overwrite=True 新建文件（走 _create_new_file_from_source -> _apply_source_metadata）
    result = await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo/script.sh",
            "target_dir": f"team/{SPACE_ID}/reports",
            "overwrite": True,
        }
    )
    landed = copy_env["reports"] / "script.sh"
    assert result["status"] == "ok"
    assert (stat.S_IMODE(os.lstat(landed).st_mode) & 0o7000) == 0


@pytest.mark.asyncio
async def test_sandbox_roots_cache_enforces_max_entries_limit(monkeypatch):
    """_sandbox_roots_cache 超出上限时先清过期项，仍超限则淘汰最旧项，防止无界增长。"""
    from app.services.ai.tools import workspace_transfer_tools as wtt

    monkeypatch.setattr(wtt, "_SANDBOX_ROOTS_CACHE_MAX_ENTRIES", 3)
    monkeypatch.setattr(wtt, "_SANDBOX_ROOTS_CACHE_TTL_SECONDS", 60.0)
    wtt._sandbox_roots_cache.clear()
    try:
        # 写入 1 条已过期 + 2 条有效
        wtt._store_sandbox_roots_cache("expired_u", 10.0, "/w", "/w/.team")
        wtt._store_sandbox_roots_cache("u1", 100.0, "/w", "/w/.team")
        wtt._store_sandbox_roots_cache("u2", 101.0, "/w", "/w/.team")
        # 触发容量上限：先清掉 expired_u，保留 u1、u2 并插入 u3
        wtt._store_sandbox_roots_cache("u3", 102.0, "/w", "/w/.team")
        assert set(wtt._sandbox_roots_cache.keys()) == {"u1", "u2", "u3"}

        # 全部未过期再次超限：淘汰最旧的 u1
        wtt._store_sandbox_roots_cache("u4", 103.0, "/w", "/w/.team")
        assert len(wtt._sandbox_roots_cache) == 3
        assert set(wtt._sandbox_roots_cache.keys()) == {"u2", "u3", "u4"}
    finally:
        wtt._sandbox_roots_cache.clear()


@pytest.mark.asyncio
async def test_overwrite_copy_and_merge_acquire_team_write_locks_and_release_cleanly(
    copy_env, monkeypatch
):
    """覆盖单文件与合并目录均接入团队路径写锁，结束后锁表清零无泄漏。"""
    from contextlib import contextmanager

    from app.services import fs_team_copy_service as service
    from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space
    from app.utils import team_write_guard

    _set_context(copy_env, permission="write")
    single_locked: list[str] = []
    batch_locked: list[list[str]] = []
    real_single = team_write_guard.team_file_write_lock
    real_batch = team_write_guard.team_files_write_lock

    @contextmanager
    def spy_single(path: str):
        single_locked.append(path)
        with real_single(path):
            yield

    @contextmanager
    def spy_batch(paths):
        captured = list(paths)
        batch_locked.append(captured)
        with real_batch(captured):
            yield

    monkeypatch.setattr(service, "team_file_write_lock", spy_single)
    monkeypatch.setattr(service, "team_files_write_lock", spy_batch)

    existing = copy_env["reports"] / "README.md"
    existing.write_text("old\n", encoding="utf-8")
    await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo/README.md",
            "target_dir": f"team/{SPACE_ID}/reports",
            "overwrite": True,
        }
    )
    assert single_locked and single_locked[0].endswith("README.md")

    dest_dir = copy_env["reports"] / "demo"
    dest_dir.mkdir()
    (dest_dir / "README.md").write_text("old dir\n", encoding="utf-8")
    await copy_to_team_space.ainvoke(
        {
            "source_path": "/workspace/projects/demo",
            "target_dir": f"team/{SPACE_ID}/reports",
            "overwrite": True,
        }
    )
    assert batch_locked and len(batch_locked[0]) == 2
    assert team_write_guard._TEAM_WRITE_LOCKS == {}
