"""契约：SPA 静态文件兜底不得越出 frontend_dist。

## 漏洞（2026-11-30 review 发现）

``serve_spa`` 原本这样找静态文件：

```python
file_path = os.path.join(frontend_dist, full_path)
if os.path.exists(file_path) and os.path.isfile(file_path):
    return FileResponse(file_path)
```

``full_path`` 来自 ``{full_path:path}``，可以带 ``..``；``join`` 本身不归一化，
``exists`` 却会让文件系统把 ``..`` 解析掉。加上这个路由**没有登录依赖**，
等于对公网开放了未认证的任意文件读取（``/..%2f..%2fetc%2fpasswd``）。

## 现在的约定

``_resolve_dist_file`` 用 ``realpath`` 消掉 ``..`` 与符号链接，再要求结果仍以
``frontend_dist`` 为前缀；越界一律返回 ``None``，落到 SPA fallback 返回首页。
"""

from __future__ import annotations

import os

import pytest

from app import main as app_main

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture()
def dist(tmp_path, monkeypatch):
    """在临时目录里造一个 dist，外加一个 dist 之外的「敏感文件」。"""
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "favicon.png").write_bytes(b"\x89PNG")
    (dist_dir / "assets").mkdir()
    (dist_dir / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("top secret")
    monkeypatch.setattr(app_main, "frontend_dist", str(dist_dir))
    return dist_dir


def test_serves_real_file_inside_dist(dist):
    """正常静态文件要照旧能取到，否则 favicon / manifest 会 404。"""
    resolved = app_main._resolve_dist_file("favicon.png")
    assert resolved == os.path.realpath(dist / "favicon.png")

    nested = app_main._resolve_dist_file("assets/app.js")
    assert nested == os.path.realpath(dist / "assets" / "app.js")


@pytest.mark.parametrize(
    "bad_path",
    [
        "../secret.txt",
        "../../etc/passwd",
        "../../../../../../etc/passwd",
        "assets/../../secret.txt",
        "./../secret.txt",
    ],
)
def test_rejects_path_traversal(dist, bad_path):
    """任何一种 ``..`` 组合都不许穿出 dist。"""
    assert app_main._resolve_dist_file(bad_path) is None


def test_rejects_absolute_path(dist):
    """绝对路径不能顶掉 join 的左半边。"""
    assert app_main._resolve_dist_file("/etc/passwd") is None


def test_rejects_directory_and_missing(dist):
    """目录与不存在的文件都返回 None（目录不能再被 FileResponse 吐出去）。"""
    assert app_main._resolve_dist_file("") is None
    assert app_main._resolve_dist_file(".") is None
    assert app_main._resolve_dist_file("assets") is None
    assert app_main._resolve_dist_file("nope.png") is None


def test_rejects_symlink_pointing_outside(dist):
    """dist 里放一个指向外部的软链，也要被 realpath 拦下来。"""
    link = dist / "evil.txt"
    try:
        link.symlink_to(dist.parent / "secret.txt")
    except (OSError, NotImplementedError):  # pragma: no cover - 平台不支持软链
        pytest.skip("当前平台不支持符号链接")
    assert app_main._resolve_dist_file("evil.txt") is None


def test_sibling_dir_with_same_prefix_is_rejected(tmp_path, monkeypatch):
    """``/app/dist-evil`` 不能因为字符串前缀相同而被放行（所以要带 sep）。"""
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    sibling = tmp_path / "dist-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("nope")
    monkeypatch.setattr(app_main, "frontend_dist", str(dist_dir))

    assert app_main._resolve_dist_file("../dist-evil/secret.txt") is None
