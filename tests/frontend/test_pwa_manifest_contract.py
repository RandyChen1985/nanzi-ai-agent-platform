"""契约：PWA manifest 必须让「站内任意跳转」都留在全屏容器里。

## 现场问题（2026-11-30）

用户从主屏图标进入聊天页是沉浸式的，但点左侧 ☰ 打开任意菜单后，页面就掉出全屏、
冒出 Safari 的地址栏与底部工具栏。

## 成因

iOS 用 **manifest 的 `scope`** 判断当前路径是否仍属于这个 Web App，超出 scope 就用
Safari 打开。项目原本**没有任何 manifest**，只有 `apple-mobile-web-app-capable` meta，
iOS 于是只能用极窄的默认作用域（基本就是起始页本身），任何站内跳转都被判成「站外」。

## 约定

- `scope` 必须是 `"/"` —— 只写起始路径会让 `/dashboard/chat` 之外的页面全部掉出全屏；
- `display` 必须是 `standalone`（或 `fullscreen`），否则不会进全屏容器；
- `start_url` 用相对路径，避免换域名后失效；
- 后端必须以 manifest 类型返回，并且 `no-store`——返回 `text/html` 时 iOS 会整份忽略，
  缓存住旧的 scope 也一样会退回旧行为；
- `apple-mobile-web-app-capable` meta 要和 manifest 同时存在：老 iOS 只认 meta。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "frontend/public/manifest.json"
INDEX = ROOT / "frontend/index.html"
MAIN_PY = ROOT / "app/main.py"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_exists_and_is_valid_json() -> None:
    assert MANIFEST.is_file(), "PWA manifest 丢了，iOS 会退回极窄的默认作用域"
    data = _manifest()
    assert data["name"]
    assert data["icons"], "没有 icons 的 manifest 无法被装到主屏"


def test_scope_covers_every_route() -> None:
    """核心：scope 必须是根路径，否则除起始页外每个路由都会被判成站外。"""
    data = _manifest()
    assert data["scope"] == "/", (
        f"scope 是 {data['scope']!r}：iOS 会把该前缀之外的页面用 Safari 打开"
    )


def test_display_is_standalone_or_fullscreen() -> None:
    assert _manifest()["display"] in {"standalone", "fullscreen", "minimal-ui"}


def test_start_url_is_root_relative() -> None:
    start_url = _manifest()["start_url"]
    assert start_url.startswith("/"), "start_url 用绝对地址换域名即失效"
    assert not start_url.startswith("//")


def test_index_html_links_manifest_and_keeps_legacy_meta() -> None:
    """manifest 与老式 meta 必须并存：新 iOS 认 manifest，老 iOS 只认 meta。"""
    html = INDEX.read_text(encoding="utf-8")
    assert '<link rel="manifest" href="/manifest.json" />' in html
    assert '<meta name="apple-mobile-web-app-capable" content="yes" />' in html


def test_backend_serves_manifest_with_manifest_mime_and_no_store() -> None:
    """返回 text/html 会让 iOS 整份忽略；被缓存住则会继续用旧的 scope 行为。"""
    src = MAIN_PY.read_text(encoding="utf-8")
    assert '@app.get("/manifest.json"' in src
    block = src[src.index('@app.get("/manifest.json"') :]
    block = block[: block.index("@app.get(\"/{full_path:path}\")")]
    assert 'media_type="application/manifest+json"' in block
    assert "no-store" in block
