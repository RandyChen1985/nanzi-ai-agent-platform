"""文件分享页的「同目录静态资源」契约。

分享的 HTML 之前只走 `/raw`（单文件字节），`./css/style.css` 会被解析到
`/{share_id}/css/style.css` → 404，访客看到一份裸 HTML。这条链路改为目录形状的
`/site/` 入口，后端只放行「入口文件所在目录 + 静态资源白名单」。
"""

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_api_exposes_site_entry_url():
    api = _source("frontend/src/api/fileShare.ts")

    assert "export function sharedFileSiteUrl" in api
    site_fn = api.split("export function sharedFileSiteUrl")[1]
    # 必须是目录形状，否则相对引用无从解析；带令牌走路径段 /site-t/{token}/
    assert "/site/" in site_fn
    assert "/site-t/" in site_fn


def test_shared_page_uses_site_entry_for_html():
    page = _source("frontend/src/views/SharedFile.vue")

    assert "sharedFileSiteUrl" in page
    assert "const effectiveSiteToken = computed(" in page
    assert "const usesSitePreview = computed(" in page
    # 只有 html 才有同目录资源语义；根目录 HTML 由后端下发 site_preview_enabled=false 回退 /raw
    uses_block = page.split("const usesSitePreview")[1]
    assert "kind.value !== 'html'" in uses_block
    assert "site_preview_enabled === false" in uses_block
    assert "access_mode === 'secret'" in uses_block
    assert "effectiveSiteToken.value" in uses_block
    assert "sharedFileRawUrl(" in page


def test_backend_serves_site_assets_from_public_router():
    endpoint = _source("app/api/v1/endpoints/file_share.py")

    # 免鉴权：访客没有平台身份，令牌/密码由 service 的 _authorize 统一校验
    assert '@public_router.api_route(\n    "/{share_id}/site/{rel_path:path}"' in endpoint
    assert '@public_router.api_route(\n    "/{share_id}/site-t/{path_token}/{rel_path:path}"' in endpoint
    assert "share_service.resolve_site_asset(" in endpoint
    # 越界/软链/非静态资源统一 404，不给状态码差异
    assert "except share_service.FileShareTargetError" in endpoint


def test_service_gates_site_assets_to_html_shares():
    service = _source("app/services/file_share_service.py")

    site_fn = service.split("async def resolve_site_asset(")[1].split("async def read_share_text")[0]
    assert 'meta.get("preview_kind") != "html"' in site_fn
    # 浏览量语义与 /raw 对齐：只有入口计一次（`count=True`），资源请求不计
    assert "if count:" in site_fn
    assert site_fn.count("_bump_view") == 1


def test_site_asset_path_rejects_any_symlink_and_non_assets():
    service = _source("app/services/file_share_service.py")

    path_fn = service.split("def resolve_site_asset_path(")[1].split("async def _resolve_shared_file_path")[0]
    # 资源路径上任何软链都拒绝（不只是逃出 root 的）：`x.css -> .env` 会绕过扩展名白名单
    assert "if real_file != candidate:" in path_fn
    # 白名单：非静态资源（README / .env / 压缩包）一律不服务
    assert "is_static_asset_name(" in path_fn
    # 保留项按真实相对路径再判一次
    assert "is_blocked_asset_path(" in path_fn


def test_share_dialog_discloses_directory_assets_for_html():
    """分享 HTML 时按是否位于工作区根目录分两态披露，防止误以为根目录也会公开整站。"""
    dialog = _source("frontend/src/components/ShareFileDialog.vue")

    assert "const isHtmlFile = computed(" in dialog
    assert "const isWorkspaceRootFile = computed(" in dialog
    assert "同目录（含子目录）下的 css / js / json / 图片 / 其它 html 等静态资源也会对访客公开" in dialog
    assert "当前 HTML 位于工作区根目录，出于安全限制仅支持单文件预览" in dialog
