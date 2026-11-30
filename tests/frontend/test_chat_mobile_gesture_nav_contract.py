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


def test_header_double_tap_zone_avoids_both_buttons() -> None:
    """双击热区是标题栏中间段，左右各让开 64px：◧ 与 ⋮ 都不能被吃掉。

    顶栏入口曾用「顶缘下滑」，但下拉与系统手势硬碰（Safari 刷新 / Android 通知栏），
    实测经常滑不动，改成双击——tap 不参与系统边缘手势竞争，且天然是 toggle。
    """
    chat = _read(CHAT)
    assert "left: 64px; right: 64px; top: 0; height: 48px;" in chat
    assert "左侧 ◧（会话历史）占 12–40px、右侧 ⋮ 是 44×44 贴右" in chat
    # 必须显式禁掉双击缩放：index.html 的 user-scalable=no 在 iOS 10+ Safari 会被忽略，
    # 否则用户在标题栏双击会把页面整块放大
    assert "touch-action: manipulation" in chat
    # 48px 高的透明热区被点时不该闪一条灰带
    assert "-webkit-tap-highlight-color: transparent" in chat
    # 顶缘下滑那套必须彻底清掉，否则又回去跟系统抢
    assert "onTopEdgeTouchStart" not in chat
    assert "TOP_OPEN_THRESHOLD" not in chat


def test_hotspots_are_invisible_and_mobile_only() -> None:
    """两条热区不能有可见样式，且只在移动端渲染；账号页（personal）要让位。"""
    chat = _read(CHAT)
    start = chat.index("移动端手势热区")
    # 只截两条热区本身：后面还有引导层（也带 lg:hidden），不能算进来
    block = chat[start : chat.index("新手提示：两条各自独立")]
    assert block.count("lg:hidden") == 2, "两条热区都要 lg:hidden（桌面端不叠）"
    # 两条热区都是纯手势热区，对辅助技术隐藏（双击语义对读屏是「单击即激活」，不能暴露成按钮）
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
        "nanzi-mobile-topbar-toggle",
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
    assert "const DOUBLE_TAP_WINDOW = 300" in chat
    assert "const DOUBLE_TAP_SLOP = 10" in chat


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
    assert "nanzi:chat-gesture-hint-nav-v2" in chat, "左缘提示要能记住「已经学会」"
    assert "nanzi:chat-gesture-hint-top-v2" in chat, "顶部提示要能记住「已经学会」"
    assert "const navHintVisible = ref(false)" in chat
    assert "const topHintVisible = ref(false)" in chat
    assert "右滑打开导航" in chat and "双击这里显示导航" in chat
    # 引导绝不能挡住操作
    hint = chat[chat.index("新手提示：两条各自独立"):]
    hint = hint[: hint.index("移动端「我的账号」把手")]
    assert "pointer-events-none" in hint
    assert 'aria-hidden="true"' in hint
    # 桌面端不提示
    assert "window.matchMedia('(max-width: 1023px)').matches) return" in chat


def test_gesture_hint_waits_for_the_user_instead_of_a_timer() -> None:
    """提示不能定时消失，必须等用户真的做过那个动作。

    用户反馈「还没来得及看就没了」——双击是最难自己发现的交互，2.6 秒后淡出等于白提示。
    现在：成功滑出侧栏 / 双击真的触发 toggle 才让对应那条退休；也可点 × 主动关掉。
    """
    chat = _read(CHAT)

    # ① 没有「展示时长」这种自动消失逻辑
    assert "GESTURE_HINT_MS" not in chat, "提示又变回定时消失了"
    assert "gestureHintTimer" not in chat

    # ② 学会即消失：左缘在「真的开出侧栏」时收，顶部在「双击生效」时收
    finish = chat[chat.index("const finishNavGesture"):]
    finish = finish[: finish.index("const onNavEdgeTouchStart")]
    assert "if (open) dismissNavHint();" in finish

    tap = chat[chat.index("const onHeaderDoubleTap"):]
    tap = tap[: tap.index("let timeoutTimer") if "let timeoutTimer" in tap else len(tap)]
    assert "dismissTopHint();" in tap

    # ③ 用户主动关：× 按钮存在，且气泡本身不吃事件（否则挡双击）
    assert 'aria-label="关闭新手提示"' in chat
    assert "@click.stop=\"dismissNavHint\"" in chat
    assert "@click.stop=\"dismissTopHint\"" in chat
    assert ".gesture-hint-close {" in chat and "pointer-events: auto;" in chat

    # ④ 挂载延迟那个 timer 仍要在卸载时清理
    tail = chat[chat.index("onUnmounted(() => {"):]
    assert "clearTimeout(gestureHintBootTimer)" in tail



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


