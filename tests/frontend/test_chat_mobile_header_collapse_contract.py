"""chat 页移动端不再常驻平台顶栏，改为「收起 + 把手唤出」。

## 现象

`/dashboard/chat` 整页只有一个 iframe（EmbedChat 挂件），挂件自己已经有一条标题栏
（产品名 / 就绪状态 / 会话菜单 / 「更多 ⋮」）。移动端外面再叠一条 Dashboard 顶栏
（汉堡 + 首页 + 通知 + 主题 + 退出，48px），等于两条 header 抢同一块屏幕：屏幕本来就窄，
顶栏高度还和挂件的标题栏重复，正文可视区被挤掉一大截。

## 采用方案（2026-11-30 演进）

顶栏在「移动端 + chat 路由」下默认收起。**唤出入口从「10px 把手」改成了手势热区**：

- 原先留 10px 高的布局内把手（中间一条 4×32 灰条）。实测热区远小于 44px、又毫无
  可点暗示，且到侧栏要「把手 → 顶栏 → ☰」两跳，因此移除；
- 现在由 `Chat.vue`（iframe 持有方）在挂件之上叠两条**完全透明**的热区：
  左缘右滑直接开导航侧栏、顶缘下滑拉出本页顶栏；
- 顶栏右侧保留显式「收起顶栏」按钮，收回到默认态；
- 桌面端、以及其它任何 dashboard 页面完全不受影响（条件里带 `!isMobile`、
  chat 之外的路由恒为显示）；
- 换页、跨断点时回到收起态，避免把上一次的唤出状态带到下一屏。

两条热区都必须避开挂件自己的点击热区：顶缘只覆盖左侧 70%（让开右上角 ⋮），
左缘从 24px 起（既让开挂件标题栏的 ◧，也避开 iOS Safari 的左缘后退手势带）。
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
    """收起态必须仍有「展开」入口——现在由顶缘下滑手势触发，不再是可见把手。"""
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
    """热区不能盖住挂件自己的按钮：顶缘让开右上 ⋮，左缘让开标题栏 ◧ 与 iOS 后退带。"""
    chat = (ROOT / "frontend/src/views/Chat.vue").read_text(encoding="utf-8")

    # 双击区：标题栏中间段，左右各让开 64px（◧ 与 ⋮ 都不被吃掉）
    assert "left: 64px; right: 64px; top: 0; height: 48px;" in chat
    # 左缘：铺满整条边缘（用户要从最边缘起手），但纵向让开挂件标题栏的 ◧
    assert "left: 0; width: 64px; top: 48px" in chat
    # 两条热区都是透明层，不带可见样式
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
