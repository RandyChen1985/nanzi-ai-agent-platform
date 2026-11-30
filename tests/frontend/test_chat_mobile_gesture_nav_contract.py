"""契约：聊天页移动端「左缘右滑开导航 / 顶缘下滑拉顶栏」两条手势。

背景与取舍（2026-11-30 定稿）：

* 原先 `/dashboard/chat` 移动端顶栏收起后靠一条 **10px 高、中间 4×32 灰条** 的把手
  唤出顶栏。热区远小于 44px、且毫无可点暗示，到侧栏还要「把手 → 顶栏 → ☰」两跳。
* 改成两条**完全透明的手势热区**，叠在 iframe 之上：
  - 左缘右滑 → 直接打开导航侧栏（一步）
  - 顶缘下滑 → 拉出平台顶栏（顶栏里仍有 ☰ / 主题 / 退出）
* 顶部不再留任何可见元素；右侧「我的账号」把手保持不动。

两个必须锁死的细节：

1. **左缘热区从 24px 起、到 64px 止**。iOS Safari 把屏幕最左缘 20px 内的右滑判成
   「浏览器后退」，网页侧 `preventDefault` 拦不住，只能避开这条系统手势带。
2. **顶缘热区只覆盖左侧 70% 宽度**。右上角 ⋮ 是 44×44、距顶 2px，热区若铺满会把它的
   顶部边缘吃掉，表现为「点更多没反应」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT = ROOT / "frontend/src/views/Chat.vue"
DASHBOARD = ROOT / "frontend/src/views/Dashboard.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_left_edge_hotspot_covers_the_whole_edge() -> None:
    """左缘热区要从 0 铺到 64px。

    曾经从 24px 起（想避开 iOS 后退带），结果用户从最边缘起手时手指落点还在 iframe 上，
    手势根本收不到 —— 实测反馈「左往右滑没反应」。现在覆盖整条边缘：
    iOS 上 0~20px 那段会被系统后退吃掉（收不到、也无害），20~64px 仍可用。
    """
    chat = _read(CHAT)
    assert "left: 0; width: 64px; top: 48px" in chat, "左缘热区没有覆盖整条边缘"
    assert "touch-action: pan-y" in chat, "左缘热区要把垂直滚动让给浏览器，否则会抢内容滚动"
    assert "iOS Safari 会把最左缘 20px 内的右滑判成" in chat, "iOS 的系统手势带要在注释里交代"


def test_top_edge_hotspot_leaves_right_side_alone() -> None:
    """顶缘热区只覆盖左侧 70%：右上角 ⋮ 的顶部边缘不能被吃掉。"""
    chat = _read(CHAT)
    assert "left: 0; width: 70%; top: 0; height: 16px" in chat
    assert "touch-action: pan-x" in chat
    assert "右上角的 ⋮" in chat


def test_hotspots_are_invisible_and_mobile_only() -> None:
    """两条热区不能有可见样式，且只在移动端渲染；账号页（personal）要让位。"""
    chat = _read(CHAT)
    start = chat.index("移动端手势热区")
    # 只截两条热区本身：后面还有引导层（也带 lg:hidden），不能算进来
    block = chat[start : chat.index("首次进入的一次性手势引导")]
    assert block.count("lg:hidden") == 2, "两条热区都要 lg:hidden（桌面端不叠）"
    assert block.count('aria-hidden="true"') == 2
    # 不允许出现背景色 / 边框 / 阴影之类的可见样式
    for noisy in ("bg-", "border-", "shadow-", "rounded-"):
        assert noisy not in block, f"热区里出现了可见样式 {noisy}"
    assert 'v-if="embedView === \'chat\'"' in chat


def test_gesture_events_are_paired_across_both_files() -> None:
    """Chat.vue 播报的三个事件，Dashboard.vue 必须逐个监听并且逐个注销。"""
    chat = _read(CHAT)
    dashboard = _read(DASHBOARD)
    for name in (
        "nanzi-mobile-nav-swipe",
        "nanzi-mobile-nav-end",
        "nanzi-mobile-topbar-open",
    ):
        assert f"new CustomEvent('{name}'" in chat, f"Chat.vue 没有播报 {name}"
        assert f"addEventListener('{name}'" in dashboard, f"Dashboard.vue 没有监听 {name}"
        assert f"removeEventListener('{name}'" in dashboard, f"Dashboard.vue 没有注销 {name}"


def test_old_ten_pixel_handle_is_gone() -> None:
    """顶部那条 10px 把手必须彻底移除，否则又会在顶部留一条可见元素。"""
    dashboard = _read(DASHBOARD)
    assert "h-2.5 w-full" not in dashboard
    assert 'aria-label="展开顶栏"' not in dashboard
    # 顶栏本身的开关要保留（顶缘下滑靠它）
    assert "chatChromeOpen" in dashboard
    assert "const showDashboardHeader = computed(" in dashboard


def test_swipe_drives_sidebar_follow_through() -> None:
    """拖动中要用内联 transform 跟手、且禁用过渡；松手回落到 class 的过渡做吸附。"""
    dashboard = _read(DASHBOARD)
    assert "const navSwipeProgress = ref(-1)" in dashboard
    assert "translateX(${(progress - 1) * 100}%)" in dashboard
    assert 'transition: "none"' in dashboard
    # 遮罩也要跟着变暗，否则侧栏滑出来了背景还是亮的
    assert "showMobileSidebar || navSwipeProgress >= 0" in dashboard
    assert ":style=\"sidebarSwipeStyle\"" in dashboard
    assert ":style=\"navScrimStyle\"" in dashboard


def test_gesture_does_not_steal_vertical_scroll() -> None:
    """垂直分量更大时放弃手势，避免和内容滚动打架。"""
    chat = _read(CHAT)
    assert "if (absDy > absDx) {" in chat, "主方向判定被删掉后就没有「让给滚动」了"
    assert "const GESTURE_SLOP = 10" in chat


def test_gesture_state_is_cleaned_up() -> None:
    """卸载要取消未执行的 rAF；跨断点要把拖动进度复位，否则桌面端会带着内联 transform。"""
    chat = _read(CHAT)
    assert "cancelAnimationFrame(navFrame)" in chat
    dashboard = _read(DASHBOARD)
    block = dashboard[dashboard.index("const handleBreakpointChange"):]
    block = block[: block.index("onMounted(")]
    assert "navSwipeProgress.value = -1" in block


def test_thresholds_are_explicit() -> None:
    """吸附阈值要写死在常量里并带上原因，避免以后被随手调成玄学值。"""
    chat = _read(CHAT)
    assert "const NAV_SWIPE_WIDTH = 256" in chat  # 与侧栏 w-64 对齐
    assert "const NAV_OPEN_RATIO = 0.35" in chat
    assert "const TOP_OPEN_THRESHOLD = 24" in chat


def test_left_hotspot_starts_below_the_widget_header() -> None:
    """左缘热区纵向从 48px 起：挂件标题栏的 ◧（会话历史）实际占 12–40px。

    热区若从顶部铺下来会盖掉它的右半边，用户点历史图标会没反应（实测推演过）。
    """
    chat = _read(CHAT)
    assert "top: 48px; bottom: 0; touch-action: pan-y" in chat
    assert "热区若从顶部铺下来会盖掉它" in chat


def test_dropping_the_gesture_always_notifies_the_host() -> None:
    """放弃手势（判定为滚动）也必须发 nav-end。

    否则 Chat 侧 navActive 已是 false、touchend 提前 return，Dashboard 的
    navSwipeProgress 会永远停在 0：那层全透明遮罩一直盖在页面上，用户点哪都没反应。
    """
    chat = _read(CHAT)
    # 收尾统一入口
    assert "const finishNavGesture = (open: boolean)" in chat
    assert "window.dispatchEvent(new CustomEvent('nanzi-mobile-nav-end'" in chat
    # 垂直滚动分支走收尾入口，而不是只 reset
    block = chat[chat.index("if (absDy > absDx) {"):]
    block = block[: block.index("navAxisLocked = true;")]
    assert "finishNavGesture(false)" in block
    assert "resetNavGesture();" not in block.replace("finishNavGesture(false);", ""), (
        "判定为滚动时不能只 reset 不发事件"
    )


def test_reset_cancels_pending_swipe_frame() -> None:
    """复位必须取消排队中的 rAF，否则迟到的那一帧会把 progress=0 又播报出去。"""
    chat = _read(CHAT)
    block = chat[chat.index("const resetNavGesture = () => {"):]
    block = block[: block.index("/** 收尾统一走这里")]
    assert "cancelAnimationFrame(navFrame)" in block
    assert "navFrame = 0" in block


def test_gesture_start_clears_previous_progress() -> None:
    """新手势开始时要把上一轮的进度清零，避免「没滑也判定为展开」。"""
    chat = _read(CHAT)
    block = chat[chat.index("const onNavEdgeTouchStart"):]
    block = block[: block.index("const onNavEdgeTouchMove")]
    assert "navProgress = 0;" in block


def test_first_visit_gesture_hint_exists() -> None:
    """可见把手删掉后，热区是透明的：没有一次性引导，用户既找不到侧栏也找不到顶栏。"""
    chat = _read(CHAT)
    assert "nanzi:chat-gesture-hint-shown-v1" in chat, "引导要能记住「已经提示过」"
    assert "const gestureHintVisible = ref(false)" in chat
    assert "gestureHintVisible.value = true" in chat
    assert "右滑打开导航" in chat and "下滑显示顶栏" in chat
    # 引导绝不能挡住操作
    hint = chat[chat.index("首次进入的一次性手势引导"):]
    hint = hint[: hint.index("移动端「我的账号」把手")]
    assert "pointer-events-none" in hint
    assert 'aria-hidden="true"' in hint
    # 桌面端不提示
    assert "window.matchMedia('(max-width: 1023px)').matches) return" in chat


def test_gesture_hint_timers_are_cleared() -> None:
    """两个 timer（挂载延迟 + 展示时长）都要在卸载时清理。"""
    chat = _read(CHAT)
    tail = chat[chat.index("onUnmounted(() => {"):]
    assert "clearTimeout(gestureHintBootTimer)" in tail
    assert "clearTimeout(gestureHintTimer)" in tail


def test_unmount_finishes_an_inflight_gesture() -> None:
    """手势进行中组件被卸载，也必须发 nav-end。

    `navActive` 是组件局部变量，卸载即消失；但 Dashboard 的 `navSwipeProgress`
    会停在拖到的那一格 —— 遮罩盖住新页面、侧栏锁在半开，且 Dashboard 不卸载，
    这个状态不会再被任何路径复位（与「垂直滑动卡死」是同一个后果）。
    """
    chat = _read(CHAT)
    tail = chat[chat.index("onUnmounted(() => {"):]
    assert "if (navActive) finishNavGesture(false);" in tail, "卸载时没有收尾手势"
    # 收尾必须早于其它清理，避免 rAF 已经被取消后才判断
    assert tail.index("finishNavGesture(false)") < tail.index("cancelAnimationFrame(navFrame)")


def test_topbar_can_be_closed_three_ways() -> None:
    """顶栏唤出后必须能收回去，而且用户模式下也要有入口。

    实机反馈：用户模式下右侧整组（在线/通知/主题/退出）不渲染，
    收起按钮原本在 `v-if="!isUserMode"` 里，导致「滑出来就关不掉了」。
    """
    chat = _read(CHAT)
    dashboard = _read(DASHBOARD)

    # ① 顶缘上滑收起（与下滑打开对称）
    assert "new CustomEvent('nanzi-mobile-topbar-close')" in chat
    assert "addEventListener('nanzi-mobile-topbar-close', handleTopbarClose)" in dashboard
    assert "removeEventListener('nanzi-mobile-topbar-close', handleTopbarClose)" in dashboard
    # ② 顶栏本身上滑收起
    assert '@touchend="onHeaderTouchEnd"' in dashboard
    assert "if (dy <= -24) chatChromeOpen.value = false;" in dashboard
    # ③ 显式按钮，且必须在 !isUserMode 分组之外（用户模式下那整组不渲染）
    import re as _re

    header = dashboard[dashboard.index("<header"):dashboard.index("</header>")]
    button_at = header.index('aria-label="收起顶栏"')
    tag_start = header.rindex("<button", 0, button_at)
    before = _re.sub(r"<!--.*?-->", "", header[:tag_start], flags=_re.S).rstrip()
    assert before.endswith("</div>"), "收起顶栏按钮仍留在 !isUserMode 分组内部"
    # 右侧整组不存在时要靠它自己贴右（class 属性排在 aria-label 之后）
    assert "ml-auto" in header[tag_start: tag_start + 400]


def test_axis_is_locked_instead_of_aborted_early() -> None:
    """方向判定要「锁定」而不是早期就判死。

    从边缘右滑时水平位移增长慢，前两帧常是 dx=8 / dy=11 这种斜抖；原来一满足
    `abs(dy) > abs(dx)` 就 finishNavGesture(false)，手势再也起不来（实测第二个原因）。
    现在：死区内先不表态，位移明确后才比较主方向，锁定后不再反复。
    """
    chat = _read(CHAT)
    assert "let navAxisLocked = false;" in chat
    assert "navAxisLocked = false;" in chat, "每次 touchstart 都要重置锁定"
    move = chat[chat.index("const onNavEdgeTouchMove"):]
    move = move[: move.index("const onNavEdgeTouchEnd")]
    assert "if (!navAxisLocked) {" in move
    assert "if (absDx < GESTURE_SLOP && absDy < GESTURE_SLOP) return;" in move, (
        "死区内应该先不表态，不能直接判死"
    )
    assert "navAxisLocked = true;" in move
