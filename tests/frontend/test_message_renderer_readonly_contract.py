"""只读渲染契约：分享页复用同一渲染内核，但必须摘掉需要登录态的增强。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure
SOURCE = "frontend/src/components/MessageRenderer.vue"


def _source() -> str:
    return (ROOT / SOURCE).read_text(encoding="utf-8")


def test_readonly_prop_exists_and_defaults_to_false():
    source = _source()
    assert "readonly?: boolean" in source
    assert "readonly: false" in source


def test_readonly_short_circuits_login_dependent_processing():
    source = _source()
    # 两处短路：渲染前的 citation 保护、渲染后的路径重映射/下载按钮/角标兜底
    assert source.count("props.readonly") >= 2
    assert "if (props.readonly) {" in source
    assert "return res;" in source


def test_canvas_cards_degrade_in_readonly_mode():
    source = _source()
    assert source.count('v-if="readonly"') >= 2, "两块画布卡片都要降级为源码"
    assert "segment.content" in source


def test_public_share_page_uses_readonly_renderer():
    source = (ROOT / "frontend/src/views/SharedConversation.vue").read_text(encoding="utf-8")
    assert "MessageRenderer" in source
    assert "readonly" in source
    assert "hide-quick-buttons" in source or "hideQuickButtons" in source


def test_readonly_still_remaps_uploads_to_public_static():
    """``/static/uploads`` 是 `app/main.py` 无鉴权挂载的静态目录，公开分享页的图片必须能显示。

    只读分支单独放行这一条转换；`fs/preview` 这种要登录态的重映射与产物下载按钮仍然跳过。
    """
    source = _source()
    assert "remapUploadsToStatic" in source
    # 只读分支仍是「先 remapUploadsToStatic、再包表格」；enablePathOpen 只往中间插路径「打开」按钮
    assert "let readonlyHtml = remapUploadsToStatic(res);" in source
    assert "return wrapResponsiveTables(readonlyHtml);" in source
    # 只读短路必须排在 fs 预览重映射之前，否则访客会拿到 401 的图片地址
    assert source.index("if (props.readonly) {") < source.index("/api/v1/chat/fs/preview")


def test_readonly_still_wraps_tables_for_mobile_responsiveness():
    """只读模式（聊天日志、对话历史、公开分享页）同样必须包裹表格并执行移动端响应式增强。

    否则裸 <table> 会命中 messageMarkdownHost.css 的 min-width: 680px，把手机屏撑出横向滚动条。
    """
    source = _source()
    assert "const wrapResponsiveTables =" in source
    assert "enhanceMarkdownTablesForMobile(table)" in source
    assert "return wrapResponsiveTables(readonlyHtml);" in source
    # 路径「打开」按钮注入必须发生在包表格之前，否则表格内的路径链接会被漏掉
    assert source.index("injectPathOpenLinksOnly(readonlyHtml)") < source.index(
        "return wrapResponsiveTables(readonlyHtml);"
    )
    # 低特异性兜底：未引入 messageMarkdownHost.css 的只读宿主也不溢出且不露出无样式工具条
    assert ":where(.markdown-body) :deep(:where(.markdown-table-scroll))" in source
    assert ":where(.markdown-body) :deep(:where(.markdown-table-toolbar))" in source


