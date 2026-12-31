"""文件分享的纯函数契约：路径归一、工作区拆分、内容指纹、越界拒绝。

这些函数是整套「不复制文件也能安全分享」的地基，任何一条退化都会直接变成越权读文件，
因此全部按单元测试覆盖，不依赖数据库与磁盘上的真实工作区。
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.services import conversation_share_service as conv_share
from app.services import file_share_service as svc

pytestmark = pytest.mark.no_infrastructure


# ---------------------------------------------------------------------------
# 路径归一：拒绝一切可能跑出用户目录的写法
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("docs/报表.xlsx", "docs/报表.xlsx"),
        ("./docs//报表.xlsx", "docs/报表.xlsx"),
        ("docs\\报表.xlsx", "docs/报表.xlsx"),
        ("docs/./sub/报表.xlsx", "docs/sub/报表.xlsx"),
    ],
)
def test_normalize_rel_path_accepts_clean_relative(raw, expected):
    assert svc.normalize_rel_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "/etc/passwd",
        "../secret.txt",
        "docs/../../secret.txt",
        "docs/C:/windows/x.txt",
    ],
)
def test_normalize_rel_path_rejects_escape(raw):
    with pytest.raises(svc.FileShareTargetError):
        svc.normalize_rel_path(raw)


def test_split_workspace_path_requires_user_directory():
    assert svc.split_workspace_path("admin__1/docs/x.xlsx") == ("admin__1", "docs/x.xlsx")
    # 只有用户目录、没有文件 → 拒绝（分享的最小单位是文件）
    with pytest.raises(svc.FileShareTargetError):
        svc.split_workspace_path("admin__1")


# ---------------------------------------------------------------------------
# 越界复核：分享记录可信，但磁盘上的目录可能被换成符号链接
# ---------------------------------------------------------------------------


def test_resolve_share_abs_path_blocks_symlink_escape(tmp_path: Path):
    root = tmp_path / "ws"
    user_root = root / "admin__1"
    user_root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")

    # 在用户目录里放一个指向外部的链接：仅靠字符串前缀校验是拦不住的
    link = user_root / "escape.txt"
    link.symlink_to(secret)

    resolved = svc.resolve_share_abs_path(
        workspace_root=str(root),
        workspace_key="admin__1",
        rel_path="escape.txt",
    )
    assert resolved is None, "符号链接指向用户目录之外必须被拒绝"


def test_resolve_share_abs_path_allows_normal_file(tmp_path: Path):
    root = tmp_path / "ws"
    (root / "admin__1" / "docs").mkdir(parents=True)
    target = root / "admin__1" / "docs" / "ok.txt"
    target.write_text("hello", encoding="utf-8")

    resolved = svc.resolve_share_abs_path(
        workspace_root=str(root),
        workspace_key="admin__1",
        rel_path="docs/ok.txt",
    )
    assert resolved == str(target.resolve())


# ---------------------------------------------------------------------------
# 内容指纹：这就是「冻结」的全部依据
# ---------------------------------------------------------------------------


def test_compute_sha256_changes_when_content_changes(tmp_path: Path):
    target = tmp_path / "a.txt"
    target.write_text("v1", encoding="utf-8")
    first = svc.compute_sha256(str(target))
    target.write_text("v2", encoding="utf-8")
    second = svc.compute_sha256(str(target))
    assert first != second
    assert len(first) == 64


def test_compute_sha256_is_stable_for_same_content(tmp_path: Path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("same", encoding="utf-8")
    b.write_text("same", encoding="utf-8")
    assert svc.compute_sha256(str(a)) == svc.compute_sha256(str(b))


# ---------------------------------------------------------------------------
# 媒体类型与分享 ID
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, expect_prefix",
    [
        ("报表.xlsx", "application/vnd.openxmlformats"),
        ("report.pdf", "application/pdf"),
        ("note.md", "text/plain"),
        ("unknown.zzz", "application/octet-stream"),
    ],
)
def test_guess_mime_type(name, expect_prefix):
    assert svc.guess_mime_type(name, Path(name).suffix.lower()).startswith(expect_prefix)


def test_generate_share_id_is_unique_and_url_safe():
    ids = {svc.generate_share_id() for _ in range(50)}
    assert len(ids) == 50
    for value in ids:
        assert all(ch.isalnum() or ch in "-_" for ch in value)


# ---------------------------------------------------------------------------
# 呈现方式分流：后端说了算，前端不复述
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "file_ext, mime, expected",
    [
        (".html", "text/html", "html"),
        (".htm", "", "html"),
        ("", "text/html; charset=utf-8", "html"),
        (".svg", "image/svg+xml", "svg"),
        (".png", "image/png", "image"),
        (".jpeg", "", "image"),
        (".pdf", "application/pdf", "pdf"),
        (".md", "text/plain; charset=utf-8", "text"),
        (".csv", "text/csv", "text"),
        (".py", "", "text"),
        (".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "download"),
        (".zip", "application/zip", "download"),
        (".docx", "", "download"),
    ],
)
def test_classify_preview_kind(file_ext, mime, expected):
    assert svc.classify_preview_kind(file_ext, mime) == expected


def test_svg_is_not_treated_as_text():
    """svg 能内嵌脚本：必须走图片通道（<img> 不执行脚本），不能当文本渲染。"""
    assert svc.classify_preview_kind(".svg", "image/svg+xml") == "svg"
    assert ".svg" not in svc.TEXT_EXTENSIONS


def test_html_sandbox_csp_never_allows_same_origin():
    """HTML 分享的全部安全性都系在这条上。

    ``allow-scripts`` 与 ``allow-same-origin`` 同时出现等于没有沙箱——文档会拿到应用同源，
    里面的脚本能读浏览者的登录凭证。这条断言就是防它被「顺手加上」。
    """
    csp = svc.HTML_SANDBOX_CSP
    assert "sandbox" in csp
    assert "allow-scripts" in csp
    assert "allow-same-origin" not in csp


def test_svg_sandbox_csp_forbids_scripts():
    assert "sandbox" in svc.SVG_SANDBOX_CSP
    assert "allow-scripts" not in svc.SVG_SANDBOX_CSP


def test_preview_text_has_size_cap():
    """几十 MB 的日志塞进 DOM 只会把访客浏览器卡死，必须有上限。"""
    assert 0 < svc.MAX_PREVIEW_TEXT_BYTES <= 8 * 1024 * 1024


# ---------------------------------------------------------------------------
# 预览响应头：inline + nosniff，html/svg 额外带 CSP sandbox
# ---------------------------------------------------------------------------


def test_preview_headers_mark_html_as_sandboxed_inline():
    from app.api.v1.endpoints.file_share import _preview_headers

    headers = _preview_headers({"preview_kind": "html", "file_name": "报告.html"})
    assert headers["Content-Disposition"].startswith("inline")
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Content-Security-Policy"] == svc.HTML_SANDBOX_CSP
    # 中文文件名走 RFC 5987，否则浏览器拿到乱码或直接失败
    assert "filename*=UTF-8''" in headers["Content-Disposition"]
    assert "%E6%8A%A5%E5%91%8A" in headers["Content-Disposition"]


def test_preview_headers_for_svg_use_scriptless_csp():
    from app.api.v1.endpoints.file_share import _preview_headers

    headers = _preview_headers({"preview_kind": "svg", "file_name": "图.svg"})
    assert headers["Content-Security-Policy"] == svc.SVG_SANDBOX_CSP
    assert "allow-scripts" not in headers["Content-Security-Policy"]


def test_preview_headers_for_plain_images_carry_no_csp():
    """图片/PDF 本身不能执行同源脚本，加 sandbox 反而可能影响浏览器内置 PDF 阅读器。"""
    from app.api.v1.endpoints.file_share import _preview_headers

    for kind in ("image", "pdf"):
        headers = _preview_headers({"preview_kind": kind, "file_name": "x"})
        assert "Content-Security-Policy" not in headers
        assert headers["X-Content-Type-Options"] == "nosniff"


def test_preview_headers_force_attachment_for_unrenderable_kinds():
    """`.xhtml` / `.xml` 这类被判成 `download` / `text` 的字节必须走 attachment。

    `/raw` **不看** `preview_kind` 就把原始字节连同 `Content-Disposition: inline`
    吐出去。`.xhtml` 的扩展名不在文本清单里，被判成 `download`，因而历史上拿不到
    CSP；访客（包括管理员）直接打开这个免鉴权地址，脚本就运行在**平台源**下，
    属于存储型 XSS。现在这些类型一律 attachment（浏览器只会下载，不会渲染执行），
    同时补一道 `sandbox` CSP，防止中间层把 disposition 摘掉。
    """
    from app.api.v1.endpoints.file_share import _preview_headers

    for kind in ("download", "text"):
        headers = _preview_headers({"preview_kind": kind, "file_name": "poc.xhtml"})
        assert headers["Content-Disposition"].startswith("attachment")
        assert headers["Content-Security-Policy"] == "sandbox; default-src 'none'"


def test_xhtml_is_classified_as_download_not_text():
    """`.xhtml` 绝不能被当成可直接渲染的文本/HTML。"""
    assert svc.classify_preview_kind(".xhtml", "application/xhtml+xml") == "download"
    assert svc.classify_preview_kind(".xht", "application/xhtml+xml") == "download"



def test_content_disposition_strips_ascii_control_characters():
    """文件名若含 CR/LF/NUL 等控制字符必须被替换，避免响应头注入或 ASGI 校验 500。"""
    from app.api.v1.endpoints.file_share import _content_disposition, _inline_disposition

    for fn in (_content_disposition, _inline_disposition):
        value = fn("bad\r\n\x00name.txt")
        assert "\r" not in value
        assert "\n" not in value
        assert "\x00" not in value
        assert 'filename="bad___name.txt"' in value


# ---------------------------------------------------------------------------
# 归属校验：workspace_root 是所有用户的共同父目录，「在 root 之内」≠「是本人的」
# ---------------------------------------------------------------------------


def test_owner_guard_accepts_own_key():
    svc.assert_share_path_belongs_to_owner("admin__1", "admin__1")


@pytest.mark.parametrize("other", ["other__2", "admin__10", "admin__1x", "admin", ""])
def test_owner_guard_rejects_any_other_key(other):
    """严格相等：``admin__1`` 与 ``admin__10`` / ``admin__1x`` 是不同用户，前缀比较会放过它们。"""
    with pytest.raises(svc.FileShareTargetError):
        svc.assert_share_path_belongs_to_owner(other, "admin__1")


def test_owner_guard_requires_known_owner():
    with pytest.raises(svc.FileShareTargetError, match="无法确定分享人"):
        svc.assert_share_path_belongs_to_owner("admin__1", "")


# ---------------------------------------------------------------------------
# create_share 整条路径：确认上面那道闸真的接进了流程，而不是只存在于函数里
# ---------------------------------------------------------------------------


def _fake_root(monkeypatch, root: Path) -> None:
    """把 ``resolve_workspace_root`` 指到临时目录——create_share 内部是延迟 import，
    所以必须打在 workspace 模块上。"""
    import app.services.ai.runtime.agentscope.workspace as ws_mod

    async def fake_resolve(ensure_exists: bool = True) -> str:  # noqa: ARG001
        return str(root)

    monkeypatch.setattr(ws_mod, "resolve_workspace_root", fake_resolve)


def _fake_db():
    """add 是同步的，commit / refresh / execute 才是 await 的。

    ``execute`` 一并给成 AsyncMock：``_bump_view`` / 下载计数走的是 ``db.execute``，
    少了它，任何经过预览或下载计数的用例都会在 ``await MagicMock`` 上炸掉。
    """
    from unittest.mock import AsyncMock, MagicMock

    db = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    empty_result = MagicMock()
    empty_result.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(return_value=empty_result)
    return db


def _owner_key() -> str:
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_user_key

    return resolve_workspace_user_key(user_id=1, user_name="admin")


async def test_create_share_rejects_other_users_file_absolute(tmp_path: Path, monkeypatch):
    """绝对路径形态：root 内、但属于别人 —— 必须拒。"""
    root = tmp_path / "ws"
    (root / "other__2" / "docs").mkdir(parents=True)
    victim = root / "other__2" / "docs" / "secret.md"
    victim.write_text("别人的文件", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    with pytest.raises(svc.FileShareTargetError, match="只能分享本人"):
        await svc.create_share(
            db,
            user_info={"user_id": 1, "username": "admin"},
            raw_path=str(victim),
        )
    db.add.assert_not_called()  # 拒绝时不能留下任何分享行


async def test_create_share_rejects_other_users_file_relative(tmp_path: Path, monkeypatch):
    """相对路径形态：首段目录存在就不会被补成本人目录名，同样要拒。"""
    root = tmp_path / "ws"
    (root / "other__2" / "docs").mkdir(parents=True)
    (root / "other__2" / "docs" / "secret.md").write_text("x", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    with pytest.raises(svc.FileShareTargetError, match="只能分享本人"):
        await svc.create_share(
            db,
            user_info={"user_id": 1, "username": "admin"},
            raw_path="other__2/docs/secret.md",
        )


async def test_create_share_still_accepts_own_file(tmp_path: Path, monkeypatch):
    """回归保护：本人的文件照常能分享，别把闸做成一刀切。"""
    root = tmp_path / "ws"
    owner = _owner_key()
    (root / owner / "docs").mkdir(parents=True)
    mine = root / owner / "docs" / "mine.md"
    mine.write_text("我的文件", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    row = await svc.create_share(
        db,
        user_info={"user_id": 1, "username": "admin"},
        raw_path=str(mine),
    )
    assert row.workspace_key == owner
    assert row.rel_path == "docs/mine.md"
    db.add.assert_called_once()


async def test_create_share_still_accepts_relative_path_of_own(tmp_path: Path, monkeypatch):
    """``docs/mine.md`` 这种「只给相对用户目录」的写法仍要能补成本人目录。"""
    root = tmp_path / "ws"
    owner = _owner_key()
    (root / owner / "docs").mkdir(parents=True)
    (root / owner / "docs" / "mine.md").write_text("x", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    row = await svc.create_share(
        db,
        user_info={"user_id": 1, "username": "admin"},
        raw_path="docs/mine.md",
    )
    assert row.workspace_key == owner


async def test_create_share_still_rejects_public_dir_outside_workspace(tmp_path: Path, monkeypatch):
    """公共目录仍在 root 之外，报的是原来的「文件不在工作区目录内」，不是归属错误。"""
    root = tmp_path / "ws"
    root.mkdir()
    outside = tmp_path / "branding"
    outside.mkdir()
    public = outside / "logo.png"
    public.write_text("img", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    with pytest.raises(svc.FileShareTargetError, match="不在工作区目录内"):
        await svc.create_share(
            db,
            user_info={"user_id": 1, "username": "admin"},
            raw_path=str(public),
        )


# ---------------------------------------------------------------------------
# 产物形态：生成的图片/导出件落在 <user_key>/generated/，前端只有 download_url
# ---------------------------------------------------------------------------


def _fake_db_with_artifact(storage_path):
    """让 ``db.execute(...).scalar_one_or_none()`` 返回产物路径（None 表示查不到）。"""
    from unittest.mock import AsyncMock, MagicMock

    db = _fake_db()
    result = MagicMock()
    result.scalar_one_or_none = lambda: storage_path
    db.execute = AsyncMock(return_value=result)
    return db


async def test_create_share_accepts_artifact_of_self(tmp_path: Path, monkeypatch):
    """图片生成后就在 generated/ 里，凭 artifact_id 应当能直接分享——这正是
    「分享文件」置灰「需先保存」的误报来源。"""
    root = tmp_path / "ws"
    owner = _owner_key()
    gen = root / owner / "generated"
    gen.mkdir(parents=True)
    img = gen / "26399a7a80ed41e58b2431a2ca949a34_generated-image.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    _fake_root(monkeypatch, root)
    db = _fake_db_with_artifact(str(img))

    row = await svc.create_share(
        db,
        user_info={"user_id": 1, "username": "admin"},
        artifact_id="26399a7a80ed41e58b2431a2ca949a34",
    )
    assert row.workspace_key == owner
    assert row.rel_path == "generated/26399a7a80ed41e58b2431a2ca949a34_generated-image.png"
    assert row.file_size == len(b"\x89PNG\r\n\x1a\n" + b"0" * 64)


async def test_create_share_rejects_unknown_artifact(tmp_path: Path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    _fake_root(monkeypatch, root)
    db = _fake_db_with_artifact(None)

    with pytest.raises(svc.FileShareTargetError, match="产物不存在或不属于当前用户"):
        await svc.create_share(
            db,
            user_info={"user_id": 1, "username": "admin"},
            artifact_id="a" * 32,
        )
    db.add.assert_not_called()


async def test_artifact_pointing_into_other_workspace_is_still_blocked(tmp_path: Path, monkeypatch):
    """DB 里的 storage_path 万一指向别人的目录（脏数据 / 迁移残留），归属闸要兜住，
    不能因为「是产物」就跳过校验。"""
    root = tmp_path / "ws"
    (root / "other__2" / "generated").mkdir(parents=True)
    foreign = root / "other__2" / "generated" / "x.png"
    foreign.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
    _fake_root(monkeypatch, root)
    db = _fake_db_with_artifact(str(foreign))

    with pytest.raises(svc.FileShareTargetError, match="只能分享本人"):
        await svc.create_share(
            db,
            user_info={"user_id": 1, "username": "admin"},
            artifact_id="b" * 32,
        )


async def test_create_share_without_path_or_artifact_is_rejected(tmp_path: Path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    _fake_root(monkeypatch, root)

    with pytest.raises(svc.FileShareTargetError, match="路径为空"):
        await svc.create_share(db=_fake_db(), user_info={"user_id": 1, "username": "admin"})


async def test_create_share_accepts_root_level_relative_file(tmp_path: Path, monkeypatch):
    """用户工作区根目录下的文件按相对路径传（如 report.pdf，不含斜杠）也应能正常分享。"""
    root = tmp_path / "ws"
    owner = _owner_key()
    (root / owner).mkdir(parents=True)
    target = root / owner / "report.pdf"
    target.write_bytes(b"%PDF-1.4\nhello")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    row = await svc.create_share(
        db,
        user_info={"user_id": 1, "username": "admin"},
        raw_path="report.pdf",
    )
    assert row.workspace_key == owner
    assert row.rel_path == "report.pdf"


def test_file_share_public_routes_support_head_for_probes():
    """落地页下载前与缓存 token 复核都发 HEAD 探测：/raw 与 /download 必须同时注册 GET 与 HEAD。"""
    from app.api.v1.endpoints.file_share import public_router

    methods_by_path = {route.path: set(route.methods or ()) for route in public_router.routes}
    assert {"GET", "HEAD"}.issubset(methods_by_path["/{share_id}/raw"])
    assert {"GET", "HEAD"}.issubset(methods_by_path["/{share_id}/download"])


def test_file_share_portal_serialize_includes_view_count():
    """「我分享的文件链接」列表要展示浏览数与下载数，序列化不能漏掉 view_count / last_viewed_at。"""
    from datetime import datetime
    from types import SimpleNamespace

    from app.api.portal.endpoints.file_shares import _serialize

    now = datetime(2026, 11, 29, 16, 0, 0)
    row = SimpleNamespace(
        share_id="abc123",
        file_name="报表.xlsx",
        file_ext=".xlsx",
        file_size=1024,
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        access_mode="public",
        status="active",
        expires_at=None,
        created_at=now,
        revoked_at=None,
        view_count=7,
        last_viewed_at=now,
        download_count=3,
        last_downloaded_at=now,
    )
    data = _serialize(row, None)
    assert data["view_count"] == 7
    assert data["last_viewed_at"] == now.isoformat()
    assert data["download_count"] == 3


async def test_file_share_unlock_converts_rate_limit_error(monkeypatch):
    """文件分享复用会话分享限流时，必须转抛 FileShareRateLimitedError，不能裸抛 ShareRateLimitedError 炸 500。"""
    from types import SimpleNamespace

    from app.services import conversation_share_service as conv_share

    fake_row = SimpleNamespace(
        share_id="file-limit-1",
        owner_user_id="1",
        access_mode="secret",
        status="active",
        expires_at=None,
        secret_cipher="cipher",
    )

    async def fake_get_share(_db, _share_id):
        return fake_row

    async def fake_assert_allowed(_share_id, _ip):
        raise conv_share.ShareRateLimitedError("too many attempts")

    async def fake_is_owner_active(_db, _owner_id):
        return True

    monkeypatch.setattr(svc, "get_share", fake_get_share)
    monkeypatch.setattr(conv_share, "is_owner_active", fake_is_owner_active)
    monkeypatch.setattr(conv_share, "assert_unlock_allowed", fake_assert_allowed)

    with pytest.raises(svc.FileShareRateLimitedError):
        await svc.unlock_share(
            _fake_db(), share_id="file-limit-1", secret="123456", client_ip="127.0.0.1"
        )


async def test_file_share_create_and_meta_preserve_watermark_enabled(tmp_path: Path, monkeypatch):
    """创建文件分享默认开启水印，显式传 False 时落库并透传给访客元信息与列表序列化。"""
    from app.api.portal.endpoints.file_shares import _serialize

    root = tmp_path / "ws"
    owner = _owner_key()
    (root / owner).mkdir(parents=True)
    target = root / owner / "demo.md"
    target.write_text("hello", encoding="utf-8")
    _fake_root(monkeypatch, root)

    row_default = await svc.create_share(
        _fake_db(), user_info={"user_id": 1, "username": "admin"}, raw_path="demo.md"
    )
    assert row_default.watermark_enabled is True
    assert svc.build_download_meta(row_default)["watermark_enabled"] is True
    assert _serialize(row_default, None)["watermark_enabled"] is True

    row_off = await svc.create_share(
        _fake_db(),
        user_info={"user_id": 1, "username": "admin"},
        raw_path="demo.md",
        watermark_enabled=False,
    )
    assert row_off.watermark_enabled is False
    assert svc.build_download_meta(row_off)["watermark_enabled"] is False
    assert _serialize(row_off, None)["watermark_enabled"] is False


def test_watermark_enabled_migrations_cover_both_tables_on_both_dialects():
    """MySQL V224 与 PG V124 必须同时为会话分享与文件分享表增加默认开启的 watermark_enabled 列。"""
    root = Path(__file__).resolve().parents[3]
    mysql_sql = (root / "db-prod/V224-add-share-watermark-enabled.sql").read_text(encoding="utf-8")
    pg_sql = (root / "db-prod-pg/V124-add-share-watermark-enabled.sql").read_text(encoding="utf-8")

    for table in ("ai_conversation_shares", "ai_file_shares"):
        assert table in mysql_sql
        assert table in pg_sql
    assert "watermark_enabled` TINYINT(1) NOT NULL DEFAULT 1" in mysql_sql
    assert '"watermark_enabled" BOOLEAN NOT NULL DEFAULT TRUE' in pg_sql


def _team_acl(*, prefixes=None, owner=False, slug="team-a"):
    """构造一份最小团队 ACL 快照（与 hydrate 之后的 user_info['fs_acl'] 同形）。"""
    return {
        "spaces": {
            "sp-test": {
                "slug": slug,
                "name": "团队A",
                "owner": owner,
                "prefixes": prefixes or {},
            }
        }
    }


def _team_user_info(acl):
    return {
        "user_id": "1",
        "username": "admin",
        "role": "user",
        "fs_acl": acl,
    }


def _patch_team_root(monkeypatch, tmp_path):
    """把团队根指到临时目录：get_team_root / is_team_fs_path / team_path_permission 同源。"""
    from app.utils import fs_access

    team_root = tmp_path / "team"
    team_root.mkdir(parents=True, exist_ok=True)
    # normalize_fs_path 只认 data 根之内的路径：数据根也一起指到临时目录，
    # 否则 is_team_fs_path() 会先被判成 None（临时路径在真实 data 根之外）。
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))
    return team_root


async def test_create_share_allows_read_member_to_share_team_file(tmp_path: Path, monkeypatch):
    """只读成员也能分享团队文件：权限门槛是 team_path_permission 的 read/write。"""
    root = tmp_path / "ws"
    (root / _owner_key() / "docs").mkdir(parents=True)
    _fake_root(monkeypatch, root)
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "docs" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("团队资料", encoding="utf-8")
    db = _fake_db()

    row = await svc.create_share(
        db,
        user_info=_team_user_info(_team_acl(prefixes={"docs": "read"})),
        raw_path=str(target),
    )

    assert row.source_scope == "team"
    assert row.team_space_id == "sp-test"
    assert row.share_kind == "file"
    assert row.rel_path == "docs/report.md"
    db.add.assert_called_once()


async def test_create_share_rejects_team_file_without_read_permission(tmp_path: Path, monkeypatch):
    """有可进入（祖先）语义但无内容读权限 → 不能分享。"""
    root = tmp_path / "ws"
    (root / _owner_key() / "docs").mkdir(parents=True)
    _fake_root(monkeypatch, root)
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "docs" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("团队资料", encoding="utf-8")
    db = _fake_db()

    with pytest.raises(svc.FileShareTargetError, match="读权限"):
        await svc.create_share(
            db,
            user_info=_team_user_info(_team_acl(prefixes={"other": "read"})),
            raw_path=str(target),
        )
    db.add.assert_not_called()


async def test_create_share_team_directory_forces_live_and_records_kind(tmp_path: Path, monkeypatch):
    """团队目录分享：share_kind=directory，content_mode 强制 live，rel_path 是相对空间根。"""
    root = tmp_path / "ws"
    (root / _owner_key() / "docs").mkdir(parents=True)
    _fake_root(monkeypatch, root)
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "site"
    target.mkdir(parents=True)
    (target / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    db = _fake_db()

    row = await svc.create_share(
        db,
        user_info=_team_user_info(_team_acl(prefixes={"site": "read"})),
        raw_path=str(target),
        content_mode="snapshot",
    )

    assert row.share_kind == "directory"
    assert row.content_mode == "live"
    assert row.rel_path == "site"
    assert row.file_name == "site"
    assert row.file_size == 0
    assert row.content_sha256 is None


async def test_create_share_personal_directory_is_supported(tmp_path: Path, monkeypatch):
    """个人工作区的目录也支持分享（用户已确认范围）。"""
    root = tmp_path / "ws"
    target = root / _owner_key() / "site"
    target.mkdir(parents=True)
    (target / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    row = await svc.create_share(
        db,
        user_info={"user_id": "1", "username": "admin"},
        raw_path=str(target),
    )

    assert row.source_scope == "personal"
    assert row.team_space_id is None
    assert row.share_kind == "directory"
    assert row.content_mode == "live"
    assert row.rel_path == "site"


async def test_get_share_rejects_case_mismatch():
    """`get_share` 必须逐字符复核大小写（MySQL 默认 collation 不区分，review C7）。

    行内容来自数据库，可能被大小写不敏感的查询命中；应用层如果直接返回它，
    错误大小写的链接就能打开分享，限流也会被拆成多个桶。
    """
    from types import SimpleNamespace

    class _DB:
        def __init__(self, row):
            self._row = row

        async def execute(self, *_args, **_kwargs):
            row = self._row
            return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: row))

    row = SimpleNamespace(share_id="AbC123xyz")
    assert await svc.get_share(_DB(row), "abc123XYZ") is None
    assert await svc.get_share(_DB(row), "") is None
    assert await svc.get_share(_DB(row), "AbC123xyz") is row


async def test_is_owner_active_is_fail_closed_on_missing_user_or_db_error():
    """已删除用户（status is None）与 DB 异常必须 fail-closed 拒绝外链访问。"""
    from types import SimpleNamespace

    from app.services import conversation_share_service as conv_share

    class _MissingUserDB:
        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: None)

    class _BrokenDB:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("db unavailable")

    class _ActiveUserDB:
        async def execute(self, *_args, **_kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: 1)

    assert await conv_share.is_owner_active(_MissingUserDB(), "123") is False
    assert await conv_share.is_owner_active(_BrokenDB(), "123") is False
    assert await conv_share.is_owner_active(_ActiveUserDB(), "123") is True


async def test_file_share_text_endpoint_sets_security_headers(monkeypatch):
    """/text 响应必须包含 no-store、nosniff 与 Referrer-Policy: no-referrer。"""
    from types import SimpleNamespace
    from fastapi import Response

    from app.api.v1.endpoints import file_share as ep

    async def _fake_read_text(*_args, **_kwargs):
        return "hello", False, {"file_name": "a.md"}

    async def _fake_viewer(*_args, **_kwargs):
        return None

    monkeypatch.setattr(ep.share_service, "read_share_text", _fake_read_text)
    monkeypatch.setattr(ep, "_optional_viewer_user_id", _fake_viewer)

    response = Response()
    request = SimpleNamespace(headers={})
    await ep.read_shared_text("sid-1", request, response, token=None, db=None)
    assert response.headers.get("Cache-Control") == "no-store"
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("Referrer-Policy") == "no-referrer"
    assert response.headers.get("X-Robots-Tag") == "noindex, nofollow"


async def test_register_and_relocate_artifact_block_symlinks_and_cross_user(tmp_path: Path, monkeypatch):
    """register_artifact 拒绝软链与跨用户路径；relocate_artifact 拒绝悬空软链冲突绕过。"""
    from unittest.mock import AsyncMock, MagicMock

    from app.models.artifact import AiArtifact
    from app.services.ai.tools import generated_file_service as gfs

    ws_root = tmp_path / "agent_workspaces"
    alice_dir = ws_root / "alice__1" / "generated"
    bob_dir = ws_root / "bob__2" / "docs"
    alice_dir.mkdir(parents=True)
    bob_dir.mkdir(parents=True)

    bob_secret = bob_dir / "secret.txt"
    bob_secret.write_text("bob", encoding="utf-8")

    symlink_in_alice = alice_dir / "link.txt"
    symlink_in_alice.symlink_to(bob_secret)

    async def _ws_root():
        return ws_root

    monkeypatch.setattr(gfs, "_workspace_root", _ws_root)

    with pytest.raises(ValueError, match="符号链接"):
        await gfs.register_artifact(
            source_path=symlink_in_alice,
            filename="link.txt",
            owner_user_id=1,
            artifact_type="document",
        )

    with pytest.raises(ValueError, match="不属于当前用户工作区"):
        await gfs.register_artifact(
            source_path=bob_secret,
            filename="secret.txt",
            owner_user_id=1,
            artifact_type="document",
        )

    # relocate_artifact：目标位置存在悬空软链时必须报冲突而非静默覆盖
    import app.services.ai.runtime.agentscope.workspace as ws_mod

    async def _fake_resolve(ensure_exists: bool = True) -> str:  # noqa: ARG001
        return str(ws_root)

    monkeypatch.setattr(ws_mod, "resolve_workspace_root", _fake_resolve)
    src = alice_dir / "a.txt"
    src.write_text("mine", encoding="utf-8")
    docs_dir = ws_root / "alice__1" / "docs"
    docs_dir.mkdir(parents=True)
    dangling = docs_dir / "target.txt"
    dangling.symlink_to(docs_dir / "nonexistent-inner.txt")

    art_id = "a" * 32
    rec = AiArtifact(
        id=art_id,
        owner_user_id=1,
        artifact_type="document",
        filename="a.txt",
        mime_type="text/plain",
        size=4,
        storage_path=str(src),
        token_hash="deadbeef",
    )
    db = MagicMock()
    db.get = AsyncMock(return_value=rec)
    db.commit = AsyncMock()

    with pytest.raises(gfs.ArtifactRelocateConflict):
        await gfs.relocate_artifact(
            db,
            artifact_id=art_id,
            owner_user_id=1,
            user_name="alice",
            target_dir="docs",
            filename="target.txt",
            overwrite=False,
        )


# ---------------------------------------------------------------------------
# 内容模式与访客展示项（2026-12-10）：live 只放开「内容是否变化」，不放开归属
# ---------------------------------------------------------------------------

#: 固定时间戳：meta 断言里要比「除了被裁的那一项，其它字段一个都没变」，
#: 用 ``datetime.now()`` 造行会让每次构造的时间戳微秒不同，比较必然假红。
_FIXED_NOW = datetime(2026, 12, 10, 9, 0, 0)
# 相对当前时间往后取，避免写死的日期到期后把「未过期」样本变成 expired。
_FIXED_EXPIRES_AT = datetime.now() + timedelta(days=30)


def _make_row(**overrides):
    """造一条内存里的分享行：不落库、不碰数据库，只用于判定与 meta 裁剪。

    用真实的 ``FileShare`` 模型而不是 ``SimpleNamespace``：这些用例断言的就是模型上的
    ``content_mode`` / ``viewer_options`` 被怎么读，用假对象等于绕开被测对象本身。
    """
    base = {
        "share_id": "sid-test",
        "owner_user_id": "1",
        "owner_username": "admin",
        "workspace_key": _owner_key(),
        "rel_path": "docs/report.md",
        "file_name": "report.md",
        "file_ext": ".md",
        "file_size": 5,
        "content_sha256": None,
        "mime_type": "text/plain; charset=utf-8",
        "access_mode": "public",
        "watermark_enabled": True,
        "content_mode": "snapshot",
        "viewer_options": None,
        "expires_at": None,
        "status": "active",
        "view_count": 0,
        "download_count": 0,
        "created_at": _FIXED_NOW,
    }
    base.update(overrides)
    return svc.FileShare(**base)


def _cropped_row(**overrides):
    """带齐「可裁字段」的行：文件名/扩展名/大小/类型/分享人/有效期都有值。"""
    base = {
        "file_name": "报表.xlsx",
        "file_ext": ".xlsx",
        "file_size": 1024,
        "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "owner_username": "admin",
        "expires_at": _FIXED_EXPIRES_AT,
    }
    base.update(overrides)
    return _make_row(**base)


def _seed_shared_file(tmp_path: Path, monkeypatch, *, content: str = "hello",
                      name: str = "docs/report.md"):
    """在临时工作区里造一个「本人的」文件，并把 ``resolve_workspace_root`` 指过去。"""
    root = tmp_path / "ws"
    target = root / _owner_key() / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _fake_root(monkeypatch, root)
    return root, target


def _patch_guest_gate(monkeypatch, row):
    """替掉访客通路/所有者通路共用的两处外部依赖：按 share_id 取记录、分享人账号是否启用。"""

    async def fake_get_share(_db, _share_id):
        return row

    async def fake_is_owner_active(_db, _owner_id):
        return True

    monkeypatch.setattr(svc, "get_share", fake_get_share)
    monkeypatch.setattr(conv_share, "is_owner_active", fake_is_owner_active)


def _statement_db():
    """记录 ``list_shares`` 发出去的 SQL 的假 session：只关心 where 里有没有路径条件。"""
    from unittest.mock import MagicMock

    captured = {}

    async def fake_execute(stmt, *_args, **_kwargs):
        captured["sql"] = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        return MagicMock(scalars=lambda: MagicMock(all=lambda: []))

    db = _fake_db()
    db.execute = fake_execute
    return db, captured


# ---- 归一函数：脏数据与老数据都不能把开关变成第三态 ---------------------------


def test_default_viewer_options_only_allows_download():
    assert set(svc.DEFAULT_VIEWER_OPTIONS) == {
        "hide_owner",
        "hide_brand",
        "hide_name",
        "hide_meta",
        "hide_expiry",
        "allow_download",
        "header_folded",
    }
    assert svc.DEFAULT_VIEWER_OPTIONS["allow_download"] is True
    assert all(
        value is False
        for key, value in svc.DEFAULT_VIEWER_OPTIONS.items()
        if key != "allow_download"
    )


@pytest.mark.parametrize("raw", [None, "", "hide_owner:true", [], 1, ["hide_owner"]])
def test_normalize_viewer_options_falls_back_on_non_dict(raw):
    """历史 NULL、手工改库写成的字符串或数组，一律回到「标准页」。"""
    assert svc.normalize_viewer_options(raw) == svc.DEFAULT_VIEWER_OPTIONS


def test_normalize_viewer_options_fills_missing_and_drops_unknown():
    options = svc.normalize_viewer_options({"hide_owner": True, "unknown_key": True})
    assert options["hide_owner"] is True
    assert options["allow_download"] is True  # 缺键取默认
    assert "unknown_key" not in options
    assert len(options) == len(svc.DEFAULT_VIEWER_OPTIONS)


@pytest.mark.parametrize("bad", ["true", "false", 1, 0, "", None])
def test_normalize_viewer_options_ignores_non_bool_values(bad):
    """非布尔不猜：猜错 ``allow_download`` 就是把不该放出去的放出去。"""
    options = svc.normalize_viewer_options({"allow_download": bad, "hide_name": bad})
    assert options["allow_download"] is True
    assert options["hide_name"] is False


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, "snapshot"),
        ("", "snapshot"),
        ("LIVE", "live"),
        (" live ", "live"),
        ("liver", "snapshot"),
        ("snapshot", "snapshot"),
    ],
)
def test_normalize_content_mode_always_lands_on_a_known_mode(raw, expected):
    assert svc.normalize_content_mode(raw) == expected


async def test_renew_file_share_extends_same_row_and_restores_expired(monkeypatch):
    """续期只改到期时间：不换 share_id，不换密码，生效中顺延 / 已过期从当下起算。"""
    from datetime import datetime

    now = datetime(2026, 12, 10, 9, 0, 0)
    active = _make_row(expires_at=now + timedelta(hours=2), secret_cipher="cipher")
    lock_calls = []

    async def fake_get(_db, _share_id, *, for_update=False):
        lock_calls.append(for_update)
        return active

    monkeypatch.setattr(svc, "get_share", fake_get)
    db = _fake_db()
    renewed = await svc.renew_share(
        db, user_id="1", share_id=active.share_id,
        expiry={"mode": "preset", "preset": "7d"}, now=now,
    )
    assert renewed is active
    assert renewed.expires_at == now + timedelta(hours=2) + timedelta(days=7)
    assert renewed.secret_cipher == "cipher"
    assert lock_calls == [True]
    db.commit.assert_awaited_once()

    expired = _make_row(share_id="sid-expired", expires_at=now - timedelta(hours=1))
    monkeypatch.setattr(svc, "get_share", lambda *_args, **_kwargs: _async_value(expired))
    renewed = await svc.renew_share(
        _fake_db(), user_id="1", share_id=expired.share_id,
        expiry={"mode": "preset", "preset": "7d"}, now=now,
    )
    assert renewed.expires_at == now + timedelta(days=7)

    permanent = await svc.renew_share(
        _fake_db(), user_id="1", share_id=expired.share_id,
        expiry={"mode": "permanent"}, now=now,
    )
    assert permanent.expires_at is None


async def test_renew_file_share_rejects_foreign_revoked_and_permanent(monkeypatch):
    from datetime import datetime

    now = datetime(2026, 12, 10, 9, 0, 0)
    foreign = _make_row(owner_user_id="2", expires_at=now + timedelta(hours=1))
    monkeypatch.setattr(svc, "get_share", lambda *_args, **_kwargs: _async_value(foreign))
    with pytest.raises(svc.FileShareNotFoundError):
        await svc.renew_share(
            _fake_db(), user_id="1", share_id=foreign.share_id,
            expiry={"mode": "preset", "preset": "7d"}, now=now,
        )

    revoked = _make_row(status="revoked", expires_at=now + timedelta(hours=1))
    monkeypatch.setattr(svc, "get_share", lambda *_args, **_kwargs: _async_value(revoked))
    with pytest.raises(svc.FileShareConflictError):
        await svc.renew_share(
            _fake_db(), user_id="1", share_id=revoked.share_id,
            expiry={"mode": "preset", "preset": "7d"}, now=now,
        )

    permanent = _make_row(expires_at=None)
    monkeypatch.setattr(svc, "get_share", lambda *_args, **_kwargs: _async_value(permanent))
    with pytest.raises(svc.FileShareConflictError):
        await svc.renew_share(
            _fake_db(), user_id="1", share_id=permanent.share_id,
            expiry={"mode": "preset", "preset": "7d"}, now=now,
        )


async def _async_value(value):
    return value


# ---- live / snapshot 的判定差异 ----------------------------------------------


async def test_live_skips_size_and_sha256_but_snapshot_rejects(tmp_path: Path, monkeypatch):
    """同一份记录、同一个被改过的文件：snapshot 必须拒绝，live 必须放行并带回当前大小。"""
    _root, target = _seed_shared_file(tmp_path, monkeypatch, content="hello")
    row = _make_row(file_size=5, content_sha256=svc.compute_sha256(str(target)))

    target.write_text("hello-v2", encoding="utf-8")  # 8 字节

    with pytest.raises(svc.FileShareTargetError, match="文件已更新"):
        await svc._resolve_shared_file_path(_fake_db(), row=row)

    row.content_mode = "live"
    abs_path, current_size = await svc._resolve_shared_file_path(_fake_db(), row=row)
    assert abs_path == str(target.resolve())
    assert current_size == 8


async def test_live_still_blocks_path_escape(tmp_path: Path, monkeypatch):
    """实时模式绝不能成为绕过归属校验的开关：符号链接指到工作区外一样失效。"""
    root = tmp_path / "ws"
    user_dir = root / _owner_key()
    user_dir.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("top secret", encoding="utf-8")
    (user_dir / "escape.txt").symlink_to(outside)
    _fake_root(monkeypatch, root)

    row = _make_row(rel_path="escape.txt", content_mode="live")
    with pytest.raises(svc.FileShareTargetError, match="文件已不存在"):
        await svc._resolve_shared_file_path(_fake_db(), row=row)


async def test_live_still_rejects_missing_file(tmp_path: Path, monkeypatch):
    _seed_shared_file(tmp_path, monkeypatch)
    row = _make_row(rel_path="docs/deleted.md", content_mode="live")
    with pytest.raises(svc.FileShareTargetError, match="文件已不存在"):
        await svc._resolve_shared_file_path(_fake_db(), row=row)


async def test_create_share_records_content_mode_and_viewer_options(tmp_path: Path, monkeypatch):
    """两种模式都照常算 ``file_size`` / ``content_sha256``：live 只把它当创建时基线。"""
    _root, target = _seed_shared_file(tmp_path, monkeypatch, content="hello")

    live_row = await svc.create_share(
        _fake_db(),
        user_info={"user_id": 1, "username": "admin"},
        raw_path="docs/report.md",
        content_mode="live",
        viewer_options={"hide_name": True, "unknown": True},
    )
    assert live_row.content_mode == "live"
    assert live_row.file_size == 5
    assert live_row.content_sha256 == svc.compute_sha256(str(target))
    assert live_row.viewer_options["hide_name"] is True
    assert "unknown" not in live_row.viewer_options

    default_row = await svc.create_share(
        _fake_db(), user_info={"user_id": 1, "username": "admin"}, raw_path="docs/report.md"
    )
    assert default_row.content_mode == "snapshot"
    assert default_row.viewer_options == svc.DEFAULT_VIEWER_OPTIONS


async def test_create_share_normalizes_unknown_content_mode(tmp_path: Path, monkeypatch):
    """非法模式归一成 snapshot，而不是落一个既不冻结也不跟随的第三态。"""
    _seed_shared_file(tmp_path, monkeypatch)
    row = await svc.create_share(
        _fake_db(),
        user_info={"user_id": 1, "username": "admin"},
        raw_path="docs/report.md",
        content_mode="liver",
    )
    assert row.content_mode == "snapshot"


# ---- meta 裁剪矩阵：7 个开关逐个断言 -----------------------------------------


def test_meta_keeps_everything_by_default():
    meta = svc.build_download_meta(_cropped_row())
    assert meta["owner_display"] == "admin"
    assert meta["file_name"] == "报表.xlsx"
    assert meta["file_size"] == 1024
    assert meta["mime_type"].startswith("application/vnd.openxmlformats")
    assert meta["expires_at"] is not None
    assert meta["preview_kind"] == "download"
    assert meta["status"] == "active"
    assert meta["content_mode"] == "snapshot"


@pytest.mark.parametrize(
    "option, expected",
    [
        ("hide_owner", {"owner_display": ""}),
        ("hide_name", {"file_name": "共享文件.xlsx"}),
        # mime_type 刻意不裁：它是 /raw 的 Content-Type 来源，裁掉会让 HTML/PDF 预览失效
        ("hide_meta", {"file_size": 0}),
        ("hide_expiry", {"expires_at": None}),
    ],
)
def test_meta_crops_exactly_the_switched_item(option, expected):
    base = svc.build_download_meta(_cropped_row())
    meta = svc.build_download_meta(_cropped_row(viewer_options={option: True}))
    for key, value in expected.items():
        assert meta[key] == value, f"{option} 应把 {key} 裁成 {value!r}"
    # 其余字段一个都不许跟着变：多裁一项就是少给访客一个信息
    for key, value in base.items():
        if key in expected or key == "viewer_ui":
            continue
        assert meta[key] == value, f"{option} 不该影响 {key}"


def test_hide_meta_clears_size_but_keeps_mime_for_transport():
    """``hide_meta`` 只藏「大小」，**不能连 `mime_type` 一起清**。

    这是踩过的坑：`mime_type` 是 `/raw` 响应 `Content-Type` 的唯一来源，清空后端点只能
    回落 `application/octet-stream`，而所有访客响应都带 `nosniff` —— HTML / PDF 的 iframe
    内联预览直接不渲染（图片在 Firefox 下裂图）。而「纯净页」预设恰好是
    `hide_meta + allow_download=false`，两者叠加会让访客**完全看不到内容**。

    不泄露：`mime_type` 是 `file_ext` 的函数，`file_ext` 按设计必须保留（前端靠它选渲染器）。
    「要不要显示类型」由前端读 `viewer_ui.hide_meta` 决定。
    """
    meta = svc.build_download_meta(_cropped_row(viewer_options={"hide_meta": True}))
    assert meta["file_size"] == 0
    assert meta["mime_type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert meta["preview_kind"] == "download"


def test_pure_page_hides_identity_but_keeps_status_and_watermark():
    """「纯净页」预设开满 5 个 hide_*：状态与水印不受影响（水印保护的是分享人）。"""
    meta = svc.build_download_meta(
        _cropped_row(
            viewer_options={
                "hide_owner": True,
                "hide_brand": True,
                "hide_name": True,
                "hide_meta": True,
                "hide_expiry": True,
                "allow_download": False,
                "header_folded": True,
            }
        )
    )
    assert meta["owner_display"] == ""
    assert meta["file_name"] == "共享文件.xlsx"
    assert meta["file_size"] == 0
    assert meta["mime_type"], "纯净页也必须保留 mime：否则 /raw 退化成 octet-stream，内容打不开"
    assert meta["expires_at"] is None
    assert meta["status"] == "active"
    assert meta["watermark_enabled"] is True
    assert meta["viewer_ui"]["allow_download"] is False
    assert meta["viewer_ui"]["hide_brand"] is True
    assert meta["viewer_ui"]["header_folded"] is True


def test_viewer_ui_always_carries_all_seven_switches():
    """前端要知道「哪一项被藏了」才能正确渲染（否则 hide_expiry 会被画成永久有效）。"""
    for options in (None, {"hide_expiry": True}):
        meta = svc.build_download_meta(_cropped_row(viewer_options=options))
        assert set(meta["viewer_ui"]) == set(svc.DEFAULT_VIEWER_OPTIONS)
        assert all(isinstance(value, bool) for value in meta["viewer_ui"].values())


def test_frontend_only_switches_do_not_change_backend_crops():
    """``hide_brand`` / ``header_folded`` 是纯渲染项：meta 的其它字段逐字节不变。"""
    base = svc.build_download_meta(_cropped_row())
    meta = svc.build_download_meta(
        _cropped_row(viewer_options={"hide_brand": True, "header_folded": True})
    )
    for key, value in base.items():
        if key == "viewer_ui":
            continue
        assert meta[key] == value


# ---- live 与裁剪的顺序：先算真实大小，再裁剪 ----------------------------------


def test_meta_uses_current_disk_size_only_in_live_mode():
    row = _cropped_row(content_mode="live", file_size=1024)
    assert svc.build_download_meta(row, live_size=4096)["file_size"] == 4096
    # snapshot 完全不受 live_size 影响（库里那一版才是契约）
    snapshot_row = _cropped_row(file_size=1024)
    assert svc.build_download_meta(snapshot_row, live_size=4096)["file_size"] == 1024


def test_hide_meta_wins_over_live_size():
    """顺序错了就会把「库里冻结的旧大小」当当前大小发出去。"""
    row = _cropped_row(content_mode="live", viewer_options={"hide_meta": True})
    assert svc.build_download_meta(row, live_size=4096)["file_size"] == 0


# ---- allow_download：只拦下载，预览照常 --------------------------------------


def test_assert_download_allowed_rejects_disabled_share():
    with pytest.raises(svc.FileShareDownloadDisabledError, match="未开放下载"):
        svc.assert_download_allowed(_make_row(viewer_options={"allow_download": False}))
    # 默认与显式开启都能过
    svc.assert_download_allowed(_make_row())
    svc.assert_download_allowed(_make_row(viewer_options={"allow_download": True, "hide_name": True}))


async def test_download_disabled_but_preview_still_works(tmp_path: Path, monkeypatch):
    """``allow_download=false`` 关的是「存到本地」：在线预览与文本必须还能用。

    下载被拒用的是独立异常（端点映射 403），不是 ``FileShareTargetError``（410）——
    混用会让访客以为「链接坏了」，而实际是分享人故意关的。
    """
    _root, target = _seed_shared_file(tmp_path, monkeypatch, content="hello")
    row = _make_row(
        file_size=5,
        content_sha256=svc.compute_sha256(str(target)),
        viewer_options={"allow_download": False},
    )
    _patch_guest_gate(monkeypatch, row)
    db = _fake_db()

    with pytest.raises(svc.FileShareDownloadDisabledError, match="未开放下载"):
        await svc.resolve_download(
            db, share_id=row.share_id, token=None, viewer_user_id=None, client_ip="127.0.0.1"
        )

    abs_path, meta = await svc.resolve_inline(
        db, share_id=row.share_id, token=None, viewer_user_id=None
    )
    assert abs_path == str(target.resolve())
    assert meta["viewer_ui"]["allow_download"] is False

    text, truncated, _meta = await svc.read_share_text(
        db, share_id=row.share_id, token=None, viewer_user_id=None
    )
    assert (text, truncated) == ("hello", False)


async def test_download_disabled_check_runs_after_authorize(monkeypatch):
    """先验令牌再回答「关没关下载」：否则拿到链接的人不用密码就能问出来。"""
    row = _make_row(access_mode="secret", viewer_options={"allow_download": False})
    _patch_guest_gate(monkeypatch, row)

    with pytest.raises(svc.FileShareAccessDeniedError):
        await svc.resolve_download(
            _fake_db(),
            share_id=row.share_id,
            token=None,
            viewer_user_id=None,
            client_ip="127.0.0.1",
        )


# ---- 模式切换：两个方向语义不对称 --------------------------------------------


async def test_update_content_mode_live_to_snapshot_refreezes_current_content(
    tmp_path: Path, monkeypatch
):
    """live → snapshot 相当于「以此刻内容重新冻结」，链接不变、指纹与描述全部覆盖。"""
    _root, target = _seed_shared_file(tmp_path, monkeypatch, content="v1")
    row = _make_row(
        file_size=2,
        content_sha256=svc.compute_sha256(str(target)),
        content_mode="live",
        file_ext=None,
        mime_type="application/octet-stream",
    )
    _patch_guest_gate(monkeypatch, row)
    target.write_text("v1-updated-longer", encoding="utf-8")
    db = _fake_db()

    updated = await svc.update_content_mode(
        db, user_id="1", share_id=row.share_id, content_mode="snapshot"
    )

    assert updated.content_mode == "snapshot"
    assert updated.file_size == len("v1-updated-longer")
    assert updated.content_sha256 == svc.compute_sha256(str(target))
    # file_name / file_ext / mime_type 也按此刻内容重算
    assert updated.file_name == "report.md"
    assert updated.file_ext == ".md"
    assert updated.mime_type.startswith("text/plain")

    # 冻好之后源文件再改，就又要「重新分享」了——这才是快照语义
    target.write_text("v3", encoding="utf-8")
    with pytest.raises(svc.FileShareTargetError, match="文件已更新"):
        await svc._resolve_shared_file_path(db, row=updated)


async def test_update_content_mode_snapshot_to_live_only_flips_the_field(
    tmp_path: Path, monkeypatch
):
    """snapshot → live 只改字段：基线指纹留着，将来做「内容更新于 xx」不用重算。"""
    _root, target = _seed_shared_file(tmp_path, monkeypatch, content="v1")
    digest = svc.compute_sha256(str(target))
    row = _make_row(file_size=2, content_sha256=digest, content_mode="snapshot")
    _patch_guest_gate(monkeypatch, row)
    target.write_text("v2-longer", encoding="utf-8")

    updated = await svc.update_content_mode(
        _fake_db(), user_id="1", share_id=row.share_id, content_mode="live"
    )

    assert updated.content_mode == "live"
    assert updated.file_size == 2
    assert updated.content_sha256 == digest


async def test_update_content_mode_is_idempotent(monkeypatch):
    row = _make_row(content_mode="live")
    _patch_guest_gate(monkeypatch, row)
    db = _fake_db()

    updated = await svc.update_content_mode(
        db, user_id="1", share_id=row.share_id, content_mode="live"
    )
    assert updated is row
    db.commit.assert_not_awaited()


async def test_update_content_mode_rejects_foreign_or_missing_share(monkeypatch):
    """非本人与不存在同一响应：能区分就等于把 share_id 的归属开放给任何人探测。"""
    row = _make_row(owner_user_id="2")
    _patch_guest_gate(monkeypatch, row)

    with pytest.raises(svc.FileShareNotFoundError):
        await svc.update_content_mode(
            _fake_db(), user_id="1", share_id=row.share_id, content_mode="live"
        )

    async def no_row(_db, _share_id):
        return None

    monkeypatch.setattr(svc, "get_share", no_row)
    with pytest.raises(svc.FileShareNotFoundError):
        await svc.update_content_mode(_fake_db(), user_id="1", share_id="nope", content_mode="live")


async def test_update_content_mode_reports_deleted_file_when_switching_back(
    tmp_path: Path, monkeypatch
):
    """切回快照时文件已不在 → 409 语义的目标异常，且模式不变（仍是 live）。"""
    _seed_shared_file(tmp_path, monkeypatch)
    row = _make_row(rel_path="docs/deleted.md", content_mode="live")
    _patch_guest_gate(monkeypatch, row)

    with pytest.raises(svc.FileShareTargetError, match="文件已不存在，无法切回快照"):
        await svc.update_content_mode(
            _fake_db(), user_id="1", share_id=row.share_id, content_mode="snapshot"
        )
    assert row.content_mode == "live"


@pytest.mark.asyncio
async def test_update_content_mode_rejects_expired_share(monkeypatch):
    """过期不落库：只查 status 会把已过期链接误当可达，仍允许切模式并重算全文件哈希。"""
    row = _make_row(
        expires_at=datetime.now() - timedelta(days=1),
        content_mode="live",
    )
    _patch_guest_gate(monkeypatch, row)

    with pytest.raises(svc.FileShareConflictError):
        await svc.update_content_mode(
            _fake_db(), user_id="1", share_id=row.share_id, content_mode="snapshot"
        )
    assert row.content_mode == "live"


# ---- 列表：按路径过滤 + 源文件状态打标 ----------------------------------------


async def test_list_shares_puts_rel_path_into_sql_and_never_drops_owner():
    """``rel_path`` 只是附加条件：``owner_user_id`` 恒在 where 里。"""
    db, captured = _statement_db()

    await svc.list_shares(db, user_id="1", rel_path="./docs/报表.xlsx")

    sql = captured["sql"]
    assert "owner_user_id" in sql
    assert "docs/报表.xlsx" in sql  # 先归一，再进 where
    assert "status" in sql


async def test_list_shares_without_rel_path_has_no_path_condition():
    db, captured = _statement_db()

    await svc.list_shares(db, user_id="1")

    # 只看 where：SELECT 的列清单里当然有 rel_path，要比的是「有没有拿它做条件」
    assert "ai_file_shares.rel_path =" not in captured["sql"]


async def test_list_shares_rejects_escaping_rel_path():
    """``..`` 这类写法在入口就断掉，免得变成「列表里什么都查不到」的哑故障。"""
    db, _captured = _statement_db()
    with pytest.raises(svc.FileShareTargetError):
        await svc.list_shares(db, user_id="1", rel_path="../secret.txt")


async def test_mark_source_state_reports_changed_and_missing(tmp_path: Path, monkeypatch):
    """一次性判定 5 种行：没变 / 大小变了 / mtime 晚于创建时间 / 文件没了 / 是目录。"""
    _root, target = _seed_shared_file(tmp_path, monkeypatch, content="hello")

    rows = [
        _make_row(share_id="sid-fresh", file_size=5, created_at=datetime.now()),
        _make_row(share_id="sid-resized", file_size=999, created_at=datetime.now()),
        # mtime 比 created_at 晚：大小没变但内容动过，也要标出来
        _make_row(
            share_id="sid-touched",
            file_size=5,
            created_at=datetime.now() - timedelta(hours=1),
        ),
        _make_row(share_id="sid-gone", rel_path="docs/gone.md", created_at=datetime.now()),
        # 目录不是普通文件：同样按「源文件不存在」处理
        _make_row(share_id="sid-dir", rel_path="docs", created_at=datetime.now()),
    ]

    states = await svc.mark_source_state(_fake_db(), rows)

    assert states["sid-fresh"] == {"source_changed": False, "source_missing": False}
    assert states["sid-resized"] == {"source_changed": True, "source_missing": False}
    assert states["sid-touched"] == {"source_changed": True, "source_missing": False}
    assert states["sid-gone"] == {"source_changed": False, "source_missing": True}
    assert states["sid-dir"] == {"source_changed": False, "source_missing": True}
    assert target.exists()  # 判定过程只读


async def test_mark_source_state_flags_escaped_path_as_missing(tmp_path: Path, monkeypatch):
    """符号链接指到工作区外：按「源文件不存在」打标，不去泄露外面有没有这个文件。"""
    root = tmp_path / "ws"
    user_dir = root / _owner_key()
    user_dir.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (user_dir / "escape.txt").symlink_to(outside)
    _fake_root(monkeypatch, root)

    states = await svc.mark_source_state(_fake_db(), [_make_row(rel_path="escape.txt")])
    assert states["sid-test"] == {"source_changed": False, "source_missing": True}


def test_content_mode_migrations_exist_on_both_dialects():
    """迁移与模型必须逐项对齐：模型加了列而迁移没写，线上只会在查询时报 1054。"""
    root = Path(__file__).resolve().parents[3]
    mysql_sql = (
        root / "db-prod/V234-add-file-share-content-mode-and-viewer-options.sql"
    ).read_text(encoding="utf-8")
    pg_sql = (
        root / "db-prod-pg/V132-add-file-share-content-mode-and-viewer-options.sql"
    ).read_text(encoding="utf-8")

    for sql in (mysql_sql, pg_sql):
        assert "ai_file_shares" in sql
        assert "content_mode" in sql
        assert "viewer_options" in sql
    assert "DEFAULT 'snapshot'" in mysql_sql
    assert "DEFAULT 'snapshot'" in pg_sql


# ---------------------------------------------------------------------------
# 端点侧只做「异常 → 状态码」与「meta → 响应头」，不另开裁剪分支
# ---------------------------------------------------------------------------


async def test_download_endpoint_maps_download_disabled_to_403(monkeypatch):
    """403 与 410 必须分开：前者是「分享人关了下载」，后者是「这一版内容没了」。

    历史上两者都走 410，访客会把「不许下载」读成「链接坏了、得找对方重发」。
    """
    from types import SimpleNamespace

    from fastapi import HTTPException, Response

    from app.api.v1.endpoints import file_share as ep

    async def _fake_viewer(*_args, **_kwargs):
        return None

    monkeypatch.setattr(ep, "_optional_viewer_user_id", _fake_viewer)
    request = SimpleNamespace(method="GET", headers={}, client=SimpleNamespace(host="127.0.0.1"))

    async def _disabled(*_args, **_kwargs):
        raise svc.FileShareDownloadDisabledError("该分享未开放下载")

    monkeypatch.setattr(ep.share_service, "resolve_download", _disabled)
    with pytest.raises(HTTPException) as disabled:
        await ep.download_shared_file("sid-1", request, Response(), token=None, db=None)
    assert disabled.value.status_code == 403
    assert "未开放下载" in str(disabled.value.detail)

    async def _stale(*_args, **_kwargs):
        raise svc.FileShareTargetError("文件已更新，请重新分享")

    monkeypatch.setattr(ep.share_service, "resolve_download", _stale)
    with pytest.raises(HTTPException) as stale:
        await ep.download_shared_file("sid-1", request, Response(), token=None, db=None)
    assert stale.value.status_code == 410, "既有 410 语义不能被这次改动挪走"


def test_hide_name_generic_name_reaches_response_headers():
    """``hide_name`` 不需要端点上另写分支：meta 里的名字已经是通用名，响应头自然跟上。"""
    from app.api.v1.endpoints.file_share import _content_disposition, _preview_headers

    meta = svc.build_download_meta(
        _cropped_row(viewer_options={"hide_name": True, "hide_meta": True})
    )
    assert meta["file_name"] == "共享文件.xlsx"

    disposition = _content_disposition(meta["file_name"])
    assert "filename*=UTF-8''%E5%85%B1%E4%BA%AB%E6%96%87%E4%BB%B6.xlsx" in disposition
    assert "报表" not in disposition  # 原文件名不得从响应头漏出去
    assert "%E5%85%B1%E4%BA%AB" in _preview_headers(meta)["Content-Disposition"]


# ---------------------------------------------------------------------------
# 团队 / 目录分享：归一与 meta
# ---------------------------------------------------------------------------


def test_normalize_share_kind_and_source_scope():
    assert svc.normalize_share_kind(None) == "file"
    assert svc.normalize_share_kind("directory") == "directory"
    assert svc.normalize_share_kind("bogus") == "file"
    assert svc.normalize_source_scope(None) == "personal"
    assert svc.normalize_source_scope("team") == "team"
    assert svc.normalize_source_scope("bogus") == "personal"


def test_directory_meta_preview_kind_and_scope_fields():
    row = _make_row(
        share_kind="directory",
        source_scope="team",
        team_space_id="sp-1",
        file_name="站点",
        file_ext="",
        mime_type="",
    )
    meta = svc.build_download_meta(row)
    assert meta["preview_kind"] == "directory"
    assert meta["share_kind"] == "directory"
    assert meta["source_scope"] == "team"
    assert meta["team_space_id"] == "sp-1"
    assert meta["site_preview_enabled"] is False


def test_file_meta_defaults_to_personal_file_scope():
    meta = svc.build_download_meta(_make_row())
    assert meta["share_kind"] == "file"
    assert meta["source_scope"] == "personal"
    assert meta["team_space_id"] is None


# ---------------------------------------------------------------------------
# 撤权即失效：访客闸门按分享人当前读权限复核
# ---------------------------------------------------------------------------


def _team_row(**overrides):
    base = {
        "source_scope": "team",
        "team_space_id": "sp-test",
        "rel_path": "docs/report.md",
        "share_kind": "file",
        "workspace_key": "admin__1",
        "file_name": "report.md",
        "file_ext": ".md",
        "file_size": 5,
    }
    base.update(overrides)
    return _make_row(**base)


async def _stub_team_guest(monkeypatch, row, *, prefixes, slug="team-a", status=1):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import app.services.fs_share_access as access_mod

    monkeypatch.setattr(svc, "get_share", AsyncMock(return_value=row))
    monkeypatch.setattr(conv_share, "is_owner_active", AsyncMock(return_value=True))
    monkeypatch.setattr(
        svc,
        "_load_team_share_space",
        AsyncMock(return_value=SimpleNamespace(slug=slug, status=status)),
    )
    monkeypatch.setattr(
        svc,
        "_load_share_owner_identity",
        AsyncMock(return_value={"user_id": 1, "role": "user"}),
    )
    monkeypatch.setattr(
        access_mod,
        "load_acl_snapshot",
        AsyncMock(return_value=_team_acl(prefixes=prefixes, slug=slug)),
    )


@pytest.mark.asyncio
async def test_require_reachable_team_share_passes_with_current_read_permission(
    tmp_path: Path, monkeypatch
):
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "docs" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("x", encoding="utf-8")
    row = _team_row()
    await _stub_team_guest(monkeypatch, row, prefixes={"docs": "read"})

    resolved = await svc._require_reachable(_fake_db(), "sid-test")
    assert resolved is row


@pytest.mark.asyncio
async def test_require_reachable_team_share_fails_after_read_permission_revoked(
    tmp_path: Path, monkeypatch
):
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "docs" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("x", encoding="utf-8")
    row = _team_row()
    # 授权被收回：快照里只剩别的前缀 → team_path_permission == None。
    await _stub_team_guest(monkeypatch, row, prefixes={"other": "read"})

    with pytest.raises(svc.FileShareNotFoundError):
        await svc._require_reachable(_fake_db(), "sid-test")


@pytest.mark.asyncio
async def test_require_reachable_team_share_fails_when_space_disabled(
    tmp_path: Path, monkeypatch
):
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "docs" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("x", encoding="utf-8")
    row = _team_row()
    await _stub_team_guest(monkeypatch, row, prefixes={"docs": "read"}, status=0)

    with pytest.raises(svc.FileShareNotFoundError):
        await svc._require_reachable(_fake_db(), "sid-test")


@pytest.mark.asyncio
async def test_require_reachable_team_directory_uses_directory_permission(
    tmp_path: Path, monkeypatch
):
    team_root = _patch_team_root(monkeypatch, tmp_path)
    site = team_root / "team-a" / "site"
    site.mkdir(parents=True)
    (site / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    row = _team_row(rel_path="site", share_kind="directory", file_name="site")
    await _stub_team_guest(monkeypatch, row, prefixes={"site": "read"})

    assert (await svc._require_reachable(_fake_db(), "sid-test")) is row


# ---------------------------------------------------------------------------
# 目录分享：清单与 /site/ 取文件
# ---------------------------------------------------------------------------


def _seed_directory_share_tree(tmp_path: Path, monkeypatch):
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_user_key

    root = tmp_path / "ws"
    site = root / resolve_workspace_user_key(user_id=1, user_name="admin") / "site"
    (site / "css").mkdir(parents=True)
    (site / "index.html").write_text("<h1>站点</h1>", encoding="utf-8")
    (site / "css" / "a.css").write_text("body{}", encoding="utf-8")
    (site / "cover.png").write_bytes(b"png")
    (site / ".env").write_text("SECRET=1", encoding="utf-8")
    (site / ".trash").mkdir()
    _fake_root(monkeypatch, root)
    row = _make_row(
        share_kind="directory",
        source_scope="personal",
        rel_path="site",
        file_name="site",
        file_ext="",
        mime_type="",
        content_mode="live",
        file_size=0,
        access_mode="public",
    )
    _patch_guest_gate(monkeypatch, row)
    return row, site


@pytest.mark.asyncio
async def test_list_directory_share_lists_entries_and_hides_blocked(tmp_path: Path, monkeypatch):
    row, _site = _seed_directory_share_tree(tmp_path, monkeypatch)

    data = await svc.list_directory_share(_fake_db(), share_id=row.share_id)

    assert data["path"] == ""
    assert data["entry_path"] == "index.html"
    names = [item["name"] for item in data["entries"]]
    assert names == ["css", "cover.png", "index.html"]
    assert ".env" not in names and ".trash" not in names
    assert data["entries"][0]["is_dir"] is True
    assert data["entries"][0]["entry_path"] is None
    file_item = next(item for item in data["entries"] if item["name"] == "index.html")
    assert file_item["preview_kind"] == "html"


@pytest.mark.asyncio
async def test_list_directory_share_supports_subdirectory(tmp_path: Path, monkeypatch):
    row, _site = _seed_directory_share_tree(tmp_path, monkeypatch)

    data = await svc.list_directory_share(_fake_db(), share_id=row.share_id, rel_path="css")

    assert data["path"] == "css"
    assert [item["name"] for item in data["entries"]] == ["a.css"]


@pytest.mark.asyncio
async def test_list_directory_share_rejects_traversal(tmp_path: Path, monkeypatch):
    row, _site = _seed_directory_share_tree(tmp_path, monkeypatch)

    with pytest.raises(svc.FileShareSiteError):
        await svc.list_directory_share(_fake_db(), share_id=row.share_id, rel_path="../")


@pytest.mark.asyncio
async def test_resolve_site_asset_directory_root_serves_index(tmp_path: Path, monkeypatch):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)

    abs_path, meta, asset_root = await svc.resolve_site_asset(
        _fake_db(), share_id=row.share_id, rel_path="", token=None, viewer_user_id=None
    )

    assert abs_path == str((site / "index.html").resolve())
    assert meta["_is_entry"] is True
    assert meta["preview_kind"] == "html"
    assert asset_root == str(site.resolve())


@pytest.mark.asyncio
async def test_resolve_site_asset_directory_nested_file_and_traversal(tmp_path: Path, monkeypatch):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    db = _fake_db()

    abs_path, _meta, _root = await svc.resolve_site_asset(
        db, share_id=row.share_id, rel_path="css/a.css", token=None, viewer_user_id=None
    )
    assert abs_path == str((site / "css" / "a.css").resolve())

    with pytest.raises(svc.FileShareSiteError):
        await svc.resolve_site_asset(
            db, share_id=row.share_id, rel_path="../outside.txt", token=None, viewer_user_id=None
        )


@pytest.mark.asyncio
async def test_resolve_site_asset_directory_without_index_has_no_entry(tmp_path: Path, monkeypatch):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    (site / "index.html").unlink()

    with pytest.raises(svc.FileShareSiteError):
        await svc.resolve_site_asset(
            _fake_db(), share_id=row.share_id, rel_path="", token=None, viewer_user_id=None
        )


def _fake_db_returning_share_rows(rows):
    from unittest.mock import AsyncMock, MagicMock

    db = _fake_db()
    result = MagicMock()
    result.scalars.return_value.all.return_value = list(rows)
    db.execute = AsyncMock(return_value=result)
    return db


@pytest.mark.asyncio
async def test_directory_site_asset_blocks_child_governed_by_another_share(tmp_path: Path, monkeypatch):
    """目录分享不能绕过同目录里另一条加密 / 失效分享对子资源的保护。"""
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    conflict = _make_row(
        id=99,
        share_id="sid-secret-child",
        rel_path="site/css/a.css",
        access_mode="secret",
    )
    db = _fake_db_returning_share_rows([conflict])

    with pytest.raises(svc.FileShareSiteError):
        await svc.resolve_site_asset(
            db, share_id=row.share_id, rel_path="css/a.css", token=None, viewer_user_id=None
        )


@pytest.mark.asyncio
async def test_directory_download_blocks_child_governed_by_another_share(tmp_path: Path, monkeypatch):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    conflict = _make_row(
        id=99,
        share_id="sid-secret-child",
        rel_path="site/css/a.css",
        access_mode="secret",
    )
    db = _fake_db_returning_share_rows([conflict])

    with pytest.raises(svc.FileShareSiteError):
        await svc.resolve_directory_download(
            db,
            share_id=row.share_id,
            rel_path="css/a.css",
            token=None,
            viewer_user_id=None,
            count=False,
        )


@pytest.mark.asyncio
async def test_create_share_team_file_admin_falls_back_to_slug_lookup(tmp_path: Path, monkeypatch):
    """管理员没被授权这个空间、快照里也没有它时，按磁盘 slug 反查 space_id 后仍可分享。"""
    root = tmp_path / "ws"
    (root / _owner_key() / "docs").mkdir(parents=True)
    _fake_root(monkeypatch, root)
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / "docs" / "report.md"
    target.parent.mkdir(parents=True)
    target.write_text("团队资料", encoding="utf-8")

    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    space_result = MagicMock()
    space_result.scalar_one_or_none.return_value = SimpleNamespace(
        id="sp-admin", slug="team-a", status=1
    )
    db = _fake_db()
    db.execute = AsyncMock(return_value=space_result)

    row = await svc.create_share(
        db,
        user_info={
            "user_id": "1",
            "username": "admin",
            "role": "admin",
            "fs_acl": {"spaces": {}},
        },
        raw_path=str(target),
    )

    assert row.source_scope == "team"
    assert row.team_space_id == "sp-admin"
    assert row.rel_path == "docs/report.md"


# ---------------------------------------------------------------------------
# review 回归：目录分享的软链 / 保留项 / owner site token / fail-closed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_directory_site_asset_rejects_symlink_to_blocked_file(
    tmp_path: Path, monkeypatch
):
    """`harmless.txt -> .env`：字面路径合法，但真实路径是点文件，必须拒绝。"""
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    (site / "harmless.txt").symlink_to(site / ".env")

    with pytest.raises(svc.FileShareSiteError):
        await svc.resolve_site_asset(
            _fake_db(), share_id=row.share_id, rel_path="harmless.txt",
            token=None, viewer_user_id=None,
        )


@pytest.mark.asyncio
async def test_list_directory_share_rejects_symlink_subdirectory(
    tmp_path: Path, monkeypatch
):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    (site / "link").symlink_to(site / "css", target_is_directory=True)

    with pytest.raises(svc.FileShareSiteError):
        await svc.list_directory_share(_fake_db(), share_id=row.share_id, rel_path="link")


@pytest.mark.asyncio
async def test_create_share_rejects_directory_whose_rel_path_is_blocked(
    tmp_path: Path, monkeypatch
):
    """`.git` / `.trash` 这种保留目录不能当目录分享根（内部相对路径检查拦不住根）。"""
    root = tmp_path / "ws"
    target = root / _owner_key() / ".git"
    target.mkdir(parents=True)
    (target / "config").write_text("[core]", encoding="utf-8")
    _fake_root(monkeypatch, root)
    db = _fake_db()

    with pytest.raises(svc.FileShareTargetError):
        await svc.create_share(
            db,
            user_info={"user_id": "1", "username": "admin"},
            raw_path=str(target),
        )
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_list_directory_share_rejects_blocked_share_root(
    tmp_path: Path, monkeypatch
):
    """老数据 / 手工构造的 `.git` 分享根，即使已落库也不能被列出来。"""
    from types import SimpleNamespace

    root = tmp_path / "ws"
    target = root / _owner_key() / ".git"
    target.mkdir(parents=True)
    (target / "config").write_text("[core]", encoding="utf-8")
    _fake_root(monkeypatch, root)
    row = _make_row(
        share_kind="directory", rel_path=".git", file_name=".git",
        file_ext="", mime_type="", content_mode="live", file_size=0,
    )
    _patch_guest_gate(monkeypatch, row)

    with pytest.raises(svc.FileShareNotFoundError):
        await svc.list_directory_share(_fake_db(), share_id=row.share_id)


@pytest.mark.asyncio
async def test_directory_share_owner_gets_site_token_without_root_index(
    tmp_path: Path, monkeypatch
):
    """根无 index 也可能点进子目录 index；owner 的 iframe 需要 site_token 才不 401。"""
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    (site / "index.html").unlink()
    row.access_mode = "secret"
    monkeypatch.setattr(
        conv_share, "issue_access_token", lambda *a, **k: ("owner-site-token", 60)
    )

    meta = await svc.publish_public_meta(
        _fake_db(), row.share_id, viewer_user_id="1"
    )

    assert meta["site_preview_enabled"] is False
    assert meta.get("site_token") == "owner-site-token"


@pytest.mark.asyncio
async def test_require_reachable_team_db_error_becomes_not_found(monkeypatch):
    """团队空间查询抛错要 fail-closed 成 404，不能让访客收到 500。"""
    from unittest.mock import AsyncMock

    row = _team_row()

    async def boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(svc, "get_share", AsyncMock(return_value=row))
    monkeypatch.setattr(conv_share, "is_owner_active", AsyncMock(return_value=True))
    monkeypatch.setattr(svc, "_resolve_team_share_abs_path", boom)

    with pytest.raises(svc.FileShareNotFoundError):
        await svc._require_reachable(_fake_db(), "sid-test")


@pytest.mark.asyncio
async def test_update_content_mode_directory_still_checks_active_status(monkeypatch):
    from unittest.mock import AsyncMock

    row = _make_row(
        share_kind="directory", status="revoked", content_mode="live",
        file_ext="", mime_type="", file_size=0,
    )
    monkeypatch.setattr(svc, "get_share", AsyncMock(return_value=row))

    with pytest.raises(svc.FileShareConflictError):
        await svc.update_content_mode(
            _fake_db(), user_id="1", share_id=row.share_id, content_mode="live"
        )


def test_directory_scan_keeps_directory_priority_when_truncated(tmp_path, monkeypatch):
    """超过 500 条只留前 N：仍必须是「目录优先 + 按名排序」后的前 N，不是 scandir 前 N。"""
    root = tmp_path / "scan"
    root.mkdir()
    for i in range(5):
        (root / f"f{i:04}.txt").write_text("x", encoding="utf-8")
    (root / "a-dir").mkdir()
    monkeypatch.setattr(svc, "DIRECTORY_LIST_LIMIT", 2)

    scanned = svc._scan_directory_entries(str(root), str(root))

    assert [item["name"] for item in scanned["entries"]] == ["a-dir", "f0000.txt"]
    assert scanned["truncated"] is True
    assert scanned["total"] == 6


@pytest.mark.asyncio
async def test_directory_share_root_replaced_by_symlink_to_blocked_dir_is_unreachable(
    tmp_path: Path, monkeypatch
):
    """row.rel_path 是合法的 site，但 site 被换成 -> .trash 的软链：所有访客通路都要不可达。"""
    import shutil

    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    owner_dir = site.parent
    shutil.rmtree(site)
    blocked_dir = owner_dir / ".trash"
    blocked_dir.mkdir()
    (blocked_dir / "deleted-secret.md").write_text("secret", encoding="utf-8")
    site.symlink_to(blocked_dir, target_is_directory=True)

    with pytest.raises(svc.FileShareNotFoundError):
        await svc.list_directory_share(_fake_db(), share_id=row.share_id)

    # 统一闸门：meta 也不能还回 200 / 入口信息
    with pytest.raises(svc.FileShareNotFoundError):
        await svc.publish_public_meta(_fake_db(), row.share_id)


# ---------------------------------------------------------------------------
# 目录条目下载：独立的按 rel_path 下载通路 + allow_download 服务端门控
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_directory_download_returns_entry_and_counts(tmp_path: Path, monkeypatch):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    db = _fake_db()

    abs_path, meta = await svc.resolve_directory_download(
        db, share_id=row.share_id, rel_path="cover.png",
        token=None, viewer_user_id=None,
    )

    assert abs_path == str((site / "cover.png").resolve())
    assert meta["file_name"] == "cover.png"
    assert meta["file_size"] == 3
    db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_resolve_directory_download_respects_allow_download(tmp_path: Path, monkeypatch):
    row, _site = _seed_directory_share_tree(tmp_path, monkeypatch)
    row.viewer_options = {"allow_download": False}

    with pytest.raises(svc.FileShareDownloadDisabledError):
        await svc.resolve_directory_download(
            _fake_db(), share_id=row.share_id, rel_path="cover.png",
            token=None, viewer_user_id=None,
        )


@pytest.mark.asyncio
async def test_directory_site_blocks_download_only_file_when_download_disabled(
    tmp_path: Path, monkeypatch
):
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    (site / "report.zip").write_bytes(b"PK")
    row.viewer_options = {"allow_download": False}
    db = _fake_db()

    with pytest.raises(svc.FileShareDownloadDisabledError):
        await svc.resolve_site_asset(
            db, share_id=row.share_id, rel_path="report.zip", token=None, viewer_user_id=None
        )

    # 站点自己的静态资源仍然可读（否则打开 HTML 会坏），不能在关下载时一起拦。
    abs_path, _meta, _root = await svc.resolve_site_asset(
        db, share_id=row.share_id, rel_path="css/a.css", token=None, viewer_user_id=None
    )
    assert abs_path.endswith("/css/a.css")


@pytest.mark.asyncio
async def test_create_share_team_single_file_rejects_blocked_trash(tmp_path: Path, monkeypatch):
    """团队单文件分享也属于团队分支：点段 / .trash 等保留项不能因 owner 权限而放行。"""
    root = tmp_path / "ws"
    (root / _owner_key() / "docs").mkdir(parents=True)
    _fake_root(monkeypatch, root)
    team_root = _patch_team_root(monkeypatch, tmp_path)
    target = team_root / "team-a" / ".trash" / "deleted-report.md"
    target.parent.mkdir(parents=True)
    target.write_text("deleted but secret", encoding="utf-8")

    with pytest.raises(svc.FileShareTargetError, match="不可分享"):
        await svc.create_share(
            _fake_db(),
            user_info=_team_user_info(_team_acl(owner=True)),
            raw_path=str(target),
        )


def test_directory_hide_name_uses_directory_placeholder():
    row = _make_row(
        share_kind="directory",
        file_name="秘密目录",
        file_ext="",
        mime_type="",
        viewer_options={"hide_name": True},
    )
    meta = svc.build_download_meta(row)
    assert meta["file_name"] == "共享目录"


@pytest.mark.asyncio
async def test_create_share_rejects_personal_symlink_directory(tmp_path: Path, monkeypatch):
    """个人相对路径指向软链目录时，必须在创建阶段就拦截（与访客侧根校验同口径）。"""
    root = tmp_path / "ws"
    user_root = root / _owner_key()
    real_dir = user_root / "real_site"
    real_dir.mkdir(parents=True)
    link_dir = user_root / "link_site"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    _fake_root(monkeypatch, root)

    with pytest.raises(svc.FileShareTargetError, match="软链"):
        await svc.create_share(
            _fake_db(),
            user_info={"user_id": "1", "username": "admin"},
            raw_path="link_site",
        )


@pytest.mark.asyncio
async def test_create_share_absolute_directory_rejects_intermediate_symlink(tmp_path: Path, monkeypatch):
    """绝对路径经过中间软链也会被 realpath 静默解引用；目录分享必须在创建时拒绝。"""
    root = tmp_path / "ws"
    user_root = root / _owner_key()
    real_dir = user_root / "real_site"
    (real_dir / "docs").mkdir(parents=True)
    link_dir = user_root / "link_site"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    _fake_root(monkeypatch, root)

    with pytest.raises(svc.FileShareTargetError, match="软链"):
        await svc.create_share(
            _fake_db(),
            user_info={"user_id": "1", "username": "admin"},
            raw_path=str(link_dir / "docs"),
        )


@pytest.mark.asyncio
async def test_create_share_absolute_directory_rejects_dotdot_after_symlink(tmp_path: Path, monkeypatch):
    """normpath 会提前吃掉 `link/..`，不能因此跳过对中间软链的检查。"""
    root = tmp_path / "ws"
    user_root = root / _owner_key()
    real_dir = user_root / "real_site"
    (real_dir / "docs").mkdir(parents=True)
    link_dir = user_root / "link_site"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    _fake_root(monkeypatch, root)

    with pytest.raises(svc.FileShareTargetError):
        await svc.create_share(
            _fake_db(),
            user_info={"user_id": "1", "username": "admin"},
            raw_path=f"{link_dir}/../real_site/docs",
        )


@pytest.mark.asyncio
async def test_has_conflicting_share_personal_filters_by_personal_scope():
    """个人 HTML 站点做冲突检查时必须限定 source_scope=personal，避免被同用户团队分享误拦。"""
    from unittest.mock import AsyncMock, MagicMock

    captured = {}

    async def fake_execute(stmt):
        captured["sql"] = str(stmt.compile())
        res = MagicMock()
        res.scalars.return_value.all.return_value = []
        return res

    db = _fake_db()
    db.execute = AsyncMock(side_effect=fake_execute)
    row = _make_row(source_scope="personal", rel_path="docs/index.html")

    has_conflict = await svc._has_conflicting_share(db, row=row, rel_path="docs/app.js")
    assert has_conflict is False
    assert "source_scope" in captured["sql"]


@pytest.mark.asyncio
async def test_list_directory_share_counts_view_only_for_root_without_index(
    tmp_path: Path, monkeypatch
):
    """无 index.html 的纯清单目录在根目录 GET 时计浏览次数；有 index.html 时交由 /site/ 计数。"""
    row, site = _seed_directory_share_tree(tmp_path, monkeypatch)
    (site / "index.html").unlink()
    db = _fake_db()

    await svc.list_directory_share(db, share_id=row.share_id, rel_path="", count=True)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_mark_source_state_batches_team_space_queries(tmp_path: Path, monkeypatch):
    """多条团队分享的 mark_source_state 只批量查一次团队空间表，避免 N+1。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    team_root = _patch_team_root(monkeypatch, tmp_path)
    (team_root / "team-a" / "docs").mkdir(parents=True)
    (team_root / "team-a" / "docs" / "a.md").write_text("a", encoding="utf-8")
    (team_root / "team-a" / "docs" / "b.md").write_text("b", encoding="utf-8")

    space = SimpleNamespace(id="sp-1", slug="team-a", status=1)
    result = MagicMock()
    result.scalars.return_value.all.return_value = [space]
    db = _fake_db()
    db.execute = AsyncMock(return_value=result)

    rows = [
        _team_row(share_id="s1", team_space_id="sp-1", rel_path="docs/a.md", file_size=1),
        _team_row(share_id="s2", team_space_id="sp-1", rel_path="docs/b.md", file_size=1),
    ]
    states = await svc.mark_source_state(db, rows)
    assert states["s1"]["source_missing"] is False
    assert states["s2"]["source_missing"] is False
    assert db.execute.await_count == 1


