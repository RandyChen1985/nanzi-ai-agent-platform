"""参数配置页 UI/UX 深度优化（方案 A）契约与行为测试。

锁定本次 6 项优化的核心行为：
1. ⌘K 全局命令面板（含中文标题匹配与被门控折叠参数）；
2. 跨分组聚合视图（未保存 / 非默认）与一键复制排障摘要；
3. 左栏模块状态胶囊与纯函数行为（node 真跑 configUxHelpers.ts）；
4. 单层吸顶分组头、分区快捷锚点、总开关 Hero 样式与去重底部保存按钮；
5. 沙箱策略 5 宫格卡片直选与单行内联撤销槽位；
6. 审阅改动抽屉支持点击「定位」直达参数行。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CMD_PALETTE = ROOT / "frontend/src/components/system/ConfigCommandPalette.vue"
REVIEW_DRAWER = ROOT / "frontend/src/components/system/ConfigChangesDrawer.vue"
HELPERS_RUNNER = Path(__file__).resolve().parent / "config_ux_helpers.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_config_ux_helpers_behaviour_via_node():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(HELPERS_RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_command_palette_wired_with_gated_items_and_keyboard_navigation():
    page = SYSTEM_CONFIG.read_text(encoding="utf-8")
    palette = CMD_PALETTE.read_text(encoding="utf-8")

    assert "ConfigCommandPalette" in page
    assert "commandPaletteItems" in page
    assert "handleCommandPaletteSelect" in page
    assert "需先开启" in page
    assert "ArrowDown" in palette and "ArrowUp" in palette and "Enter" in palette


def test_cross_group_aggregate_view_and_summary_copy():
    page = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "configAggregateGroups" in page
    assert "全局未保存修改" in page
    assert "全局非默认参数（排障视图）" in page
    assert "copyNonDefaultSummary" in page
    assert "buildNonDefaultSummaryMarkdown" in page


def test_sticky_group_header_anchors_and_single_save_bar():
    page = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "scrollToConfigSection" in page
    assert "快速跳转：" in page
    assert "getConfigCategoryBadge" in page
    # 表单最底部的重复「重置修改」按钮已移除
    assert ">重置修改</button>" not in page


def test_sandbox_policy_cards_and_review_drawer_locate():
    page = SYSTEM_CONFIG.read_text(encoding="utf-8")
    drawer = REVIEW_DRAWER.read_text(encoding="utf-8")

    assert 'role="radiogroup" aria-label="沙箱执行策略"' in page
    assert '@locate="locateConfigKey"' in page
    assert "emit('locate', row.key)" in drawer


def test_review_fixes_guard_zero_one_multi_gate_and_next_tick_scroll():
    """锁定代码评审修复的三处边界：0/1 仅真布尔翻译、多重门控全解锁、nextTick 后定位滚动。"""
    page = SYSTEM_CONFIG.read_text(encoding="utf-8")

    value_text_fn = page.split("function configValueText", 1)[1][:500]
    assert "isZeroOneBoolean(item)" in value_text_fn
    assert "gatedActions" in page
    select_fn = page.split("const selectConfigSearchResult", 1)[1][:600]
    assert "nextTick(" in select_fn
