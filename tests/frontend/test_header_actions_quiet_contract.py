"""页头操作区「常态降透明度、悬停才高亮」的接线契约（方案 A）。

需求来源：用户看 Token 统计分析 / 系统概览 截图后提出「右上角那组按钮是不是可以降低
透明度，鼠标放上去才高亮显示」。原型：`prototypes/2026-12-02-header-actions-quiet.html`
（方案 A：逐元素 opacity 55% + hover 恢复 100%）。

这里锁的是几处**顺手就会改坏**的地方：

1. **三个入口都要 quiet**：日期胶囊、导出 CSV、刷新漏掉任意一个，页头就会出现
   「两颗灰一颗白」的残缺形态；
2. **触屏必须回退**：手机没有 hover，只剩 55% 透明度等于把按钮做成隐形的，
   所以 each 入口都要带 `[@media(hover:none)]:opacity-100`；
3. **键盘可达**：只给 `hover:` 不够，`focus-visible:` / `focus-within:` 也要恢复，
   否则 Tab 到按钮上还是灰的；
4. **`DateRangePicker` 是共享组件**（Overview / TokenStats / KnowledgeMetrics 三处在用），
   quiet 必须 opt-in，默认不得影响其它调用方；且只能作用在触发器上——
   日历面板打开时若也跟着半透明，用户会以为弹层被禁用；
5. **Overview 刷新组被既有契约锁着完整 class 串**（`test_overview_header_contract.py`），
   quiet 只能追加在末尾，不能插进那串中间。
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure

QUIET_OPACITY = "opacity-[0.55]"
HOVER_RESTORE = "hover:opacity-100"
TOUCH_FALLBACK = "[@media(hover:none)]:opacity-100"
PANEL_MARKER = "data-date-range-panel"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _picker_trigger_block() -> str:
    """DateRangePicker 模板里触发器 `<button …>…</button>` 那一段（不含面板）。"""
    src = _read("frontend/src/components/common/DateRangePicker.vue")
    template = src.split("<template>", 1)[1]
    start = template.index("<button", template.index("触发器"))
    return template[start : template.index("</button>", start)]


def test_token_stats_header_actions_are_quiet():
    """Token 统计：日期胶囊 + 导出 CSV + 刷新 三处都降透明度，悬停/聚焦恢复。"""
    src = _read("frontend/src/views/TokenStats.vue")
    header = src.split("<header", 1)[1].split("</header>", 1)[0]

    assert "<DateRangePicker" in header and "quiet" in header, (
        "日期胶囊要显式传 quiet，否则它与旁边两颗灰按钮不在同一视觉层级"
    )
    # 导出 CSV 与刷新两颗按钮各自一份 quiet 类
    assert header.count(QUIET_OPACITY) == 2, header.count(QUIET_OPACITY)
    assert header.count(HOVER_RESTORE) >= 2
    assert header.count(TOUCH_FALLBACK) == 2, "两颗按钮都要有触屏回退"


def test_overview_refresh_group_is_quiet_without_breaking_existing_toolbar_contract():
    """系统概览：刷新组整组变淡（内部两颗按钮不各自降，否则透明度会叠加）。"""
    src = _read("frontend/src/views/Overview.vue")
    toolbar = src.split("overview-toolbar", 1)[1].split("</header>", 1)[0]

    assert "<DateRangePicker" in toolbar and "quiet" in toolbar
    # 既有契约要求这一整串连续出现：quiet 只能追加在它后面
    legacy = (
        "flex h-9 items-stretch overflow-hidden rounded-xl border border-gray-200 "
        "bg-white shadow-sm"
    )
    assert legacy in toolbar, "既有 overview header 契约被破坏"
    assert f"{legacy} {QUIET_OPACITY}" in toolbar, "quiet 必须追加在既有 class 串之后"
    assert HOVER_RESTORE in toolbar.replace(QUIET_OPACITY, "")
    assert "focus-within:opacity-100" in toolbar, "整组要靠 focus-within 恢复，键盘才看得见"
    assert TOUCH_FALLBACK in toolbar
    # 组内按钮不重复降透明度
    assert toolbar.count(QUIET_OPACITY) == 1


def test_date_range_picker_quiet_is_opt_in_and_only_affects_the_trigger():
    """共享组件的 quiet 必须默认关闭，且只作用于触发器，不能连日历面板一起变淡。"""
    src = _read("frontend/src/components/common/DateRangePicker.vue")

    assert "quiet?: boolean" in src, "quiet 要作为显式 prop 声明"
    assert "quiet: false" in src, "quiet 默认必须是关闭的，别把三页之外的调用方一起改淡"
    assert "props.quiet" in src, "quiet 要参与 class 计算，否则 prop 是摆设"

    trigger = _picker_trigger_block()
    # class 串收在 quietClasses 里（避免模板里堆一长串），触发器只负责引用它
    assert "quietClasses" in trigger
    quiet_expr = src.split("const quietClasses", 1)[1].split(";", 1)[0]
    assert "props.quiet" in quiet_expr
    assert QUIET_OPACITY in quiet_expr
    assert HOVER_RESTORE in quiet_expr
    assert "focus-visible:opacity-100" in quiet_expr
    assert TOUCH_FALLBACK in quiet_expr
    # 面板打开时不降：否则「正在交互」的边框/ring 会跟着变淡，像被禁用
    assert "!open.value" in quiet_expr

    # 面板不能跟着降透明度：它自己那行 class 里不该出现 quiet 的透明度
    panel_tag = src.split(PANEL_MARKER, 1)[1].split(">", 1)[0]
    assert QUIET_OPACITY not in panel_tag, "日历弹层不能被半透明，否则像被禁用"


def test_knowledge_metrics_header_is_unified_with_the_other_two_pages():
    """知识指标页用的是同一个日期组件，页头也跟着安静化，三页视觉口径一致。

    这一页在本轮第一版里刻意没动（用户截图只圈了 Token 统计与系统概览），
    随后按用户要求统一。数量断 1 是为了防止「组件 quiet + 按钮又各降一次」
    这类重复叠加——本页刷新按钮只有一颗，同理不叠。
    """
    src = _read("frontend/src/views/KnowledgeMetrics.vue")
    header = src.split("<!-- Header -->", 1)[1].split("<!-- 口径与新鲜度 -->", 1)[0]

    assert "<DateRangePicker" in header and "quiet" in header
    assert header.count(QUIET_OPACITY) == 1
    assert HOVER_RESTORE in header
    assert "focus-visible:opacity-100" in header
    assert TOUCH_FALLBACK in header
