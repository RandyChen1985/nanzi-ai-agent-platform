"""与 Java ``com.weaver.openapi.service.FileService`` 同构（本期方法）。"""

from __future__ import annotations

from typing import MutableMapping, Optional

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_bytes
from app.plugins.ecology10.pojo.file.params.FileVo import FileVo
from app.plugins.ecology10.util.HostUtil import HostUtil


class FileService:
    @staticmethod
    async def downloadFileV2(
        fileVo: FileVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> bytes:
        hdrs: MutableMapping[str, str] = {} if headers is None else headers
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        params = {
            "access_token": fileVo.accessToken,
            "userid": fileVo.userid,
            "module": fileVo.module,
        }
        # Java: GET + .form → query；fileId 在 path
        return await request_bytes(
            method="GET",
            url=f"{host}/api/file/v2/common/download/{fileVo.fileId}",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.FILE_DOWNLOAD,
        )
