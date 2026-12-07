"""与 Java ``com.weaver.openapi.util.HostUtil`` 同构。"""

from __future__ import annotations

from typing import MutableMapping, Optional


class HostUtil:
    @staticmethod
    def beforeRequestCheckHeaders(
        host: Optional[str],
        header: Optional[MutableMapping[str, str]],
        contentType: str,
    ) -> str:
        if header is None:
            header = {}
        header["Content-Type"] = contentType
        if host is None:
            return ""
        if host.endswith("/"):
            host = host[: host.rfind("/")]
        return host
