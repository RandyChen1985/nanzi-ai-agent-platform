"""Contract: 「我的目录」里系统保留目录带小字说明。

需求来源（用户截图）：「能不能一些确定性的目录下面加个小字的说明呢，
sessions 会话目录 / generated 默认文生图保存目录 / sandbox 沙箱目录 /
docs 默认文档保存目录 / skills 技能目录 / uploads 默认上传目录 —— 其他还有吗？」

补充的两个（对着代码里的真实写入点核过）：`scratch`（沙箱临时工作目录）、
`export`（数据导出产物）。

刻意不收录：
- `data` / `fonts`：代码里没有任何地方把它们当系统目录维护；
- `public` / `personal-skills`：前端不加说明、后端列表直接隐藏 —— `public` 只是容器内
  `/workspace/public/docs` 的只读挂载点（内容来自平台 `data/docs`，宿主侧永远为空，
  用户往里放文件看不到也读不到）；`personal-skills` 是历史布局遗留。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "WorkspaceManage.vue"
UTIL = ROOT / "frontend" / "src" / "utils" / "workspaceSystemDirs.ts"
PROBE = ROOT / "tests" / "frontend" / "workspace_system_dirs.cjs"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_system_dir_hints_behaviour_via_node():
    assert PROBE.exists(), "系统目录说明的行为测试脚本缺失"
    proc = subprocess.run(["node", str(PROBE)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "工作空间系统目录说明行为测试全部通过" in proc.stdout


def test_user_named_dirs_all_documented():
    text = _read(UTIL)
    for name, keyword in (
        ("sessions", "会话工作目录"),
        ("generated", "生成产物"),
        ("sandbox", "沙箱临时目录"),
        ("docs", "我的文档"),
        ("skills", "我的技能"),
        ("uploads", "上传附件"),
        # 用户问「其他还有吗」后补充的两个
        ("scratch", "沙箱临时工作目录"),
        ("export", "数据导出"),
    ):
        assert f"{name}:" in text or f"'{name}':" in text, f"{name} 缺少说明"
        assert keyword in text, f"{name} 的说明口径不对（缺 {keyword}）"
    assert "data:" not in text and "fonts:" not in text, "非系统目录不能凭空标注"
    assert "public:" not in text and "personal-skills:" not in text, (
        "public（空挂载点）与 personal-skills（历史布局）已在后端隐藏，不该再有说明"
    )


def test_hint_only_for_direct_children_of_own_workspace_root():
    text = _read(UTIL)
    assert "parentDirectoryOf(item.path)" in text and "normParent !== normRoot" in text, (
        "必须按层级判定：子目录/回收站里的同名文件夹不能显示说明"
    )
    assert "!item.is_dir" in text, "文件不该显示系统目录说明"


def test_page_renders_hint_in_all_three_views():
    text = _read(PAGE)
    assert "systemDirHintFor" in text
    assert "const sysDirHint = (item: FsItem) => systemDirHintFor(item, userWorkspaceRoot.value)" in text
    # 桌面表格 / 移动端文件流 / 卡片视图三处都要接
    assert text.count("sysDirHint(item)") >= 5, "三处视图都要挂上说明（含 title）"


def test_projects_dir_is_consistent_across_layers():
    """`projects/` 是一个「跨层」目录：任何一层漏掉都会让入口点进去报错或丢保护。

    它同时出现在：AI 目录清单、会话提示词、后端根级保留名单（不可删改）、
    list 端点补建（首次点入口时建目录）、前端保护名单与系统目录说明。
    """
    root = ROOT
    backend_reserved = (root / "app/utils/fs_access.py").read_text(encoding="utf-8")
    assert '"projects"' in backend_reserved, "后端根级保留名单缺 projects"

    fs_endpoint = (root / "app/api/v1/endpoints/fs.py").read_text(encoding="utf-8")
    assert "get_user_projects_dir(user_info)" in fs_endpoint, "list 端点缺 projects 补建"

    catalog = (root / "app/services/ai/tools/resource_catalog_tools.py").read_text(encoding="utf-8")
    assert '"directory_name": "projects"' in catalog, "AI 目录清单缺 projects"

    prompts = (root / "app/services/ai/agent_prompts.py").read_text(encoding="utf-8")
    assert "项目目录" in prompts, "会话提示词缺项目目录说明"

    front_protected = (root / "frontend/src/utils/workspacePath.ts").read_text(encoding="utf-8")
    assert "'projects'," in front_protected, "前端保护名单缺 projects"

    page = (root / "frontend/src/views/WorkspaceManage.vue").read_text(encoding="utf-8")
    # 数据源两处都要有（顶部 quickNavLinks 供移动端「我的」面板、railShortcuts 供收起态）
    assert page.count('ref: "mine/projects"') == 2, "railShortcuts 与 quickNavLinks 都要有「我的项目」"
    # 桌面顶部胶囊要去掉与左栏重复的项，否则同一入口出现两次。
    # 2026-12-10 起「上传目录 / 回收站」也一并收掉：左栏目录树里都有，顶上再摆一遍
    # 既占高度也让人犹豫该点哪个。移动端不受影响（手机左栏是收起的）。
    hidden_begin = page.index("const DESKTOP_HIDDEN_NAV_KEYS")
    hidden_block = page[hidden_begin : page.index("const desktopQuickNavLinks", hidden_begin)]
    for key in ("docs", "projects", "uploads", "trash"):
        assert f'"{key}"' in hidden_block, f"桌面 chips 未过滤掉 {key}（左栏已经有了）"
    assert 'v-for="link in desktopQuickNavLinks"' in page, "桌面 chips 应改用过滤后的列表"

    # 「我的目录/我的文档/上传目录」这类入口全仓共四处，每个都要有 projects：
    #   ① 工作空间页收起态 rail  ② 工作空间页顶部 chips（都在 WorkspaceManage.vue）
    #   ③ 工作空间页展开态左栏（TeamSpaceTree.vue，用 path）
    #   ④ 聊天抽屉「快捷」面板（WorkspaceBrowserDrawer.vue，用 markRaw 图标）
    # 漏一处就会出现「这里有一套入口、那里没有」的缺项（第 ④ 处就漏过一次）。
    tree = (root / "frontend/src/components/workspace/TeamSpaceTree.vue").read_text(encoding="utf-8")
    assert "label: '我的项目'" in tree and "path: `${root}/projects`" in tree, (
        "展开态左栏缺「我的项目」，会出现「收起时有、展开后消失」"
    )
    drawer = (root / "frontend/src/components/embed/WorkspaceBrowserDrawer.vue").read_text(encoding="utf-8")
    assert "label: '我的项目'" in drawer and "/projects`" in drawer, (
        "聊天抽屉「快捷」面板缺「我的项目」"
    )

    # 「AI 写权限没被收紧」要按行为断言，不能只查清单里的 permission 字符串
    from app.utils.fs_access import is_runtime_path_writable

    for name in ("projects", "generated", "export", "sandbox", "docs"):
        assert is_runtime_path_writable(
            f"{root}/data/agent_workspaces/probe__1/{name}/x.md",
            {"user_id": 1, "user_name": "probe", "role": "user"},
        ) is True, f"{name} 不应被 AI 写权限拦下"
