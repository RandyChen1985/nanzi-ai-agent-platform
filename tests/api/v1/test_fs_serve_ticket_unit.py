"""目录级签名托管（画布多文件 HTML）单测：票据、MIME、serve 处理器与越权拦截。

不依赖数据库 / Redis：票据只做 HMAC，serve 只读本地文件，路径根一律 monkeypatch。
"""

from __future__ import annotations

import os
import time
from urllib.parse import quote, urlsplit

import pytest
from fastapi import HTTPException
from starlette.responses import FileResponse

from app.api.v1.endpoints import fs as fs_module
from app.services import fs_serve_ticket as ticket_module


pytestmark = pytest.mark.no_infrastructure

PREFIX = "agent_workspaces/u1_alice/demo"


def _setup_site(tmp_path, monkeypatch):
    data_base = tmp_path / "data"
    demo = data_base / "agent_workspaces" / "u1_alice" / "demo"
    (demo / "css").mkdir(parents=True)
    (demo / "js").mkdir()
    (demo / "css" / "style.css").write_text("body{color:#111}", encoding="utf-8")
    (demo / "js" / "app.js").write_text("console.log('hi')", encoding="utf-8")
    (demo / "index.html").write_text(
        "<!doctype html><link rel=stylesheet href='./css/style.css'>", encoding="utf-8"
    )
    (demo / "data.json").write_text('{"rows": []}', encoding="utf-8")
    (demo / "logo.svg").write_text("<svg></svg>", encoding="utf-8")

    workspace = data_base / "agent_workspaces" / "u1_alice"
    (workspace / ".trash").mkdir(parents=True)
    (workspace / ".trash" / "secret.css").write_text("x", encoding="utf-8")
    (workspace / ".versions").mkdir(parents=True)
    (workspace / ".versions" / "old.css").write_text("x", encoding="utf-8")
    (workspace / "other.css").write_text("y", encoding="utf-8")

    monkeypatch.setattr(fs_module, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(ticket_module, "get_data_base_dir", lambda: str(data_base))
    monkeypatch.setattr(ticket_module, "_secret", lambda: b"unit-test-secret")
    return data_base, demo


def _ticket(prefix: str = PREFIX, ttl: int = 600) -> tuple[str, int]:
    exp = int(time.time()) + ttl
    return ticket_module.build_serve_ticket(prefix, exp), exp


# --------------------------------------------------------------------------- #
# 票据本身
# --------------------------------------------------------------------------- #
def test_ticket_covers_entry_dir_and_subdirs(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    for rel in ("index.html", "css/style.css", "js/app.js"):
        ticket = ticket_module.verify_serve_ticket(f"{PREFIX}/{rel}", exp, sig)
        assert ticket is not None and ticket.prefix == PREFIX
        assert ticket.real_root == os.path.realpath(str(tmp_path / "data" / PREFIX))


def test_ticket_rejects_other_dir_tampered_exp_and_expiry(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    # 同一工作区、但不在被签目录下
    assert ticket_module.verify_serve_ticket("agent_workspaces/u1_alice/other.css", exp, sig) is None
    # 前缀字符串只是前缀不够：兄弟目录 demo2 不能被 demo 的票据覆盖
    assert ticket_module.verify_serve_ticket(f"{PREFIX}2/index.html", exp, sig) is None
    # 篡改过期时间
    assert ticket_module.verify_serve_ticket(f"{PREFIX}/index.html", exp + 600, sig) is None
    # 换了签名
    tampered = sig[:-1] + ("0" if sig[-1] != "0" else "1")
    assert ticket_module.verify_serve_ticket(f"{PREFIX}/index.html", exp, tampered) is None
    # 已过期
    expired_sig, expired_exp = _ticket(ttl=-1)
    assert ticket_module.verify_serve_ticket(f"{PREFIX}/index.html", expired_exp, expired_sig) is None
    # 空签名
    assert ticket_module.verify_serve_ticket(f"{PREFIX}/index.html", exp, "") is None


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("index.html", "text/html"),
        ("about.htm", "text/html"),
        ("style.css", "text/css"),
        ("app.js", "text/javascript"),
        ("app.mjs", "text/javascript"),
        ("visits.json", "application/json"),
        ("logo.svg", "image/svg+xml"),
        ("logo.png", "image/png"),
        ("photo.jpeg", "image/jpeg"),
        ("font.woff2", "font/woff2"),
        ("core.wasm", "application/wasm"),
        ("app.js.map", "application/json"),
        ("archive.zip", "application/octet-stream"),
        ("noext", "application/octet-stream"),
    ],
)
def test_serve_mime_type_covers_frontend_assets(filename, expected):
    assert ticket_module.serve_mime_type(filename).split(";")[0] == expected


@pytest.mark.parametrize(
    "rel_path",
    [
        "agent_workspaces/u1_alice/.trash/secret.css",
        "agent_workspaces/u1_alice/.versions/old.css",
        "agent_workspaces/u1_alice/demo/.trash_meta.json",
        "agent_workspaces/u1_alice/demo/sub/.versions",
    ],
)
def test_platform_reserved_paths_are_blocked(rel_path):
    assert ticket_module.is_blocked_serve_path(rel_path) is True


def test_normal_site_paths_are_not_blocked():
    assert ticket_module.is_blocked_serve_path(f"{PREFIX}/index.html") is False
    assert ticket_module.is_blocked_serve_path(f"{PREFIX}/css/style.css") is False


# --------------------------------------------------------------------------- #
# serve 处理器
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_serve_returns_file_with_real_mime_and_private_cache(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    response = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{PREFIX}/css/style.css"
    )

    # 现在走 `StreamingResponse`（fd 校验后从同一 fd 出数据），不再用 FileResponse：
    # 后者会在 `__call__` 里按路径再 open 一次，等于把 TOCTOU 窗口还回来。
    from starlette.responses import StreamingResponse

    assert isinstance(response, StreamingResponse)
    assert response.media_type.startswith("text/css")
    assert response.headers["cache-control"] == "private, no-cache"
    # iframe 是 opaque origin：不显式给 ACAO，收敛 ALLOWED_ORIGINS 后模块脚本会被 CORS 拒
    assert response.headers["access-control-allow-origin"] == "null"


@pytest.mark.asyncio
async def test_serve_html_response_is_sandboxed(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    response = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{PREFIX}/index.html"
    )

    assert response.media_type.startswith("text/html")
    csp = response.headers["content-security-policy"]
    # 直接贴进新标签页也必须是沙箱化的，且不给 allow-same-origin
    assert "sandbox" in csp
    assert "allow-scripts" in csp
    assert "allow-same-origin" not in csp


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rel_path",
    [
        # 越出被签目录（同工作区兄弟文件）
        "agent_workspaces/u1_alice/other.css",
        # .. 外逃
        "agent_workspaces/u1_alice/demo/../../other.css",
        # 绝对路径
        "/etc/passwd",
    ],
)
async def test_serve_rejects_paths_outside_ticket(tmp_path, monkeypatch, rel_path):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(sig=sig, exp=exp, rel_path=rel_path)
    # 必须命中显式的路径闸门（403）；放宽到 404 会让「分支没进」也假绿
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_serve_rejects_directory(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(sig=sig, exp=exp, rel_path=f"{PREFIX}/css")
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_serve_rejects_reserved_dirs_even_with_valid_ticket(tmp_path, monkeypatch):
    """票据伪造到 .trash 也不能取删除副本：serve 侧必须独立硬拒。"""
    _setup_site(tmp_path, monkeypatch)
    exp = int(time.time()) + 600
    trash_prefix = "agent_workspaces/u1_alice/.trash"
    sig = ticket_module._signature(
        trash_prefix, ticket_module._prefix_real_root(trash_prefix), exp
    )

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(
            sig=sig, exp=exp, rel_path="agent_workspaces/u1_alice/.trash/secret.css"
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_serve_rejects_expired_ticket(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket(ttl=-1)

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(sig=sig, exp=exp, rel_path=f"{PREFIX}/index.html")
    assert exc.value.status_code == 403


# --------------------------------------------------------------------------- #
# 票据载荷（签发点）
# --------------------------------------------------------------------------- #
def test_ticket_payload_binds_entry_dir_and_signature_in_path(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)

    payload = fs_module._build_serve_ticket_payload(
        os.path.join(str(tmp_path / "data"), PREFIX, "index.html")
    )

    assert payload["prefix"] == PREFIX
    # 签名必须在路径里：相对引用会把 query 丢掉（见设计文档不变量 2）
    parts = urlsplit(payload["entry_url"])
    assert parts.query == ""
    assert payload["entry_url"].startswith("/api/v1/chat/fs/serve/")
    assert payload["entry_url"].endswith(f"/{PREFIX}/index.html")
    assert payload["base_url"] == payload["entry_url"].rsplit("/", 1)[0]
    assert payload["expires_at"] > int(time.time())

    # URL 片段能反解并通过 serve 侧校验：签名段 + 过期段 + 相对路径
    segments = payload["entry_url"].split("/")
    # ['', 'api', 'v1', 'chat', 'fs', 'serve', '<sig>', '<exp>', 'agent_workspaces', ...]
    sig, exp = segments[6], int(segments[7])
    rel_path = "/".join(segments[8:])
    verified = ticket_module.verify_serve_ticket(rel_path, exp, sig)
    assert verified is not None and verified.prefix == PREFIX


def test_ticket_payload_rejects_file_at_data_root(tmp_path, monkeypatch):
    data_base, _ = _setup_site(tmp_path, monkeypatch)
    (data_base / "loose.html").write_text("<html></html>", encoding="utf-8")

    with pytest.raises(HTTPException) as exc:
        fs_module._build_serve_ticket_payload(str(data_base / "loose.html"))
    assert exc.value.status_code == 403


def test_ticket_payload_rejects_path_outside_data_root(tmp_path, monkeypatch):
    _setup_site(tmp_path, monkeypatch)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "index.html").write_text("<html></html>", encoding="utf-8")

    with pytest.raises(HTTPException) as exc:
        fs_module._build_serve_ticket_payload(str(outside / "index.html"))
    assert exc.value.status_code == 403


# --------------------------------------------------------------------------- #
# 路由装配：serve 必须免鉴权（iframe 带不了 Cookie），签发必须鉴权
# --------------------------------------------------------------------------- #
def test_serve_endpoint_takes_no_auth_dependency():
    import inspect

    # 只吃路径参数；一旦加了 user_info=Depends(require_api_key)，iframe 里必然 401
    assert list(inspect.signature(fs_module.serve_workspace_file).parameters) == [
        "sig",
        "exp",
        "rel_path",
    ]


def test_serve_router_is_mounted_outside_the_secured_chain():
    import app.api.v1.api as api_mod

    def originals(router):
        return [getattr(route, "original_router", None) for route in router.routes]

    # 挂在不带鉴权链的 v1_router 上……
    assert fs_module.serve_router in originals(api_mod.v1_router)
    # ……且没有被塞进 v1_secured（那里有 require_api_key + verify_v1_api_access）
    assert fs_module.serve_router not in originals(api_mod.v1_secured)


def test_ticket_endpoint_requires_user_info():
    import inspect

    params = inspect.signature(fs_module.create_serve_ticket).parameters
    assert "user_info" in params


# --------------------------------------------------------------------------- #
# 源码契约：签名必须在路径段、serve 不挂鉴权链、TTL 与密钥隔离
# --------------------------------------------------------------------------- #
def _repo_source(path: str) -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parents[3] / path).read_text(encoding="utf-8")


def test_serve_route_is_path_signed_not_query_signed():
    fs_source = _repo_source("app/api/v1/endpoints/fs.py")

    # 相对引用会丢掉 query，签名只能放路径段
    assert '@serve_router.get(\n    "/serve/{sig}/{exp}/{rel_path:path}"' in fs_source
    # 验签走线程池（逐级 realpath + HMAC 是同步磁盘调用，不能卡事件循环）
    assert "run_in_threadpool(verify_serve_ticket, rel_path, exp, sig)" in fs_source
    # 回收站 / 历史版本在 serve 侧独立硬拒（签名只证明签发时过了 ACL）
    assert "is_blocked_serve_path(normalized)" in fs_source


def test_serve_router_is_not_wired_into_the_secured_router():
    api_source = _repo_source("app/api/v1/api.py")

    assert 'v1_router.include_router(fs.serve_router, prefix="/chat/fs"' in api_source
    secured_block = api_source.split("v1_secured.include_router(fs.router")[0]
    assert "serve_router" not in secured_block


def test_ticket_uses_short_ttl_and_domain_separated_secret():
    ticket_source = _repo_source("app/services/fs_serve_ticket.py")

    assert "SERVE_TICKET_TTL_SECONDS = 600" in ticket_source
    # 与产物下载 token 同源，但必须域隔离，两种 token 不能互相顶用
    assert 'ARTIFACT_TOKEN_SECRET' in ticket_source
    assert '_TICKET_DOMAIN = "fs-serve:v1"' in ticket_source
    assert "hmac.compare_digest" in ticket_source


def test_ticket_url_is_percent_encoded_and_round_trips(tmp_path, monkeypatch):
    """中文 / 空格目录名：URL 要逐段编码，解回来仍能通过 serve 侧校验。"""
    from urllib.parse import unquote

    data_base, _ = _setup_site(tmp_path, monkeypatch)
    cn_dir = data_base / "agent_workspaces" / "u1_alice" / "元旦 活动"
    cn_dir.mkdir(parents=True)
    (cn_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    payload = fs_module._build_serve_ticket_payload(str(cn_dir / "index.html"))

    assert "%E5%85%83%E6%97%A6" in payload["entry_url"]  # 元旦
    assert "%20" in payload["entry_url"]

    segments = payload["entry_url"].split("/")
    sig, exp = segments[6], int(segments[7])
    rel_path = "/".join(unquote(part) for part in segments[8:])
    verified = ticket_module.verify_serve_ticket(rel_path, exp, sig)
    assert verified is not None and verified.prefix == payload["prefix"]


@pytest.mark.asyncio
async def test_serve_reads_non_ascii_path(tmp_path, monkeypatch):
    data_base, _ = _setup_site(tmp_path, monkeypatch)
    cn_dir = data_base / "agent_workspaces" / "u1_alice" / "元旦 活动"
    cn_dir.mkdir(parents=True)
    (cn_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    prefix = "agent_workspaces/u1_alice/元旦 活动"
    sig, exp = _ticket(prefix=prefix)

    response = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{prefix}/index.html"
    )
    assert response.media_type.startswith("text/html")


@pytest.mark.asyncio
async def test_ticket_endpoint_mints_payload_after_acl(tmp_path, monkeypatch):
    """签发端点：寻址 / ACL / 软链约束都通过后，返回可直接喂给 iframe 的载荷。"""
    data_base, demo = _setup_site(tmp_path, monkeypatch)

    async def fake_workspace_root(**kwargs):
        return str(data_base)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_workspace_root,
    )
    # ACL 判定本身由 test_fs_security_unit.py 覆盖，这里只验证接线与载荷
    monkeypatch.setattr(
        fs_module,
        "_resolve_fs_file_path",
        lambda path, conversation_id, user_info, **kwargs: str(demo / "index.html"),
    )
    monkeypatch.setattr(fs_module, "_assert_workspace_symlink_contained", lambda path: None)
    # 目录级 ACL 由 `_assert_serve_dir_readable` 负责（下面有用例单独覆盖），这里只验证接线
    monkeypatch.setattr(fs_module, "is_path_allowed", lambda path, user: True)
    monkeypatch.setattr(fs_module, "is_team_fs_path", lambda path: False)

    response = await fs_module.create_serve_ticket(
        fs_module.ServeTicketRequest(path=str(demo / "index.html")),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        db=None,
    )

    data = response.data
    assert data.prefix == PREFIX
    assert data.entry_url.endswith(f"/{PREFIX}/index.html")
    assert data.base_url == data.entry_url.rsplit("/", 1)[0]
    assert data.expires_at > int(time.time())


@pytest.mark.asyncio
async def test_ticket_endpoint_accepts_ref_only(tmp_path, monkeypatch):
    """团队最近更新的 HTML 只有 ref，没有服务器绝对路径，也要能换目录票据。"""
    data_base, demo = _setup_site(tmp_path, monkeypatch)
    captured: dict[str, object] = {}

    async def fake_require_target(ref, path, user_info, db):
        captured["ref"] = ref
        captured["path"] = path
        return str(demo / "index.html")

    async def fake_workspace_root(**kwargs):
        return str(data_base)

    monkeypatch.setattr(fs_module, "_require_target_path", fake_require_target)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_workspace_root,
    )
    monkeypatch.setattr(
        fs_module,
        "_resolve_fs_file_path",
        lambda path, conversation_id, user_info, **kwargs: str(demo / "index.html"),
    )
    monkeypatch.setattr(fs_module, "_assert_workspace_symlink_contained", lambda path: None)
    monkeypatch.setattr(fs_module, "is_path_allowed", lambda path, user: True)
    monkeypatch.setattr(fs_module, "is_team_fs_path", lambda path: False)

    response = await fs_module.create_serve_ticket(
        fs_module.ServeTicketRequest(ref="team/sp-1/demo/index.html"),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        db=None,
    )

    assert captured == {"ref": "team/sp-1/demo/index.html", "path": None}
    assert response.data.entry_url.endswith(f"/{PREFIX}/index.html")
    assert response.data.base_url == response.data.entry_url.rsplit("/", 1)[0]


