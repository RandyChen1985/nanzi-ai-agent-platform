"""契约：聊天日志长会话的「轮次不全」修复。

用户反馈：某会话有 107 轮，点进详情后「全部轮次」显示 100，下拉总览也只有 100 轮。

根因不是后端截断，而是前端详情把分页写死成 `page: 1, page_size: 100` 且从不翻页
（后端按 `id desc` 分页，page 1 即最近 100 轮）。除了少 7 轮，还有个更隐蔽的坑：
轮次号按下标从 1 编号，于是真实第 8~107 轮被标成「第 1~100 轮」，审计场景按轮次号
对账会整体错位。

这里锁四条不变式，避免回归：
1. 首屏只取一页（保住长会话首屏），更早的轮次由「加载更早的轮次」按需补拉；
2. 补拉入口在「轮次总览」与对话流提示条各一处，且共用同一个加载函数；
3. 模板里所有「第 N 轮」一律走 `turnNumberLabel`（全局编号），不得再用下标 + 1；
4. 「全部轮次」这类总数展示走后端 `total`，不用已载入条数。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "ChatLogs.vue"


def _src() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_first_screen_loads_one_page_and_older_turns_are_fetched_on_demand():
    src = _src()

    # 单页大小集中定义，首屏 / 补拉 / 导出共用
    assert "const CHAT_TURNS_PAGE_SIZE = 100" in src
    assert "const fetchConversationTurnsPage = async (conversationId: string, page: number) =>" in src
    assert "page_size: CHAT_TURNS_PAGE_SIZE," in src

    # 首屏仍只拉 page 1（不能改回一次拉全部：每轮都带 process_timeline）
    assert "log.conversation_id.trim(),\n      1,\n    )" in src

    # 详情请求不得再出现写死的 page 1 + page_size 100 组合
    assert "page: 1,\n      page_size: 100," not in src


def test_older_turns_can_be_loaded_from_overview_and_conversation_flow():
    src = _src()

    assert "const loadOlderTurns = async () =>" in src
    # 补拉按已载入条数接着翻页，并对重叠结果去重（期间会话继续追加时窗口会漂移）
    assert "let page = Math.floor(merged.length / CHAT_TURNS_PAGE_SIZE) + 1" in src
    # 单次点击最多补几页：一次补到上千轮会把详情区同时渲染的回复数翻倍
    assert "const MAX_OLDER_PAGES_PER_CLICK = 3" in src
    assert "page + MAX_OLDER_PAGES_PER_CLICK - 1" in src
    assert "if (seen.has(key)) continue" in src
    # 途中切换会话要丢弃结果，且不能把新会话的 loading 关掉
    assert "if (reqVer !== turnsRequestVersion) return" in src

    # 两处入口：轮次总览网格顶部 + 对话流顶部提示条
    assert src.count('@click="loadOlderTurns"') == 2
    assert "加载更早的轮次（${turnsIndexOffset} 轮未载入）" in src


def test_turn_numbers_use_global_offset_not_array_index():
    src = _src()

    assert "const turnsIndexOffset = computed(" in src
    assert "Math.max(0, turnsTotal.value - conversationTurns.value.length)" in src
    assert "const hasOlderTurns = computed(() => turnsIndexOffset.value > 0)" in src
    assert "const turnNumberLabel = (index: number) => index + turnsIndexOffset.value + 1" in src

    # 四处轮次号（胶囊条 / 总览卡片 / 总览标题 / 对话流分隔带）全部走全局编号
    assert "第 {{ turnNumberLabel(Number(idx)) }} 轮" in src
    assert "第 {{ item.number }} 轮" in src
    assert "turnNumberLabel(roundPickerActiveIndex)" in src
    assert "第 {{ turnNumberLabel(Number(index)) }} 轮" in src

    # 不得再出现按下标编号的写法
    assert "第 {{ Number(idx) + 1 }} 轮" not in src
    assert "第 {{ item.index + 1 }} 轮" not in src
    assert "第 {{ Number(index) + 1 }} 轮" not in src
    assert "roundPickerActiveIndex + 1" not in src

    # 总览卡片的派生字段带真实轮次号，搜索也按真实轮次号匹配
    assert "number: turnNumberLabel(index)," in src
    assert "String(item.number) === keyword" in src


def test_turn_total_comes_from_backend_instead_of_loaded_count():
    src = _src()

    # 「全部轮次」按钮与总览标题显示真实总轮数
    assert "{{ turnsTotal || conversationTurns.length }}" in src
    assert src.count("{{ turnsTotal || conversationTurns.length }}") >= 2

    # 提示条说清「共多少轮 / 已载入多少轮 / 缺哪一段」
    assert "已载入最近 {{ conversationTurns.length }} 轮" in src
    assert "{{ turnsIndexOffset + 1 }}–{{ turnsTotal }}" in src
