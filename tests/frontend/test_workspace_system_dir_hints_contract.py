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