@pytest.mark.asyncio
async def test_serve_svg_response_is_sandboxed(tmp_path, monkeypatch):
    """SVG 也是可执行文档：不带 CSP sandbox 时，直接打开签名 URL 就是同源 XSS。"""
    data_base, demo = _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    response = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{PREFIX}/logo.svg"
    )

    assert response.media_type.startswith("image/svg+xml")
    csp = response.headers["content-security-policy"]
    assert "sandbox" in csp
    assert "allow-same-origin" not in csp


@pytest.mark.asyncio
async def test_serve_text_assets_declare_real_charset(tmp_path, monkeypatch):
    """工作区里 GBK 存盘的 HTML / CSS 不能被硬写成 utf-8（中文会变乱码）。"""
    data_base, demo = _setup_site(tmp_path, monkeypatch)
    (demo / "gbk.html").write_bytes("<html><body>中文标题</body></html>".encode("gbk"))
    (demo / "gbk.css").write_bytes('body{font-family:"微软雅黑"}'.encode("gbk"))
    sig, exp = _ticket()

    html = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{PREFIX}/gbk.html"
    )
    css = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{PREFIX}/gbk.css"
    )

    assert "charset=utf-8" not in html.media_type
    assert "charset=" in html.media_type
    assert "charset=" in css.media_type
    assert html.media_type.split("charset=")[1].strip() in {"gb18030", "gbk", "gb2312"}


