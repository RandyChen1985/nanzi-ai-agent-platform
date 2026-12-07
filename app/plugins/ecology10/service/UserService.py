"""审批场景最小用户查询面（按 userid / 条件查人 + HR queryEmployee）。"""

from __future__ import annotations

from typing import MutableMapping, Optional

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_json
from app.plugins.ecology10.pojo.NormalRes import NormalRes
from app.plugins.ecology10.pojo.user.params.UserVo import UserVo
from app.plugins.ecology10.pojo.user.res.QueryEmployeeResultVo import (
    QueryEmployeeResultVo,
)
from app.plugins.ecology10.pojo.user.res.UserResultVo import UserResultVo
from app.plugins.ecology10.util.HostUtil import HostUtil


def _hdrs(headers: Optional[MutableMapping[str, str]]) -> MutableMapping[str, str]:
    return {} if headers is None else headers


class UserService:
    @staticmethod
    async def findUserV3(
        userVo: UserVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> NormalRes:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        params = {
            "access_token": userVo.accessToken,
            "userid": userVo.userid,
            "name": userVo.name,
            "mobile": userVo.mobile,
            "email": userVo.email,
            "jobNum": userVo.jobNum,
        }
        payload = await request_json(
            method="GET",
            url=f"{host}/user/v3/findUser",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.USER_FIND,
        )
        return NormalRes.model_validate(payload)

    @staticmethod
    async def getUsersV3(
        userVo: UserVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> UserResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        params = {
            "access_token": userVo.accessToken,
            "userid": userVo.userid,
        }
        payload = await request_json(
            method="GET",
            url=f"{host}/user/v3/get",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.USER_GET,
        )
        return UserResultVo.model_validate(payload)

    @staticmethod
    async def queryEmployee(
        userVo: UserVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> QueryEmployeeResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": userVo.accessToken,
            "jobNumList": userVo.jobNumList,
            "subcompanyIds": userVo.subcompanyIds,
            "departmentIds": userVo.departmentIds,
            "ids": userVo.ids,
            "containUserInfo": userVo.containUserInfo,
            "containEmployeeExtend": userVo.containEmployeeExtend,
            "containUserInfoExtend": userVo.containUserInfoExtend,
            "current": userVo.current,
            "pageSize": userVo.pageSize,
            "userStatusList": userVo.userStatusList,
            "nameLikeList": userVo.nameLikeList,
            "returnFieldList": userVo.returnFieldList,
            "multiFieldList": userVo.multiFieldList,
            "account": userVo.account,
            "needAccountInfo": userVo.needAccountInfo,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/hrm/restful/queryEmployee",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.USER_QUERY_EMPLOYEE,
        )
        return QueryEmployeeResultVo.model_validate(payload)
