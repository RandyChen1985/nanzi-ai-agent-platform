"""契约：聊天日志「轮次总览」入口（桌面弹层 / 移动端底部抽屉）。

为什么要这个东西：详情区顶部的轮次条本质是一条横滑带，胶囊里塞了状态点 + 轮次号 + 耗时，
几十轮的会话必然溢出——要找的那一轮被推出可视区，只能横向拖着逐个读耗时去猜。
所以轮次超过阈值后，在**第一轮前面**露出一个总览入口，点开一次看全。

锁五件事：
1. 入口只在轮次 > 8 时渲染，且位于横向胶囊条之前（不是塞在胶囊末尾，滚到末尾才看得见）；
2. 面板走 Teleport + fixed：桌面锚定入口下方，移动端（< 768px）改成底部抽屉——
   详情区自己带 overflow，absolute 弹层会被裁掉；
3. 卡片一屏给全：轮次号、状态点、耗时、时间、提问摘要、作答智能体
   （同一会话常在主助手/专家/子代理之间切换，只看轮次号分不清是哪一轮出的问题）；
4. 搜索 + 状态筛选（全部/异常/已取消）+ 跳到第一个异常轮 + 键盘（Esc / 方向键 / Enter）；
5. 跳转沿用既有 scrollToTurn / switchTraceTurn 按 Tab 分支，既有胶囊条与「全部展开/收起」不退化。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "ChatLogs.vue"


def _src() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_round_picker_entry_appears_only_past_threshold_and_sits_before_the_strip():
    src = _src()

    # 阈值常量 + 入口的渲染条件（轮次少的会话不出现，避免给工具条加噪音）
    assert "const ROUND_PICKER_THRESHOLD = 8" in src
    assert 'v-if="conversationTurns.length > ROUND_PICKER_THRESHOLD"' in src

    # 入口在横向胶囊条之前：横滑容器（chips）应该排在按钮之后
    entry_at = src.index("<span>全部轮次</span>")
    strip_at = src.index('class="flex items-center gap-1.5 flex-1 min-w-0 overflow-x-auto no-scrollbar"')
    assert entry_at < strip_at, "「全部轮次」入口必须在轮次胶囊条之前渲染"

    # 入口本身带图标、总数与展开态
    assert "toggleRoundPicker" in src
    assert 'aria-haspopup="dialog"' in src
    assert 'aria-label="关闭轮次总览"' in src


def test_picker_is_teleported_and_switches_to_bottom_sheet_on_narrow_screens():
    src = _src()

    # Teleport 到 body：详情区带 overflow，absolute 弹层会被裁
    assert '<Teleport to="body">' in src
    assert 'aria-label="轮次总览"' in src

    # 桌面：锚定入口下方（位置由 CSS 变量传入 Tailwind 任意值类）
    assert "md:left-[var(--round-pop-left)]" in src
    assert "md:top-[var(--round-pop-top)]" in src
    assert "md:w-[720px]" in src
    assert "const roundPickerStyle = computed(" in src

    # 移动端：贴底抽屉 + 半透明遮罩
    assert "absolute inset-x-0 bottom-0 flex max-h-[78vh]" in src
    assert 'class="absolute inset-0 bg-slate-900/40 md:bg-transparent"' in src

    # 下方放不下时翻到上方（详情区贴底时按钮常在屏幕下半）
    assert "rect.top - estimatedHeight - 6" in src


def test_picker_cards_carry_status_duration_clock_preview_and_agent():
    src = _src()

    # 派生字段只算一次
    assert "const roundPickerAll = computed(" in src
    assert "preview: parseChatLogQuery(turn.query).displayText" in src
    assert "duration: turn.execution_time_ms ? formatDurationMs(turn.execution_time_ms) : ''" in src
    assert "clock: formatTurnClock(turn.created_at)" in src
    assert "agent: turn.agent_display_name || getAgentName(turn.agent_id)" in src

    # 卡片渲染这五样
    assert 'class="w-1.5 h-1.5 rounded-full shrink-0" :class="item.meta.dotClass"' in src
    # 轮次号用全局编号（真实轮次号），不能退回数组下标
    assert "第 {{ item.number }} 轮" in src
    assert "{{ item.duration || item.meta.label }}" in src
    assert "{{ item.clock }}" in src
    assert "{{ item.preview || '(空)' }}" in src
    assert "{{ item.agent }}" in src

    # 当前轮高亮 + 键盘光标态
    assert ':data-round-active="item.index === roundPickerActiveIndex' in src
    assert ':data-round-cursor="i === roundPickerCursor' in src


def test_picker_supports_search_filter_first_error_and_keyboard():
    src = _src()

    # 搜索：匹配提问摘要与轮次号
    assert 'v-model="roundPickerQuery"' in src
    assert "item.preview.toLowerCase().includes(keyword)" in src
    assert "String(item.number) === keyword" in src

    # 状态筛选：全部 / 异常 / 已取消，计数来自 tone
    assert "const roundPickerFilterOptions = computed(" in src
    assert "item.meta.tone !== 'error'" in src
    assert "item.meta.tone !== 'cancelled'" in src
    assert "const setRoundPickerFilter = (value: 'all' | 'error' | 'cancelled') =>" in src
    assert '@click="setRoundPickerFilter(opt.value)"' in src

    # 跳到第一个异常轮：优先取当前轮之后的，没有就回第一条异常
    assert "const jumpToFirstErrorTurn = () =>" in src
    assert "showToast('本会话没有异常轮次', 'info')" in src

    # 键盘：Esc 关闭并回焦、方向键在网格内移动、Enter 跳转
    assert "const handleRoundPickerKeydown = (event: KeyboardEvent) =>" in src
    assert "event.key === 'Escape'" in src
    assert "event.key === 'ArrowDown'" in src
    assert "event.key === 'Enter'" in src
    assert "roundPickerAnchor.value?.focus()" in src


def test_picker_reuses_existing_jump_helpers_and_cleans_up_listeners():
    src = _src()

    # 轨迹 Tab 切换轮次、对话 Tab 滚动定位
    assert "if (activeDetailTab.value === 'trace') switchTraceTurn(item.turn)" in src
    assert "else scrollToTurn(item.turn, item.index)" in src

    # 换会话要收起（否则会把上一会话的轮次列表悬在新会话上）
    assert "  closeRoundPicker()\n  void loadConversationTurns(log)" in src

    # 全局监听必须成对清理
    assert "window.addEventListener('keydown', handleRoundPickerKeydown)" in src
    assert "window.addEventListener('resize', closeRoundPicker)" in src
    assert "window.removeEventListener('keydown', handleRoundPickerKeydown)" in src
    assert "window.removeEventListener('resize', closeRoundPicker)" in src


def test_existing_strip_and_trace_actions_stay_intact():
    src = _src()

    # 原有胶囊条：轮次号 + 状态点 + 耗时，轨迹 Tab 下切轮次
    assert "<span>第 {{ turnNumberLabel(Number(idx)) }} 轮</span>" in src
    assert ':class="getChatLogStatusMeta(turn.status).dotClass"' in src
    assert '@click="activeDetailTab === \'trace\' ? switchTraceTurn(turn) : scrollToTurn(turn, Number(idx))"' in src

    # 轨迹 Tab 的「全部展开 / 全部收起」还在
    assert "全部展开" in src
    assert "全部收起" in src
