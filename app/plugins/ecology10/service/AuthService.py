"""与 Java ``com.weaver.openapi.service.AuthService`` 同构。"""

from __future__ import annotations

from typing import MutableMapping, Optional

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_json
from app.plugins.ecology10.pojo.auth.params.AccessTokenParam import (
    AccessTokenParam,
)
from app.plugins.ecology10.pojo.auth.params.CodeParam import CodeParam
from app.plugins.ecology10.pojo.auth.res.AccessToken import AccessToken
from app.plugins.ecology10.pojo.auth.res.Code import Code
from app.plugins.ecology10.util.HostUtil import HostUtil


class AuthService:
    @staticmethod
    async def getAuthCode(
        code: CodeParam,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> Code:
        hdrs: MutableMapping[str, str] = {} if headers is None else headers
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        params = {
            "corpid": code.corpId,
            "response_type": code.responseType,
            "state": code.state,
        }
        # Java: GET + .form → query string
        payload = await request_json(
            method="GET",
            url=f"{host}/oauth2/authorize",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.AUTH_AUTHORIZE,
        )
        return Code.model_validate(payload)

    @staticmethod
    async def getAuthAccessToken(
        tokenParam: AccessTokenParam,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> AccessToken:
        hdrs: MutableMapping[str, str] = {} if headers is None else headers
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        form = {
            "app_key": tokenParam.appKey,
            "app_secret": tokenParam.appSecret,
            "grant_type": tokenParam.grantType,
            "code": tokenParam.code,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/oauth2/access_token",
            headers=hdrs,
            data=form,
            transport=transport,
            sys_module=SM.AUTH_ACCESS_TOKEN,
        )
        return AccessToken.model_validate(payload)

    @staticmethod
    async def refreshAccessToken(
        tokenParam: AccessTokenParam,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> AccessToken:
        hdrs: MutableMapping[str, str] = {} if headers is None else headers
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "grant_type": tokenParam.grantType,
            "refresh_token": tokenParam.refreshToken,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/oauth2/refresh_token",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.AUTH_REFRESH_TOKEN,
        )
        return AccessToken.model_validate(payload)
