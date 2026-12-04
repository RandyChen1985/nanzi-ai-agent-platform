"""内部预审连开发库验收。只删除本用例写入的 request_key。"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.api.portal.endpoints import smart_approval
from app.core.config import get_settings
from app.core.dependencies import require_api_key
from app.core.orm import AsyncSessionLocal
from app.core.redis import close_redis, get_redis, init_redis
from app.models.event_ingress import InboundEvent
from app.models.user import User
from app.services.auth_service import AuthService
from app.services.events.dispatch_queue import DISPATCH_QUEUE_KEY
from app.utils.encryption import get_api_key_manager

_BASE = "/api/portal/apps/approval"
_BODY_PATH = Path("/tmp/nanzi-precheck-live-body.json")
_SERVICE_USER = "集成预审"
_PROBE_USER = "预审探针"


def _live_app() -> FastAPI:
    app = FastAPI()
    app.include_router(
        smart_approval.router,
        prefix=_BASE,
        dependencies=[Depends(require_api_key)],
    )
    return app


def _body(*, owner_user_id: int, request_key: str, capability_key: str = "travel_apply", flow_id: str | None = None) -> dict:
    source_ref = {
        "source_system": "picc",
        "request_id": "live-req",
        "source_task_key": "live-task",
        "workflow_id": "63",
        "node_id": None,
        "flow_id": flow_id,
    }
    return {
        "capability_key": capability_key,
        "review_generation": 1,
        "owner_user_id": owner_user_id,
        "task_uuid": "550e8400-e29b-41d4-a716-446655440000",
        "request_key": request_key,
        "source_ref": source_ref,
    }


async def _replay_main() -> str:
    body = json.loads(_BODY_PATH.read_text())
    await init_redis()
    try:
        key = (get_settings().PICC_INTEGRATION_API_KEY or "").strip()
        app = _live_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                f"{_BASE}/internal/prechecks",
                json=body,
                headers={"X-API-Key": key},
            )
        if resp.status_code != 200:
            raise SystemExit(f"replay status {resp.status_code}")
        return str(resp.json()["data"]["event_id"])
    finally:
        await close_redis()


def _key(label: str) -> str:
    import hashlib

    return hashlib.sha256(f"nanzi-internal-precheck-live-{label}".encode()).hexdigest()


async def _enabled_owners() -> list[int]:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.id).where(
                User.status == 1,
                User.user_name.notin_([_SERVICE_USER, _PROBE_USER]),
            ).order_by(User.id).limit(2)
        )
        return [int(row[0]) for row in result.all()]


async def _probe_key() -> tuple[int, str]:
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_name == _PROBE_USER))
        user = result.scalar_one_or_none()
    if user is None:
        plaintext = await AuthService.generate_api_key(
            user_name=_PROBE_USER,
            real_name="预审探针",
            role="user",
            remark="只用于证明普通 Key 不能调用内部预审",
            status=1,
        )
        async with AsyncSessionLocal() as session:
            result = await session.execute(select(User.id).where(User.user_name == _PROBE_USER))
            return int(result.scalar_one()), plaintext
    plaintext = get_api_key_manager().decrypt_api_key(user.api_key_encrypted)
    return int(user.id), plaintext


async def _delete_keys(keys: list[str]) -> None:
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(InboundEvent).where(InboundEvent.request_key.in_(keys))
        )
        await session.commit()


@pytest.mark.asyncio
async def test_section7_against_dev_database():
    configured = (get_settings().PICC_INTEGRATION_API_KEY or "").strip()
    if not configured:
        pytest.skip("PICC_INTEGRATION_API_KEY 未配置")

    owners = await _enabled_owners()
    if len(owners) < 2:
        pytest.skip("启用用户不足两人，无法验收 A/B 执行人")

    keys = [_key("a"), _key("b"), _key("bad-cap"), _key("conflict")]
    await init_redis()
    created_ids: list[str] = []
    try:
        await _delete_keys(keys)
        app = _live_app()
        probe_id, probe_key = await _probe_key()
        assert probe_id not in owners
        headers = {"X-API-Key": configured}
        body_a = _body(owner_user_id=owners[0], request_key=keys[0])
        body_b = _body(owner_user_id=owners[1], request_key=keys[1])

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            missing = await client.post(f"{_BASE}/internal/prechecks", json=body_a)
            assert missing.status_code == 401

            cookie = await AuthService.create_portal_session(probe_id)
            assert cookie
            cooked = await client.post(
                f"{_BASE}/internal/prechecks",
                json=body_a,
                cookies={"portal_session": cookie},
            )
            assert cooked.status_code == 403

            ordinary = await client.post(
                f"{_BASE}/internal/prechecks",
                json=body_a,
                headers={"X-API-Key": probe_key},
            )
            assert ordinary.status_code == 403

            created = await client.post(
                f"{_BASE}/internal/prechecks", json=body_a, headers=headers
            )
            assert created.status_code == 200, created.text
            payload = created.json()["data"]
            event_id = payload["event_id"]
            created_ids.append(event_id)
            uuid.UUID(event_id)
            assert payload["run_id"] == event_id
            assert payload["owner_user_id"] == str(owners[0])
            assert payload["status"] == "pending"
            assert payload["review_content"] is None

            same = await client.post(
                f"{_BASE}/internal/prechecks", json=body_a, headers=headers
            )
            assert same.status_code == 200
            assert same.json()["data"]["event_id"] == event_id

            _BODY_PATH.write_text(json.dumps(body_a))
            child_env = {k: v for k, v in __import__("os").environ.items() if k != "ALLOWED_ORIGINS"}
            child_env["EVENT_DISPATCH_WORKER"] = "0"
            proc = subprocess.run(
                [sys.executable, "-m", "tests.api.portal.test_internal_precheck_live", "replay"],
                cwd=str(Path(__file__).resolve().parents[3]),
                env=child_env,
                text=True,
                capture_output=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stderr
            assert proc.stdout.strip() == event_id

            conflict = await client.post(
                f"{_BASE}/internal/prechecks",
                json=_body(
                    owner_user_id=owners[0],
                    request_key=keys[0],
                    capability_key="travel_expense",
                    flow_id="flow-live",
                ),
                headers=headers,
            )
            assert conflict.status_code == 409
            assert conflict.json()["data"]["error_code"] == "payload_conflict"

            invalid_owner = await client.post(
                f"{_BASE}/internal/prechecks",
                json=_body(owner_user_id=0, request_key=keys[3]),
                headers=headers,
            )
            assert invalid_owner.status_code == 422
            assert invalid_owner.json()["data"]["error_code"] == "owner_invalid"

            unknown = await client.post(
                f"{_BASE}/internal/prechecks",
                json=_body(
                    owner_user_id=owners[0],
                    request_key=keys[2],
                    capability_key="manual",
                ),
                headers=headers,
            )
            assert unknown.status_code == 422
            assert unknown.json()["data"]["error_code"] == "capability_unsupported"

            other = await client.post(
                f"{_BASE}/internal/prechecks", json=body_b, headers=headers
            )
            assert other.status_code == 200, other.text
            other_id = other.json()["data"]["event_id"]
            created_ids.append(other_id)
            assert other_id != event_id
            assert other.json()["data"]["owner_user_id"] == str(owners[1])

            async with AsyncSessionLocal() as session:
                event = await session.get(InboundEvent, event_id)
                assert event is not None
                assert int(event.executor_user_id) == owners[0]
                assert int(event.producer_user_id) != owners[0]
                event.status = "dispatching"
                event.updated_at = datetime.utcnow() - timedelta(seconds=1200)
                await session.commit()

            from app.services.events import dispatch_worker as dw

            await dw.reclaim_stale_dispatching(stale_after_s=60)
            async with AsyncSessionLocal() as session:
                event = await session.get(InboundEvent, event_id)
                assert event.status == "dispatching"

            found = await client.get(
                f"{_BASE}/internal/prechecks/{keys[0]}",
                headers=headers,
            )
            assert found.status_code == 200
            assert found.json()["data"]["status"] == "needs_review"
            assert found.json()["data"]["event_id"] == event_id

            card = {
                "decision": "pass",
                "suggested_action": "approve",
                "risk": "green",
                "confidence": "high",
                "headline": "可以出差",
                "reasons": [],
                "field_checks": [],
                "suggested_comment": "同意",
                "checks": [{"id": "purpose_present", "result": "pass", "note": "已填写"}],
                "source": {
                    "request_id": "live-req",
                    "workflow_id": "63",
                    "node_id": "1535",
                    "flow_name": "出差申请",
                },
            }
            async with AsyncSessionLocal() as session:
                event = await session.get(InboundEvent, event_id)
                event.status = "dispatched"
                event.dispatch = {"summary": json.dumps(card, ensure_ascii=False)}
                event.updated_at = datetime.utcnow()
                await session.commit()
            done = await client.get(
                f"{_BASE}/internal/prechecks/{keys[0]}",
                headers=headers,
            )
            assert done.status_code == 200
            done_body = done.json()["data"]
            assert done_body["status"] == "succeeded"
            assert done_body["review_content"]["decision"] == "pass"

            from app.models.event_ingress import EventRoute

            async with AsyncSessionLocal() as session:
                route_result = await session.execute(
                    select(EventRoute.id).where(
                        EventRoute.enabled.is_(True),
                        EventRoute.source_key == "approval-travel-review",
                    ).limit(1)
                )
                route_id = route_result.scalar_one_or_none()
                event = await session.get(InboundEvent, other_id)
                event.executor_user_id = None
                event.status = "queued"
                if route_id:
                    event.route_hits = [str(route_id)]
                await session.commit()

            if route_id:
                original_run = dw.run_event_agent

                async def _no_agent(*_args, **_kwargs):
                    raise AssertionError("must not run agent")

                dw.run_event_agent = _no_agent
                try:
                    outcome = await dw.process_inbound_event(other_id)
                finally:
                    dw.run_event_agent = original_run
                assert outcome == "failed"
                async with AsyncSessionLocal() as session:
                    event = await session.get(InboundEvent, other_id)
                    assert event.status == "failed"
                    assert "执行人" in str((event.dispatch or {}).get("error") or "")
    finally:
        await _delete_keys(keys)
        redis = await get_redis()
        if redis is not None:
            for event_id in created_ids:
                await redis.lrem(DISPATCH_QUEUE_KEY, 0, event_id)
        await close_redis()
        _BODY_PATH.unlink(missing_ok=True)


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "replay":
    print(asyncio.run(_replay_main()))
