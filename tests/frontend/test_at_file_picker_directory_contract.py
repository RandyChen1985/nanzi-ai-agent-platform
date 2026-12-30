"""Contract: @ 菜单只保留文件/目录，并支持把目录选定为上下文。

交互目标（2026-12-30 确认）：

* 不再有「专家 / 文件」双 Tab，也不再有「智能委派」入口；
* 面板明显放大（桌面 760×560 量级，且顶部给标题栏留出空间），显示更多条目；
* Enter 选定当前项（文件或目录都行），Tab 只用于进入目录；
* 鼠标点击行 = 选定，点击目录行右侧「进入」按钮 = 浏览目录；
* 选中的目录通过既有的 local_dir 附件通道挂到输入框。
"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MENTION_LIST = ROOT / "frontend" / "src" / "components" / "agent" / "MentionList.vue"
PICKER = ROOT / "frontend" / "src" / "components" / "embed" / "WorkspaceFilePicker.vue"
CHAT_INPUT = ROOT / "frontend" / "src" / "components" / "embed" / "ChatInput.vue"
TOUR = ROOT / "frontend" / "src" / "components" / "embed" / "tourSteps.ts"
HELP_GUIDE = ROOT / "frontend" / "src" / "components" / "embed" / "EmbedHelpGuideModal.vue"
TEAM_BANNER = ROOT / "frontend" / "src" / "components" / "chat" / "TeamLeadBanner.vue"
AGENT_MANAGEMENT = ROOT / "frontend" / "src" / "views" / "AgentManagement.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_mention_list_is_file_only_and_wide():
    text = _read(MENTION_LIST)
    assert "WorkspaceFilePicker" in text
    assert "选择文件或目录" in text
    assert "select-file" in text
    assert "open-workspace" in text
    for removed in (
        "activeTab",
        "initialTab",
        "expertLocked",
        "选择专家",
        "智能委派",
        "agentOwnAvatarUrl",
        "data-mention-index",
    ):
        assert removed not in text, f"MentionList 不应再包含专家菜单残留：{removed}"
    assert "Math.min(760" in text, "桌面面板宽度应放大到 760px 量级"
    assert "PANEL_MAX_HEIGHT = 560" in text, "桌面最大高度应约 560px"
    assert "PANEL_TOP_CLEARANCE = 64" in text, "顶部要预留标题栏 48px + 16px 间距"
    assert "windowHeight.value - bottom - PANEL_TOP_CLEARANCE" in text, "高度计算必须扣除标题栏净空"
    assert "Math.max(0, windowHeight.value - bottom - PANEL_TOP_CLEARANCE)" in text, "极矮视口也不能突破顶部净空"
    assert "0.64" in text, "移动端面板应占视口高度约 64%"
    assert "position.bottom" in text, "面板应以上方输入框为锚点，而不是旧的 top 定位"


def test_mention_list_reopens_with_search_focus_and_forwards_keys():
    text = _read(MENTION_LIST)
    assert "watch(" in text
    assert "pickerRef.value?.focusSearch?.()" in text
    assert "pickerRef.value?.handleKeydown" in text
    assert "defineExpose({ handleKeydown })" in text


def test_mention_panel_closes_on_outside_pointer_down():
    """点面板外部要能关闭；原型即如此，面板放大后尤其不能只能靠 X/Esc。"""
    text = _read(MENTION_LIST)
    assert "ref=\"panelRef\"" in text
    assert "pointerdown" in text
    assert "panelRef.value?.contains(target)" in text
    assert "emit('close')" in text
    assert "document.addEventListener('pointerdown', handleOutsidePointerDown, true)" in text
    assert "document.removeEventListener('pointerdown', handleOutsidePointerDown, true)" in text


def test_mention_panel_keeps_keyboard_control_when_search_loses_focus():
    """点标题、面包屑或目录「进入」按钮后焦点可能丢失；键盘仍需由浮层接管。"""
    text = _read(MENTION_LIST)
    assert "document.addEventListener('keydown', handleDocumentKeydown)" in text
    assert "document.removeEventListener('keydown', handleDocumentKeydown)" in text
    assert "event.defaultPrevented" in text
    assert '@click="handlePanelClick"' in text
    assert "pickerRef.value?.focusSearch?.()" in text


def test_keyboard_keeps_native_behavior_for_tabs_and_buttons():
    """document 级监听不能抢 tab/按钮的原生 Enter，Shift+Tab 要能回到 tab 栏。"""
    mention = _read(MENTION_LIST)
    doc_handler = mention.split(
        "const handleDocumentKeydown = (event: KeyboardEvent) => {", 1
    )[1].split("\n};", 1)[0]
    assert "event.target instanceof Element" in doc_handler
    assert "button, a, input, textarea, select" in doc_handler
    assert 'event.key !== "Escape"' in doc_handler

    picker = _read(PICKER)
    handler = picker.split("const handleKeydown = (e: KeyboardEvent): boolean => {", 1)[
        1
    ].split("\n};", 1)[0]
    assert "if (e.shiftKey) return false;" in handler


def test_picker_marks_rows_as_directory_navigable():
    text = _read(PICKER)
    assert 'type: "local_file" | "local_dir"' in text
    pick_body = text.split("const pickRow = (row: PickerRow) => {", 1)[1].split("\n};", 1)[0]
    assert 'type: "local_dir"' in pick_body, "选定目录必须走既有的 local_dir 附件通道"
    assert "size: 0" in pick_body
    assert 'type: "local_file"' in pick_body
    assert "isMounted(row.path)" in pick_body
    # 行点击是选定；目录行右侧的按钮才是进入
    assert '@click="pickRow(row)"' in text
    assert '@click.stop="enterDirRow(row)"' in text
    assert "进入目录" in text
    assert "aria-label" in text


def test_picker_syncs_keyword_when_parent_keeps_typing_on_mobile():
    """移动端焦点留在 textarea，父组件的 @ 关键字变化必须同步进 picker。"""
    text = _read(PICKER)
    marker = "() => props.initialKeyword"
    assert marker in text
    start = text.index(marker)
    snippet = text[start : start + 260]
    assert "keyword.value = value" in snippet


def test_enter_selects_current_row_and_tab_only_enters_directories():
    text = _read(PICKER)
    handler = text.split("const handleKeydown = (e: KeyboardEvent): boolean => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert 'if (e.key === "Enter") {' in handler
    assert "pickRow(row)" in handler, "Enter 应选定（文件或目录），不负责进入"
    assert 'if (e.key === "Tab") {' in handler
    assert "row?.isDir" in handler, "Tab 只能进入目录，文件上不能误触发选定"
    assert "enterDirRow(row)" in handler
    assert "switch-tab" not in text, "双 Tab 切换已移除，搜索框左右键还给光标"
    assert "canLeaveByArrow" not in text


def test_empty_results_still_swallow_enter_tab_and_ignore_ime_composition():
    text = _read(PICKER)
    handler = text.split("const handleKeydown = (e: KeyboardEvent): boolean => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert "if (e.isComposing || e.keyCode === 229) return false;" in handler
    # Enter/Tab 必须在 rows 为空判断之前消费，否则会漏成发送消息或跳走焦点
    enter_pos = handler.index('if (e.key === "Enter") {')
    tab_pos = handler.index('if (e.key === "Tab") {')
    empty_pos = handler.index("if (!rows.value.length) return false;")
    assert enter_pos < empty_pos and tab_pos < empty_pos
    assert "if (row) pickRow(row);" in handler
    assert "if (row?.isDir) enterDirRow(row);" in handler
    assert handler.count("return true;") >= 2


def test_picker_restores_search_focus_after_mouse_navigation():
    """目录浏览/面包屑按钮可能在重绘后消失，不还焦点会落回 body。"""
    text = _read(PICKER)
    for name in ("enterSpace", "enterSpaceList", "enterDir", "goToCrumb"):
        body = text.split(f"const {name} = ", 1)[1].split("\n};", 1)[0]
        assert "focusSearch();" in body, f"{name} 导航后应把焦点交还搜索框"
        assert "resetListScroll();" in body, f"{name} 切换目录后应把列表滚回顶部"


def test_chat_input_guards_ime_and_consumes_mention_keys_before_child_mounts():
    text = _read(CHAT_INPUT)
    handler = text.split("const handleKeydown = (e: KeyboardEvent) => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert "e.keyCode === 229" in handler, "IME 候选确认不能被当成发送/选定"
    mention_block = handler.split("if (showMentionList.value) {", 1)[1].split(
        "if (showCommandMenu.value) {", 1
    )[0]
    assert "mentionListRef.value?.handleKeydown?.(e)" in mention_block
    assert 'if (e.key === "Enter" || (e.key === "Tab" && !e.shiftKey))' in mention_block
    assert "e.preventDefault();" in mention_block
    assert "handleMentionClose();" in mention_block


def test_directory_enter_button_navigates_not_selects():
    text = _read(PICKER)
    enter_body = text.split("const enterDirRow = (row: PickerRow) => {", 1)[1].split(
        "\n};", 1
    )[0]
    assert "if (!row.isDir) return;" in enter_body
    assert "enterDir(row, { resetBreadcrumbs: isSearching.value })" in enter_body
    assert 'type: "local_dir"' not in enter_body


def test_chat_input_accepts_directory_mention_and_removes_expert_tab_binding():
    text = _read(CHAT_INPUT)
    start = text.index("const handleMentionFileSelect")
    body = text[start : start + 520]
    assert "type: 'local_file' | 'local_dir'" in body
    assert "pushLocalFile(payload)" in body
    assert "mentionInitialTab" not in text
    assert "@ 选择文件或目录" in text
    assert "@ 选择专家或文件" not in text
    mention_binding = text.split("<MentionList", 1)[1].split("/>", 1)[0]
    for removed in (
        ":agents=",
        ":routing-mode=",
        ":expert-agent-id=",
        ":initial-tab=",
        ":expert-locked=",
        "@select=",
        "@select-auto=",
        "@tab-change=",
    ):
        assert removed not in mention_binding, f"@ 菜单不再接专家参数：{removed}"
    assert ':position="mentionPosition"' in mention_binding
    assert ':mounted-file-paths="mountedFilePaths"' in mention_binding
    assert '@select-file="handleMentionFileSelect"' in mention_binding


def test_user_facing_guides_no_longer_teach_at_expert_switch():
    tour = _read(TOUR)
    assert "选择文件或目录" in tour
    assert "临时选专家" not in tour

    help_guide = _read(HELP_GUIDE)
    assert "引用文件与目录" in help_guide
    assert "Tab 进入目录、Enter 选定" in help_guide
    for removed in ("提及专家", "艾特符号", "@运维专家", "@数据分析"):
        assert removed not in help_guide

    banner = _read(TEAM_BANNER)
    assert "在输入框里 @ 他" not in banner
    assert "点击输入框下方的专家入口切换" in banner

    management = _read(AGENT_MANAGEMENT)
    assert "@智能体名称" not in management
    assert "输入框下方的专家入口" in management
