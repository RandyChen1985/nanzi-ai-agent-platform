"""chat 页移动端不再常驻平台顶栏，改为「收起 + 把手唤出」。

## 现象

`/dashboard/chat` 整页只有一个 iframe（EmbedChat 挂件），挂件自己已经有一条标题栏
（产品名 / 就绪状态 / 会话菜单 / 「更多 ⋮」）。移动端外面再叠一条 Dashboard 顶栏
（汉堡 + 首页 + 通知 + 主题 + 退出，48px），等于两条 header 抢同一块屏幕：屏幕本来就窄，
顶栏高度还和挂件的标题栏重复，正文可视区被挤掉一大截。

## 采用方案（2026-11-30 演进）

顶栏在「移动端 + chat 路由」下默认收起。**唤出入口从「10px 把手」改成了手势**：

- 原先留 10px 高的布局内把手（中间一条 4×32 灰条）。实测热区远小于 44px、又毫无
  可点暗示，且到侧栏要「把手 → 顶栏 → ☰」两跳，因此移除；
- 现在只剩 `Chat.vue`（iframe 持有方）叠的**一条**透明左缘热区：右滑直接开导航侧栏；
  它必须留在父页——跟手驱动侧栏 transform 要求触摸从父页元素起手；
- 顶栏的唤出入口是**双击挂件标题栏**，判定在挂件内部（`EmbedChat.handleHeaderTap`），
  postMessage 回宿主后由 `Chat.vue` 广播 `nanzi-mobile-topbar-toggle`。
  这条入口原先也是宿主盖在标题栏中间段的透明热区，2026-12-01 因「退出 / 进行中的会话
  两个真按钮被压住」改成现在的形态；
- 顶栏右侧保留显式「收起顶栏」按钮，收回到默认态；
- 桌面端、以及其它任何 dashboard 页面完全不受影响（条件里带 `!isMobile`、
  chat 之外的路由恒为显示）；
- 换页、跨断点时回到收起态，避免把上一次的唤出状态带到下一屏。

热区必须避开挂件自己的可点区域：左缘覆盖整条边缘 0–64px（iOS 最左 20px 的后退手势带
拦不住，只能让系统吃掉），纵向从标题栏下 48px 起，**底边再抬到输入区之上**
（`composerHeight`，挂件实测上报），否则它会盖住输入框左下的「+」号。
"""

import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _normalized() -> str:
    source = (ROOT / "frontend/src/views/Dashboard.vue").read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", source)


def test_chat_route_is_recognized_by_route_name():
    source = _normalized()

    assert 'const isChatRoute = computed(() => route.name === "AIChat")' in source


def test_header_hides_only_for_mobile_chat_route():
    source = _normalized()

    # 桌面端（!isMobile）恒显示：cond 必须同时包含移动端与 chat 路由两个否定条件
    assert "const showDashboardHeader = computed(" in source
    assert "() => !isMobile.value || !isChatRoute.value || chatChromeOpen.value," in source
    # 用户模式的顶栏在桌面整体隐藏（通知/主题/退出已收进左下角用户卡），
    # 但移动端必须保留，否则没有抽屉入口。
    assert 'v-if="showDashboardHeader && (!isUserMode || isMobile)"' in source


def test_collapsed_state_can_still_expand_the_header():
    """收起态必须仍有「展开」入口——现在是双击挂件标题栏，不再是可见把手。"""
    source = _normalized()
    chat = (ROOT / "frontend/src/views/Chat.vue").read_text(encoding="utf-8")

    # 展开路径：Chat.vue 播报双击 → Dashboard 监听并 toggle
    assert "new CustomEvent('nanzi-mobile-topbar-toggle')" in chat
    assert "addEventListener('nanzi-mobile-topbar-toggle', handleTopbarToggle)" in source
    assert "chatChromeOpen.value = !chatChromeOpen.value;" in source
    # 收起路径：顶栏右侧的显式按钮仍在
    assert 'aria-label="收起顶栏"' in source
    assert "@click=\"chatChromeOpen = false\"" in source
    # 旧的可见把手已经移除
    assert 'aria-label="展开顶栏"' not in source


def test_gesture_hotspots_do_not_cover_the_widget_header_controls():
    """热区不能盖住挂件自己的按钮：左缘让开标题栏 ◧ 与 iOS 后退带，标题栏整条不再覆盖。

    标题栏那条双击热区（`left:64px; right:64px; top:0; height:48px`）已经移除：
    它虽然左右让开了 ◧ 与 ⋮，却把中间段的「退出」与「进行中的会话」两个真按钮一起吃掉了
    （用户反馈「移动端退出按钮以及查看进行中的任务都无法点击」）。双击判定改由挂件
    自己监听（`EmbedChat.handleHeaderTap`）后 postMessage 回宿主，宿主广播
    `nanzi-mobile-topbar-toggle`，标题栏内控件全部恢复可点。
    """
    chat = (ROOT / "frontend/src/views/Chat.vue").read_text(encoding="utf-8")
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")

    # 宿主的标题栏热区必须保持移除（回归判据）
    assert "left: 64px; right: 64px; top: 0; height: 48px;" not in chat
    # 双击能力不能跟着丢：挂件接管判定，宿主转发
    embed_header = (ROOT / "frontend/src/components/embed/EmbedChatHeader.vue").read_text(encoding="utf-8")
    assert '@header-tap="handleHeaderTap"' in embed
    assert "@click=\"emit('header-tap', $event)\"" in embed_header
    assert "data.type === 'TOGGLE_TOPBAR'" in chat
    assert "new CustomEvent('nanzi-mobile-topbar-toggle')" in chat
    # 左缘：铺满整条边缘（用户要从最边缘起手），但纵向让开挂件标题栏的 ◧
    assert "left: 0; width: 64px; top: 48px" in chat
    # 热区都是透明层，不带可见样式
    block = chat[chat.index("移动端手势热区") : chat.index("移动端「我的账号」把手")]
    for noisy in ("bg-", "border-", "shadow-"):
        assert noisy not in block


def test_collapsed_state_resets_on_route_change_and_breakpoint_change():
    source = _normalized()

    # 锁进两个具体位置而不是数总数：路由 watcher 与跨断点各复位一次
    route_watch = source[source.index("watch(() => route.path"):]
    route_watch = route_watch[: route_watch.index("const breadcrumbs")]
    assert "chatChromeOpen.value = false" in route_watch, "换页没有回到收起态"

    breakpoint = source[source.index("const handleBreakpointChange"):]
    breakpoint = breakpoint[: breakpoint.index("onMounted(")]
    assert "chatChromeOpen.value = false" in breakpoint, "跨断点没有回到收起态"
