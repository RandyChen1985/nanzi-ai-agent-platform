"""智能审批领域错误（对齐详设 §6.5 错误码字典）。"""

from __future__ import annotations


class ApprovalDomainError(Exception):
    """领域业务错误；由 API 层映射为 HTTP + ``{code, message}``。"""

    def __init__(self, code: str, message: str, *, http_status: int = 409) -> None:
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(f"{code}: {message}")


CASE_NOT_FOUND = "case_not_found"
SNAPSHOT_STALE = "snapshot_stale"
WRITEBACK_RUNNING = "writeback_running"
UNCS_UNCONFIRMED = "uncs_unconfirmed"
REVIEW_REQUIRED = "review_required"
WEAVER_UNAVAILABLE = "weaver_unavailable"
WEAVER_SUBMIT_CONFLICT = "weaver_submit_conflict"
INVALID_ROLE = "invalid_inbox_role"
INVALID_VERDICT = "invalid_sample_verdict"
RUN_NOT_FOUND = "run_not_found"
WRITEBACK_NOT_FOUND = "writeback_not_found"
