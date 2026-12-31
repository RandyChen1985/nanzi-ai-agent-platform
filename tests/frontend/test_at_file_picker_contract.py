"""Contract: @ 浮层的文件/目录选择器（搜索、加载、焦点与挂载通道）。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PICKER = ROOT / "frontend" / "src" / "components" / "embed" / "WorkspaceFilePicker.vue"
MENTION_LIST = ROOT / "frontend" / "src" / "components" / "agent" / "MentionList.vue"
CHAT_INPUT = ROOT / "frontend" / "src" / "components" / "embed" / "ChatInput.vue"
EMBED_CHAT = ROOT / "frontend" / "src" / "views" / "EmbedChat.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_picker_hits_three_fs_endpoints_with_bounded_search():
    text = _read(PICKER)
    assert "/api/v1/chat/fs/list" in text
    assert "/api/v1/chat/fs/search" in text
    assert "/api/v1/chat/fs/recent-files" in text
    assert "max_results" in text, "搜索结果必须有上限，避免一次灌进几百行"
    assert "params" in text


def test_picker_debounces_search_and_drops_stale_responses():
    text = _read(PICKER)
    assert "setTimeout" in text and "clearTimeout" in text, "搜索必须防抖"
    assert "searchSeq" in text, "用自增序号丢弃过期响应"
    assert "seq !== searchSeq" in text


def test_picker_exposes_keyboard_handler():
    text = _read(PICKER)
    assert "handleKeydown" in text
    assert "defineExpose({ handleKeydown, focusSearch })" in text
    for key in ("ArrowUp", "ArrowDown", "Enter", "Escape"):
        assert key in text


def test_picker_marks_mounted_rows_and_blocks_click():
    text = _read(PICKER)
    assert "mountedPaths" in text
    assert "已挂载" in text
    assert "isMounted" in text


def test_mention_list_hosts_only_the_file_picker():
    text = _read(MENTION_LIST)
    assert "WorkspaceFilePicker" in text
    assert "select-file" in text
    assert "open-workspace" in text
    assert "activeTab" not in text
    assert "expertLocked" not in text


def test_chat_input_mention_detection_guards_ime():
    text = _read(CHAT_INPUT)
    assert "!isComposing.value" in text, "@ 检测必须避开输入法组合态"
    assert "atMatch && !props.lockExpertAgent" not in text
    assert "isStartOfWord && props.allowedAgents.length > 0" not in text


def test_chat_input_exposes_push_local_file():
    text = _read(CHAT_INPUT)
    assert "pushLocalFile" in text
    assert "local_file" in text and "local_dir" in text
    assert "mountedFilePaths" in text


def test_chat_input_mention_key_consumption_prevents_default():
    """键盘焦点还在 textarea 时（尤其移动端），被 @ 选择器消费的 Tab/Enter 不能漏成输入行为。"""
    text = _read(CHAT_INPUT)
    start = text.index("if (showMentionList.value) {")
    snippet = text[start : start + 900]
    assert "mentionListRef.value?.handleKeydown?.(e)" in snippet
    assert "e.preventDefault();" in snippet


def test_chat_input_returns_focus_after_closing_mention_list():
    text = _read(CHAT_INPUT)
    assert "handleMentionClose" in text
    assert "inputRef.value?.focus()" in text


def test_embed_chat_reuses_push_local_file_for_drawer_selection():
    text = _read(EMBED_CHAT)
    start = text.index("const handleSelectLocalFs")
    body = text[start:start + 320]
    assert "pushLocalFile" in body, "抽屉选中必须走同一个入列方法，避免两份去重逻辑"
    assert "uploadedFiles.push" not in body


def test_input_placeholder_mentions_files_and_directories_for_at_trigger():
    text = _read(CHAT_INPUT)
    assert "@ 选择文件或目录" in text, "占位文案要说明 @ 用于选择文件或目录"
    assert "@ 选择专家或文件" not in text, "@ 不再承担切专家入口"
    assert "@ 选择智能体专家" not in text, "旧文案只说切专家，已过期"
