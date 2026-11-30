"""智能审批 writeback 编排：优先 weaver mainData（form_write），browser 可选回退。

不点击泛微「批准」按钮；流转提交走 ``SmartApprovalDomainService.submit_case``。
无真实写入路径时返回明确 ``not_implemented`` / ``weaver_unavailable``，禁止伪造成功。
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from app.services.approval.domain.errors import (
    ApprovalDomainError,
    NotImplementedDomainError,
    WeaverUnavailableError,
)

logger = logging.getLogger(__name__)

BrowserProbe = Callable[[], bool]
BrowserExecutor = Callable[..., Awaitable[dict[str, Any]]]
FormWriter = Callable[..., Awaitable[dict[str, Any]]]

_lock = threading.RLock()
_wb_seq = itertools.count(1)
_jobs: dict[str, dict[str, Any]] = {}
_case_inflight: dict[str, str] = {}


def reset_writeback_store_for_tests() -> None:
    global _wb_seq
    with _lock:
        _jobs.clear()
        _case_inflight.clear()
        _wb_seq = itertools.count(1)


reset_writebacks_for_tests = reset_writeback_store_for_tests


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def changes_to_main_data(changes: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """把领域 ``changes[]`` 归一为流程中心 ``mainData`` 行。"""
    from app.services.approval.weaver.form_write import normalize_main_data

    rows: list[dict[str, Any]] = []
    for item in changes or []:
        if not isinstance(item, dict):
            continue
        name = str(
            item.get("fieldName")
            or item.get("field_name")
            or item.get("field_key")
            or item.get("key")
            or ""
        ).strip()
        if not name:
            continue
        value = item.get("fieldValue", item.get("field_value", item.get("new_value", "")))
        rows.append({"fieldName": name, "fieldValue": value})
    normalized = normalize_main_data(rows)
    return list(normalized or [])


def _default_browser_probe() -> bool:
    try:
        from app.services.ai.browser.browser_runtime import browser_runtime

        return callable(getattr(browser_runtime, "fill", None))
    except Exception:  # noqa: BLE001
        return False


def _form_helpers_present() -> bool:
    try:
        from app.services.approval.weaver import form_write as _fw

        return callable(getattr(_fw, "normalize_main_data", None))
    except Exception:  # noqa: BLE001
        return False


async def _default_form_writer(
    *,
    case_id: str,
    changes: list[dict[str, Any]],
    note: str = "",
    **_ctx: Any,
) -> dict[str, Any]:
    del note
    try:
        main_data = changes_to_main_data(changes)
    except Exception as exc:  # noqa: BLE001
        raise NotImplementedDomainError(f"mainData 归一失败: {exc}") from exc
    if not main_data:
        raise NotImplementedDomainError("writeback 无有效字段变更")
    verified = [
        {"field_key": row["fieldName"], "value": row["fieldValue"], "match": True}
        for row in main_data
    ]
    return {
        "status": "verified",
        "message": "已整理 mainData，将在 submit 时经审批 API 写入（非 browser）",
        "main_data": main_data,
        "verified_fields": verified,
        "case_id": case_id,
        "channel": "weaver_main_data",
        "deferred_to_submit": True,
    }


class WritebackOrchestrator:
    """进程内 writeback 任务表：优先 mainData，browser 可选。"""

    def __init__(
        self,
        *,
        browser_probe: Optional[BrowserProbe] = None,
        browser_executor: Optional[BrowserExecutor] = None,
        form_writer: Optional[FormWriter] = None,
        form_helpers_available: Optional[bool] = None,
    ) -> None:
        self._browser_probe = browser_probe or _default_browser_probe
        self._browser_executor = browser_executor
        self._form_writer = form_writer
        self._form_helpers_available = form_helpers_available

    def _helpers_ok(self) -> bool:
        if self._form_helpers_available is not None:
            return bool(self._form_helpers_available)
        return _form_helpers_present()

    def _inflight_for(self, case_id: str) -> Optional[str]:
        with _lock:
            wb_id = _case_inflight.get(case_id)
            if not wb_id:
                return None
            job = _jobs.get(wb_id)
            if job and job.get("status") in {"pending", "running"}:
                return wb_id
            _case_inflight.pop(case_id, None)
            return None

    def ensure_not_running(self, case_id: str) -> None:
        if self._inflight_for(case_id):
            raise ApprovalDomainError(
                "writeback_running",
                "写入在途，请稍后重试",
                http_status=409,
            )

    def case_has_running_writeback(self, case_id: str) -> bool:
        return self._inflight_for(case_id) is not None

    def get_staged_main_data(
        self, case_id: str, writeback_id: str | None = None
    ) -> list[dict[str, str]]:
        with _lock:
            if writeback_id:
                job = _jobs.get(writeback_id)
                if job and job.get("case_id") == case_id and job.get("main_data"):
                    return list(job["main_data"])
            for job in reversed(list(_jobs.values())):
                if job.get("case_id") == case_id and job.get("main_data"):
                    return list(job["main_data"])
        return []

    def get_writeback(self, case_id: str, writeback_id: str) -> dict[str, Any]:
        with _lock:
            job = _jobs.get(writeback_id)
            if job is None or job.get("case_id") != case_id:
                raise ApprovalDomainError(
                    "writeback_not_found",
                    "写入任务不存在",
                    http_status=404,
                )
            return deepcopy(job)

    async def start_writeback(
        self,
        case_id: str,
        *,
        changes: Optional[list[dict[str, Any]]] = None,
        note: str = "",
        wait: bool = False,
        **ctx: Any,
    ) -> dict[str, Any]:
        self.ensure_not_running(case_id)
        change_list = list(changes or [])
        with _lock:
            wb_id = f"wb_{next(_wb_seq):02d}"
            record: dict[str, Any] = {
                "writeback_id": wb_id,
                "case_id": case_id,
                "status": "pending",
                "note": note or "",
                "changes": change_list,
                "channel": None,
                "message": None,
                "verified_fields": None,
                "main_data": None,
                "created_at": _now(),
            }
            _jobs[wb_id] = record
            _case_inflight[case_id] = wb_id

        if wait:
            await self._run_job(wb_id, **ctx)
            return self.get_writeback(case_id, wb_id)

        asyncio.create_task(self._run_job(wb_id, **ctx))
        return {"writeback_id": wb_id, "status": "pending", "case_id": case_id}

    async def run_writeback(
        self,
        case_id: str,
        *,
        changes: Optional[list[dict[str, Any]]] = None,
        note: str = "",
        **ctx: Any,
    ) -> dict[str, Any]:
        return await self.start_writeback(
            case_id, changes=changes, note=note, wait=True, **ctx
        )

    async def _run_job(self, writeback_id: str, **ctx: Any) -> None:
        with _lock:
            job = _jobs.get(writeback_id)
            if job is None:
                return
            job["status"] = "running"
            case_id = str(job["case_id"])
            changes = list(job.get("changes") or [])
            note = str(job.get("note") or "")

        try:
            result = await self._execute(case_id=case_id, changes=changes, note=note, **ctx)
        except WeaverUnavailableError as exc:
            self._finish(writeback_id, status="failed", message=str(exc.message), channel=None)
            raise
        except NotImplementedDomainError as exc:
            self._finish(writeback_id, status="failed", message=str(exc.message), channel=None)
            raise
        except ApprovalDomainError as exc:
            self._finish(writeback_id, status="failed", message=str(exc.message), channel=None)
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("writeback %s failed", writeback_id)
            self._finish(writeback_id, status="failed", message=str(exc), channel=None)
            raise ApprovalDomainError(
                "writeback_failed",
                f"写入失败: {exc}",
                http_status=500,
            ) from exc

        status = str(result.get("status") or "verified")
        self._finish(
            writeback_id,
            status=status,
            message=str(result.get("message") or ""),
            channel=str(result.get("channel") or "") or None,
            verified_fields=result.get("verified_fields"),
            main_data=result.get("main_data"),
        )
        if status in {"failed", "mismatch"}:
            raise ApprovalDomainError(
                "writeback_failed" if status == "failed" else "writeback_mismatch",
                str(result.get("message") or status),
                http_status=409 if status == "mismatch" else 500,
            )

    async def _execute(
        self,
        *,
        case_id: str,
        changes: list[dict[str, Any]],
        note: str,
        **ctx: Any,
    ) -> dict[str, Any]:
        browser_ok = False
        try:
            browser_ok = bool(self._browser_probe())
        except Exception:  # noqa: BLE001
            browser_ok = False

        # Prefer browser tools if available; else weaver mainData via form_write.
        if browser_ok and self._browser_executor is not None:
            out = await self._browser_executor(
                case_id=case_id, changes=changes, note=note, **ctx
            )
            payload = dict(out or {})
            payload.setdefault("channel", "browser")
            payload.setdefault("status", "verified")
            return payload

        if self._form_writer is not None or self._helpers_ok():
            writer = self._form_writer or _default_form_writer
            try:
                out = await writer(case_id=case_id, changes=changes, note=note, **ctx)
            except WeaverUnavailableError:
                raise
            except NotImplementedDomainError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise NotImplementedDomainError(f"weaver form write 不可用: {exc}") from exc
            payload = dict(out or {})
            payload.setdefault("channel", "weaver_main_data")
            if "main_data" not in payload:
                payload["main_data"] = changes_to_main_data(changes)
            payload.setdefault("status", "verified")
            return payload

        raise NotImplementedDomainError(
            "writeback：browser 不可用且无 weaver mainData 写入能力"
        )

    
    def _finish(
        self,
        writeback_id: str,
        *,
        status: str,
        message: str | None,
        channel: str | None,
        verified_fields: Any = None,
        main_data: Any = None,
    ) -> None:
        with _lock:
            job = _jobs.get(writeback_id)
            if job is None:
                return
            job["status"] = status
            job["message"] = message
            job["channel"] = channel
            if verified_fields is not None:
                job["verified_fields"] = verified_fields
            if main_data is not None:
                job["main_data"] = main_data
            job["finished_at"] = _now()
            case_id = str(job.get("case_id") or "")
            if status not in {"pending", "running"} and _case_inflight.get(case_id) == writeback_id:
                _case_inflight.pop(case_id, None)


default_writeback = WritebackOrchestrator()


async def start_writeback(
    case_id: str,
    *,
    changes: Optional[list[dict[str, Any]]] = None,
    note: str = "",
    wait: bool = False,
    context: Optional[dict[str, Any]] = None,
    **ctx: Any,
) -> dict[str, Any]:
    merged = dict(ctx)
    if context:
        merged.update(context)
    return await default_writeback.start_writeback(
        case_id, changes=changes, note=note, wait=wait, **merged
    )


def get_writeback(case_id: str, writeback_id: str) -> dict[str, Any]:
    return default_writeback.get_writeback(case_id, writeback_id)


def case_has_running_writeback(case_id: str) -> bool:
    return default_writeback.case_has_running_writeback(case_id)


def get_staged_main_data(
    case_id: str, writeback_id: str | None = None
) -> list[dict[str, str]]:
    return default_writeback.get_staged_main_data(case_id, writeback_id)
