"""画布多文件 HTML（目录级签名托管）的前端契约。

只做源码级契约：真正跑 DOM 需要 vitest + happy-dom，本仓库没有该环境；
后端行为由 `tests/api/v1/test_fs_serve_ticket_unit.py` 覆盖。
"""

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_canvas_panel_data_carries_serve_url():
    assert "serveUrl?: string" in _source("frontend/src/types/canvas.ts")


def test_canvas_renders_serve_url_iframe_without_same_origin():
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "const htmlServeUrl = computed(" in canvas
    assert ':src="serveIframeSrc"' in canvas
    # 回退路径必须还在：AI 直出未落盘的 HTML 没有 serveUrl，只能走 srcdoc
    assert ':srcdoc="resolvedContent"' in canvas

    anchor = canvas.index(':src="serveIframeSrc"')
    serve_iframe = canvas[anchor : anchor + 400]
    assert 'sandbox="allow-scripts allow-forms allow-modals allow-popups"' in serve_iframe
    # 有 allow-same-origin 等于没有沙箱：页面能读父页面、带 Cookie 打接口
    assert "allow-same-origin" not in serve_iframe


def test_canvas_marks_directory_preview_with_badge():
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    badge_anchor = canvas.index("目录预览：iframe 按入口页所在目录解析")
    badge = canvas[badge_anchor - 700 : badge_anchor + 400]
    assert 'v-if="htmlServeUrl"' in badge


def test_preview_utils_expose_html_ticket_helper():
    utils = _source("frontend/src/utils/workspaceFilePreview.ts")

    assert "export function isWorkspaceHtmlPreview" in utils
    assert "export async function requestWorkspaceServeTicket" in utils
    # 票据是 POST（签发要鉴权，不能做成可缓存的 GET）
    assert "axios.post('/api/v1/chat/fs/serve-ticket'" in utils

    ticket_fn = utils.split("export async function requestWorkspaceServeTicket")[1]
    # 失败回退成 null 而不是抛错：多文件渲染是增强能力，不能阻断单文件预览
    assert "return null" in ticket_fn
    assert "console.warn(" in ticket_fn


def test_workspace_drawer_preview_requests_ticket_for_html():
    utils = _source("frontend/src/utils/workspaceFilePreview.ts")
    open_fn = utils.split("export async function openWorkspaceFileInCanvas")[1].split(
        "export async function downloadWorkspaceFile"
    )[0]

    assert "isWorkspaceHtmlPreview(name)" in open_fn
    assert "requestWorkspaceServeTicket({" in open_fn
    assert "serveUrl: serveTicket.entryUrl" in open_fn


def test_canvas_composable_requests_ticket_in_html_branch():
    composable = _source("frontend/src/composables/chat/useWorkspaceCanvas.ts")

    assert "isWorkspaceHtmlPreview(filename)" in composable
    assert "requestWorkspaceServeTicket({" in composable
    assert "serveUrl: serveTicket.entryUrl" in composable

    # 换票在文本解码之后、写入 canvasData 之前，并且仍要过一次 previewSeq 过期判定
    # （换票是第二个 await，慢响应不能覆盖用户后来打开的文件）
    text_branch = composable.split("const serveTicket = isWorkspaceHtmlPreview")[1]
    before_assign = text_branch.split("nextData = {")[0]
    assert "if (seq !== previewSeq) return;" in before_assign


def test_html_ticket_is_only_requested_for_workspace_html():
    """`.md` / `.csv` / 图片等不该多发一次换票请求。"""
    utils = _source("frontend/src/utils/workspaceFilePreview.ts")
    helper = utils.split("export function isWorkspaceHtmlPreview")[1].split("}")[0]

    assert "'.html'" in helper and "'.htm'" in helper


def test_canvas_reloads_directory_preview_after_save():
    """保存后磁盘内容变了，签名地址没变：必须重建 iframe，否则预览停在保存前那一份。"""
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "const serveReloadToken = ref(0)" in canvas
    assert ":key=\"serveReloadToken\"" in canvas
    assert ':src="serveIframeSrc"' in canvas
    # 缓存旁路 + 重建 iframe 必须发生在保存成功之后
    save_block = canvas.split("const saveWorkspaceFile = async")[1].split("const handleMoreMenuOutside")[0]
    assert "serveReloadToken.value += 1" in save_block


def test_workspace_page_drops_stale_serve_url_after_rename():
    """重命名/移动后签名地址会 404，必须丢掉退回 srcdoc，而不是留一个坏 iframe。"""
    manage = _source("frontend/src/views/WorkspaceManage.vue")

    sync_block = manage.split("const syncCanvasOnPathAffected")[1].split("const handleCanvasSaved")[0]
    assert "serveUrl: undefined" in sync_block


def test_renewal_resumes_when_canvas_becomes_visible_again():
    """隐藏画布时只停表、不清上下文；重新显示要能把续签续上。

    否则「折叠/展开画布」会精确复现「停留超过 10 分钟后 iframe 内全是 403、且没有恢复入口」。
    """
    composable = _source("frontend/src/composables/chat/useWorkspaceCanvas.ts")

    assert "const resumeServeRenewal = () =>" in composable
    assert "let serveRenewalContext" in composable

    watcher = composable.split("watch(canvasVisible")[1].split("onUnmounted")[0]
    visible_branch = watcher.split("if (visible) {")[1].split("}")[0]
    assert "resumeServeRenewal()" in visible_branch
    # 隐藏时不能连上下文一起清，否则重新显示无票可续
    assert "clearServeRenewalTimer()" in watcher
    assert "clearServeRenewal();" not in watcher
