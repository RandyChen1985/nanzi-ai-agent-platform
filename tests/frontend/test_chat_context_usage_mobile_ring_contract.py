"""聊天输入框 · 移动端上下文用量环形指示器契约（方案 A）。

需求来源（用户确认方案 A）：
- 移动端（< sm / 640px）原右上角「0 / 1024k」文字胶囊较宽，占输入框首行空间；
- 改为右上角原位 20px 极简 SVG 环形进度指示器，通过弧度比例体现上下文占用情况，
  点击仍展开完整上下文详情浮层；
- 桌面端（sm: 及以上）完全保持现有「● 0 / 1024k」胶囊样式不变。
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"


def _source() -> str:
    return CHAT_INPUT.read_text(encoding="utf-8")


def test_mobile_renders_ring_and_desktop_keeps_pill_inside_same_indicator_button():
    source = _source()
    start = source.index('data-testid="context-usage-indicator"')
    button = source[start : source.index("</button>", start)]

    # 单按钮复用点击、aria 属性与详情弹层锚点，桌面/移动通过 sm: 响应式切换
    assert 'data-testid="context-usage-ring"' in button
    assert 'data-testid="context-usage-pill"' in button
    assert "sm:hidden" in button
    assert "hidden h-[22px]" in button
    assert "sm:inline-flex" in button
    # 桌面端原胶囊元素完整保留
    assert "contextUsageTone.badge" in button
    assert "contextUsageTone.dot" in button
    assert "formatContextTokens(contextCurrentTokens)" in button
    assert "/ {{ formatContextTokens(contextUsage.physical_window) }}" in button
    # 移动端 32px 易点热区 + 20px SVG 环形进度条（-rotate-90 从 12 点钟顺时针绘制）
    assert "h-8 w-8" in button
    assert "sm:h-[22px] sm:w-auto" in button
    assert "h-5 w-5 -rotate-90" in button
    assert ':class="contextUsageTone.ring"' in button
    assert ':stroke-dasharray="CONTEXT_RING_CIRCUMFERENCE"' in button
    assert ':stroke-dashoffset="contextUsageRingDashOffset"' in button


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


def test_mobile_textarea_reclaims_horizontal_padding_when_only_context_ring_is_shown():
    source = _source()
    padding = source[source.index("const textareaPaddingRightClass") : source.index("const fileInputRef")]

    # 仅上下文用量时：移动端圆环只需 pr-12 / pr-20，桌面端维持 sm:pr-28 / sm:pr-36 不变
    assert 'if (hasContextPill && !hasGroundingPill) return "pr-12 sm:pr-28";' in padding
    assert 'if (hasContextPill && !hasGroundingPill) return "pr-20 sm:pr-36";' in padding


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
