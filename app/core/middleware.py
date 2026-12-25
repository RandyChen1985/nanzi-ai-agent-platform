import time
import uuid
import json
import asyncio
import gzip
import logging
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.datastructures import Headers, MutableHeaders
from app.core import database
from typing import Optional

from app.services.audit_service import AuditService, MAX_AUDIT_TEXT_BYTES

logger = logging.getLogger(__name__)

# Starlette 的 ``BaseHTTPMiddleware.call_next()`` 在「下游一个响应消息都没发出就结束」时
# 抛出的 RuntimeError 文本。只精确匹配这一条，避免把其他 RuntimeError 也当成断连吞掉。
_NO_RESPONSE_RETURNED = "No response returned."


def _is_no_response_error(exc: BaseException) -> bool:
    """是否为「下游没发出响应」导致的 Starlette 中间件错误。

    ``call_next()`` 内部有一层判定：下游真抛了异常时它会原样重新抛出那个异常，只有
    ``app_exc is None``（下游正常结束、但没发 ``http.response.start``）时才抛
    ``RuntimeError("No response returned.")``。所以命中这条意味着响应流已断，
    而不是业务代码出错。
    """
    if isinstance(exc, RuntimeError) and _NO_RESPONSE_RETURNED in str(exc):
        return True
    # 少数路径下 EndOfStream 会直接冒到这一层。按类名判断，避免为此新增 anyio 依赖。
    return type(exc).__name__ == "EndOfStream"


async def _client_disconnected(request: Request) -> bool:
    """尽力探测客户端是否已断开。

    Starlette 的 ``is_disconnected()`` 用「立即取消的 cancel scope」去偷看 receive，
    在真实服务器里往往拿不到消息而返回 False，所以这里只作参考信息写进日志，
    不作为是否收尾的唯一依据。
    """
    try:
        return await request.is_disconnected()
    except Exception:  # pragma: no cover - 探测本身不该影响主流程
        return False


def _decode_captured_response_body(
    body: bytes,
    *,
    content_encoding: Optional[str],
    content_type: Optional[str],
) -> str:
    """将响应体转换成可安全写入审计文本字段的字符串。"""
    if not body:
        return ""

    encoding = (content_encoding or "").split(",", 1)[0].strip().lower()
    payload = body
    if encoding == "gzip" or body.startswith(b"\x1f\x8b"):
        try:
            payload = gzip.decompress(body)
        except (OSError, EOFError):
            return f"<compressed response: {encoding or 'gzip'}, {len(body)} bytes>"
    elif encoding:
        return f"<compressed response: {encoding}, {len(body)} bytes>"

    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type == "application/json" or media_type.startswith("text/"):
        return payload.decode("utf-8", errors="replace").replace("\x00", "")
    return f"<binary response: {len(payload)} bytes>"

#: 会按字节回文件内容的路径前缀：**不抓响应体**、`endpoint` 里的能力签名要脱敏。
#:
#: 这些端点的响应体就是文件本身（一个页面打开几十个资源请求），照旧抓取会把每份内容副本
#: 写进审计表、撑爆库；而 `/chat/fs/serve/<sig>/…` 的路径里带着能力签名，落库等于把
#: 10 分钟有效的读权限一起存档。
_FILE_STREAM_PATH_PREFIXES = (
    "/api/v1/chat/fs/serve/",
    "/api/v1/share/file/",
)

#: 审计表 `endpoint` 列宽（`app/models/audit.py`: ``String(255)``）
_AUDIT_ENDPOINT_MAX = 255


def _is_file_stream_path(path: str) -> bool:
    return any(str(path or "").startswith(prefix) for prefix in _FILE_STREAM_PATH_PREFIXES)


def _safe_endpoint_label(path: str) -> str:
    """落库用的 endpoint：脱掉能力签名并截断到列宽。

    签名出现在路径段里（相对引用会丢掉 query，签名只能放路径），不脱敏就等于把
    「10 分钟内可读该目录」这条能力一起写进审计库。
    """
    clean = str(path or "")
    marker = "/chat/fs/serve/"
    if marker in clean:
        head, _, tail = clean.partition(marker)
        parts = tail.split("/")
        if parts:
            parts[0] = "<sig>"
        clean = head + marker + "/".join(parts)
    return clean[:_AUDIT_ENDPOINT_MAX]


class AccessLogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # 1. Path Filtering: Only log /api/ requests
        if not request.url.path.startswith("/api/"):
            try:
                return await call_next(request)
            except RuntimeError as exc:
                if not _is_no_response_error(exc):
                    raise
                # 客户端在响应写出前就断开（页面刷新、前端路由切换导致动态 import 的
                # js/css 请求被浏览器取消、代理超时等）时，下游 StaticFiles / 路由
                # 会被取消并正常结束，一个响应消息都没发出，BaseHTTPMiddleware 的内存
                # 流随之关闭，于是抛出 "No response returned."。
                # 这不是服务端故障，但异常会一路冒到 general_exception_handler，刷出
                # 两条 ERROR traceback（"Unhandled exception" + "Exception in ASGI
                # application"）。此处按 nginx 的 499 语义收尾：记一条 warning 保留
                # 可观测性，不产生堆栈，也不污染 5xx。
                logger.warning(
                    "客户端在响应前断开，跳过响应: %s %s (disconnected=%s)",
                    request.method,
                    request.url.path,
                    await _client_disconnected(request),
                )
                return Response(status_code=499)

        # 2. Trace ID Logic
        trace_id = request.headers.get("X-Trace-Id") or str(uuid.uuid4())
        request.state.trace_id = trace_id
        
        start_time = time.time()
        
        # 3. Process Request & Capture Response Body (Optional chunks capture)
        request_body_str = None
        try:
            content_type = request.headers.get("content-type", "")
            content_length = request.headers.get("content-length")
            
            # Only capture JSON/Text, skip large files or unknown types
            if ("application/json" in content_type or "text/" in content_type) and \
               (not content_length or int(content_length) < 102400): # 100KB limit
                body_bytes = await request.body()
                request_body_str = body_bytes.decode("utf-8", errors="ignore")
                # Truncate if still too long (double safety)
                if len(request_body_str) > 10000:
                    request_body_str = request_body_str[:10000] + "...(truncated)"
        except Exception:
            request_body_str = "<error capturing body>"

        response_body_chunks = []
        captured_response_bytes = 0
        response_content_encoding = None
        response_content_type = None
        
        try:
            response = await call_next(request)
        except Exception as e:
            # Re-raise to let exception handlers catch it
            raise e
            
        # Add Trace ID to headers
        response.headers["X-Trace-Id"] = trace_id
        response_content_encoding = response.headers.get("content-encoding")
        response_content_type = response.headers.get("content-type")

        # Wrap body to capture for audit log
        async def body_iterator(actual_iterator):
            nonlocal captured_response_bytes
            async for chunk in actual_iterator:
                remaining = MAX_AUDIT_TEXT_BYTES - captured_response_bytes
                if remaining > 0:
                    captured_chunk = chunk[:remaining]
                    if captured_chunk:
                        response_body_chunks.append(captured_chunk)
                        captured_response_bytes += len(captured_chunk)
                yield chunk

        # 文件流端点不抓响应体：抓了就是把文件内容副本写进审计表（且请求量按资源数放大）
        capture_body = not _is_file_stream_path(request.url.path)
        if capture_body:
            original_iterator = response.body_iterator
            response.body_iterator = body_iterator(original_iterator)

        # 4. Immediate async enqueue (Non-blocking)
        # We define a post-response callback to be called later
        async def perform_logging():
            process_time = (time.time() - start_time) * 1000 # ms
            
            # Reconstruct response body
            if capture_body:
                full_body = b"".join(response_body_chunks)
                response_body = _decode_captured_response_body(
                    full_body,
                    content_encoding=response_content_encoding,
                    content_type=response_content_type,
                )
            else:
                response_body = "<skipped: file stream>"

            user_name = getattr(request.state, "user", {}).get("user_name") if hasattr(request.state, "user") else None
            
            await AuditService.log_request_data(
                trace_id=trace_id,
                user_name=user_name,
                endpoint=_safe_endpoint_label(request.url.path),
                method=request.method,
                status_code=response.status_code,
                process_time_ms=process_time,
                client_ip=request.client.host if request.client else None,
                request_params=request_body_str or request.query_params.__str__(),
                response_body=response_body
            )

        # Use asyncio.create_task to ensure it runs even if the client disconnects
        # or use starlette's background task if we want it to be part of the request lifecycle.
        # Given we want maximum performance, create_task is fine as long as we don't leak.
        # Actually, to be safe and standard with FastAPI, we'll stick to BackgroundTask
        # but the content will be just a simple queue put.
        from starlette.background import BackgroundTask
        response.background = BackgroundTask(perform_logging)
            
        return response


