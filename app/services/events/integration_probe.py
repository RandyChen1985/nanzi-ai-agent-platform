"""Admin integration probe: sign → ingest → route check → outcome (no long wait)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import EventSource, InboundEvent
from app.services.events.event_outcome import build_event_outcome
from app.services.events.ingest_service import get_secret, ingest_webhook
from app.services.events.ip_policy import IpPolicyError, assert_ip_allowed
from app.services.events.verify import EventVerifyError

logger = logging.getLogger(__name__)

PROBE_EXTERNAL_ID_PREFIX = "nanzi-probe-"


@dataclass
class ProbeStep:
    id: str
    ok: bool
    title: str
    detail: str
    skipped: bool = False


@dataclass
class IntegrationProbeResult:
    ok: bool
    steps: list[ProbeStep] = field(default_factory=list)
    event_id: Optional[str] = None
    probe_external_id: Optional[str] = None


def _step(
    step_id: str,
    *,
    ok: bool,
    title: str,
    detail: str,
    skipped: bool = False,
) -> ProbeStep:
    return ProbeStep(
        id=step_id, ok=ok, title=title, detail=detail, skipped=skipped
    )


def _skipped(step_id: str, title: str, reason: str = "上一步未通过，已跳过") -> ProbeStep:
    return _step(step_id, ok=False, title=title, detail=reason, skipped=True)


def _inject_probe_ids(body: dict[str, Any], probe_external_id: str) -> dict[str, Any]:
    """Best-effort: set common id fields so mapping can produce nanzi-probe-* external_id."""
    out = dict(body)
    out["id"] = probe_external_id
    out["external_id"] = probe_external_id
    data = out.get("data")
    if isinstance(data, dict):
        nested = dict(data)
        nested["id"] = probe_external_id
        nested.setdefault("kind", "probe")
        nested.setdefault("note", "nanzi integration probe")
        out["data"] = nested
    elif "data" not in out:
        # Support mappings like $.data.id without requiring caller body shape
        out["data"] = {
            "id": probe_external_id,
            "kind": "probe",
            "note": "nanzi integration probe",
        }
    out.setdefault("message", "nanzi integration probe")
    return out


def _default_body(probe_external_id: str) -> dict[str, Any]:
    return _inject_probe_ids({}, probe_external_id)


def _sign_headers(
    *,
    body_bytes: bytes,
    secret: str,
    header_name: str,
    prefix: Optional[str],
) -> dict[str, str]:
    digest = hmac.new(
        secret.encode("utf-8"), body_bytes, hashlib.sha256
    ).hexdigest()
    value = f"{prefix}{digest}" if prefix else digest
    return {
        "content-type": "application/json",
        header_name: value,
    }


async def run_integration_probe(
    session: AsyncSession,
    source: EventSource,
    *,
    client_ip: str,
    body: Optional[dict[str, Any]] = None,
) -> IntegrationProbeResult:
    """Run portal 一键验通. Does not wait for Agent terminal state."""
    steps: list[ProbeStep] = []
    probe_external_id = f"{PROBE_EXTERNAL_ID_PREFIX}{uuid.uuid4().hex[:16]}"

    # --- prerequisites ---
    secret_ref = (getattr(source, "secret_ref", None) or "").strip()
    mapping_spec = getattr(source, "mapping_spec", None)
    if not secret_ref:
        steps.append(
            _step(
                "prerequisites",
                ok=False,
                title="来源与映射",
                detail="未配置来源密钥，请先轮换/设置密钥",
            )
        )
        steps.extend(
            [
                _skipped("ip_policy", "IP 策略"),
                _skipped("ingest", "入站验签"),
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )
    if not mapping_spec:
        steps.append(
            _step(
                "prerequisites",
                ok=False,
                title="来源与映射",
                detail="没有已发布映射；请试投通过后发布，运行时不会使用草稿",
            )
        )
        steps.extend(
            [
                _skipped("ip_policy", "IP 策略"),
                _skipped("ingest", "入站验签"),
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )

    steps.append(
        _step(
            "prerequisites",
            ok=True,
            title="来源与映射",
            detail="已发布映射；密钥已配置",
        )
    )

    # --- IP ---
    try:
        matched = assert_ip_allowed(client_ip, getattr(source, "ip_policy_json", None))
        steps.append(
            _step(
                "ip_policy",
                ok=True,
                title="IP 策略",
                detail=f"探针客户端 IP {client_ip} 已允许（规则：{matched}）",
            )
        )
    except IpPolicyError as exc:
        steps.append(
            _step(
                "ip_policy",
                ok=False,
                title="IP 策略",
                detail=(
                    f"{exc.message}（客户端 IP {client_ip}）。"
                    "请在本源 IP 策略中 allow 该地址，或用 0.0.0.0 放行全部 IPv4"
                    "（不要写 0.0.0.0/0）。"
                    "说明：门户自检 IP 与对接方出口 IP 可能不同，对方仍须跑导出脚本验证。"
                ),
            )
        )
        steps.extend(
            [
                _skipped("ingest", "入站验签"),
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )

    # --- ingest ---
    payload = _inject_probe_ids(dict(body) if body else _default_body(probe_external_id), probe_external_id)
    body_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    try:
        secret = await get_secret(secret_ref)
    except Exception as exc:  # noqa: BLE001
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail=f"无法解析来源密钥：{exc}",
            )
        )
        steps.extend(
            [
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )

    header_name = (getattr(source, "verify_header", None) or "x-signature").strip()
    prefix = (getattr(source, "verify_prefix", None) or "").strip() or None
    headers = _sign_headers(
        body_bytes=body_bytes,
        secret=secret,
        header_name=header_name,
        prefix=prefix,
    )

    try:
        ingest = await ingest_webhook(
            session,
            source.source_key,
            body_bytes,
            headers,
            client_ip=client_ip,
        )
    except EventVerifyError as exc:
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail=f"验签失败：{exc}",
            )
        )
        steps.extend(
            [
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )
    except IpPolicyError as exc:
        # ingest also checks IP; should be rare after our check
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail=exc.message,
            )
        )
        steps.extend(
            [
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("integration probe ingest failed: %s", exc, exc_info=True)
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail=f"入站失败：{exc}",
            )
        )
        steps.extend(
            [
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False, steps=steps, probe_external_id=probe_external_id
        )

    if ingest.ignored or not ingest.event_id:
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail="入站被忽略或未生成事件（可能被映射判为心跳/空映射）。请调整探针 body 或映射。",
            )
        )
        steps.extend(
            [
                _skipped("routing", "路由命中"),
                _skipped("outcome", "查结局"),
            ]
        )
        return IntegrationProbeResult(
            ok=False,
            steps=steps,
            event_id=ingest.event_id,
            probe_external_id=probe_external_id,
        )

    event_id = str(ingest.event_id)
    steps.append(
        _step(
            "ingest",
            ok=True,
            title="入站验签",
            detail=(
                f"成功；event_id={event_id}；external_id={probe_external_id}"
                + ("；幂等命中" if ingest.duplicate else "")
            ),
        )
    )

    # --- routing ---
    routed = list(ingest.routed or [])
    if not routed:
        steps.append(
            _step(
                "routing",
                ok=False,
                title="路由命中",
                detail="无路由：检查事件 type 是否命中启用中的路由，以及映射是否已发布",
            )
        )
    else:
        steps.append(
            _step(
                "routing",
                ok=True,
                title="路由命中",
                detail=f"routed={routed}",
            )
        )

    # --- outcome (auth/path only; queued is OK) ---
    event = await session.get(InboundEvent, event_id)
    if event is None or str(event.source_key) != str(source.source_key):
        steps.append(
            _step(
                "outcome",
                ok=False,
                title="查结局",
                detail="入站后未能读到本源事件，无法验证查结局",
            )
        )
        return IntegrationProbeResult(
            ok=False,
            steps=steps,
            event_id=event_id,
            probe_external_id=probe_external_id,
        )

    outcome = build_event_outcome(event)
    runs = outcome.get("runs") or []
    state = None
    if runs:
        state = runs[0].get("state")
    if not routed:
        # still report outcome readability
        steps.append(
            _step(
                "outcome",
                ok=True,
                title="查结局",
                detail=(
                    f"可读取结局；state={state or 'n/a'}（鉴权/读取 OK；"
                    "因无路由不会进入派发）"
                ),
            )
        )
        return IntegrationProbeResult(
            ok=False,
            steps=steps,
            event_id=event_id,
            probe_external_id=probe_external_id,
        )

    detail = f"可读取结局；state={state or 'n/a'}"
    if state in (None, "queued"):
        detail += "（鉴权 OK，结局待执行——自检不等待 Agent 跑完）"
    steps.append(
        _step(
            "outcome",
            ok=True,
            title="查结局",
            detail=detail,
        )
    )
    overall = all(s.ok and not s.skipped for s in steps)
    return IntegrationProbeResult(
        ok=overall,
        steps=steps,
        event_id=event_id,
        probe_external_id=probe_external_id,
    )
