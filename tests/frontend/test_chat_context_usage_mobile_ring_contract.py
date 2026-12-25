"""聊天输入框 · 上下文用量环形指示器契约。

需求来源（用户确认）：
- 一开始只给移动端（< sm / 640px）把「● 0 / 1024k」文字胶囊换成 20px 极简环形进度，
  桌面端保留文字胶囊；
- 加了 AI 星星浮标后右上角更挤，用户再次确认：桌面端也统一换成这枚环形指示器，
  不再保留文字胶囊，点击仍展开完整上下文详情浮层（完整用量改由 aria/title 与浮层提供）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"


def _source() -> str:
    return CHAT_INPUT.read_text(encoding="utf-8")


def test_ring_is_the_only_context_indicator_on_all_widths():
    source = _source()
    start = source.index('data-testid="context-usage-indicator"')
    button = source[start : source.index("</button>", start)]

    # 本轮（加了 AI 星星后）确认：桌面端也统一用移动端那枚极简环形指示器，不再有文字胶囊
    assert 'data-testid="context-usage-ring"' in button
    assert 'data-testid="context-usage-pill"' not in button
    assert "sm:hidden" not in button
    assert "hidden h-[22px]" not in button
    # 按钮：移动端 32px 易点热区，桌面端收成与其它浮标同高的 22px 圆
    assert "h-8 w-8" in button
    assert "sm:h-[22px] sm:w-[22px]" in button
    assert "sm:w-auto" not in button
    # 环形指示器：移动端更大的容器，桌面端 22px 容器；内仍是 20px SVG、从 12 点钟顺时针
    assert button.count("sm:h-[22px] sm:w-[22px]") >= 2
    assert "h-5 w-5 -rotate-90" in button
    assert ':class="contextUsageTone.ring"' in button
    assert ':stroke-dasharray="CONTEXT_RING_CIRCUMFERENCE"' in button
    assert ':stroke-dashoffset="contextUsageRingDashOffset"' in button
    # 完整用量仍可从 aria-label / title 与点击后的详情浮层读到
    assert ':aria-label="contextUsageReadingLabel"' in button
    assert "toggleContextUsageDetails" in button
    assert 'data-testid="context-usage-details"' in source


def test_ring_math_and_three_tier_tone_colors():
    source = _source()
    assert "const CONTEXT_RING_RADIUS = 9;" in source
    assert "const CONTEXT_RING_CIRCUMFERENCE =" in source
    assert "const contextUsageRingDashOffset = computed(() => {" in source
    # 0% 保留 4% 起跑弧段，避免空白圆圈误判为加载失败
    assert "const visualPct = pct <= 0 ? 4 : Math.max(6, Math.min(100, pct));" in source
    # 与现有三档配色口径一致（正常中性灰、接近上限琥珀、达上限红）
    assert 'ring: "stroke-red-500 dark:stroke-red-400"' in source
    assert 'ring: "stroke-amber-500 dark:stroke-amber-400"' in source
    assert 'stroke-slate-400 dark:stroke-slate-500' in source
    assert 'stroke-slate-600 dark:stroke-slate-300' in source


def test_textarea_padding_tracks_the_smaller_ring_on_desktop_too():
    source = _source()
    padding = source[source.index("const textareaPaddingRightClass") : source.index("const fileInputRef")]

    # 桌面端也换成环形后，文字胶囊时代的宽留白（sm:pr-28 / sm:pr-36）要一起收掉
    assert 'if (hasContextPill && !hasGroundingPill) return "pr-12 sm:pr-10";' in padding
    assert 'if (hasContextPill && !hasGroundingPill) return "pr-20 sm:pr-16";' in padding
    assert 'return "pr-12 sm:pr-28";' not in padding
    assert 'return "pr-20 sm:pr-36";' not in padding


def test_mobile_approval_capsule_uses_two_char_short_labels_while_desktop_keeps_full():
    source = _source()
    options_block = source[source.index("const APPROVAL_MODE_OPTIONS") : source.index("type ModelOption")]
    assert 'shortLabel: "请求"' in options_block
    assert 'shortLabel: "自动"' in options_block
    assert 'shortLabel: "拒绝"' in options_block

    trigger_start = source.index('ref="approvalTriggerRef"')
    trigger = source[trigger_start : source.index("</button>", trigger_start)]
    assert 'data-testid="approval-capsule-short-label"' in trigger
    assert 'class="truncate sm:hidden"' in trigger
    assert "{{ activeApprovalShortLabel }}" in trigger
    assert 'data-testid="approval-capsule-full-label"' in trigger
    assert 'class="hidden truncate sm:inline"' in trigger
    assert "{{ approvalCapsuleLabel }}" in trigger
    assert ':aria-label="`工具批准：${activeApprovalLabel}`"' in trigger


def test_ring_and_star_visible_circles_are_both_20px():
    """用户反馈「圆环和小星星一大一小」：两个按钮热区都是 22px，但可见圆要同为 20px。

    旧几何：20px 的 svg 里 viewBox=24、r=9、stroke=2.6 → 可见外径只有 ~17.2px，
    而星星的内圈是 22px 的 border 圆。现在圆环改用 20×20 画布让 r=9 + 描边 2 贴满，
    星星内圈收到 20px（外层的 22px 按钮热区不变）。
    """
    source = _source()
    ring_start = source.index('data-testid="context-usage-ring"')
    ring = source[ring_start : source.index("</svg>", ring_start)]
    assert 'class="h-5 w-5 -rotate-90" viewBox="0 0 20 20"' in ring
    assert 'cx="10"' in ring and 'r="9"' in ring
    assert 'stroke-width="2"' in ring
    assert 'stroke-width="2.6"' not in ring

    star_start = source.rindex("<button", 0, source.rindex('data-testid="composer-input-polish-btn"'))
    star = source[star_start : source.index("</button>", star_start)]
    assert 'class="flex h-5 w-5 items-center justify-center rounded-full border border-violet-200' in star
    # 点击热区仍然是 22px，与其它浮标同高
    assert "sm:h-[22px] sm:w-[22px]" in star
