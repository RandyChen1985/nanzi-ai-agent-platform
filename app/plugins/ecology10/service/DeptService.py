"""部门列表。对应 Java ``DeptService.listDeptV2``。

不传部门 ID 时请求 ``GET /department/v2/list``，用来取组织架构。
"""

from __future__ import annotations

from typing import Any, MutableMapping, Optional

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_json
from app.plugins.ecology10.pojo.dept.params.DeptListParam import DeptListParam
from app.plugins.ecology10.pojo.dept.res.DeptList import DeptList
from app.plugins.ecology10.util.HostUtil import HostUtil


def _hdrs(headers: Optional[MutableMapping[str, str]]) -> MutableMapping[str, str]:
    return {} if headers is None else headers


def _form(param: DeptListParam) -> dict[str, Any]:
    raw = {
        "access_token": param.accessToken,
        "depid": param.deptId,
        "status": param.status,
        "isDelete": param.isDelete,
    }
    return {key: value for key, value in raw.items() if value is not None}


class DeptService:
    @staticmethod
    async def listDeptV2(
        deptListParam: DeptListParam,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> DeptList:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        payload = await request_json(
            method="GET",
            url=f"{host}/department/v2/list",
            headers=hdrs,
            params=_form(deptListParam),
            transport=transport,
            sys_module=SM.DEPT_LIST,
        )
        return DeptList.model_validate(payload)