@pytest.mark.asyncio
async def test_directory_share_not_blocked_by_same_or_ancestor_revoked_or_secret_share():
    """同一目录存在历史作废/加密链接，或外层祖先目录有历史链接时，不能把新目录分享反杀成 404。"""
    from unittest.mock import AsyncMock, MagicMock

    current_row = _make_row(
        id=20,
        share_id="dir-new",
        share_kind="directory",
        rel_path="projects/site",
        access_mode="public",
    )
    other_rows = [
        # 同一目录的历史作废链接
        _make_row(
            id=10,
            share_id="dir-old-revoked",
            share_kind="directory",
            rel_path="projects/site",
            status="revoked",
        ),
        # 同一目录给另一组对象的加密链接
        _make_row(
            id=11,
            share_id="dir-old-secret",
            share_kind="directory",
            rel_path="projects/site",
            access_mode="secret",
        ),
        # 外层祖先目录的历史作废链接
        _make_row(
            id=12,
            share_id="ancestor-revoked",
            share_kind="directory",
            rel_path="projects",
            status="revoked",
        ),
    ]
    res = MagicMock()
    res.scalars.return_value.all.return_value = other_rows
    db = _fake_db()
    db.execute = AsyncMock(return_value=res)

    assert (
        await svc._has_conflicting_share(db, row=current_row, rel_path="projects/site/index.html")
        is False
    )