@pytest.mark.asyncio
async def test_serve_plain_ascii_assets_do_not_invent_charset(tmp_path, monkeypatch):
    """纯 ASCII 前缀探测不出结论时不声明 charset（与 /preview 同一口径）。"""
    data_base, demo = _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    js = await fs_module.serve_workspace_file(sig=sig, exp=exp, rel_path=f"{PREFIX}/js/app.js")

    assert js.media_type == "text/javascript"


@pytest.mark.asyncio
@pytest.mark.parametrize("rel_path", [f"{PREFIX}/\x00", f"{PREFIX}/\x00.html", f"{PREFIX}/a\x01b"])
async def test_serve_rejects_control_characters_without_500(tmp_path, monkeypatch, rel_path):
    """`os.path.realpath("\\x00…")` 抛 ValueError：免鉴权端点不能因此 500。"""
    _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(sig=sig, exp=exp, rel_path=rel_path)
    assert exc.value.status_code == 403


# --------------------------------------------------------------------------- #
# 目录级签名的边界：物理目录绑定 + 目录整体可读
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_ticket_binds_physical_directory_so_symlink_swap_is_rejected(tmp_path, monkeypatch):
    """P0：把被签目录换成软链后，票据必须失效（否则可读 data 下任意已知路径）。

    只签「相对路径字符串」时，serve 侧重新 realpath 会跟着软链走，`data/team/**`、
    `.trash`、`.versions` 全部可读。签名覆盖签发时的真实路径后，换目录必然对不上。
    """
    data_base, demo = _setup_site(tmp_path, monkeypatch)
    sig, exp = _ticket()

    # 换目录之前：正常
    assert ticket_module.verify_serve_ticket(f"{PREFIX}/index.html", exp, sig) is not None

    target = data_base / "agent_workspaces" / "u2_bob" / "private"
    target.mkdir(parents=True)
    (target / "salary.html").write_text("BOB PRIVATE", encoding="utf-8")

    victim = data_base / PREFIX
    victim.rename(victim.parent / "demo_real")
    victim.symlink_to(target, target_is_directory=True)

    # 换目录之后：同一张票据不再能验过
    assert ticket_module.verify_serve_ticket(f"{PREFIX}/salary.html", exp, sig) is None

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(
            sig=sig, exp=exp, rel_path=f"{PREFIX}/salary.html"
        )
    assert exc.value.status_code == 403


