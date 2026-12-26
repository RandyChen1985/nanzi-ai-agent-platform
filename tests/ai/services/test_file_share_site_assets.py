"""文件分享「同目录静态资源」的路径收口。

只测纯函数 `resolve_site_asset_path`：它决定了「分享一个 HTML 会不会顺带把同目录的
`.env` / README / 整个工作区变成公开资源」，是这条链路唯一的安全边界，用真实临时目录覆盖。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services import file_share_service as svc


pytestmark = pytest.mark.no_infrastructure


def _make_site(tmp_path: Path) -> Path:
    root = tmp_path / "ws" / "u1_demo"
    site = root / "demo"
    (site / "css").mkdir(parents=True)
    (site / "js").mkdir()
    (site / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    (site / "about.html").write_text("<html>about</html>", encoding="utf-8")
    (site / "css" / "style.css").write_text("body{}", encoding="utf-8")
    (site / "js" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (site / "data.json").write_text("{}", encoding="utf-8")
    (site / "README.md").write_text("# readme", encoding="utf-8")
    (site / ".env").write_text("SECRET=1", encoding="utf-8")
    (site / ".secret.css").write_text("body{}", encoding="utf-8")
    return site


def test_entry_path_returns_the_shared_file_itself(tmp_path):
    site = _make_site(tmp_path)

    resolved = svc.resolve_site_asset_path(str(site / "index.html"), "")

    assert resolved == str(site / "index.html")


@pytest.mark.parametrize(
    "rel",
    ["css/style.css", "js/app.js", "data.json", "about.html", "./css/style.css"],
)
def test_whitelisted_site_assets_are_served(tmp_path, rel):
    site = _make_site(tmp_path)

    resolved = svc.resolve_site_asset_path(str(site / "index.html"), rel)

    assert os.path.isfile(resolved)
    assert svc.is_static_asset_name(os.path.basename(resolved))


@pytest.mark.parametrize(
    "rel",
    [
        "../other.css",  # 越出入口目录
        "css/../../other.css",
        "/etc/passwd",
        "css/.env",
        ".env",  # 点文件
        ".secret.css",  # 点文件 + 资源扩展名
        "README.md",  # 不在静态资源白名单
        "archive.zip",
        "export.csv",  # 数据/日志类扩展名不走 /site/ 公开
        "notes.txt",
        "config.xml",
        "css",  # 目录不是资源
        "css/\x00.css",  # 控制字符
        ".trash/x.css",
        ".versions/x.css",
    ],
)
def test_escape_and_non_asset_paths_are_rejected(tmp_path, rel):
    site = _make_site(tmp_path)

    with pytest.raises(svc.FileShareSiteError):
        svc.resolve_site_asset_path(str(site / "index.html"), rel)


def test_entry_is_trusted_because_upstream_realpaths_it(tmp_path):
    """入口路径由 `resolve_share_abs_path` realpath 并做归属复核，这里不再重复判目录软链。

    反向说明为什么不能在这一层要求「字面路径 == realpath」：macOS 的 `/var -> /private/var`、
    某些挂载形态会让整条站点预览 404，而目录被换成软链时上游已经把整条分享判为不可用。
    """
    site = _make_site(tmp_path)
    other = tmp_path / "ws" / "u2_other"
    other.mkdir(parents=True)
    (other / "index.html").write_text("<html>other</html>", encoding="utf-8")
    linked = tmp_path / "ws" / "u1_demo" / "linked"
    linked.symlink_to(other, target_is_directory=True)

    # 入口本身（模板可信路径）直接放行……
    assert svc.resolve_site_asset_path(str(linked / "index.html"), "").endswith("index.html")
    # ……但经由入口访问到的**资源**仍然拒绝任何软链（这里指到另一个合法 html 也算）
    (site / "css" / "evil.css").symlink_to(other / "index.html")
    with pytest.raises(svc.FileShareSiteError):
        svc.resolve_site_asset_path(str(site / "index.html"), "css/evil.css")


def test_symlink_inside_directory_cannot_escape(tmp_path):
    site = _make_site(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "stolen.css").write_text("x", encoding="utf-8")
    (site / "css" / "evil.css").symlink_to(outside / "stolen.css")

    with pytest.raises(svc.FileShareSiteError):
        svc.resolve_site_asset_path(str(site / "index.html"), "css/evil.css")




# ---------------------------------------------------------------------------
# 软链：不只是「逃出 root」，目录内的软链一律拒绝
# ---------------------------------------------------------------------------


def test_symlink_cannot_bypass_extension_whitelist(tmp_path):
    """`style.css -> .env`：请求名命中白名单，读到的却是非白名单文件。"""
    site = _make_site(tmp_path)
    (site / "style.css").symlink_to(site / ".env")

    with pytest.raises(svc.FileShareSiteError):
        svc.resolve_site_asset_path(str(site / "index.html"), "style.css")


def test_symlinked_subdirectory_cannot_reach_reserved_dirs(tmp_path):
    """`assets -> .trash`：保留项黑名单只看请求串，软链能把它绕过。"""
    site = _make_site(tmp_path)
    (site / ".trash").mkdir()
    (site / ".trash" / "deleted.css").write_text("body{x:1}", encoding="utf-8")
    (site / "assets").symlink_to(site / ".trash", target_is_directory=True)

    with pytest.raises(svc.FileShareSiteError):
        svc.resolve_site_asset_path(str(site / "index.html"), "assets/deleted.css")


def test_is_within_rejects_root_slash(tmp_path):
    """root 为 `/` 时 rstrip 会得到空串，任何绝对路径都会「命中」——必须拒绝。"""
    assert svc._is_within("/", "/etc/passwd") is False


# ---------------------------------------------------------------------------
# 指纹与冲突分享
# ---------------------------------------------------------------------------


def _row(**overrides):
    base = {
        "share_id": "sid-1",
        "owner_user_id": "1",
        "owner_username": "admin",
        "workspace_key": "u1_demo",
        "rel_path": "demo/index.html",
        "file_name": "index.html",
        "file_ext": ".html",
        "file_size": 24,
        "content_sha256": "deadbeef",
        "mime_type": "text/html",
        "access_mode": "public",
        "watermark_enabled": True,
        "content_mode": "snapshot",
        "viewer_options": None,
        "expires_at": None,
        "status": "active",
        "view_count": 0,
        "download_count": 0,
    }
    base.update(overrides)
    return svc.FileShare(**base)


@pytest.mark.asyncio
async def test_asset_requests_skip_fingerprint_but_entry_verifies(tmp_path, monkeypatch):
    """入口要过快照指纹；同目录资源跳过——否则一次打开会做 N+1 次整文件哈希。"""
    site = _make_site(tmp_path)
    target = site / "index.html"
    async def fake_root(**_kwargs):
        return str(tmp_path / "ws")

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root", fake_root
    )
    hashed: list[str] = []
    monkeypatch.setattr(svc, "compute_sha256", lambda path: hashed.append(path) or "cafebabe")

    row = _row(file_size=target.stat().st_size)

    # 入口：指纹不匹配 → 拒绝（deadbeef 与真实内容不同）
    with pytest.raises(svc.FileShareTargetError):
        await svc._resolve_shared_file_path(db=None, row=row)
    assert hashed == [str(target)]

    # 资源：跳过指纹 → 通过，且没有再哈希
    path, size = await svc._resolve_shared_file_path(
        db=None, row=row, verify_fingerprint=False
    )
    assert path == str(target)
    assert size == target.stat().st_size
    assert hashed == [str(target)]


class _FakeScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _FakeScalars(self._rows)


class _FakeDb:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, _stmt):
        return _FakeResult(self._rows)


@pytest.mark.asyncio
async def test_conflicting_share_blocks_sibling_asset():
    """同目录里另一条「加密 / 已作废」的分享必须拦住：否则 `/site/` 绕过它的密码与有效期。"""
    row = _row()
    secret = _row(share_id="sid-2", rel_path="demo/secret.html", access_mode="secret")
    assert await svc._has_conflicting_share(
        _FakeDb([secret]), row=row, rel_path="demo/secret.html"
    )

    revoked = _row(share_id="sid-3", rel_path="demo/old.html", status="revoked")
    assert await svc._has_conflicting_share(
        _FakeDb([revoked]), row=row, rel_path="demo/old.html"
    )

    # 另一条「公开且可达」的分享不构成冲突（本来就人人可读）
    public = _row(share_id="sid-4", rel_path="demo/about.html")
    assert not await svc._has_conflicting_share(
        _FakeDb([public]), row=row, rel_path="demo/about.html"
    )

    # 没有别的分享
    assert not await svc._has_conflicting_share(
        _FakeDb([]), row=row, rel_path="demo/css/s.css"
    )


def test_is_site_share_eligible_blocks_workspace_root_and_non_html():
    """仅非工作区根目录的 HTML（公开与加密均支持）允许开启整站资源。"""
    assert svc.is_site_share_eligible("demo/index.html", preview_kind="html", access_mode="public")
    assert svc.is_site_share_eligible("a/b/index.html", preview_kind="html", access_mode="public")
    assert svc.is_site_share_eligible("demo/index.html", preview_kind="html", access_mode="secret")
    # 工作区根目录 HTML 与越界 `..` 路径必须拒绝
    assert not svc.is_site_share_eligible("index.html", preview_kind="html", access_mode="public")
    assert not svc.is_site_share_eligible("index.html", preview_kind="html", access_mode="secret")
    assert not svc.is_site_share_eligible("./index.html", preview_kind="html", access_mode="public")
    assert not svc.is_site_share_eligible("/index.html", preview_kind="html", access_mode="public")
    assert not svc.is_site_share_eligible("../index.html", preview_kind="html", access_mode="public")
    assert not svc.is_site_share_eligible("a/../../index.html", preview_kind="html", access_mode="public")
    # 非 HTML 一律拒绝
    assert not svc.is_site_share_eligible("demo/report.pdf", preview_kind="pdf", access_mode="public")


@pytest.mark.asyncio
async def test_backslash_cannot_bypass_conflicting_share_check(tmp_path, monkeypatch):
    """请求 `sub\\secret.html` 必须与数据库里 `demo/sub/secret.html` 命中冲突检查。"""
    site = _make_site(tmp_path)
    (site / "sub").mkdir()
    (site / "sub" / "secret.html").write_text("<html>secret</html>", encoding="utf-8")

    async def fake_root(**_kwargs):
        return str(tmp_path / "ws")

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root", fake_root
    )
    entry_row = _row(content_mode="live")
    secret_row = _row(
        id=2,
        share_id="sid-secret",
        rel_path="demo/sub/secret.html",
        access_mode="secret",
    )
    monkeypatch.setattr(svc, "_authorize", lambda *a, **kw: _async_return(entry_row))

    with pytest.raises(svc.FileShareSiteError):
        await svc.resolve_site_asset(
            _FakeDb([secret_row]),
            share_id="sid-1",
            rel_path="sub\\secret.html",
            token=None,
            viewer_user_id=None,
            count=False,
        )


@pytest.mark.asyncio
async def test_snapshot_site_invalidates_subassets_when_entry_changes_and_caches_hash(
    tmp_path, monkeypatch
):
    """快照入口被改写后子资源通道必须一并失效；入口未变时多资源请求只做一次哈希。"""
    site = _make_site(tmp_path)
    target = site / "index.html"
    orig_hash = svc.compute_sha256(str(target))
    svc._SNAPSHOT_FINGERPRINT_CACHE.clear()

    async def fake_root(**_kwargs):
        return str(tmp_path / "ws")

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root", fake_root
    )
    real_hash = svc.compute_sha256
    hash_calls: list[str] = []

    def counting_hash(path: str) -> str:
        hash_calls.append(path)
        return real_hash(path)

    monkeypatch.setattr(svc, "compute_sha256", counting_hash)
    entry_row = _row(
        file_size=target.stat().st_size,
        content_sha256=orig_hash,
        content_mode="snapshot",
    )
    monkeypatch.setattr(svc, "_authorize", lambda *a, **kw: _async_return(entry_row))

    # 连续访问入口 + 两个子资源：入口未变，命中轻量缓存，仅哈希 1 次
    await svc.resolve_site_asset(
        _FakeDb([]), share_id="sid-1", rel_path="", token=None, viewer_user_id=None
    )
    await svc.resolve_site_asset(
        _FakeDb([]), share_id="sid-1", rel_path="css/style.css", token=None, viewer_user_id=None
    )
    await svc.resolve_site_asset(
        _FakeDb([]), share_id="sid-1", rel_path="js/app.js", token=None, viewer_user_id=None
    )
    assert len(hash_calls) == 1

    # 改写入口文件（破坏快照）：再请求子资源必须立刻失效，不能绕过
    target.write_text("<!doctype html><title>MODIFIED</title>", encoding="utf-8")
    with pytest.raises(svc.FileShareTargetError):
        await svc.resolve_site_asset(
            _FakeDb([]), share_id="sid-1", rel_path="css/style.css", token=None, viewer_user_id=None
        )


async def _async_return(value):
    return value




@pytest.mark.asyncio
async def test_conflicting_directory_share_blocks_descendant_asset():
    """同空间目录分享是祖先路径：它的加密 / 失效也必须拦住院落里的子资源。"""
    row = _row()
    directory = _row(
        share_id="sid-dir", rel_path="demo", share_kind="directory", access_mode="secret"
    )
    assert await svc._has_conflicting_share(
        _FakeDb([directory]), row=row, rel_path="demo/secret.html"
    )

    public_directory = _row(
        share_id="sid-dir-public", rel_path="demo", share_kind="directory"
    )
    assert not await svc._has_conflicting_share(
        _FakeDb([public_directory]), row=row, rel_path="demo/secret.html"
    )
    assert not await svc._has_conflicting_share(
        _FakeDb([directory]), row=row, rel_path="other/secret.html"
    )


@pytest.mark.asyncio
async def test_directory_share_is_not_blocked_by_same_or_ancestor_directory_share():
    """目录分享支持同目录多条链接；更粗粒度的祖先分享不应反杀更窄的目录分享。"""
    current = _row(
        share_id="sid-current-dir",
        rel_path="demo/sub",
        share_kind="directory",
    )
    same_dir = _row(
        share_id="sid-same-dir",
        rel_path="demo/sub",
        share_kind="directory",
        access_mode="secret",
    )
    ancestor = _row(
        share_id="sid-ancestor-dir",
        rel_path="demo",
        share_kind="directory",
        access_mode="secret",
    )

    assert not await svc._has_conflicting_share(
        _FakeDb([same_dir]), row=current, rel_path="demo/sub/a.css"
    )
    assert not await svc._has_conflicting_share(
        _FakeDb([ancestor]), row=current, rel_path="demo/sub/a.css"
    )