def test_topbar_toggles_and_can_always_be_closed() -> None:
    """顶栏要能开、也必须能关，而且用户模式下也要有可见入口。

    ① 双击热区是 toggle（开/关同一个动作）；
    ② 顶栏本身上滑也能收起；
    ③ 显式 `^` 按钮不能留在 `v-if="!isUserMode"` 分组里——用户模式下那整组不渲染，
       实机反馈「滑出来就关不掉」。
    """
    chat = _read(CHAT)
    dashboard = _read(DASHBOARD)

    # ① 双击 = toggle
    assert "new CustomEvent('nanzi-mobile-topbar-toggle')" in chat
    assert "addEventListener('nanzi-mobile-topbar-toggle', handleTopbarToggle)" in dashboard
    assert "chatChromeOpen.value = !chatChromeOpen.value;" in dashboard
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


def test_double_tap_window_and_slop_are_guarded() -> None:
    """双击判定要有时间窗与位移上限，否则「滑动中连点」会被误判成双击。"""
    chat = _read(CHAT)
    assert "const DOUBLE_TAP_WINDOW = 300;" in chat
    assert "const DOUBLE_TAP_SLOP = 10;" in chat
    body = chat[chat.index("const onHeaderDoubleTap"):]
    body = body[: body.index("let navStartX") if "let navStartX" in body else body.index("let timeoutTimer")]
    assert "withinWindow && nearLast" in body
    assert "lastTapAt = 0;" in body, "配对成功后要消费掉，避免三连击算成两次双击"


def test_hint_flag_fallback_keeps_hinting_when_storage_is_blocked() -> None:
    """隐私模式下 localStorage 抛错时要继续提示，而不是静默当成「已看过」。

    反过来会让用户永远看不到入口提示 —— 找不到侧栏/顶栏比多弹一次严重得多。
    """
    chat = _read(CHAT)
    block = chat[chat.index("const readHintFlag"):]
    block = block[: block.index("const writeHintFlag")]
    assert "return false;" in block
    assert "return true;" not in block, "读不到时不要装作已学会"


def test_left_edge_swipe_works_on_every_page() -> None:
    """左缘右滑在**所有页面**都能开侧栏，不只是 chat 页。

    之前只有 chat 页能滑（手势写在 Chat.vue 里），别的页面只能点 ☰ ——同一 app 里
    「滑」和「点」两套肌肉记忆会打架。非 chat 页没有 iframe，触摸本来就在父页，
    直接在 Dashboard 根容器上监听即可，不必再盖透明热区。
    """
    dashboard = _read(DASHBOARD)

    # 根容器上挂了触摸监听
    assert '@touchstart.passive="onEdgeSwipeStart"' in dashboard
    assert '@touchmove="onEdgeSwipeMove"' in dashboard
    assert '@touchend="onEdgeSwipeEnd"' in dashboard

    # 只接管左缘起手（页面内部的横滑区域不该被抢）
    assert "const EDGE_SWIPE_ZONE = 64;" in dashboard
    assert "if (touch.clientX > EDGE_SWIPE_ZONE) return;" in dashboard

    # chat 页排除，避免和 Chat.vue 的热区重复触发
    assert "!isChatRoute.value" in dashboard


