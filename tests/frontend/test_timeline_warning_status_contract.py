"""时间线「软失败」状态（warning）三层渲染的一致性契约。

背景：预热预算到点后工作区仍在后台构建、构建段接续，这类行后端落 ``warning``
（不是 ``error``）。前端三层渲染（child / subStep / 顶层 item）都必须把它渲染成
琥珀色「接续」而不是红底 +「失败」。

最容易漏的是 **subStep 层**：它的兜底样式 ``status !== 'pending' && status !== 'error'``
会把 warning 一起吃掉，于是同一状态在顶层是琥珀、在子步骤是灰——而「沙箱工作区
准备」恰恰就挂在 preparation 父卡的 subStep 层。
"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]

WARNING_TONE = "'bg-amber-50/60 text-amber-700 dark:bg-amber-950/20 dark:text-amber-300'"
ERROR_TONE = "'bg-red-50/60 text-red-700 dark:bg-red-950/20 dark:text-red-300'"
FALLBACK_TONE = (
    "'text-gray-400 hover:bg-gray-50 dark:text-gray-500 dark:hover:bg-gray-800/40'"
)


def _timeline_source() -> str:
    return (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(
        encoding="utf-8"
    )


def test_every_status_tone_block_pairs_error_with_warning():
    """按计数对齐：每一处红色失败块都必须有配对的琥珀 warning 块。

    时间线的状态底色在 5 处渲染里各写一遍（旁白下的 child、旁白下 child 的
    subStep、顶层 item、顶层 item 的 subStep、nestedStep）。用「按变量名逐层断言」
    会漏掉同名变量出现在多层的场景（subStep 就有两处），因此改成计数对齐。
    """
    source = _timeline_source()

    error_blocks = source.count(f"{ERROR_TONE}: ")
    warning_blocks = source.count(f"{WARNING_TONE}: ")

    assert error_blocks >= 5, "状态底色渲染层数少于预期，先确认模板结构是否变了"
    assert warning_blocks == error_blocks, (
        f"{error_blocks} 处失败块只配了 {warning_blocks} 处 warning 块："
        "漏掉的那层会把 warning 落到灰色兜底或红底，同一状态在不同层级长得不一样"
    )
    # 兜底灰色样式必须逐块排除 warning，否则它会与琥珀色同时命中
    assert source.count("status !== 'warning'") == error_blocks


def test_warning_never_renders_failure_label():
    """「失败」只属于 error；warning 不写文字标签（接续不是失败）。"""
    source = _timeline_source()

    assert 'function settledStatusLabel(status: ProcessTimelineLogItem["status"]): string {' in source
    assert 'if (status === "error") return "失败";' in source
    # 各层子步骤的「失败」标签同样只认 error
    assert source.count('<span v-if="subStep.status === \'error\'" class="shrink-0 text-[10px] text-red-600">失败</span>') == 2
    assert '<span v-if="nestedStep.status === \'error\'" class="shrink-0 text-[10px] text-red-600">失败</span>' in source


def test_warning_uses_exclamation_icon_instead_of_success_check():
    """warning 用三角告警图标，不能沿用成功/普通气泡图标。"""
    source = _timeline_source()

    assert 'if (item.status === "warning") return ExclamationTriangleIcon;' in source