# --- 安全响应头 ---

# 管理控制台等常规页面：只允许同源框架嵌入，并禁用 <object>/<embed> 与外部 <base>。
# 未收紧 script-src / style-src：前端存在动态内联样式与模板，直接收紧需要先收集
# 一轮违规报告，否则有整站白屏风险。当前这几条指令不依赖内联资源，可安全启用。
CSP_RESTRICTED = "base-uri 'self'; object-src 'none'; frame-ancestors 'self'"

# 嵌入对话必须保持可被第三方站点 iframe，否则组件交付能力直接失效。
CSP_EMBEDDABLE = "base-uri 'self'; object-src 'none'; frame-ancestors *"

# 嵌入路由前缀：这些页面是被第三方 iframe 引用的，不能加框架限制。
EMBEDDABLE_PATH_PREFIX = "/embed/"

#: 画布多文件 HTML 的目录预览端点。
#:
#: 它同样不能加 `X-Frame-Options: SAMEORIGIN`：嵌入形态下画布 iframe 的祖先链顶端是
#: 第三方站点（`/embed/` 页面被客户站点 iframe），按祖先逐级判定后会被浏览器拒绝，
#: 整块预览直接白屏。该端点的安全边界由签名 URL + `Content-Security-Policy: sandbox`
#: （opaque origin，碰不到父页面与 Cookie）承担，框架限制在这里没有收益。
SERVE_PATH_PREFIX = "/api/v1/chat/fs/serve/"


def _scope_requests_https(scope: dict) -> bool:
    """判断请求是否经由 HTTPS（含反向代理终止 TLS 的情况）。

    与 app/api/portal/endpoints/auth.py 的 Cookie Secure 判断保持同一策略：
    TLS 常终止在 k8s ingress / nginx，此时后端看到的是 http，需优先信任
    X-Forwarded-Proto。
    """
    forwarded = Headers(scope=scope).get("x-forwarded-proto")
    if forwarded:
        return forwarded.split(",")[0].strip().lower() == "https"
    return scope.get("scheme") == "https"


class SecurityHeadersMiddleware:
    """为响应补充安全响应头。

    采用纯 ASGI 中间件而非 BaseHTTPMiddleware：只在 http.response.start
    消息上追加 header，既不包装也不缓冲响应体，因此对 SSE 流式输出零影响。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        from app.utils.context import current_user_info

        user_ctx_token = current_user_info.set(None)
        try:
            if scope.get("type") != "http":
                await self.app(scope, receive, send)
                return

            path = scope.get("path", "")
            is_embeddable_route = path.startswith(EMBEDDABLE_PATH_PREFIX) or path.startswith(
                SERVE_PATH_PREFIX
            )

            async def send_with_security_headers(message):
                if message["type"] == "http.response.start":
                    headers = MutableHeaders(scope=message)

                    headers.setdefault("X-Content-Type-Options", "nosniff")
                    headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")

                    if _scope_requests_https(scope):
                        # 30 天且不含 includeSubDomains：该域下可能存在仅 HTTP 的子服务，
                        # 而 HSTS 一旦下发就无法在用户端绕过，故取保守窗口便于纠错。
                        headers.setdefault(
                            "Strict-Transport-Security",
                            "max-age=2592000",
                        )

                    # 框架与 CSP 只对文档生效，API/静态资源不需要也没有意义。
                    content_type = headers.get("content-type", "")
                    if content_type.startswith("text/html"):
                        if is_embeddable_route:
                            headers.setdefault("Content-Security-Policy", CSP_EMBEDDABLE)
                        else:
                            headers.setdefault("Content-Security-Policy", CSP_RESTRICTED)
                            headers.setdefault("X-Frame-Options", "SAMEORIGIN")

                await send(message)

            await self.app(scope, receive, send_with_security_headers)
        finally:
            current_user_info.reset(user_ctx_token)
