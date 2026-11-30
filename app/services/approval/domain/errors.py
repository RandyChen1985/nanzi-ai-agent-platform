"""智能审批领域错误（映射为 HTTP + 契约 code）。"""

from __future__ import annotations


class ApprovalDomainError(Exception):
    """领域层可预期失败。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
    ) -> None:
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(f"{code}: {message}")


class WeaverUnavailableError(ApprovalDomainError):
    def __init__(self, message: str = "流程中心适配层不可用或未配置") -> None:
        super().__init__("weaver_unavailable", message, http_status=503)


class CaseNotFoundError(ApprovalDomainError):
    def __init__(self, case_id: str) -> None:
        super().__init__(
            "case_not_found",
            f"案卷不存在或无权访问: {case_id}",
            http_status=404,
        )


class NotImplementedDomainError(ApprovalDomainError):
    def __init__(self, feature: str) -> None:
        super().__init__(
            "not_implemented",
            f"能力尚未实现: {feature}",
            http_status=501,
        )


class UncsUnconfirmedError(ApprovalDomainError):
    def __init__(self, message: str = "仍有不确定点未确认，禁止一键采纳") -> None:
        super().__init__("uncs_unconfirmed", message, http_status=409)


class WritebackRunningError(ApprovalDomainError):
    def __init__(self, message: str = "写入在途，请稍后重试") -> None:
        super().__init__("writeback_running", message, http_status=409)


class WritebackNotFoundError(ApprovalDomainError):
    def __init__(self, writeback_id: str) -> None:
        super().__init__(
            "writeback_not_found",
            f"写入任务不存在: {writeback_id}",
            http_status=404,
        )


class RunNotFoundError(ApprovalDomainError):
    def __init__(self, run_id: str) -> None:
        super().__init__(
            "run_not_found",
            f"预审 run 不存在: {run_id}",
            http_status=404,
        )