def test_mint_requires_whole_directory_readable(monkeypatch):
    """只授权单个文件的团队场景：目录级票据会把它放大成整目录可读，必须拒绝。"""
    monkeypatch.setattr(fs_module, "is_path_allowed", lambda path, user: True)
    monkeypatch.setattr(fs_module, "is_team_fs_path", lambda path: True)
    monkeypatch.setattr(fs_module, "team_path_permission", lambda path, user: None)

    with pytest.raises(HTTPException) as exc:
        fs_module._assert_serve_dir_readable("/data/team/acme/docs", {"user_id": 1})
    assert exc.value.status_code == 403


def test_mint_allows_directory_with_content_permission(monkeypatch):
    monkeypatch.setattr(fs_module, "is_path_allowed", lambda path, user: True)
    monkeypatch.setattr(fs_module, "is_team_fs_path", lambda path: True)
    monkeypatch.setattr(fs_module, "team_path_permission", lambda path, user: "read")

    fs_module._assert_serve_dir_readable("/data/team/acme/docs", {"user_id": 1})


@pytest.mark.asyncio
async def test_serve_responses_are_not_given_x_frame_options():
    """嵌入形态下画布 iframe 的祖先链含第三方站点：加了 XFO 就会被浏览器拒掉（白屏）。"""
    from app.core.middleware import SecurityHeadersMiddleware

    async def inner_app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/html; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": b"<html></html>"})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def call_path(path: str) -> dict:
        captured: dict = {}

        async def send(message):
            if message["type"] == "http.response.start":
                captured.update(
                    {key.decode().lower(): value.decode() for key, value in message["headers"]}
                )

        app = SecurityHeadersMiddleware(inner_app)
        await app(
            {"type": "http", "path": path, "scheme": "http", "headers": [], "method": "GET"},
            receive,
            send,
        )
        return captured

    serve_headers = await call_path("/api/v1/chat/fs/serve/9f2c/1765596600/a/index.html")
    assert "x-frame-options" not in serve_headers

    # 普通页面仍然按原策略加 XFO（不能顺手把全站防护删了）
    page_headers = await call_path("/dashboard/chat")
    assert page_headers["x-frame-options"] == "SAMEORIGIN"


