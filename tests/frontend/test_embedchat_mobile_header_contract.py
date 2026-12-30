"""EmbedChat 头部收纳与历史入口布局契约测试。

背景：
1. 移动端（< 640px）头部原有多颗 32px 图标并排挤压标题；收敛后**只留一颗「⋯ 更多」**
   （44px 热区），会话历史 / 设置 / 快捷指令 / 帮助 / 服务端浏览器全部收进「更多」锚定弹层
   —— 两颗并排会把「智能体名 + 准备就绪」挤成窄条（用户真机反馈）。
2. 桌面端（≥ 640px）原左上角独立历史图标占去 48×48px 并顶偏标题，右侧 5 颗图标也偏满；
   改版后（方案 B+）：
   - 顶栏左上角零占位，主画布左侧边缘居中提供 4×36px 极简微把手（悬停展开「历史 ⌘H」）；
   - 右侧原全屏位放置显式「会话历史」按钮（**仅桌面端**，挂 `data-tour="history-toggle"`）；
   - 桌面端低频的「服务端浏览器」「全屏模式」「查看帮助」统一收进「对话设置 ⚙」锚定下拉菜单。

只做源码静态断言（沿用 tests/frontend 既有风格），不启动浏览器。
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/EmbedChat.vue"
HOST_BRIDGE = ROOT / "frontend/src/composables/embed/useEmbedHostBridge.ts"
HEADER = ROOT / "frontend/src/components/embed/EmbedChatHeader.vue"


def _view() -> str:
    return VIEW.read_text(encoding="utf-8")


def _host_bridge() -> str:
    return HOST_BRIDGE.read_text(encoding="utf-8")


def _header() -> str:
    return HEADER.read_text(encoding="utf-8")


def _container_tag_after(view: str, marker: str) -> str:
    """取某段注释标记之后第一个 <div ...> 开标签（即该按钮的容器）。"""
    idx = view.index(marker)
    start = view.index("<div", idx)
    end = view.index(">", start)
    return view[start:end]


def test_view_exists():
    assert VIEW.exists(), f"缺少视图文件: {VIEW}"
    assert HEADER.exists(), f"缺少头部组件: {HEADER}"


def test_left_header_has_no_standalone_history_button():
    """左上角标题前不再摆放独立历史按钮，标题顶格左对齐。"""
    header = _header()
    header_start = header.index("@click=\"emit('header-tap', $event)\"")
    status_pos = header.index('data-tour="header-status"', header_start)
    left_region = header[header_start:status_pos]
    assert 'data-tour="history-toggle"' not in left_region, "左上角标题前仍残留独立历史按钮"


def test_history_entry_is_desktop_header_button_and_mobile_more_menu_item():
    """会话历史：桌面端是右侧工具组的独立按钮（+ 左缘微把手双入口），移动端收进「更多」弹层首项。

    移动端顶栏只留一颗「⋯」——375px 下再并排一颗历史图标会把「智能体名 + 准备就绪」挤成窄条
    （用户反馈），所以移动端不再单独占位；功能引导锚点跟着落到「⋯」按钮上。
    """
    view = _view()
    header = _header()
    actions_start = header.index('data-tour="header-actions"')
    actions_end = header.index("</template>", actions_start)
    actions_region = header[actions_start:actions_end]

    # 桌面端独立历史按钮仍在右侧工具组，但必须限制为桌面端渲染
    history_idx = actions_region.index('data-tour="history-toggle"')
    assert "@click=\"emit('toggle-history-sidebar')\"" in actions_region, "历史按钮未触发 toggle-history-sidebar"
    assert '@toggle-history-sidebar="toggleHistorySidebar"' in view, "EmbedChat 未接线 toggleHistorySidebar"
    before_button = actions_region[:history_idx]
    wrapper = before_button[before_button.rindex("<div"):]
    assert 'v-if="!isMobile"' in wrapper, "历史按钮未限制为桌面端，移动端顶栏仍会并排两颗图标"

    # 移动端顶栏只留「⋯」，它同时承担功能引导的锚点（平台无历史按钮可指）
    assert 'data-tour="header-more"' in header, "移动端「更多」按钮缺少引导锚点"

    # 「更多」弹层里必须有历史入口，且排在第一项（高于对话设置 / 快捷指令）
    more_start = header.index('v-if="showHeaderMore"')
    more_end = header.index("</transition>", more_start)
    more_html = header[more_start:more_end]
    assert '@click="runHeaderMoreHistory"' in more_html, "「更多」弹层缺少会话历史入口"
    assert "会话历史" in more_html, "「更多」弹层缺少「会话历史」文案"
    assert more_html.index("runHeaderMoreHistory") < more_html.index("runHeaderMoreSettings"), (
        "会话历史应排在「更多」弹层首项（对话设置之前）"
    )

    # 左缘极简微把手仅桌面端且侧栏收起时渲染，并在嵌入 iframe <1024px 时给宿主左缘手势让位
    assert 'v-if="showHistoryEdgeHandle"' in view, "缺少左缘历史微把手显隐绑定"
    assert "group/history-edge" in view, "缺少左缘历史微把手交互容器"
    assert "useEmbedHostBridge(" in view
    edge_fn = re.search(r"const showHistoryEdgeHandle = computed\(\(\) => \{(.*?)\n  \}\);", _host_bridge(), re.S)
    assert edge_fn, "缺少 showHistoryEdgeHandle 计算属性"
    edge_body = edge_fn.group(1)
    assert "options.isMobile.value || options.showHistorySidebar.value" in edge_body, "未在移动端或侧栏展开时隐藏微把手"
    assert "isHostGestureWidth.value" in edge_body, "未在嵌入态 <1024px 时给宿主左缘热区让位"


def test_mobile_more_history_action_closes_menu_before_opening_sidebar():
    """「更多」里的历史动作要先收起弹层再拉侧栏，否则侧栏会被压在弹层之下。"""
    header = _header()
    m = re.search(r"const runHeaderMoreHistory = \(\) => \{(.*?)\n\};", header, re.S)
    assert m, "缺少 runHeaderMoreHistory"
    body = m.group(1)
    assert "closeHeaderMore()" in body, "历史动作未先收起「更多」弹层"
    assert 'emit("toggle-history-sidebar")' in body, "历史动作未触发 toggle-history-sidebar"
    assert body.index("closeHeaderMore()") < body.index('emit("toggle-history-sidebar")'), (
        "必须先关弹层再开侧栏"
    )


def test_history_edge_handle_hit_area_stays_inside_canvas_padding():
    """左缘微把手的热区宽度必须 ≤ 画布左侧内边距，不能再用「大盒子套一颗小竖线」去吃点击。

    消息列表容器是 `px-3`（12px）左内边距，热区 `w-2`（8px）永远只落在留白里；
    之前是 `h-14 w-5`（56×20px），透明部分会把正文最左侧的选文本 / 点链接吃掉。
    """
    view = _view()
    m = re.search(r'class="(group/history-edge[^"]*)"', view)
    assert m, "缺少左缘历史微把手按钮"
    cls = m.group(1)

    assert "h-9" in cls, "热区高度必须与竖线同高（h-9）"
    assert re.search(r"(?:^|\s)w-2(?:\s|$)", cls), "热区宽度必须收敛到 w-2（8px ≤ 列表 px-3 内边距）"
    assert "w-5" not in cls and "h-14" not in cls, "热区又变回 56×20px 大盒子，会吃掉画布点击"


def test_history_edge_handle_hides_when_session_is_not_usable():
    """鉴权失败 / 智能体不可访问时不渲染微把手，避免键盘 Tab 落到遮罩后面的隐形按钮上。"""
    edge_fn = re.search(r"const showHistoryEdgeHandle = computed\(\(\) => \{(.*?)\n  \}\);", _host_bridge(), re.S)
    assert edge_fn, "缺少 showHistoryEdgeHandle 计算属性"
    edge_body = edge_fn.group(1)
    assert "options.getHasPermission()" in edge_body, "未在无权限时隐藏微把手"
    assert "options.urlAgentAccessError.value" in edge_body, "未在智能体不可访问时隐藏微把手"


def test_desktop_settings_menu_is_keyboard_operable():
    """桌面端设置下拉要能纯键盘用：aria 关联完整、↓ 打开、↑↓/Home/End 导航、Tab 收起、Esc 归还焦点。"""
    view = _view()
    header = _header()

    # aria 关联：触发按钮 aria-controls → 菜单 id
    assert 'aria-controls="embed-desktop-settings-menu"' in header, "触发按钮缺少 aria-controls"
    assert 'id="embed-desktop-settings-menu"' in header, "菜单缺少可被 aria-controls 指向的 id"
    assert 'aria-label="对话设置与更多"' in header, "菜单缺少无障碍名称"
    assert '@keydown.down.prevent="openDesktopSettingsMenu(true)"' in header, "触发按钮缺少 ↓ 打开菜单"
    assert '@keydown="handleDesktopSettingsMenuKeydown"' in header, "菜单容器缺少键盘导航处理器"

    nav = re.search(r"const handleDesktopSettingsMenuKeydown = \(event: KeyboardEvent\) => \{(.*?)\n\};", header, re.S)
    assert nav, "缺少 handleDesktopSettingsMenuKeydown"
    nav_body = nav.group(1)
    for key in ("ArrowDown", "ArrowUp", "Home", "End", "Tab"):
        assert f'case "{key}":' in nav_body, f"菜单键盘导航缺少 {key} 分支"
    assert "closeDesktopSettingsMenu()" in nav_body, "Tab 移出菜单时应先收起"

    # 打开时可指定把焦点送进首项；Esc 收起后焦点回到触发按钮
    assert "focusDesktopSettingsMenuItem(0)" in header, "键盘打开菜单时未聚焦首项"
    key_fn = re.search(r"const handleGlobalKeydown = \(e: KeyboardEvent\) => \{(.*?)\n\};", view, re.S)
    assert key_fn and "handleEscapeKey()" in key_fn.group(1), "handleGlobalKeydown 未委托处理头部 Escape"
    esc_fn = re.search(r"const handleEscapeKey = \(\): boolean => \{(.*?)\n\};", header, re.S)
    assert esc_fn and "desktopSettingsMenuTriggerRef.value?.focus()" in esc_fn.group(1), "Esc 收起菜单后未归还焦点"


def test_settings_dropdown_is_desktop_only_and_consolidates_secondary_actions():
    """桌面端「对话设置 ⚙」下拉菜单对移动端隐藏，并收拢设置 / 服务端浏览器 / 全屏 / 查看帮助。"""
    header = _header()
    tag = _container_tag_after(header, "<!-- Settings Button")
    assert 'v-if="!isMobile"' in tag, "桌面端设置下拉容器未对移动端隐藏"
    assert 'ref="desktopSettingsMenuRef"' in tag, "桌面端设置下拉缺少外点判定 ref"

    # 触发按钮的静态 class 不得与动态颜色类冲突
    btn_idx = header.index('@click="toggleDesktopSettingsMenu"')
    btn_start = header.rindex("<button", 0, btn_idx)
    btn_end = header.index(">", btn_idx)
    btn_tag = header[btn_start:btn_end]
    static_cls = re.search(r'\bclass="([^"]*)"', btn_tag)
    assert static_cls and "text-gray-400" not in static_cls.group(1), "设置按钮静态 class 含 text-gray-400 会与动态态颜色冲突"

    # 弹层锚定定位 + 防双击顶栏误触标记（属性可能分多行书写，按属性块匹配，别锁死单行）
    match = re.search(r'<div\s+v-if="showDesktopSettingsMenu"([^>]*)>', header, re.S)
    assert match, "未找到桌面端设置下拉弹层容器"
    attrs = match.group(1)
    cls_match = re.search(r'class="([^"]*)"', attrs)
    assert cls_match, "桌面端设置下拉弹层缺少 class 属性"
    cls = cls_match.group(1)
    assert "absolute" in cls and "top-full" in cls and "right-0" in cls, "桌面端设置下拉未锚定在按钮下方右侧"
    assert "data-header-popover" in attrs, "桌面端设置下拉缺少 data-header-popover，窄窗双击可能误触顶栏"

    # 收拢四项入口：对话设置 / 服务端浏览器 / 全屏模式 / 查看帮助
    menu_start = header.index('v-if="showDesktopSettingsMenu"')
    menu_end = header.index("</transition>", menu_start)
    menu_html = header[menu_start:menu_end]
    for handler, label in [
        ('@click="runDesktopSettingsOpen"', "对话设置"),
        ('@click="runDesktopSettingsBrowser"', "服务端浏览器"),
        ('@click="runDesktopSettingsFullscreen"', "全屏模式"),
        ('@click="runDesktopSettingsHelp"', "查看帮助"),
    ]:
        assert handler in menu_html, f"桌面端设置下拉缺少处理器: {handler}"
        assert label in menu_html, f"桌面端设置下拉缺少文案: {label}"


def test_desktop_settings_menu_actions_close_before_acting():
    """桌面端设置下拉动作必须先关闭菜单再触发原动作，且支持外部点击 / 跨断点 / Escape 关闭。"""
    view = _view()
    header = _header()
    for fn_name, action in [
        ("runDesktopSettingsOpen", 'emit("open-settings")'),
        ("runDesktopSettingsBrowser", 'emit("toggle-browser-panel")'),
        ("runDesktopSettingsFullscreen", 'emit("toggle-full-screen")'),
        ("runDesktopSettingsHelp", 'emit("open-help")'),
    ]:
        m = re.search(rf"const {fn_name} = \(\) => \{{(.*?)\n\}};", header, re.S)
        assert m, f"缺少 {fn_name}"
        body = m.group(1)
        assert "closeDesktopSettingsMenu()" in body, f"{fn_name} 未先关闭下拉菜单"
        assert action in body, f"{fn_name} 未触发原动作"
        assert body.index("closeDesktopSettingsMenu()") < body.index(action), f"{fn_name} 应先关菜单再执行动作"

    m_click = re.search(r"const handleHeaderMoreGlobalClick = \(event: MouseEvent\) => \{(.*?)\n\};", header, re.S)
    assert m_click and "desktopSettingsMenuRef.value.contains" in m_click.group(1), "外部点击未关闭桌面端设置下拉"
    assert "showDesktopSettingsMenu.value = false" in m_click.group(1), "外部点击未重置 showDesktopSettingsMenu"

    m_bp = re.search(r"if \(wasMobile !== isMobile\.value\) \{(.*?)\}", view, re.S)
    assert m_bp and "closeDesktopSettingsMenu()" in m_bp.group(1), "跨断点未关闭桌面端设置下拉"

    m_key = re.search(r"const handleGlobalKeydown = \(e: KeyboardEvent\) => \{(.*?)\n\};", view, re.S)
    assert m_key and 'e.key === "Escape"' in m_key.group(1), "未支持 Escape 关闭头部下拉菜单"


def test_parent_wires_every_extracted_header_action():
    """Header 只负责 emit，父组件必须把每个动作接到真实副作用，否则入口静默失效。"""
    view = _view()
    for binding in (
        '@open-settings="showSettings = true"',
        '@toggle-browser-panel="toggleBrowserPanel"',
        '@toggle-full-screen="toggleFullScreen"',
        '@open-help="showHelpModal = true"',
        '@header-shortcuts-click="handleHeaderShortcutsClick"',
    ):
        assert binding in view, f"EmbedChat 未绑定头部动作：{binding}"


def test_settings_moves_into_menu_on_mobile():
    """移动端设置收进「更多」弹层，不在头部单独占位。"""
    header = _header()
    tag = _container_tag_after(header, "<!-- Settings Button")
    assert 'v-if="!isMobile"' in tag, "设置未对移动端隐藏，仍在头部单独占位"

    start = header.index('@click="runHeaderMoreSettings"')
    end = header.index("</transition>", start)
    assert "对话设置" in header[start:end], "弹层里缺少「对话设置」入口——设置就没有移动端入口了"


def test_shortcuts_moves_into_menu_on_mobile():
    """快捷指令在移动端进弹层；桌面上仅作为「重新打开快捷指令」的入口存在。"""
    view = _view()
    header = _header()
    tag = _container_tag_after(header, "<!-- Shortcuts Button")
    assert 'v-if="!isMobile"' in tag, "快捷指令未对移动端隐藏，应改由弹层进入"
    assert ':show-shortcuts="config.showShortcuts"' in view
    assert 'v-if="!showShortcuts"' in header, "桌面端缺少快捷指令的重新打开入口"


def test_desktop_entrypoints_are_kept():
    """收纳不等于删除：快捷指令 / 帮助 / 服务端浏览器 / 全屏的桌面入口动作必须仍在。"""
    header = _header()
    for handler in (
        "@click=\"emit('header-shortcuts-click')\"",
        '@click="runDesktopSettingsHelp"',
        '@click="runDesktopSettingsBrowser"',
        '@click="runDesktopSettingsFullscreen"',
    ):
        assert handler in header, f"桌面入口丢失: {handler}"


def test_more_button_is_mobile_only_and_meets_touch_target():
    """「更多」按钮仅移动端出现，且热区达到 44px（min-h-11/min-w-11）。"""
    header = _header()
    idx = header.index('@click="toggleHeaderMore"')
    start = header.rindex("<button", 0, idx)
    end = header.index(">", idx)
    tag = header[start:end]

    assert "min-h-11" in tag and "min-w-11" in tag, "「更多」按钮热区未达 44px"
    assert 'aria-haspopup="menu"' in tag, "「更多」按钮缺少 aria-haspopup"
    assert ':aria-expanded="showHeaderMore"' in tag, "「更多」按钮缺少 aria-expanded 状态"


def test_more_menu_is_anchored_popover_not_bottom_sheet():
    """必须是贴着按钮展开的锚定弹层，而不是贴底抽屉。"""
    header = _header()

    match = re.search(r'<div v-if="showHeaderMore" class="([^"]*)"', header)
    assert match, "未找到「更多」弹层容器"
    cls = match.group(1)
    assert "absolute" in cls, "弹层未使用绝对定位（无法贴按钮）"
    assert "top-full" in cls and "right-0" in cls, "弹层未锚定在按钮下方右侧"
    assert "inset-x-0" not in cls and "bottom-0" not in cls, "弹层退化成了贴底抽屉"

    assert not re.search(r"<MobileActionSheet[^>]*showHeaderMore", header, re.S), (
        "「更多」不应再使用底部抽屉壳"
    )


def test_more_menu_closes_on_outside_click():
    """点弹层外部要能关闭，且不能把弹层内部的点击也当外部。"""
    header = _header()

    m = re.search(r"const handleHeaderMoreGlobalClick = \(event: MouseEvent\) => \{(.*?)\n\};", header, re.S)
    assert m, "缺少全局点击处理"
    body = m.group(1)
    assert "headerMoreRef.value.contains" in body, "未做 contains 判定，点弹层内部也会被关掉"
    assert "showHeaderMore.value = false" in body, "外部点击未关闭弹层"
    normalized = " ".join(body.split())
    assert (
        'if ( !props.isMobile && props.showActiveRuns && activeRunsRef.value '
        '&& !activeRunsRef.value.contains(event.target as Node) ) { emit("close-active-runs"); }'
        in normalized
    ), (
        "移动端「进行中的会话」是 Teleport 到 body 的 modal，全局点击判定必须排除移动端，"
        "否则点弹窗里的刷新/空白区会把它关掉"
    )

    assert 'document.addEventListener("click", handleHeaderMoreGlobalClick)' in header
    assert 'document.removeEventListener("click", handleHeaderMoreGlobalClick)' in header, (
        "监听未卸载，组件销毁后会泄漏"
    )


def test_menu_actions_close_menu_before_acting():
    """弹层内动作必须先关弹层再触发原动作，否则 modal 会叠在弹层之上。"""
    header = _header()
    for fn_name, action in [
        ("runHeaderMoreSettings", 'emit("open-settings")'),
        ("runHeaderMoreShortcuts", 'emit("header-shortcuts-click")'),
        ("runHeaderMoreHelp", 'emit("open-help")'),
        ("runHeaderMoreBrowser", 'emit("toggle-browser-panel")'),
        ("runHeaderMoreAccount", 'emit("open-account")'),
    ]:
        m = re.search(rf"const {fn_name} = \(\) => \{{(.*?)\n\}};", header, re.S)
        assert m, f"缺少 {fn_name}"
        body = m.group(1)
        assert "closeHeaderMore()" in body, f"{fn_name} 未先关闭弹层"
        assert action in body, f"{fn_name} 未触发原动作"
        assert body.index("closeHeaderMore()") < body.index(action), f"{fn_name} 应先关弹层再执行动作"


def test_menu_is_compact_single_line():
    """移动端「更多」弹层走紧凑单行：w-52 宽、无副标题（与输入区「+」弹层同一密度）。"""
    header = _header()

    more_start = header.index('v-if="showHeaderMore"')
    more_end = header.index("</transition>", more_start)
    more_html = header[more_start:more_end]

    m = re.search(r'<div class="(w-\d+) rounded-xl border border-gray-200 bg-white py-1\.5 shadow-xl', more_html)
    assert m, "未找到「更多」弹层面板"
    assert m.group(1) == "w-52", f"弹层未使用紧凑宽度 w-52（当前 {m.group(1)}）"

    assert "text-[11px]" not in more_html, "弹层里仍有副标题，不够紧凑"


def test_account_entry_opens_embed_personal_not_portal():
    """「我的账号」必须跳 embed 个人中心，不能跳门户的 /dashboard/personal。

    门户路由 meta.public 为 false，嵌入场景（iframe / 小程序 web-view）下会被守卫
    拦到登录页；/embed/personal 与之同 layout 且 public，可直接 SPA 内切换。
    """
    view = _view()
    header = _header()
    assert "我的账号" in header, "弹层里缺少「我的账号」入口"
    assert '@open-account="openEmbedPersonal"' in view

    m = re.search(r"const openEmbedPersonal = \(\) => \{(.*?)\n\};", view, re.S)
    assert m, "缺少 openEmbedPersonal"
    body = m.group(1)
    assert 'router.push({ name: "EmbedPersonal" })' in body, "未跳转到 /embed/personal"
    assert "/dashboard/personal" not in body, "跳到了门户路由，嵌入场景会被守卫拦走"


def test_breakpoint_change_closes_more_menu():
    """跨过 640px 断点必须收起弹层，否则状态会悬空。"""
    view = _view()
    m = re.search(r"if \(wasMobile !== isMobile\.value\) \{(.*?)\}", view, re.S)
    assert m, "未找到断点判断"
    assert "closeHeaderMore()" in m.group(1), "跨断点未收起「更多」弹层"
    assert "closeMobileActions()" in m.group(1), "跨断点未收起消息操作抽屉（回归）"


def test_badge_surfaces_state_hidden_by_the_menu():
    """收起后状态不能丢：设置的反幻觉校验 / 服务端浏览器已打开，都要能透出提示。"""
    header = _header()
    m = re.search(r"const headerMoreBadge = computed\(\(\) => (.*?)\);", header, re.S)
    assert m, "缺少 headerMoreBadge"
    expr = m.group(1)
    assert "browserPanelVisible" in expr, "未透出「服务端浏览器已打开」状态"
    assert "enableGrounding" in expr, "未透出「反幻觉校验已开启」状态"
