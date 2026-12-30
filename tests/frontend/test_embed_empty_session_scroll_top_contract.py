"""新建空会话（欢迎页）应当停在顶部，而不是滚到底。

`settleInitialScroll` 在骨架撤除后强制贴底，这是为历史会话定位到最新一条服务的。
但空会话展示的是欢迎页，移动端欢迎页比一屏高：强制贴底会把问候语与首页入口推到屏外，
新建会话后只看到最下面的个人资源卡片。空会话必须滚到顶，并跳过贴底补帧链。
清空消息回欢迎页的所有路径（新建会话、/project、批量删除当前会话、空历史落地）都要回顶。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EMBED = ROOT / "frontend/src/views/EmbedChat.vue"
AUTO_SCROLL = ROOT / "frontend/src/composables/embed/useEmbedAutoScroll.ts"


def _embed() -> str:
    return EMBED.read_text(encoding="utf-8")


def _scroll_source() -> str:
    return AUTO_SCROLL.read_text(encoding="utf-8")


def _run_scroll_body() -> str:
    source = _scroll_source()
    start = source.index("const runScrollToBottom")
    return source[start : source.index("const scrollToBottom = (force = false)", start)]


def _empty_branch() -> str:
    body = _run_scroll_body()
    branch_start = body.index("if (options.messages.value.length === 0) {")
    return body[branch_start : body.index("if (force) {", branch_start)]


def test_empty_session_scrolls_to_top_before_force_bottom():
    assert "useEmbedAutoScroll(" in _embed()
    branch = _empty_branch()
    assert "el.scrollTop = 0;" in branch
    # 空会话直接返回，不得继续走到下面的贴底逻辑
    assert "return;" in branch
    assert branch.index("el.scrollTop = 0;") < branch.index("return;")


def test_empty_session_scroll_top_guards_scroll_event_first():
    """滚顶会触发 scroll 事件：保护窗口必须先于赋值设置，且不能当成用户上滚去关跟底。"""
    branch = _empty_branch()
    guard = "programmaticScrollUntil.value = Date.now() + PROGRAMMATIC_SCROLL_GUARD_MS;"
    assert guard in branch
    assert branch.index(guard) < branch.index("el.scrollTop = 0;")
    assert "showNewMessageHint.value = false;" in branch


def test_settle_chain_skips_empty_session_inside_raf():
    """切到空会话时，上一会话残留的 6 帧补底链必须在 rAF 回调内逐帧中断。"""
    source = _scroll_source()
    settle = source[source.index("const settleScrollToBottom"):]
    settle = settle[: settle.index("const runScrollToBottom")]
    raf = settle[settle.index("requestAnimationFrame(() => {"):]
    guard = "if (options.messages.value.length === 0) return;"
    assert guard in raf
    assert raf.index(guard) < raf.index("el.scrollTop = height;")


def test_emptying_messages_triggers_scroll_reset():
    """消息由非空变空时统一回顶，覆盖不经过 initChat/骨架撤除的清空路径。"""
    source = _scroll_source()
    start = source.index("watch(\n    () => options.messages.value.length,")
    body = source[start : start + 800]
    assert "if (length === 0 && previousLength > 0)" in body
    assert "settleInitialScroll();" in body


def test_clearing_paths_reset_scroll_even_when_already_empty():
    """/project 与批量删除当前会话不走 initChat，需自己触发空会话回顶。"""
    source = _embed()
    slash_source = (ROOT / "frontend/src/composables/embed/useEmbedSlashCommands.ts").read_text(encoding="utf-8")
    history_source = (ROOT / "frontend/src/composables/embed/useEmbedHistory.ts").read_text(encoding="utf-8")

    assert "useEmbedSlashCommands(" in source
    project = slash_source.split('case "/project":', 1)[1].split("return true;", 1)[0]
    assert "options.messages.value = [];" in project
    assert "options.settleInitialScroll();" in project

    assert "useEmbedHistory(" in source
    delete_group = history_source.split("const confirmDeleteGroup", 1)[1]
    delete_group = delete_group[: delete_group.index("\n  };")]
    assert "options.messages.value = [];" in delete_group
    assert "options.settleInitialScroll();" in delete_group