@pytest.mark.asyncio
async def test_serve_route_decodes_paths_through_asgi(tmp_path, monkeypatch):
    """真实路由层回归：Starlette 解码后的 `%2e%2e` / `%2f` / 中文 / `%00` 行为。

    前面的用例都直接调 handler，绕过了路由与百分号解码；这一条走完整 ASGI 栈，
    防止「换个写法就能绕过闸门」的回归。
    """
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    data_base, demo = _setup_site(tmp_path, monkeypatch)
    cn_dir = data_base / "agent_workspaces" / "u1_alice" / "元旦 活动"
    cn_dir.mkdir(parents=True)
    (cn_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    prefix = "agent_workspaces/u1_alice/demo"
    sig, exp = _ticket()
    cn_prefix = "agent_workspaces/u1_alice/元旦 活动"
    cn_sig, cn_exp = _ticket(prefix=cn_prefix)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ok = await client.get(f"/api/v1/chat/fs/serve/{sig}/{exp}/{prefix}/index.html")
        traversal = await client.get(f"/api/v1/chat/fs/serve/{sig}/{exp}/{prefix}/%2e%2e/other.css")
        encoded_slash = await client.get(f"/api/v1/chat/fs/serve/{sig}/{exp}/{prefix}%2fother.css")
        nul = await client.get(f"/api/v1/chat/fs/serve/{sig}/{exp}/{prefix}/%00")
        chinese = await client.get(
            f"/api/v1/chat/fs/serve/{cn_sig}/{cn_exp}/"
            + "/".join(quote(part) for part in cn_prefix.split("/"))
            + "/index.html"
        )

    assert ok.status_code == 200
    assert traversal.status_code == 403
    assert encoded_slash.status_code in (403, 404)
    assert nul.status_code == 403
    assert chinese.status_code == 200


# --------------------------------------------------------------------------- #
# 点文件口径：canvas 目录预览与分享 /site/ 的共同底线
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rel_name", [".env", ".env.local", ".gitignore", ".npmrc", ".hidden/site.css"]
)
async def test_serve_refuses_dot_files_and_dot_dirs(tmp_path, monkeypatch, rel_name):
    """点文件从来不是网页资源，却常放密钥：签名 URL 会进截图/日志，必须一律拒。"""
    _setup_site(tmp_path, monkeypatch)
    target = tmp_path / "data" / PREFIX / rel_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("SECRET=1", encoding="utf-8")
    sig, exp = _ticket()

    with pytest.raises(HTTPException) as exc:
        await fs_module.serve_workspace_file(sig=sig, exp=exp, rel_path=f"{PREFIX}/{rel_name}")
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_serve_still_allows_non_whitelisted_extension_as_attachment(tmp_path, monkeypatch):
    """非点文件但不在 MIME 表里的资源（`.glb` / `.data` / `.bin`）仍以附件下发。

    这是与分享 `/site/` 的**有意差异**：`/serve` 只发给文件属主自己的浏览器，
    按白名单卡死会误伤 3D 模型、wasm 数据包这类真实站点资源；受众是访客的 `/site/`
    才需要白名单。
    """
    _setup_site(tmp_path, monkeypatch)
    (tmp_path / "data" / PREFIX / "model.glb").write_bytes(b"glTF")
    sig, exp = _ticket()

    response = await fs_module.serve_workspace_file(
        sig=sig, exp=exp, rel_path=f"{PREFIX}/model.glb"
    )
    assert response.media_type == "application/octet-stream"
    assert response.headers["content-disposition"] == "attachment"


