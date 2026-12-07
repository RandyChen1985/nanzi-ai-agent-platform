"""文件分享的纯函数契约：路径归一、工作区拆分、内容指纹、越界拒绝。

这些函数是整套「不复制文件也能安全分享」的地基，任何一条退化都会直接变成越权读文件，
因此全部按单元测试覆盖，不依赖数据库与磁盘上的真实工作区。
"""

from pathlib import Path

import pytest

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
    """add 是同步的，commit / refresh 才是 await 的。"""
    from unittest.mock import AsyncMock, MagicMock

    db = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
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


async def test_create_share_rejects_team_space_with_actionable_message(tmp_path: Path, monkeypatch):
    """团队空间一期不支持链接分享（规格 §3 / §7），且文案要能指导下一步。

    早期落到「文件不在工作区目录内」，用户看不懂为什么自己的团队文件不能分享。
    """
    from app.utils.fs_access import get_team_root, TEAM_ROOT_DIR_NAME

    root = tmp_path / "ws"
    owner = _owner_key()
    (root / owner / "docs").mkdir(parents=True)
    _fake_root(monkeypatch, root)
    db = _fake_db()

    team_dir = Path(get_team_root()) / "pytest-team-share"
    team_dir.mkdir(parents=True, exist_ok=True)
    victim = team_dir / "report.md"
    victim.write_text("团队资料", encoding="utf-8")
    try:
        with pytest.raises(svc.FileShareTargetError, match="团队空间暂不支持链接分享"):
            await svc.create_share(
                db,
                user_info={"user_id": 1, "username": "admin"},
                raw_path=str(victim),
            )
        db.add.assert_not_called()
    finally:
        victim.unlink(missing_ok=True)
        team_dir.rmdir()
        # 护栏：只可能清自己命名空间下的目录
        assert TEAM_ROOT_DIR_NAME in str(team_dir)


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
