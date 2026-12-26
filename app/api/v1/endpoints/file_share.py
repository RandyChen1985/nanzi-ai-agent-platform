"""访客视角的文件分享接口（免鉴权）。

三条路径都挂在 ``public_router``（不经 ``require_api_key``）：

- ``GET /{share_id}``          元信息（文件名、大小、有效期），不含磁盘路径，因此不计数；
- ``POST /{share_id}/unlock``  校验访问密码，签发短期令牌；
- ``GET /{share_id}/download`` 校验通过后返回 ``FileResponse``，成功即 +1 下载计数。

与会话分享（``share.py``）同一套对外语义：失效统一 404、响应头带 ``X-Robots-Tag``
防收录、能从登录态认出分享人本人时免密码。

**安全边界**：下载路径只来自分享记录，绝不接受请求里的路径参数。记录里的路径还要再经
``resolve_share_abs_path`` 复核一次是否仍在分享人目录内（防目录被换成符号链接），并对内容
做 sha256 比对——文件一旦被改写就拒绝，这正是「不复制文件也能冻结内容」的实现方式。

``content_mode = live`` 的分享**跳过**上面这一步 sha256 比对（实时跟随是它的目的），
但归属复核、密码、有效期、作废、``allow_download`` 全部照常：实时模式换的是内容策略，
不是权限。``viewer_options`` 的裁剪已在 service 的 ``build_download_meta`` 里完成，
本层只做「异常 → 状态码」与「meta → 响应头」两件事，不再有任何地方读原始值。
"""

from __future__ import annotations

import logging
import os
import urllib.parse
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import get_db_session
from app.schemas.response import StandardResponse
from starlette.concurrency import run_in_threadpool

from app.services import file_share_service as share_service
from app.api.v1.endpoints.share import (
    GONE_DETAIL,
    NOINDEX_HEADERS,
    _client_ip,
    _optional_viewer_user_id,
)
from app.utils.safe_file_response import fd_stream_response, open_verified_file
from app.utils.static_asset_mime import SANDBOXED_DOCUMENT_TYPES
from app.utils.static_asset_mime import serve_mime_type as static_serve_mime_type
from app.utils.static_asset_mime import with_charset_fd

logger = logging.getLogger(__name__)

public_router = APIRouter()


class UnlockPayload(BaseModel):
    """解锁请求体：只收访问密码。"""

    secret: str