def test_reserved_names_stay_in_sync_with_shared_constant():
    """`ALWAYS_HIDDEN_DOT_NAMES` 与静态资源保留项共用一份，别又各写一份。"""
    from app.utils.static_asset_mime import BLOCKED_ASSET_SEGMENTS
    from app.utils.fs_trash import TRASH_DIR_NAME

    assert TRASH_DIR_NAME in BLOCKED_ASSET_SEGMENTS
    assert fs_module.ALWAYS_HIDDEN_DOT_NAMES == frozenset(
        name.casefold() for name in BLOCKED_ASSET_SEGMENTS
    )


def test_path_within_root_rejects_slash_root():
    """`parent="/"` 时 rstrip 会得到空串，任何绝对路径都会「命中」——必须拒绝。"""
    assert fs_module._is_path_within_root("/", "/etc/passwd") is False
    assert fs_module._is_path_within_root("/data", "/data/a/b.css") is True
    assert fs_module._is_path_within_root("/data", "/data2/b.css") is False


# --------------------------------------------------------------------------- #
# 审计：能力签名不落库、文件流不抓响应体、endpoint 不超列宽
# --------------------------------------------------------------------------- #
def test_audit_endpoint_label_redacts_signature_and_fits_column():
    from app.core.middleware import _AUDIT_ENDPOINT_MAX, _safe_endpoint_label

    label = _safe_endpoint_label(
        "/api/v1/chat/fs/serve/AbCdEf123456/1765596600/agent_workspaces/u1/demo/index.html"
    )
    assert "<sig>" in label
    assert "AbCdEf123456" not in label

    long_label = _safe_endpoint_label("/api/v1/share/file/x/site/" + "a" * 600)
    assert len(long_label) <= _AUDIT_ENDPOINT_MAX