def test_edge_swipe_is_mobile_only() -> None:
    """桌面端零影响：只监听 touch 事件（鼠标拖动不产生），外面还有 isMobile 守卫。"""
    dashboard = _read(DASHBOARD)
    block = dashboard[dashboard.index("const edgeSwipeEnabled"):]
    block = block[: block.index("const finishEdgeSwipe")]
    assert "isMobile.value" in block, "缺少 isMobile 守卫"

    # 桌面端不会派发 touch 事件；确认没有监听 mouse/pointer 造成误触发
    root = dashboard[dashboard.index('class="h-screen bg-gray-50 flex overflow-hidden relative"'):]
    root = root[: root.index("<!-- Mobile Overlay -->")]
    assert "mouse" not in root.lower()
    assert "pointerdown" not in root


def test_edge_swipe_does_not_steal_vertical_scroll_or_taps() -> None:
    """主轴锁定：垂直手势让给滚动；没锁定主轴的单击不改侧栏状态。"""
    dashboard = _read(DASHBOARD)
    move = dashboard[dashboard.index("const onEdgeSwipeMove"):]
    move = move[: move.index("const onEdgeSwipeEnd")]
    assert "if (absDy > absDx) {" in move
    assert "finishEdgeSwipe(false)" in move
    assert "if (event.cancelable) event.preventDefault();" in move

    end = dashboard[dashboard.index("const onEdgeSwipeEnd"):]
    end = end[: end.index("/**\n * 接 Chat.vue 的手势播报")]
    assert "if (!edgeAxisLocked) {" in end, "单击左缘不应改动侧栏状态"


def test_edge_swipe_is_blocked_by_page_overlays() -> None:
    """页面内的抽屉/弹窗打开时不能接管左缘手势。

    不是所有浮层都 Teleport 到 body：知识库左导航 Sheet 是页面内的
    `fixed inset-0 z-[100]` 遮罩，触摸会冒泡到 Dashboard 根容器。不挡住的话，
    在抽屉上左滑会同时打开平台侧栏（侧栏 z-50 被抽屉压住看不见），
    等抽屉关掉之后侧栏才突然冒出来。
    """
    dashboard = _read(DASHBOARD)
    assert "const isCoveredByOverlay" in dashboard
    block = dashboard[dashboard.index("const isCoveredByOverlay"):]
    block = block[: block.index("const onEdgeSwipeStart")]
    assert 'getComputedStyle(node).position === "fixed"' in block

    start = dashboard[dashboard.index("const onEdgeSwipeStart"):]
    start = start[: start.index("const onEdgeSwipeMove")]
    assert "if (isCoveredByOverlay(event.target)) return;" in start


def test_edge_swipe_progress_is_frame_throttled_and_frame_is_cancelled() -> None:
    """跟手进度按帧播报，且收尾必须掐掉排队中的帧。

    120Hz 屏上 touchmove 频率高于 60Hz，不去重会每帧更新两次响应式状态（Chat.vue 那边
    同一套参数也是按帧做的）。更关键的是收尾：排队的帧若在复位之后才执行，会把刚清掉的
    -1 又顶成拖动中的值，透明遮罩就永久挂在页面上了。
    """
    dashboard = _read(DASHBOARD)
    assert "const emitEdgeProgress" in dashboard
    assert "requestAnimationFrame" in dashboard

    finish = dashboard[dashboard.index("const finishEdgeSwipe"):]
    finish = finish[: finish.index("const isCoveredByOverlay")]
    assert "cancelAnimationFrame(edgeFrame)" in finish
    assert "navSwipeProgress.value = -1" in finish

    # 松手判定要读最新值（pending），不是可能落后一帧的 navSwipeProgress
    end = dashboard[dashboard.index("const onEdgeSwipeEnd"):]
    end = end[: end.index("/**\n * 接 Chat.vue 的手势播报")]
    assert "edgePendingProgress >= EDGE_SWIPE_RATIO" in end
