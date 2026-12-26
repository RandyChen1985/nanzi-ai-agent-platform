"""分享「同目录静态资源」端点的路由级回归（ASGI 全栈）。

service 的路径收口由 `tests/ai/services/test_file_share_site_assets.py` 覆盖；
这里验证接线：路由可达（免鉴权）、响应头正确、越界/非资源统一 404。

DB 只用来满足 `get_db_session` 依赖：分享记录与磁盘解析都 monkeypatch 掉，
不往共享开发库里写任何数据。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient


pytestmark = pytest.mark.no_infrastructure


def _site(tmp_path: Path) -> Path:
    site = tmp_path / "ws" / "u1_demo" / "demo"
    (site / "css").mkdir(parents=True)
    (site / "index.html").write_text("<!doctype html><link rel=stylesheet href='./css/s.css'>", encoding="utf-8")
    (site / "css" / "s.css").write_bytes('body{font-family:"微软雅黑"}'.encode("gbk"))
    (site / "app.js").write_text("console.log(1)", encoding="utf-8")
    (site / "README.md").write_text("# readme", encoding="utf-8")
    return site


def _patch_share(monkeypatch, site: Path, view_calls: list | None = None):
    from app.services import file_share_service as svc

    target = site / "index.html"

    async def fake_authorize(_db, *, share_id, token, viewer_user_id):
        return svc.FileShare(
            share_id="sid-1",
            owner_user_id="1",
            owner_username="admin",
            workspace_key="u1_demo",
            rel_path="demo/index.html",
            file_name="index.html",
            file_ext=".html",
            file_size=os.path.getsize(target),
            content_sha256=None,
            mime_type="text/html",
            access_mode="public",
            watermark_enabled=True,
            content_mode="live",
            viewer_options=None,
            expires_at=None,
            status="active",
            view_count=0,
            download_count=0,
        )

    async def fake_resolve(_db, *, row, verify_fingerprint=True, use_fingerprint_cache=False):
        return str(target), os.path.getsize(target)

    async def fake_bump(_db, *, row):
        if view_calls is not None:
            view_calls.append(row.share_id)

    async def fake_no_conflict(_db, *, row, rel_path):
        return False

    monkeypatch.setattr(svc, "_authorize", fake_authorize)
    monkeypatch.setattr(svc, "_resolve_shared_file_path", fake_resolve)
    monkeypatch.setattr(svc, "_bump_view", fake_bump)
    monkeypatch.setattr(svc, "_has_conflicting_share", fake_no_conflict)


async def _client():
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_site_entry_and_assets_are_served_with_correct_headers(tmp_path, monkeypatch):
    site = _site(tmp_path)
    _patch_share(monkeypatch, site)

    async with await _client() as client:
        entry = await client.get("/api/v1/share/file/sid-1/site/")
        css = await client.get("/api/v1/share/file/sid-1/site/css/s.css")
        js = await client.get("/api/v1/share/file/sid-1/site/app.js")

    assert entry.status_code == 200
    assert entry.headers["content-type"].startswith("text/html")
    # 顶层打开也要被沙箱化（iframe 属性管不到直接打开）
    csp = entry.headers["content-security-policy"]
    assert "sandbox" in csp
    assert "allow-same-origin" not in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "frame-ancestors 'self'" in csp
    # 访客能带 CORS 读到资源（同样是不透明源场景）
    assert entry.headers["access-control-allow-origin"] == "null"
    # 分享页与资源同源，XFO 保留 SAMEORIGIN：不能被第三方站点框走（与画布 /serve 的豁免不同）
    assert entry.headers.get("x-frame-options") == "SAMEORIGIN"
    assert entry.headers["cache-control"] == "private, no-cache"

    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    # GBK 存盘的样式不能被硬写成 utf-8
    assert "charset=gb18030" in css.headers["content-type"]

    assert js.status_code == 200
    assert js.headers["content-type"] == "text/javascript"
    # 内容真的从 fd 流出来了（不是空 body / 不是 404 后回填）
    assert js.text == "console.log(1)"
    assert css.content.decode("gb18030").startswith("body{font-family")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rel_path",
    ["..%2fother.css", "%2e%2e/other.css", "README.md", ".env", "css", "%00"],
)
async def test_site_asset_out_of_scope_is_404(tmp_path, monkeypatch, rel_path):
    site = _site(tmp_path)
    _patch_share(monkeypatch, site)

    async with await _client() as client:
        resp = await client.get(f"/api/v1/share/file/sid-1/site/{rel_path}")

    # 统一 404：不通过状态码差异暴露目录结构
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_unknown_share_is_404(tmp_path, monkeypatch):
    from app.services import file_share_service as svc

    async def missing(_db, *, share_id, token, viewer_user_id):
        raise svc.FileShareNotFoundError("gone")

    monkeypatch.setattr(svc, "_authorize", missing)

    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/nope/site/css/s.css")

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_only_entry_request_counts_a_view(tmp_path, monkeypatch):
    """浏览量语义与 /raw 一致：打开页面算一次，资源请求与 HEAD 探测都不算。"""
    site = _site(tmp_path)
    views: list = []
    _patch_share(monkeypatch, site, view_calls=views)

    async with await _client() as client:
        await client.get("/api/v1/share/file/sid-1/site/")
        await client.get("/api/v1/share/file/sid-1/site/css/s.css")
        await client.get("/api/v1/share/file/sid-1/site/app.js")
        await client.head("/api/v1/share/file/sid-1/site/")

    assert views == ["sid-1"]


@pytest.mark.asyncio
async def test_non_html_share_has_no_site_entry(tmp_path, monkeypatch):
    """只有 HTML 分享才有同目录资源；PDF/图片等走 /raw，别给 /site/ 变成下载旁路。"""
    from app.services import file_share_service as svc

    site = _site(tmp_path)
    pdf = site / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    async def fake_authorize(_db, *, share_id, token, viewer_user_id):
        return svc.FileShare(
            share_id="sid-pdf",
            owner_user_id="1",
            owner_username="admin",
            workspace_key="u1_demo",
            rel_path="demo/report.pdf",
            file_name="report.pdf",
            file_ext=".pdf",
            file_size=8,
            content_sha256=None,
            mime_type="application/pdf",
            access_mode="public",
            watermark_enabled=True,
            content_mode="live",
            viewer_options=None,
            expires_at=None,
            status="active",
            view_count=0,
            download_count=0,
        )

    async def fake_resolve(_db, *, row, verify_fingerprint=True, use_fingerprint_cache=False):
        return str(pdf), 8

    monkeypatch.setattr(svc, "_authorize", fake_authorize)
    monkeypatch.setattr(svc, "_resolve_shared_file_path", fake_resolve)

    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/sid-pdf/site/")

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_dot_slash_entry_still_counts_a_view(tmp_path, monkeypatch):
    """`/site/./` 归一后仍是入口页，不能绕过浏览计数。"""
    site = _site(tmp_path)
    views: list = []
    _patch_share(monkeypatch, site, view_calls=views)

    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/sid-1/site/./")

    assert resp.status_code == 200
    assert views == ["sid-1"]


@pytest.mark.asyncio
async def test_workspace_root_html_rejects_site_route(tmp_path, monkeypatch):
    """工作区根目录 HTML 无论公开还是加密均禁止开 `/site/`。"""
    from app.services import file_share_service as svc

    site = _site(tmp_path)
    target = site / "index.html"

    async def fake_authorize(_db, *, share_id, token, viewer_user_id):
        return svc.FileShare(
            share_id="sid-root",
            owner_user_id="1",
            owner_username="admin",
            workspace_key="u1_demo",
            rel_path="index.html",
            file_name="index.html",
            file_ext=".html",
            file_size=os.path.getsize(target),
            content_sha256=None,
            mime_type="text/html",
            access_mode="public",
            watermark_enabled=True,
            content_mode="live",
            viewer_options=None,
            expires_at=None,
            status="active",
            view_count=0,
            download_count=0,
        )

    monkeypatch.setattr(svc, "_authorize", fake_authorize)

    async with await _client() as client:
        r_entry = await client.get("/api/v1/share/file/sid-root/site/")
        r_asset = await client.get("/api/v1/share/file/sid-root/site/app.js")

    assert r_entry.status_code == 404
    assert r_asset.status_code == 404


@pytest.mark.asyncio
async def test_secret_share_supports_path_token_site_route_and_protects_headers(
    tmp_path, monkeypatch
):
    """加密 HTML 分享通过 `/site-t/{token}/` 加载入口与相对静态资源，且响应强制 no-store + no-referrer；错令牌 401。"""
    from app.services import file_share_service as svc

    site = _site(tmp_path)
    target = site / "index.html"

    async def fake_authorize(_db, *, share_id, token, viewer_user_id):
        if token != "valid-tok":
            raise svc.FileShareAccessDeniedError("需要访问密码")
        return svc.FileShare(
            share_id="sid-sec",
            owner_user_id="1",
            owner_username="admin",
            workspace_key="u1_demo",
            rel_path="demo/index.html",
            file_name="index.html",
            file_ext=".html",
            file_size=os.path.getsize(target),
            content_sha256=None,
            mime_type="text/html",
            access_mode="secret",
            watermark_enabled=True,
            content_mode="live",
            viewer_options=None,
            expires_at=None,
            status="active",
            view_count=0,
            download_count=0,
        )

    async def fake_resolve(_db, *, row, verify_fingerprint=True, use_fingerprint_cache=False):
        return str(target), os.path.getsize(target)

    async def fake_no_conflict(_db, *, row, rel_path):
        return False

    async def fake_bump(_db, *, row):
        return None

    monkeypatch.setattr(svc, "_authorize", fake_authorize)
    monkeypatch.setattr(svc, "_resolve_shared_file_path", fake_resolve)
    monkeypatch.setattr(svc, "_has_conflicting_share", fake_no_conflict)
    monkeypatch.setattr(svc, "_bump_view", fake_bump)

    async with await _client() as client:
        ok_entry = await client.get("/api/v1/share/file/sid-sec/site-t/valid-tok/")
        ok_js = await client.get("/api/v1/share/file/sid-sec/site-t/valid-tok/app.js")
        bad_entry = await client.get("/api/v1/share/file/sid-sec/site-t/wrong-tok/")
        no_tok = await client.get("/api/v1/share/file/sid-sec/site/")

    assert ok_entry.status_code == 200
    assert ok_entry.headers["cache-control"] == "private, no-store"
    assert ok_entry.headers["referrer-policy"] == "no-referrer"
    assert ok_js.status_code == 200
    assert ok_js.headers["content-type"] == "text/javascript"
    assert ok_js.headers["cache-control"] == "private, no-store"
    assert ok_js.headers["referrer-policy"] == "no-referrer"
    assert bad_entry.status_code == 401
    assert no_tok.status_code == 401


@pytest.mark.asyncio
async def test_oversized_site_asset_returns_413(tmp_path, monkeypatch):
    from app.services import file_share_service as svc

    site = _site(tmp_path)
    _patch_share(monkeypatch, site)
    monkeypatch.setattr(svc, "MAX_SITE_ASSET_BYTES", 4)

    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/sid-1/site/app.js")

    assert resp.status_code == 413


@pytest.mark.asyncio
async def test_directory_download_endpoint_returns_403_when_download_disabled(monkeypatch):
    """目录下载必须把 FileShareDownloadDisabledError 映射 403，不能落进 410/500。"""
    from app.services import file_share_service as svc

    async def denied(*_args, **_kwargs):
        raise svc.FileShareDownloadDisabledError("分享人未开放下载")

    monkeypatch.setattr(svc, "resolve_directory_download", denied)
    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/sid-1/download-file/report.zip")

    assert resp.status_code == 403
    assert "未开放下载" in resp.text


@pytest.mark.asyncio
async def test_directory_site_sandboxes_and_attaches_active_xml_documents(tmp_path, monkeypatch):
    """目录分享放开扩展名白名单后，.rdf / .xslt 等 +xml 活跃文档必须强制 sandbox CSP + attachment。"""
    from app.services import file_share_service as svc

    site = tmp_path / "site"
    site.mkdir()
    rdf = site / "evil.rdf"
    rdf.write_text("<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'/>", encoding="utf-8")

    async def fake_resolve(_db, *, share_id, rel_path, token, viewer_user_id, count=False):
        return (
            str(rdf),
            {
                "share_id": share_id,
                "share_kind": "directory",
                "file_name": "evil.rdf",
                "file_ext": ".rdf",
                "mime_type": "application/rdf+xml",
                "preview_kind": "download",
                "_is_entry": True,
                "_force_attachment": True,
            },
            str(site),
        )

    monkeypatch.setattr(svc, "resolve_site_asset", fake_resolve)
    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/sid-1/site/evil.rdf")

    assert resp.status_code == 200
    assert resp.headers.get("content-security-policy") == "sandbox; default-src 'none'"
    assert resp.headers.get("content-disposition", "").startswith("attachment;")


@pytest.mark.asyncio
async def test_directory_download_maps_site_path_errors_to_404_without_leaking_detail(monkeypatch):
    """目录下载遇越界 / 软链 / 不存在必须统一 404，不能以 410 + 内部原因泄露目录结构。"""
    from app.services import file_share_service as svc

    async def blocked(*_args, **_kwargs):
        raise svc.FileShareSiteError("资源路径包含软链")

    monkeypatch.setattr(svc, "resolve_directory_download", blocked)
    async with await _client() as client:
        resp = await client.get("/api/v1/share/file/sid-1/download-file/link.txt")

    assert resp.status_code == 404
    assert "软链" not in resp.text


@pytest.mark.asyncio
async def test_directory_list_endpoint_supports_head_without_counting(monkeypatch):
    """HEAD /{share_id}/directory 用于访客页探测令牌，不得计浏览次数。"""
    from app.services import file_share_service as svc

    seen = {}

    async def fake_list(_db, *, share_id, rel_path="", token=None, viewer_user_id=None, count=False):
        seen["count"] = count
        return {"path": rel_path, "entry_path": None, "entries": [], "truncated": False, "total": 0}

    monkeypatch.setattr(svc, "list_directory_share", fake_list)
    async with await _client() as client:
        resp = await client.head("/api/v1/share/file/sid-1/directory")

    assert resp.status_code == 200
    assert seen["count"] is False
