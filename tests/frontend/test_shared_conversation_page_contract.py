"""分享页契约：四态齐备、先取元信息再决定要不要密码、令牌不进 URL。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _page() -> str:
    return (ROOT / "frontend/src/views/SharedConversation.vue").read_text(encoding="utf-8")


def test_page_has_four_states():
    source = _page()
    for marker in ("phase === 'loading'", "phase === 'locked'", "phase === 'ready'", "phase === 'error'"):
        assert marker in source, marker


def test_token_is_kept_in_session_storage_not_url():
    source = _page()
    assert "sessionStorage" in source
    assert "share_token:" in source
    assert "?token=" not in source


def test_page_loads_renderer_lazily_and_readonly():
    source = _page()
    assert "defineAsyncComponent" in source
    assert "readonly" in source


def test_footer_states_readonly_snapshot():
    assert "只读快照" in _page()


def test_router_registers_public_share_route():
    router = (ROOT / "frontend/src/router/index.ts").read_text(encoding="utf-8")
    assert "path: '/share/:shareId'" in router
    assert "public: true" in router


# ---------------------------------------------------------------------------
# 方案 B：阅读器化（左侧可折叠目录 + 轮次卡）
# ---------------------------------------------------------------------------


def test_page_renders_turns_as_articles_with_anchors():
    """每轮一问一答折成一张卡，并带锚点——否则「你看第 3 轮」只能靠描述。"""
    source = _page()
    assert ":id=\"`turn-${turn.index}`\"" in source
    assert "第 ${turn.index} 轮问答" in source
    assert "scroll-mt-" in source, "锚点跳转要留出 sticky header 的高度"


def test_toc_has_three_collapsible_modes():
    source = _page()
    for mode in ("toc-expand", "toc-rail", "toc-hidden"):
        assert mode in source, mode
    # 收起后侧栏是 v-if 移除的，网格必须切回单列，否则正文被挤进 0 宽的第一列
    assert ".doc-layout.toc-hidden" in source
    assert "minmax(0, 1fr)" in source


def test_toc_preference_uses_local_ui_storage_only():
    """访问令牌只能走 sessionStorage；目录偏好是纯 UI 偏好，才允许 localStorage。"""
    source = _page()
    assert "shareReaderToc" in source
    assert "readTocMode" in source and "writeTocMode" in source
    assert "localStorage" in source


def test_brand_is_loaded_from_public_config_not_hardcoded():
    """访客第一眼要能判断这是哪个系统发的链接，产品名不能写死在页面里。"""
    source = _page()
    assert "useBranding" in source
    assert "branding.value.product_name" in source


def test_page_offers_copy_and_print_actions():
    source = _page()
    assert "copyLink" in source
    assert "copyTurn" in source
    assert "@media print" in source


def test_expiry_is_surfaced_as_a_chip():
    source = _page()
    assert "chip-warn" in source, "48 小时内到期要换醒目样式"
    assert "formatRemaining" in source


def test_locked_state_is_delegated_to_the_shared_card():
    """密码卡的交互（显示密码 / autofocus / 大小写提示）已抽到两页共用的组件。

    断言点跟着搬过去：留在这里只会锁死「卡片必须写在本文件里」这个无关事实。
    """
    source = _page()
    assert "<ShareLockCard" in source
    assert "submit-label=\"查看会话\"" in source

    card = (ROOT / "frontend/src/components/share/ShareLockCard.vue").read_text(encoding="utf-8")
    assert "visible = !visible" in card, "要有「显示密码」"
    assert "onMounted(focus)" in card, "要自动聚焦输入框"
    assert "大写锁定" in card
    assert "12 小时内免重复输入" in card
    assert "连续输错 5 次" in card


def test_error_state_offers_way_out():
    source = _page()
    assert "<ShareGoneCard" in source

    card = (ROOT / "frontend/src/components/share/ShareGoneCard.vue").read_text(encoding="utf-8")
    assert "返回平台首页" in card
    assert "重新加载" in card
    assert "不区分具体原因" in card, "后端统一 404，文案不能假装知道原因"


# ---------------------------------------------------------------------------
# 正文形态：左右气泡（与聊天页同一语言）+ 弱化轮次标记 + 每轮首字头像
# ---------------------------------------------------------------------------


def test_body_renders_chat_bubbles_instead_of_turn_cards():
    """用户靠右、助手靠左：分享页要与聊天页同一套视觉语言，不做成「分组卡」。"""
    source = _page()
    assert "msg-row-user" in source
    assert "msg-row-ai" in source
    assert "bubble-user" in source
    assert "bubble-ai" in source
    # 轮次卡的外壳（灰底表头 + 卡片边框）不该再出现在正文里
    assert "rounded-2xl border border-gray-200" not in source.split("v-for=\"turn in turns\"")[1][:1200]


def test_turn_marker_is_weak_by_default():
    """标记只留浅灰编号；时间与复制按钮 hover 才淡入，且不能引起布局跳动。"""
    source = _page()
    assert "turn-mark" in source and "turn-no" in source
    assert "turn:hover .turn-time" in source
    # 用 opacity 而不是 display：display 会让 hover 时整行跳一下
    assert "opacity: 0" in source
    assert "display: none;\n  }\n.turn-acts" not in source


def test_user_bubble_has_owner_initial_avatar_every_turn():
    """分享快照里的 user 消息必然都来自分享人本人，所以头像放显示名首字。"""
    source = _page()
    assert "ownerInitial" in source
    assert "avatar-user" in source
    assert "{{ ownerInitial }}" in source
    # 每轮都渲染（不接受「仅首轮」那种条件判断挂在头像上）
    assert "v-if=\"turn.question\" class=\"msg-row msg-row-user\"" in source
