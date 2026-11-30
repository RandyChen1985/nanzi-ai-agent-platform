"""差旅预审 run：事件中心入站 → worker 异步派发 → 客户端轮询结论卡。

主路径：启动时读 Portal、入站 ``approval.travel_review`` 并入队；
advance / GET 只读 ``dispatch``，**不**同步 ``process_inbound_event``
（避免抢跑 Agent、拖垮 HTTP）。picc 反复轮询即可。
单测可注入 ``event_process`` 模拟派发。
规则出卡仅在 ``TRAVEL_REVIEW_RULES_FALLBACK=1`` 时作兜底。
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import logging
import os
import uuid
from typing import Any, Awaitable, Callable, Mapping, Optional

from app.services.approval import travel_events as te
from app.services.approval.domain.queueing import case_id_for_request
from app.services.approval.travel_review import TravelReviewParseError
from app.services.approval.weaver.client import assert_portal_success
from app.services.approval.weaver.oidc import PortalOidcHeaders

logger = logging.getLogger(__name__)

ClientFactory = Callable[[], Any]
EventIngestFn = Callable[..., Awaitable[str]]
EventProcessFn = Callable[[str], Awaitable[Optional[str]]]
DispatchLoaderFn = Callable[[str], Awaitable[Optional[dict[str, Any]]]]
EventStateLoaderFn = Callable[[str], Awaitable[Optional[dict[str, Any]]]]

# 生产 advance 只读一次；注入 process 的单测可提高 attempts。
_DEFAULT_POLL_ATTEMPTS = 1
_DEFAULT_POLL_INTERVAL_S = 0.05


def _env_int(name: str, default: int) -> int:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = str(os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(0.01, float(raw))
    except ValueError:
        return default


def _dispatch_has_blob(dispatch: Mapping[str, Any] | None) -> bool:
    if not isinstance(dispatch, Mapping):
        return False
    for key in ("content", "agent_content", "summary"):
        if str(dispatch.get(key) or "").strip():
            return True
    return False


def _dispatch_terminal_failure(dispatch: Mapping[str, Any] | None) -> bool:
    if not isinstance(dispatch, Mapping):
        return False
    if str(dispatch.get("error") or "").strip():
        return True
    status = str(dispatch.get("agent_status") or "").strip().lower()
    return status in {"failed", "error", "cancelled"}


class ReviewRunStore:
    """进程内 run 存储（第一期；与 stub 同寿命）。"""

    def __init__(self) -> None:
        self._runs: dict[str, dict[str, Any]] = {}
        self._seq = itertools.count(1)

    def new_run_id(self) -> str:
        # uuid 后缀避免进程重启后 tr_0001 撞上库里旧入站事件
        return f"tr_{next(self._seq):04d}_{uuid.uuid4().hex[:8]}"

    def put(self, run_id: str, rec: dict[str, Any]) -> None:
        self._runs[run_id] = rec

    def get(self, run_id: str) -> Optional[dict[str, Any]]:
        return self._runs.get(run_id)


_DEFAULT_STORE = ReviewRunStore()


def _ingest_call_kwargs(
    fn: EventIngestFn,
    *,
    request_id: str,
    detail: dict[str, Any],
    run_id: str,
    user_id: Any,
    force: bool = False,
) -> dict[str, Any]:
    """只传入注入函数认识的关键字，避免旧测试签名被多出来的参数打断。"""
    kwargs: dict[str, Any] = {
        "request_id": request_id,
        "detail": detail,
        "run_id": run_id,
    }
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    accepts_var = any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if user_id is not None and ("user_id" in params or accepts_var):
        kwargs["user_id"] = user_id
    if force and ("force" in params or accepts_var):
        kwargs["force"] = True
    return kwargs


class ReviewRunner:
    def __init__(
        self,
        *,
        store: ReviewRunStore | None = None,
        client_factory: ClientFactory | None = None,
        event_ingest: EventIngestFn | None = None,
        event_process: EventProcessFn | None = None,
        dispatch_loader: DispatchLoaderFn | None = None,
        event_state_loader: EventStateLoaderFn | None = None,
        poll_attempts: int | None = None,
        poll_interval_s: float | None = None,
    ) -> None:
        self._store = store or _DEFAULT_STORE
        self._client_factory = client_factory
        self._event_ingest = event_ingest
        self._event_process = event_process or te.process_travel_review_event
        self._dispatch_loader = dispatch_loader or te.load_event_dispatch
        if event_state_loader is not None:
            self._event_state_loader = event_state_loader
        elif dispatch_loader is not None:
            # 单测只注入 dispatch_loader 时：无真实 status，空 status 会走 process（与旧行为一致）
            async def _state_from_dispatch(
                eid: str, _loader: DispatchLoaderFn = dispatch_loader
            ) -> Optional[dict[str, Any]]:
                blob = await _loader(eid)
                return {"status": "", "dispatch": blob}

            self._event_state_loader = _state_from_dispatch
        else:
            self._event_state_loader = te.load_event_state
        # 仅当调用方注入了非默认 process 时，advance 才内联触发（单测）
        self._inline_process = (
            event_process is not None
            and event_process is not te.process_travel_review_event
        )
        self._poll_attempts = (
            poll_attempts
            if poll_attempts is not None
            else _env_int("TRAVEL_REVIEW_POLL_ATTEMPTS", _DEFAULT_POLL_ATTEMPTS)
        )
        self._poll_interval_s = (
            poll_interval_s
            if poll_interval_s is not None
            else _env_float(
                "TRAVEL_REVIEW_POLL_INTERVAL_S", _DEFAULT_POLL_INTERVAL_S
            )
        )

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        from app.services.approval.domain import weaver_gateway as gateway

        return gateway.build_weaver_client()

    async def start_review_run(
        self,
        *,
        case_id: str,
        request_id: str,
        oidc: PortalOidcHeaders,
        force: bool = False,
        event_id: str | None = None,
        detail_snapshot: dict[str, Any] | None = None,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        run_id = self._store.new_run_id()
        supplied = (event_id or "").strip()
        eid = supplied or f"evt_{run_id}"
        rec: dict[str, Any] = {
            "run_id": run_id,
            "case_id": case_id,
            "request_id": request_id,
            "kind": "review",
            "status": "pending",
            "review_content": None,
            "event_id": eid,
            "error": None,
            "user_id": user_id,
            "force": bool(force),
            "_oidc": oidc,
        }
        if detail_snapshot is not None:
            rec["_detail"] = dict(detail_snapshot)
        self._store.put(run_id, rec)
        if not supplied or supplied.startswith("evt_"):
            await self._bootstrap_pending(rec)
        await self._hydrate_from_event_if_ready(rec)
        return self._public(rec)

    def get_review_run(self, case_id: str, run_id: str) -> dict[str, Any]:
        rec = self._store.get(run_id)
        if rec is None or str(rec.get("case_id")) != str(case_id):
            raise KeyError(run_id)
        return self._public(rec)

    async def _load_detail(
        self, *, request_id: str, oidc: Any, rec: dict[str, Any]
    ) -> dict[str, Any]:
        cached = rec.get("_detail")
        if isinstance(cached, dict) and cached:
            return cached
        client = self._client()
        raw = await client.call_detail_api(business_key=request_id, oidc=oidc)
        data = assert_portal_success(raw)
        if not isinstance(data, dict):
            data = {}
        data.setdefault("requestid", request_id)
        rec["_detail"] = data
        return data

    async def _bootstrap_pending(self, rec: dict[str, Any]) -> None:
        """试跑/启动时读 Portal 详情并入站，失败留待 advance 再试。"""
        run_id = str(rec.get("run_id") or "")
        request_id = str(rec.get("request_id") or "")
        try:
            detail = await self._load_detail(
                request_id=request_id,
                oidc=rec.get("_oidc"),
                rec=rec,
            )
            event_id = await self._ensure_ingested(
                run_id=run_id,
                request_id=request_id,
                detail=detail,
            )
            rec["event_id"] = event_id
        except Exception as exc:  # noqa: BLE001
            logger.warning("travel review run %s ingest skipped: %s", run_id, exc)

    async def _hydrate_from_event_if_ready(self, rec: dict[str, Any]) -> None:
        """能力侧已有结论时，启动接口直接返回 succeeded，避免前端空转轮询。"""
        if str(rec.get("status") or "") != "pending":
            return
        event_id = str(rec.get("event_id") or "").strip()
        if not event_id or event_id.startswith("evt_"):
            return
        try:
            state = await self._event_state_loader(event_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "travel review run %s hydrate state failed: %s",
                rec.get("run_id"),
                exc,
            )
            return
        status = str((state or {}).get("status") or "")
        dispatch = (state or {}).get("dispatch")
        if not isinstance(dispatch, dict):
            dispatch = None
        detail = rec.get("_detail") if isinstance(rec.get("_detail"), dict) else {}
        if _dispatch_has_blob(dispatch) or (
            status == "dispatched" and _dispatch_has_blob(dispatch)
        ):
            try:
                card = te.resolve_card_from_dispatch(dispatch, detail=detail)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "travel review run %s hydrate parse failed: %s",
                    rec.get("run_id"),
                    exc,
                )
                return
            rec["status"] = "succeeded"
            rec["review_content"] = card
            rec["error"] = None
            return
        if _dispatch_terminal_failure(dispatch) or status == "failed":
            try:
                card = te.resolve_card_from_dispatch(dispatch, detail=detail)
                rec["status"] = "succeeded"
                rec["review_content"] = card
                rec["error"] = None
            except Exception as exc:  # noqa: BLE001
                rec["status"] = "failed"
                rec["review_content"] = None
                rec["error"] = str(exc)[:500]

    async def _ensure_ingested(
        self,
        *,
        run_id: str,
        request_id: str,
        detail: dict[str, Any],
    ) -> str:
        rec = self._store.get(run_id)
        if rec is None:
            raise KeyError(run_id)
        event_id = str(rec.get("event_id") or "").strip()
        if event_id and not event_id.startswith("evt_"):
            return event_id

        user_id = rec.get("user_id")
        force = bool(rec.get("force"))
        if self._event_ingest is not None:
            event_id = await self._event_ingest(
                **_ingest_call_kwargs(
                    self._event_ingest,
                    request_id=request_id,
                    detail=detail,
                    run_id=run_id,
                    user_id=user_id,
                    force=force,
                )
            )
        else:
            from app.core.orm import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                event_id = await te.ingest_travel_review_event(
                    session,
                    request_id=request_id,
                    detail=detail,
                    run_id=run_id,
                    owner_user_id=user_id,
                    force=force,
                )
        rec["event_id"] = event_id
        return event_id

    async def _await_dispatch(
        self, event_id: str
    ) -> tuple[Optional[str], Optional[dict[str, Any]]]:
        """读派发结局；生产路径不内联跑 Agent，交给事件 worker + 客户端轮询。"""
        if self._inline_process:
            process_status = await self._event_process(event_id)
            dispatch = await self._dispatch_loader(event_id)
            if _dispatch_has_blob(dispatch) or _dispatch_terminal_failure(dispatch):
                return process_status, dispatch
            if process_status in {"dispatched", "failed", "awaiting"}:
                return process_status, dispatch
            attempts = max(1, int(self._poll_attempts))
            interval = float(self._poll_interval_s)
            for _ in range(1, attempts):
                await asyncio.sleep(interval)
                if process_status is None:
                    process_status = await self._event_process(event_id)
                dispatch = await self._dispatch_loader(event_id)
                if _dispatch_has_blob(dispatch) or _dispatch_terminal_failure(
                    dispatch
                ):
                    return process_status, dispatch
                if process_status in {"dispatched", "failed", "awaiting"}:
                    return process_status, dispatch
            return process_status, dispatch

        state = await self._event_state_loader(event_id)
        status = str((state or {}).get("status") or "") or None
        dispatch = (state or {}).get("dispatch")
        if not isinstance(dispatch, dict):
            dispatch = None
        # queued / 卡住的 dispatching：补推队列（不内联跑 Agent）
        if status in {"queued", "received", "dispatching"}:
            try:
                await te.kick_travel_review_dispatch(event_id)
                state = await self._event_state_loader(event_id)
                status = str((state or {}).get("status") or "") or status
                dispatch = (state or {}).get("dispatch")
                if not isinstance(dispatch, dict):
                    dispatch = None
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "travel review run kick enqueue failed for %s: %s",
                    event_id,
                    exc,
                )
        return status, dispatch

    async def _complete_via_agent_event(
        self, *, event_id: str, detail: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        """解析结论卡；派发仍在进行时返回 ``None``（run 保持 pending）。"""
        process_status, dispatch = await self._await_dispatch(event_id)
        if _dispatch_has_blob(dispatch):
            return te.resolve_card_from_dispatch(dispatch, detail=detail)
        if _dispatch_terminal_failure(dispatch) or process_status == "failed":
            return te.resolve_card_from_dispatch(dispatch, detail=detail)
        # claim lost / 仍在 dispatching：留给后续 GET 继续等
        if process_status is None or process_status in {
            "queued",
            "received",
            "dispatching",
        }:
            return None
        return te.resolve_card_from_dispatch(dispatch, detail=detail)

    async def advance_review_run(self, run_id: str) -> dict[str, Any]:
        rec = self._store.get(run_id)
        if rec is None:
            raise KeyError(run_id)
        if str(rec.get("status")) != "pending":
            return self._public(rec)

        oidc = rec.get("_oidc")
        request_id = str(rec.get("request_id") or "")
        try:
            detail = await self._load_detail(
                request_id=request_id, oidc=oidc, rec=rec
            )
            event_id = await self._ensure_ingested(
                run_id=run_id,
                request_id=request_id,
                detail=detail,
            )
            card = await self._complete_via_agent_event(
                event_id=event_id,
                detail=detail,
            )
            if card is None:
                # worker 仍在跑：保持 pending，不写 error
                return self._public(rec)
            rec["status"] = "succeeded"
            rec["review_content"] = card
            rec["error"] = None
        except Exception as exc:  # noqa: BLE001 — 失败写入 run，供轮询展示
            logger.warning("travel review run %s failed: %s", run_id, exc)
            rec["status"] = "failed"
            rec["review_content"] = None
            rec["error"] = str(exc)[:500]
            if isinstance(exc, TravelReviewParseError):
                rec["error"] = f"结论卡解析失败: {exc}"
        return self._public(rec)

    async def start_trial_runs(
        self,
        *,
        request_ids: list[str],
        oidc: PortalOidcHeaders,
        force: bool = False,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        runs: list[dict[str, Any]] = []
        seen: list[str] = []
        for raw_id in request_ids:
            rid = str(raw_id or "").strip()
            if not rid:
                continue
            seen.append(rid)
            case_id = case_id_for_request(rid)
            started = await self.start_review_run(
                case_id=case_id,
                request_id=rid,
                oidc=oidc,
                force=force,
                user_id=user_id,
            )
            runs.append(started)
        return {"runs": runs, "count": len(runs), "request_ids": seen}

    @staticmethod
    def _public(rec: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "run_id": rec["run_id"],
            "case_id": rec["case_id"],
            "request_id": rec.get("request_id"),
            "status": rec["status"],
            "review_content": rec.get("review_content"),
            "event_id": rec.get("event_id"),
            "error": rec.get("error"),
        }


def get_default_review_runner() -> ReviewRunner:
    return ReviewRunner()