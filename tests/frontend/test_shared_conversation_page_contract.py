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


def test_toc_has_four_modes():
    source = _page()
    for mode in ("toc-expand", "toc-rail", "toc-hidden", "toc-float"):
        assert mode in source, mode
    # 收起 / 悬浮时侧栏是 v-if 移除的，网格必须切回单列，否则正文被挤进 0 宽的第一列
    assert ".doc-layout.toc-hidden" in source
    assert ".doc-layout.toc-float" in source
    assert "minmax(0, 1fr)" in source


def test_default_toc_mode_is_floating():
    """宽屏首次访问默认悬浮目录，不能先把正文挤成左侧边栏布局。"""
    source = _page()
    assert "const tocMode = ref<TocMode>('float')" in source


def test_scroll_lives_in_the_doc_column_not_the_body():
    """全局 `html/body/#app { overflow-x: hidden }` 会把 body 变成滚动容器，
    `position: sticky` 因此失效（侧栏与顶栏都不跟随）。滚动必须关在正文列里。"""
    source = _page()
    assert "share-shell" in source
    assert 'class="doc-col"' in source or "doc-col" in source
    assert '@scroll.passive="handleDocScroll"' in source
    assert ".doc-col {" in source and "overflow-y: auto" in source
    # 侧栏与正文列是兄弟：侧栏在滚动容器之外，才能天然常驻
    aside_index = source.index('class="toc-side')
    scroller_index = source.index('ref="docScroller"')
    assert aside_index < scroller_index


def test_float_mode_pill_is_dim_until_hover():
    """悬浮入口默认半透明，hover / 聚焦才高亮——不能一直抢正文注意力。"""
    source = _page()
    assert "toc-pill" in source
    assert "opacity: 0.42" in source
    assert ".toc-pill:hover" in source


def test_pill_class_does_not_collide_with_layout_mode_class():
    """`.doc-layout` 在悬浮档上的类名就是 `toc-float`。

    胶囊如果也叫 `.toc-float`，两条规则会同时命中那个 div，布局直接变成
    「inline-flex + 999px 圆角 + 半透明白底」——实机上表现为「后面有个大圆圈、
    整体还居左」。这条用例把类名钉死，别再撞上。
    """
    source = _page()
    assert ".doc-layout.toc-float" in source
    # 独立规则（行首）才危险：`.doc-layout.toc-float {` 是布局规则，允许存在
    assert "\n.toc-float {" not in source
    assert "\n.toc-pill {" in source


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


# ---------------------------------------------------------------------------
# 顶部可折叠：滚动时把垂直空间还给正文，但目录入口不能跟着消失
# ---------------------------------------------------------------------------


def test_header_can_collapse_into_one_line():
    """品牌行 + 标题 + chips 三行常驻会一直占 ~120px，滚动后应折成一行。"""
    source = _page()
    assert "headCollapsed" in source
    assert "hd-toggle" in source
    assert "hd-mini" in source
    # 手动点过之后以手动为准，直到滚回顶部（否则上翻看标题会被立刻收回）
    assert "headPinned" in source


def test_collapsed_header_keeps_the_toc_entry():
    """「目录完全收起 + 顶部收起」是最容易漏的组合：没有入口访客就打不开目录了。"""
    source = _page()
    assert "tocMode.value === 'hidden' || isNarrow.value" in source
    assert 'v-if="showHeaderTocButton"' in source
    # 窄屏统一走顶栏入口、不渲染悬浮胶囊（避免压挡右侧用户气泡并杜绝两个「目录」）
    assert "!isNarrow && tocMode === 'float' && headHeight > 0" in source

    # 目录按钮在动作区，不在被折叠掉的那块里
    mini_start = source.index('class="hd-mini"')
    mini_end = source.index("</div>", source.index("hd-mini-title", mini_start))
    assert "toc-fab" not in source[mini_start:mini_end]


