"""ecology10 内部 httpx 传输（非 Java SDK 表面）+ 调用流水埋点。"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Mapping, MutableMapping, Optional

import httpx

from app.plugins.ecology10.call_log_context import (
    get_operator_name,
    should_skip_call_log,
)

logger = logging.getLogger(__name__)

LogSink = Callable[..., Awaitable[None]]


async def _default_log_sink(**kwargs: Any) -> None:
    from app.core.orm import AsyncSessionLocal
    from app.services.plugin_call_log_service import append_call_log

    async with AsyncSessionLocal() as session:
        await append_call_log(session, **kwargs)


async def _emit_log(
    *,
    log_sink: LogSink | None,
    plugin_key: str,
    sys_module: str,
    request_body: Any,
    response_body: Any,
    status: str,
) -> None:
    if should_skip_call_log():
        return
    sink = log_sink or _default_log_sink
    try:
        await sink(
            plugin_key=plugin_key,
            sys_module=sys_module,
            request_body=request_body,
            response_body=response_body,
            status=status,
            operator_name=get_operator_name(),
        )
    except Exception:  # noqa: BLE001 — 日志失败不得打断主调用
        logger.exception("plugin call log failed module=%s", sys_module)


def _request_snapshot(
    *,
    data: Optional[Mapping[str, Any]],
    json_body: Optional[Mapping[str, Any]],
    params: Optional[Mapping[str, Any]],
) -> Any:
    if json_body is not None:
        return dict(json_body)
    if data is not None:
        return dict(data)
    if params is not None:
        return dict(params)
    return {}


async def request_json(
    *,
    method: str,
    url: str,
    headers: Optional[MutableMapping[str, str]] = None,
    data: Optional[Mapping[str, Any]] = None,
    json_body: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    transport: httpx.BaseTransport | None = None,
    sys_module: str = "unknown",
    plugin_key: str = "ecology10",
    log_sink: LogSink | None = None,
) -> dict[str, Any]:
    hdrs = dict(headers or {})
    req_snap = _request_snapshot(data=data, json_body=json_body, params=params)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
            resp = await client.request(
                method,
                url,
                headers=hdrs,
                data=data,
                json=json_body,
                params=params,
            )
            text = resp.text
            if resp.status_code >= 400:
                await _emit_log(
                    log_sink=log_sink,
                    plugin_key=plugin_key,
                    sys_module=sys_module,
                    request_body=req_snap,
                    response_body=text,
                    status="error",
                )
                resp.raise_for_status()
            if not resp.content:
                payload: dict[str, Any] = {}
            else:
                payload = resp.json()
            await _emit_log(
                log_sink=log_sink,
                plugin_key=plugin_key,
                sys_module=sys_module,
                request_body=req_snap,
                response_body=payload,
                status="success",
            )
            return payload
    except httpx.HTTPStatusError:
        raise
    except Exception as exc:
        await _emit_log(
            log_sink=log_sink,
            plugin_key=plugin_key,
            sys_module=sys_module,
            request_body=req_snap,
            response_body=str(exc),
            status="error",
        )
        raise


async def request_bytes(
    *,
    method: str,
    url: str,
    headers: Optional[MutableMapping[str, str]] = None,
    data: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    transport: httpx.BaseTransport | None = None,
    sys_module: str = "file.download",
    plugin_key: str = "ecology10",
    log_sink: LogSink | None = None,
) -> bytes:
    hdrs = dict(headers or {})
    req_snap = _request_snapshot(data=data, json_body=None, params=params)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
            resp = await client.request(
                method,
                url,
                headers=hdrs,
                data=data,
                params=params,
            )
            if resp.status_code >= 400:
                await _emit_log(
                    log_sink=log_sink,
                    plugin_key=plugin_key,
                    sys_module=sys_module,
                    request_body=req_snap,
                    response_body=resp.text,
                    status="error",
                )
                resp.raise_for_status()
            content = resp.content
            await _emit_log(
                log_sink=log_sink,
                plugin_key=plugin_key,
                sys_module=sys_module,
                request_body=req_snap,
                response_body={"bytes": len(content), "url": url},
                status="success",
            )
            return content
    except httpx.HTTPStatusError:
        raise
    except Exception as exc:
        await _emit_log(
            log_sink=log_sink,
            plugin_key=plugin_key,
            sys_module=sys_module,
            request_body=req_snap,
            response_body=str(exc),
            status="error",
        )
        raise
