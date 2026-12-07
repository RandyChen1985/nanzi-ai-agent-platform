"""ecology10 内部 httpx 传输（非 Java SDK 表面）。"""

from __future__ import annotations

from typing import Any, Mapping, MutableMapping, Optional

import httpx


async def request_json(
    *,
    method: str,
    url: str,
    headers: Optional[MutableMapping[str, str]] = None,
    data: Optional[Mapping[str, Any]] = None,
    json_body: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    hdrs = dict(headers or {})
    async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
        resp = await client.request(
            method,
            url,
            headers=hdrs,
            data=data,
            json=json_body,
            params=params,
        )
        resp.raise_for_status()
        if not resp.content:
            return {}
        return resp.json()


async def request_bytes(
    *,
    method: str,
    url: str,
    headers: Optional[MutableMapping[str, str]] = None,
    data: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    transport: httpx.BaseTransport | None = None,
) -> bytes:
    hdrs = dict(headers or {})
    async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
        resp = await client.request(
            method,
            url,
            headers=hdrs,
            data=data,
            params=params,
        )
        resp.raise_for_status()
        return resp.content