@pytest.mark.asyncio
async def test_directory_share_still_blocks_strict_child_secret_share():
    """严格落在当前目录子树内的单独加密文件或子目录，依然必须被冲突检查拦截。"""
    from unittest.mock import AsyncMock, MagicMock

    current_row = _make_row(
        id=20,
        share_id="dir-public",
        share_kind="directory",
        rel_path="projects/site",
        access_mode="public",
    )
    child_secret_file = _make_row(
        id=21,
        share_id="child-secret-file",
        share_kind="file",
        rel_path="projects/site/secret.pdf",
        access_mode="secret",
    )
    child_secret_dir = _make_row(
        id=22,
        share_id="child-secret-dir",
        share_kind="directory",
        rel_path="projects/site/private",
        access_mode="secret",
    )
    res = MagicMock()
    res.scalars.return_value.all.return_value = [child_secret_file, child_secret_dir]
    db = _fake_db()
    db.execute = AsyncMock(return_value=res)

    assert (
        await svc._has_conflicting_share(db, row=current_row, rel_path="projects/site/secret.pdf")
        is True
    )
    assert (
        await svc._has_conflicting_share(
            db, row=current_row, rel_path="projects/site/private/report.html"
        )
        is True
    )
    assert (
        await svc._has_conflicting_share(db, row=current_row, rel_path="projects/site/public.pdf")
        is False
    )
