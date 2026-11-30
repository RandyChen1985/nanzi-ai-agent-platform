"""流程中心 Portal 错误类型。"""

from __future__ import annotations


class WeaverConfigError(RuntimeError):
    """OA / Portal 配置不完整，尚未发起 HTTP。"""


class PortalWorkflowError(Exception):
    """Portal 业务失败（含 errno != 10000）。"""

    def __init__(self, errno: int | str, errmsg: str) -> None:
        self.errno = errno
        self.errmsg = errmsg
        super().__init__(f"portal_workflow errno={errno} errmsg={errmsg}")


class PortalFormRequiredError(PortalWorkflowError):
    """errno=66668 — 表单有必填项，无法审批。"""


class PortalFormWriteError(ValueError):
    """调用方入参不符合流程中心提交/退回契约，尚未请求 OA。"""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)