def test_file_stream_paths_skip_body_capture():
    from app.core.middleware import _is_file_stream_path

    # 这两个前缀的响应体就是文件内容：抓了等于把每份内容副本写进审计表
    assert _is_file_stream_path("/api/v1/chat/fs/serve/sig/1/a/index.html") is True
    assert _is_file_stream_path("/api/v1/share/file/sid/site/css/s.css") is True
    # 普通接口仍要抓
    assert _is_file_stream_path("/api/v1/chat/fs/preview") is False
    assert _is_file_stream_path("/api/v1/chat/completions") is False


@pytest.mark.parametrize("exp_offset", [0, -1])
def test_expired_or_equal_exp_is_rejected(tmp_path, monkeypatch, exp_offset):
    """`exp == now` 也算过期；顺带挡住「比签发策略更长」的票据。"""
    _setup_site(tmp_path, monkeypatch)
    now = int(time.time())
    sig = ticket_module.build_serve_ticket(PREFIX, now + exp_offset)
    assert (
        ticket_module.verify_serve_ticket(
            f"{PREFIX}/index.html", now + exp_offset, sig, now=now
        )
        is None
    )


@pytest.mark.asyncio
async def test_require_target_path_resolves_team_ref_from_acl_snapshot(tmp_path, monkeypatch):
    """ref-only 票据走真实 ref 解析：team/<space_id>/... 必须由 ACL 快照定位到磁盘。

    以前只有把 `_require_target_path` 整体替身的契约测试；这条不替换 ref 解析链，
    防止 `serve-ticket` 真实路径解析/快照读取回归时测试仍然全绿。
    """
    from app.utils import fs_access

    data_base = tmp_path / "data"
    team_root = data_base / "team"
    slug = "team-slug"
    target = team_root / slug / "demo" / "index.html"
    target.parent.mkdir(parents=True)
    target.write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_base))

    user_info = {
        "user_id": 1,
        "user_name": "alice",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-1": {
                    "slug": slug,
                    "name": "demo",
                    "owner": True,
                    "prefixes": {"": "write"},
                }
            }
        },
    }

    resolved = await fs_module._require_target_path(
        "team/sp-1/demo/index.html", None, user_info, None
    )

    assert resolved == str(target)