@public_router.get(
    "/{share_id}",
    response_model=StandardResponse[Dict[str, Any]],
    summary="文件分享元信息",
)
async def get_share_meta(
    share_id: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
):
    """访客页首屏：文件名、大小、剩余有效期；**不含磁盘路径**，也不计数。"""
    response.headers.update(NOINDEX_HEADERS)
    viewer_user_id = await _optional_viewer_user_id(request, db)
    try:
        return StandardResponse(
            data=await share_service.publish_public_meta(
                db, share_id, viewer_user_id=viewer_user_id
            )
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc


@public_router.api_route(
    "/{share_id}/directory",
    methods=["GET", "HEAD"],
    response_model=StandardResponse[Dict[str, Any]],
    summary="目录分享：相对分享根的文件清单",
)
async def list_shared_directory(
    share_id: str,
    request: Request,
    response: Response,
    path: str = Query(default="", description="相对分享根的目录路径；空串=根目录"),
    token: Optional[str] = Query(default=None, description="解锁令牌；也可用请求头 X-Share-Token"),
    db: AsyncSession = Depends(get_db_session),
):
    """目录分享的文件清单（同时支持 HEAD 探测且不计浏览次数）。

    密码 / 有效期 / 团队撤权复核都复用 `_authorize` 同一道闸门；路径只能是相对分享根的
    子目录，`..` / 绝对路径 / 点文件 / 保留项在 service 里一律拒绝。
    """
    response.headers.update(NOINDEX_HEADERS)
    is_head = request.method == "HEAD"
    try:
        data = await share_service.list_directory_share(
            db,
            share_id=share_id,
            rel_path=path,
            token=token or request.headers.get("x-share-token"),
            viewer_user_id=await _optional_viewer_user_id(request, db),
            count=not is_head,
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(status_code=401, detail="需要访问密码", headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareTargetError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    if is_head:
        return Response(status_code=200, headers=dict(NOINDEX_HEADERS))
    return StandardResponse(data=data)


@public_router.post(
    "/{share_id}/unlock",
    response_model=StandardResponse[Dict[str, Any]],
    summary="解锁文件分享",
)
async def unlock_share(
    share_id: str,
    payload: UnlockPayload,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
):
    """校验访问密码并签发短期令牌；失败次数由 Redis 限流兜住。"""
    response.headers.update(NOINDEX_HEADERS)
    try:
        token, expires_in = await share_service.unlock_share(
            db, share_id=share_id, secret=payload.secret, client_ip=_client_ip(request)
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareRateLimitedError as exc:
        raise HTTPException(
            status_code=429, detail="尝试次数过多，请稍后再试", headers=NOINDEX_HEADERS
        ) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(
            status_code=401, detail="访问密码不正确", headers=NOINDEX_HEADERS
        ) from exc
    except ValueError as exc:
        # public 分享本身不需要解锁：这是调用方的用法错误，不是访客的密码错误
        raise HTTPException(status_code=400, detail=str(exc), headers=NOINDEX_HEADERS) from exc
    return StandardResponse(data={"token": token, "expires_in": expires_in})


def _transport_media_type(meta: Dict[str, Any]) -> str:
    """传输用的 ``Content-Type``：**不看展示裁剪**，只要文件本身能被渲染。

    为什么不能直接用 ``meta["mime_type"] or "application/octet-stream"``：`hide_meta`
    之类展示开关一旦把 mime 裁掉（现在是裁 `file_size`，但将来可能有人加回来），
    兜底值会让 HTML / PDF 的 iframe 在 ``nosniff`` 下不渲染——「纯净页」恰好是
    `hide_meta + 不允许下载`，两者叠加访客就**完全看不到内容**了。

    这里按扩展名重新推一次：扩展名是渲器等件的依据（`preview_kind` 就由它算），
    用它的函数值当 Content-Type 不泄露任何新东西。
    """
    mime = str(meta.get("mime_type") or "")
    if mime:
        return mime
    file_ext = str(meta.get("file_ext") or "")
    return share_service.guess_mime_type(f"x{file_ext}", file_ext)


def _ascii_filename_fallback(file_name: str) -> str:
    """生成仅含可打印 ASCII 字符的文件名兜底，过滤控制字符（如 CR/LF/NUL）与引号反斜杠。"""
    cleaned = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in str(file_name or "")
    ).strip()
    return cleaned or "file"


def _content_disposition(file_name: str) -> str:
    """中文文件名必须走 RFC 5987：``filename*`` 带 UTF-8 百分号编码。

    同时保留 ASCII 兜底 ``filename``，极老的客户端至少能拿到一个不含乱码的近似名。
    """
    fallback = _ascii_filename_fallback(file_name)
    encoded = urllib.parse.quote(file_name, safe="")
    return f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'


def _inline_disposition(file_name: str) -> str:
    """在线预览用 ``inline``：浏览器直接渲染，不弹下载框。"""
    fallback = _ascii_filename_fallback(file_name)
    encoded = urllib.parse.quote(file_name, safe="")
    return f'inline; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'


#: 允许以 ``inline`` 返回的呈现类型。
#:
#: 其余类型（``download`` / ``text``）一律强制 ``attachment``：``/raw`` 不看
#: ``preview_kind`` 就把原始字节吐出去，而 ``.xhtml`` 的扩展名不在文本清单里、被判成
#: ``download``——若仍以 ``inline`` + ``application/xhtml+xml`` 返回，访客（含管理员）
#: 直接打开这个免鉴权地址，脚本就运行在平台源下，属于存储型 XSS。
#: 前端对 ``text`` 走 ``/text``、对 ``download`` 走 ``/download``，不受此限制影响。
_INLINE_PREVIEW_KINDS: tuple[str, ...] = ("html", "svg", "image", "pdf")


def _preview_headers(meta: Dict[str, Any]) -> Dict[str, str]:
    """按 preview_kind 给响应头。

    **html/svg 必须带 CSP sandbox**：这是「允许页面内的脚本运行、但拿不到平台身份」的关键。
    只靠外层 ``<iframe sandbox>`` 是不够的——访客把 iframe 地址复制到地址栏直接打开，
    属性就绕过了，而响应头依然生效。

    ``file_name`` 取的是 meta 里的值：``hide_name`` 时 service 已经把它换成了
    ``共享文件.<ext>``，所以预览页的 disposition 与落地页标题一致，不会在响应头里
    把想藏的原文件名漏出去。
    """
    kind = meta.get("preview_kind") or "download"
    file_name = meta.get("file_name") or "file"
    headers: Dict[str, str] = {
        **NOINDEX_HEADERS,
        "Content-Disposition": (
            _inline_disposition(file_name)
            if kind in _INLINE_PREVIEW_KINDS
            else _content_disposition(file_name)
        ),
    }
    if kind == "html":
        headers["Content-Security-Policy"] = share_service.HTML_SANDBOX_CSP
    elif kind == "svg":
        headers["Content-Security-Policy"] = share_service.SVG_SANDBOX_CSP
    elif kind not in ("image", "pdf"):
        # 兜底：任何解析不到可渲染类型的字节（`.xml` / `.xhtml` / `.mht` …）
        # 即便中间层把 disposition 摘掉，也拿不到平台身份与同源能力。
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return headers


@public_router.api_route(
    "/{share_id}/raw",
    methods=["GET", "HEAD"],
    summary="在线预览：以 inline 方式返回原始字节",
    response_class=FileResponse,
    response_model=None,
)
async def preview_shared_file(
    share_id: str,
    request: Request,
    response: Response,
    token: Optional[str] = Query(default=None, description="解锁令牌；也可用请求头 X-Share-Token"),
    db: AsyncSession = Depends(get_db_session),
):
    """HTML / 图片 / PDF / SVG 的页内渲染来源（同时支持 HEAD 探测且不计预览次数）。

    不可预览的格式在这里也会返回字节（浏览器会因 Content-Type 变成下载），但前端不会对
    这类文件调用本端点——``preview_kind == "download"`` 时直接用 ``/download``。
    """
    is_head = request.method == "HEAD"
    try:
        abs_path, meta = await share_service.resolve_inline(
            db,
            share_id=share_id,
            token=token or request.headers.get("x-share-token"),
            viewer_user_id=await _optional_viewer_user_id(request, db),
            # HEAD 探测（落地页判断令牌是否还有效）不算一次预览
            count=not is_head,
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(status_code=401, detail="需要访问密码", headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareTargetError as exc:
        raise HTTPException(status_code=410, detail=str(exc), headers=NOINDEX_HEADERS) from exc

    media_type = _transport_media_type(meta)
    headers = _preview_headers(meta)
    if is_head:
        head_headers = dict(headers)
        # 大小被隐藏时不带 Content-Length：给 0 既不真实也没意义（前端只用 HEAD 判状态码），
        # 而带上真实值又等于把「藏起来的大小」还回去。
        if meta.get("file_size"):
            head_headers["Content-Length"] = str(meta.get("file_size"))
        return Response(status_code=200, media_type=media_type, headers=head_headers)

    return FileResponse(
        abs_path,
        media_type=media_type,
        headers=headers,
    )


async def _serve_shared_site_asset(
    *,
    share_id: str,
    request: Request,
    rel_path: str,
    token: Optional[str],
    db: AsyncSession,
    token_in_path: bool = False,
):
    is_head = request.method == "HEAD"
    try:
        abs_path, meta, asset_root = await share_service.resolve_site_asset(
            db,
            share_id=share_id,
            rel_path=rel_path,
            token=token or request.headers.get("x-share-token"),
            viewer_user_id=await _optional_viewer_user_id(request, db),
            # 是否为入口页由 service 基于规范化真实路径判定（防止 /site/./ 绕过浏览计数）
            count=not is_head,
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(status_code=401, detail="需要访问密码", headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareDownloadDisabledError as exc:
        raise HTTPException(status_code=403, detail=str(exc), headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareTargetError as exc:
        # 越界 / 软链 / 非静态资源一律 404：不给访客从状态码差异里推理目录结构
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc

    file_name = os.path.basename(abs_path)
    is_entry_req = bool(meta.get("_is_entry"))
    # 入口用与 /raw 同一套 MIME 口径（meta 里的 mime/file_ext）：`preview_kind` 就是按它算的，
    # 若这里只查静态表，部署环境的 mime.types 认得、而静态表没收录的扩展名（如 `.shtml`）
    # 会从「渲染」退化成「下载」。资源则按静态表白名单给类型。
    base_media_type = (
        _transport_media_type(meta) if is_entry_req else static_serve_mime_type(file_name)
    )
    # **先打开再核对**：避免「realpath 判定」与「按路径 open」之间的软链替换窗口。
    # 之后只从这个 fd 读，编码探测也用同一个 fd（不再按路径 open 一次）。
    fd, file_stat = open_verified_file(abs_path, [asset_root])
    try:
        if not is_entry_req and file_stat.st_size > share_service.MAX_SITE_ASSET_BYTES:
            raise HTTPException(
                status_code=413,
                detail="静态资源体积超出在线预览上限",
                headers=NOINDEX_HEADERS,
            )
        media_type = await run_in_threadpool(with_charset_fd, base_media_type, fd)
    except BaseException:
        os.close(fd)
        raise
    headers: Dict[str, str] = {
        **NOINDEX_HEADERS,
        # 路径段携带短期令牌时禁止中间代理/磁盘缓存，并强制 no-referrer 避免向外部资源泄露令牌路径
        "Cache-Control": "private, no-store" if token_in_path else "private, no-cache",
        # 分享页 iframe 同样是不透明源：模块脚本与 fetch 都以 CORS 模式发出。
        "Access-Control-Allow-Origin": "null",
        "Vary": "Origin",
        # 显式钉住：Starlette 的 FileResponse 会给 text/* 自动补 charset=utf-8，
        # 那会把编码探测的「探测不出就不声明」推翻（GBK 存盘的页面会被解错）。
        "content-type": media_type,
    }
    if token_in_path:
        headers["Referrer-Policy"] = "no-referrer"
    force_attachment = bool(meta.get("_force_attachment"))
    if force_attachment:
        headers["Content-Disposition"] = _content_disposition(
            str(meta.get("file_name") or file_name)
        )
    media_base = media_type.split(";", 1)[0].strip().lower()
    if media_base == "text/html":
        headers["Content-Security-Policy"] = share_service.HTML_SANDBOX_CSP
    elif media_base == "image/svg+xml":
        # 与 /raw 的 svg 同一策略（不许脚本）：同一份文件两条通路不该有不同的执行权限
        headers["Content-Security-Policy"] = share_service.SVG_SANDBOX_CSP
    elif (
        media_base in SANDBOXED_DOCUMENT_TYPES
        or media_base.endswith("+xml")
        or media_base in ("message/rfc822", "multipart/related")
        or force_attachment
    ):
        # 覆盖 .rdf (application/rdf+xml) / .xslt (application/xslt+xml) / .mhtml 等活跃文档
        # 以及目录分享的未知扩展名附件，确保绝不以平台同源身份执行脚本。
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"

    if is_head:
        os.close(fd)
        return Response(status_code=200, media_type=media_type, headers=headers)
    return fd_stream_response(
        fd, media_type=media_type, size=file_stat.st_size, headers=headers
    )


@public_router.api_route(
    "/{share_id}/site/{rel_path:path}",
    methods=["GET", "HEAD"],
    summary="在线预览：分享 HTML 的同目录静态资源",
    response_class=FileResponse,
    response_model=None,
)
async def preview_shared_site_asset(
    share_id: str,
    request: Request,
    rel_path: str = "",
    token: Optional[str] = Query(default=None, description="解锁令牌；也可用请求头 X-Share-Token"),
    db: AsyncSession = Depends(get_db_session),
):
    """把分享的 HTML 当「站点入口」渲染，同目录的 css / js / json / 图片一起可读。"""
    return await _serve_shared_site_asset(
        share_id=share_id,
        request=request,
        rel_path=rel_path,
        token=token,
        db=db,
        token_in_path=False,
    )


@public_router.api_route(
    "/{share_id}/site-t/{path_token}/{rel_path:path}",
    methods=["GET", "HEAD"],
    summary="在线预览：加密分享 HTML 的同目录静态资源（路径段令牌）",
    response_class=FileResponse,
    response_model=None,
)
async def preview_shared_site_asset_with_token(
    share_id: str,
    path_token: str,
    request: Request,
    rel_path: str = "",
    db: AsyncSession = Depends(get_db_session),
):
    """加密 HTML 分享的整站入口：把短期解锁令牌放进路径段，使相对引用 `./css/`、`./js/` 自动保留令牌。"""
    return await _serve_shared_site_asset(
        share_id=share_id,
        request=request,
        rel_path=rel_path,
        token=path_token,
        db=db,
        token_in_path=True,
    )


@public_router.get(
    "/{share_id}/text",
    summary="在线预览：文本内容（供页内渲染 markdown / csv / 代码）",
)
async def read_shared_text(
    share_id: str,
    request: Request,
    response: Response,
    token: Optional[str] = Query(default=None, description="解锁令牌；也可用请求头 X-Share-Token"),
    db: AsyncSession = Depends(get_db_session),
):
    """文本类内容走 JSON 而不是裸字节。

    这样前端能拿到 ``truncated`` 标记，也能避免浏览器把 ``.md`` 当纯文本下载；
    超限只读前 2 MB，超出的部分明确告诉访客「请下载完整文件」。

    响应头与其它访客端点同口径：`noindex` 防被搜索引擎收录、`no-store` 防中间缓存
    留存正文（这条曾经漏掉，正文可以被代理/CDN 缓存后绕过「作废」）。
    """
    response.headers.update(NOINDEX_HEADERS)
    try:
        text, truncated, meta = await share_service.read_share_text(
            db,
            share_id=share_id,
            token=token or request.headers.get("x-share-token"),
            viewer_user_id=await _optional_viewer_user_id(request, db),
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(status_code=401, detail="需要访问密码", headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareTargetError as exc:
        raise HTTPException(status_code=410, detail=str(exc), headers=NOINDEX_HEADERS) from exc

    return StandardResponse(
        data={
            "content": text,
            "truncated": truncated,
            "max_bytes": share_service.MAX_PREVIEW_TEXT_BYTES,
            "file": meta,
        }
    )


@public_router.api_route(
    "/{share_id}/download",
    methods=["GET", "HEAD"],
    summary="下载分享的文件",
    response_class=FileResponse,
    response_model=None,
)
async def download_shared_file(
    share_id: str,
    request: Request,
    response: Response,
    token: Optional[str] = Query(default=None, description="解锁令牌；也可用请求头 X-Share-Token"),
    db: AsyncSession = Depends(get_db_session),
):
    """读文件流：唯一会给下载计数 +1 的入口；分享人本人带登录态可免密码（同时支持 HEAD 探测）。

    两类失败要分开：``FileShareTargetError`` → 410（链接还在，但那一版内容没了/变了），
    ``FileShareDownloadDisabledError`` → **403**（分享人没开下载，是权限语义）。
    共用 410 会让访客以为「链接坏了、得找对方重发」，而实际是对方故意关的。

    ``hide_name`` 不需要在这里另开分支：``meta["file_name"]`` 在 service 侧已经被换成
    通用名，``_content_disposition(meta["file_name"])`` 自然就是通用名——下载下来的
    文件名与页面上看到的一致，不会一边藏一边在响应头里漏出来。
    """
    response.headers.update(NOINDEX_HEADERS)
    is_head = request.method == "HEAD"
    try:
        abs_path, meta = await share_service.resolve_download(
            db,
            share_id=share_id,
            token=token or request.headers.get("x-share-token"),
            viewer_user_id=await _optional_viewer_user_id(request, db),
            client_ip=_client_ip(request),
            # 落地页用 HEAD 探测「令牌还有效吗 / 文件还是那一版吗」，探测不算一次下载
            count=not is_head,
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(
            status_code=401, detail="需要访问密码", headers=NOINDEX_HEADERS
        ) from exc
    except share_service.FileShareDownloadDisabledError as exc:
        # 必须在 FileShareTargetError 之前捕获：两者是并列的兄弟异常，顺序写错就会
        # 让「未开放下载」落进 410 分支
        raise HTTPException(
            status_code=403, detail=str(exc), headers=NOINDEX_HEADERS
        ) from exc
    except share_service.FileShareTargetError as exc:
        # 文件被删/被改写：链接本身还有效，但这版内容已经不在了
        raise HTTPException(
            status_code=410, detail=str(exc), headers=NOINDEX_HEADERS
        ) from exc

    media_type = _transport_media_type(meta)
    headers = {
        **NOINDEX_HEADERS,
        "Content-Disposition": _content_disposition(meta.get("file_name") or "file"),
    }
    if is_head:
        head_headers = dict(headers)
        if meta.get("file_size"):
            head_headers["Content-Length"] = str(meta.get("file_size"))
        return Response(status_code=200, media_type=media_type, headers=head_headers)

    return FileResponse(
        abs_path,
        media_type=media_type,
        headers=headers,
    )


@public_router.api_route(
    "/{share_id}/download-file/{rel_path:path}",
    methods=["GET", "HEAD"],
    summary="下载目录分享内的文件",
    response_class=FileResponse,
    response_model=None,
)
async def download_shared_directory_file(
    share_id: str,
    rel_path: str,
    request: Request,
    response: Response,
    token: Optional[str] = Query(default=None, description="解锁令牌；也可用请求头 X-Share-Token"),
    db: AsyncSession = Depends(get_db_session),
):
    """目录分享的按条目下载：执行 allow_download，并单独计 download_count。"""
    response.headers.update(NOINDEX_HEADERS)
    is_head = request.method == "HEAD"
    try:
        abs_path, meta = await share_service.resolve_directory_download(
            db,
            share_id=share_id,
            rel_path=rel_path,
            token=token or request.headers.get("x-share-token"),
            viewer_user_id=await _optional_viewer_user_id(request, db),
            count=not is_head,
        )
    except share_service.FileShareNotFoundError as exc:
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareAccessDeniedError as exc:
        raise HTTPException(status_code=401, detail="需要访问密码", headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareDownloadDisabledError as exc:
        raise HTTPException(status_code=403, detail=str(exc), headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareSiteError as exc:
        # 越界 / 软链 / 保留项 / 文件不存在一律 404：与 /site 和 /directory 同口径，
        # 不给访客从 410 状态码与具体报错文案里枚举目录结构。
        raise HTTPException(status_code=404, detail=GONE_DETAIL, headers=NOINDEX_HEADERS) from exc
    except share_service.FileShareTargetError as exc:
        raise HTTPException(status_code=410, detail=str(exc), headers=NOINDEX_HEADERS) from exc

    media_type = _transport_media_type(meta)
    asset_root = str(meta.pop("_asset_root", "") or os.path.dirname(abs_path))
    headers = {
        **NOINDEX_HEADERS,
        "Content-Disposition": _content_disposition(meta.get("file_name") or "file"),
    }
    # 先构造响应头再打开 fd，并在异常路径兜底关闭 fd，防止软链 TOCTOU 与 fd 泄漏。
    fd, file_stat = open_verified_file(abs_path, [asset_root])
    if is_head:
        os.close(fd)
        if meta.get("file_size"):
            headers["Content-Length"] = str(meta["file_size"])
        return Response(status_code=200, media_type=media_type, headers=headers)
    try:
        return fd_stream_response(
            fd, media_type=media_type, size=file_stat.st_size, headers=headers
        )
    except BaseException:
        os.close(fd)
        raise
