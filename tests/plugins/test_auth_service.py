"""AuthService 与 Java OpenAPI SDK 路径/字段契约。"""

from __future__ import annotations

import json

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


def _capture_transport(recorder: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        recorder["method"] = request.method
        recorder["url"] = str(request.url)
        recorder["headers"] = dict(request.headers)
        body = request.content
        recorder["body"] = body
        ct = request.headers.get("content-type", "")
        if "application/json" in ct:
            recorder["json"] = json.loads(body.decode() or "{}")
        else:
            recorder["form"] = dict(httpx.QueryParams(body.decode() if body else ""))
        return httpx.Response(
            200,
            json={
                "errcode": 0,
                "errmsg": "ok",
                "accessToken": "tok-1",
                "refreshToken": "ref-1",
                "expiresIn": 7200,
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_get_auth_access_token_posts_form_fields():
    from app.plugins.ecology10.pojo.auth.params.AccessTokenParam import (
        AccessTokenParam,
    )
    from app.plugins.ecology10.service.AuthService import AuthService

    recorder: dict = {}
    transport = _capture_transport(recorder)
    param = AccessTokenParam(
        appKey="ak",
        appSecret="sk",
        grantType="authorization_code",
        code="c1",
    )
    result = await AuthService.getAuthAccessToken(
        param,
        "https://api.eteams.cn/",
        {},
        transport=transport,
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].startswith("https://api.eteams.cn/oauth2/access_token")
    assert "application/x-www-form-urlencoded" in recorder["headers"].get(
        "content-type", ""
    )
    assert recorder["form"]["app_key"] == "ak"
    assert recorder["form"]["app_secret"] == "sk"
    assert recorder["form"]["grant_type"] == "authorization_code"
    assert recorder["form"]["code"] == "c1"
    assert result.accessToken == "tok-1"
    assert result.refreshToken == "ref-1"
    assert result.expiresIn == 7200


@pytest.mark.asyncio
async def test_refresh_access_token_posts_json_body():
    from app.plugins.ecology10.pojo.auth.params.AccessTokenParam import (
        AccessTokenParam,
    )
    from app.plugins.ecology10.service.AuthService import AuthService

    recorder: dict = {}
    transport = _capture_transport(recorder)
    param = AccessTokenParam(grantType="refresh_token", refreshToken="ref-old")
    await AuthService.refreshAccessToken(
        param,
        "https://api.eteams.cn",
        {},
        transport=transport,
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith("/oauth2/refresh_token")
    assert "application/json" in recorder["headers"].get("content-type", "")
    assert recorder["json"]["grant_type"] == "refresh_token"
    assert recorder["json"]["refresh_token"] == "ref-old"


@pytest.mark.asyncio
async def test_get_auth_code_get_form_fields():
    from app.plugins.ecology10.pojo.auth.params.CodeParam import CodeParam
    from app.plugins.ecology10.service.AuthService import AuthService

    recorder: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        recorder["method"] = request.method
        recorder["url"] = str(request.url)
        recorder["headers"] = dict(request.headers)
        return httpx.Response(200, json={"errcode": 0, "code": "auth-code"})

    transport = httpx.MockTransport(handler)
    param = CodeParam(corpId="corp1", responseType="code", state="s1")
    result = await AuthService.getAuthCode(
        param, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["method"] == "GET"
    assert "/oauth2/authorize" in recorder["url"]
    q = httpx.URL(recorder["url"]).params
    assert q.get("corpid") == "corp1"
    assert q.get("response_type") == "code"
    assert q.get("state") == "s1"
    assert result.code == "auth-code"