def test_copy_link_only_lives_in_the_footer():
    """顶栏那个「复制链接」是多余的：地址栏里就是这条链接，位置要留给目录与折叠。"""
    source = _page()
    assert source.count('@click="copyLink"') == 1
    assert 'class="toc-fab" @click="copyLink"' not in source


def test_print_expands_the_header_first():
    """v-if 决定渲染哪一套，纯 CSS 改不回来——滚动中途打印不能只剩一行标题。"""
    source = _page()
    assert "beforeprint" in source
    assert "setHeadCollapsed(false)" in source


# ---------------------------------------------------------------------------
# 评审补丁：浮层的关闭方式与边界
# ---------------------------------------------------------------------------


def test_floating_toc_can_be_dismissed_by_click_outside_or_escape():
    """原来只有 ✕ 一个出口，点开之后想关掉必须精确点到 18px 的小按钮。"""
    source = _page()
    assert "handleDocumentPointerDown" in source
    assert "'Escape'" in source
    assert 'document.addEventListener(\'pointerdown\'' in source
    assert 'document.removeEventListener(\'pointerdown\'' in source, "卸载时要摘掉监听"


def test_floating_toc_panel_is_bounded_by_viewport():
    """浮层是绝对定位，超出滚动容器就再也滚不到——必须限制尺寸。"""
    panel = (ROOT / "frontend/src/components/share/ShareTocPanel.vue").read_text(encoding="utf-8")
    assert "max-height: min(360px, calc(100dvh - 160px))" in panel
    assert "max-width: calc(100vw - 24px)" in panel


def test_float_pill_waits_for_measured_header_height():
    """头部高度还没量出来就渲染胶囊，会先压在标题上一帧。"""
    source = _page()
    assert "tocMode === 'float' && headHeight > 0" in source


def test_rail_mode_stays_scrollable_with_fixed_tooltip():
    """图标条不能用 overflow: visible（长会话会被 share-shell 裁切滚不动），摘要应走 fixed 浮层。"""
    source = _page()
    rail_block = source.split(".toc-rail .toc-side {")[1].split("}")[0]
    assert "overflow-y: auto" in rail_block
    assert "overflow: visible" not in rail_block
    assert "rail-tooltip" in source


def test_floating_toc_highlights_active_turn_and_keeps_pill_visible_when_open():
    """浮层目录必须接收 activeTurn 高亮当前轮，且展开时胶囊保持不透明。"""
    source = _page()
    panel = (ROOT / "frontend/src/components/share/ShareTocPanel.vue").read_text(encoding="utf-8")
    assert ":active-turn=\"activeTurn\"" in source
    assert "activeTurn?: number | null" in panel
    assert ".toc-panel-item.is-active" in panel
    assert ".toc-pill[aria-expanded='true']" in source


def test_consecutive_assistant_messages_do_not_overwrite_previous_answer():
    """连续两条 assistant 消息不得互相覆盖，否则第二段回答会静默吃掉第一段。"""
    source = _page()
    assert "if (!last || last.answer)" in source


def test_owner_bypasses_password_and_print_forces_full_header():
    """分享人本人带登录态应跳过密码页；打印时同时用 CSS 强制展开头部避免异步竞态。"""
    source = _page()
    assert "meta.value.is_owner" in source
    # 展开态拆成「品牌行 / 标题 / chips」三块（顶栏改 grid 修窄屏挤压），打印时逐个强制显示
    assert ".hd-brand," in source and ".hd-title," in source and ".hd-chips {" in source
    assert "await nextTick()" in source
    # 悬浮胶囊容器必须 align-items: flex-start，防止 height:0 的 flex 拉伸把按钮压扁
    pill_wrap_block = source.split(".toc-pill-wrap {")[1].split("}")[0]
    assert "align-items: flex-start" in pill_wrap_block
    # 顶栏浮层右对齐 px-5(20px) 动作区
    header_panel_block = source.split(".toc-panel-header {")[1].split("}")[0]
    assert "right: 20px" in header_panel_block