# --------------------------------------------------------------------------- #
# AI 产物目录票据（artifact_id 寻址）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_ticket_endpoint_accepts_artifact_id_for_owned_artifact(tmp_path, monkeypatch):
    """客户端只给产物 ID 时，按归属反查工作区真实路径换目录票据（忽略客户端 path）。"""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    data_base, demo = _setup_site(tmp_path, monkeypatch)
    captured: dict[str, object] = {}
    artifact_id = "a" * 32
    artifact_file = str(demo / "index.html")

    async def fake_workspace_root(**kwargs):
        return str(data_base)

    def fake_resolve_fs_file_path(path, conversation_id, user_info, **kwargs):
        captured["path"] = path
        captured["conversation_id"] = conversation_id
        return artifact_file

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_workspace_root,
    )
    monkeypatch.setattr(fs_module, "_resolve_fs_file_path", fake_resolve_fs_file_path)
    monkeypatch.setattr(fs_module, "_assert_workspace_symlink_contained", lambda path: None)
    monkeypatch.setattr(fs_module, "is_path_allowed", lambda path, user: True)
    monkeypatch.setattr(fs_module, "is_team_fs_path", lambda path: False)

    db = AsyncMock()
    db.get = AsyncMock(
        return_value=SimpleNamespace(
            id=artifact_id,
            owner_user_id=1,
            storage_path=artifact_file,
            conversation_id="conv-1",
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        )
    )

    response = await fs_module.create_serve_ticket(
        fs_module.ServeTicketRequest(artifact_id=artifact_id, path="/etc/passwd"),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        db=db,
    )

    assert captured == {"path": artifact_file, "conversation_id": "conv-1"}
    assert response.data.prefix == PREFIX
    assert response.data.entry_url.endswith(f"/{PREFIX}/index.html")


@pytest.mark.asyncio
async def test_ticket_endpoint_rejects_foreign_expired_or_missing_artifact(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    data_base, demo = _setup_site(tmp_path, monkeypatch)
    artifact_file = str(demo / "index.html")
    calls: list[str] = []

    async def fake_workspace_root(**kwargs):
        return str(data_base)

    def fake_resolve_fs_file_path(path, conversation_id, user_info, **kwargs):
        calls.append(str(path))
        return artifact_file

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_workspace_root,
    )
    monkeypatch.setattr(fs_module, "_resolve_fs_file_path", fake_resolve_fs_file_path)
    monkeypatch.setattr(fs_module, "_assert_workspace_symlink_contained", lambda path: None)
    monkeypatch.setattr(fs_module, "is_path_allowed", lambda path, user: True)
    monkeypatch.setattr(fs_module, "is_team_fs_path", lambda path: False)

    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    artifact_id = "b" * 32
    cases = [
        SimpleNamespace(
            owner_user_id=2,
            storage_path=artifact_file,
            conversation_id=None,
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        ),
        SimpleNamespace(
            owner_user_id=1,
            storage_path=artifact_file,
            conversation_id=None,
            expires_at=datetime.now(timezone.utc) - timedelta(days=1),
        ),
        None,
    ]
    for record in cases:
        db = AsyncMock()
        db.get = AsyncMock(return_value=record)
        with pytest.raises(HTTPException) as exc:
            await fs_module.create_serve_ticket(
                fs_module.ServeTicketRequest(artifact_id=artifact_id),
                user_info=user_info,
                db=db,
            )
        assert exc.value.status_code == 404
    assert calls == []
