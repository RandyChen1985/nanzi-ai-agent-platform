"""Admin integration probe: sign → ingest → route check → outcome (Bearer+IP)."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import EventRoute, EventSource, InboundEvent
from app.services.events.event_outcome import (
    build_event_outcome,
    find_sources_for_bearer,
)
from app.services.events.ingest_service import (
    EventSourceNotFound,
    get_secret,
    ingest_webhook,
)
from app.services.events.ip_policy import (
    IpPolicyError,
    assert_ip_allowed,
    evaluate_ip_policy,
)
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


def _human_exc(exc: BaseException) -> str:
    """Admin-facing short reason; never dump stack / infra internals."""
    if isinstance(exc, EventVerifyError):
        return "验签失败，请核对密钥与验签头/前缀"
    if isinstance(exc, IpPolicyError):
        return exc.message
    if isinstance(exc, EventSourceNotFound):
        return "来源不存在或已停用"
    if isinstance(exc, ValueError):
        msg = str(exc).strip()
        return msg[:200] if msg else "请求体或映射无效"
    return "内部错误，请查看服务日志"


_TEMPLATE_PATH_RE = re.compile(r"\{\$\.([^}]+)\}")
_SIMPLE_PATH_RE = re.compile(r"^\$?\.?[\w]+(?:\.[\w]+)*$")


def _normalize_mapping_path(path: str) -> str:
    cleaned = (path or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("$."):
        return cleaned[2:]
    if cleaned.startswith("$"):
        return cleaned[1:].lstrip(".")
    return cleaned


def _set_path(root: dict[str, Any], dotted: str, value: Any) -> None:
    segs = [s for s in _normalize_mapping_path(dotted).split(".") if s]
    if not segs:
        return
    cur: dict[str, Any] = root
    for seg in segs[:-1]:
        nxt = cur.get(seg)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[seg] = nxt
        cur = nxt
    cur[segs[-1]] = value


def _path_has_value(root: dict[str, Any], dotted: str) -> bool:
    segs = [s for s in _normalize_mapping_path(dotted).split(".") if s]
    cur: Any = root
    for seg in segs:
        if not isinstance(cur, dict) or seg not in cur:
            return False
        cur = cur[seg]
    return cur is not None and cur != ""


def _collect_mapping_paths(mapping: dict[str, Any]) -> list[str]:
    """Collect $.… paths referenced by mapping fields / type_template placeholders."""
    out: set[str] = set()

    def add_raw(raw: Any) -> None:
        if not isinstance(raw, str):
            return
        text = raw.strip()
        if not text:
            return
        found = False
        for m in _TEMPLATE_PATH_RE.finditer(text):
            out.add(_normalize_mapping_path(m.group(1)))
            found = True
        if not found and "{" not in text and _SIMPLE_PATH_RE.match(text):
            if "." in text or text.startswith("$"):
                out.add(_normalize_mapping_path(text))

    for key, value in mapping.items():
        if key == "ping_when" and isinstance(value, dict):
            add_raw(value.get("path"))
            continue
        add_raw(value)
    return sorted(out)


def _concrete_type_from_pattern(pattern: str) -> str:
    """Turn route type_pattern into a concrete type string for template binding."""
    return (pattern or "").replace("*", "probe")


def bind_type_template_fields(
    type_template: str, concrete_type: str
) -> Optional[dict[str, str]]:
    """Bind ``order.{$.kind}`` against ``order.paid`` → ``{"kind": "paid"}``."""
    if not type_template or "{" not in type_template:
        return None
    names: list[str] = []
    parts = re.split(r"(\{\$\.[^}]+\})", type_template)
    rx = ""
    for part in parts:
        m = re.fullmatch(r"\{\$\.([^}]+)\}", part)
        if m:
            names.append(m.group(1))
            rx += r"([^.]+)"
        else:
            rx += re.escape(part)
    matched = re.fullmatch(rx, concrete_type)
    if not matched:
        return None
    return {names[i]: matched.group(i + 1) for i in range(len(names))}


def build_probe_payload(
    *,
    mapping_spec: Any,
    route_type_patterns: list[str],
    probe_external_id: str,
    body: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build ingest body that satisfies mapping paths + at least one route type.

    - Fills missing mapping paths (``$.alert_id`` / ``$.case_id`` …) with probe id.
    - Forces the mapped ``external_id`` path to ``nanzi-probe-…``.
    - Binds ``type_template`` placeholders from the first enabled route pattern
      (e.g. ``order.paid`` → ``kind=paid``) so 一键验通不会卡在「无路由」。
    """
    out: dict[str, Any] = dict(body) if isinstance(body, dict) else {}
    mapping = mapping_spec if isinstance(mapping_spec, dict) else {}

    for path in _collect_mapping_paths(mapping):
        if not _path_has_value(out, path):
            _set_path(out, path, probe_external_id)

    tmpl = mapping.get("type_template")
    if isinstance(tmpl, str) and "{" in tmpl:
        for pattern in route_type_patterns:
            if not isinstance(pattern, str) or not pattern.strip():
                continue
            bound = bind_type_template_fields(
                tmpl, _concrete_type_from_pattern(pattern.strip())
            )
            if bound:
                for key, value in bound.items():
                    _set_path(out, key, value)
                break

    ext = mapping.get("external_id")
    if isinstance(ext, str) and ("$" in ext or ext.startswith("$")):
        # pure path or template with single path — force probe prefix on leaves
        if "{" in ext:
            for m in _TEMPLATE_PATH_RE.finditer(ext):
                _set_path(out, m.group(1), probe_external_id)
        else:
            _set_path(out, ext, probe_external_id)

    return _inject_probe_ids(out, probe_external_id)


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
        out["data"] = {
            "id": probe_external_id,
            "kind": "probe",
            "note": "nanzi integration probe",
        }
    out.setdefault("message", "nanzi integration probe")
    return out


async def _load_route_type_patterns(
    session: AsyncSession, source_key: str
) -> list[str]:
    try:
        result = await session.execute(
            select(EventRoute.type_pattern).where(
                EventRoute.source_key == source_key,
                EventRoute.enabled.is_(True),
            )
        )
        scalars = result.scalars()
        # 单测 AsyncMock：scalars()/all() 可能是未 await 的 coroutine
        if inspect.isawaitable(scalars):
            close = getattr(scalars, "close", None)
            if callable(close):
                close()
            return []
        rows = scalars.all()
        if inspect.isawaitable(rows):
            close = getattr(rows, "close", None)
            if callable(close):
                close()
            return []
        if not isinstance(rows, (list, tuple)):
            return []
        return [p for p in rows if isinstance(p, str) and p.strip()]
    except Exception:  # noqa: BLE001 — unit mocks / missing execute
        logger.debug(
            "integration probe: skip route bind for source_key=%s",
            source_key,
            exc_info=True,
        )
        return []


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


def _fail_prereq(detail: str, probe_external_id: str) -> IntegrationProbeResult:
    steps = [
        _step("prerequisites", ok=False, title="来源与映射", detail=detail),
        _skipped("ip_policy", "IP 策略"),
        _skipped("ingest", "入站验签"),
        _skipped("routing", "路由命中"),
        _skipped("outcome", "查结局"),
    ]
    return IntegrationProbeResult(
        ok=False, steps=steps, probe_external_id=probe_external_id
    )


async def _outcome_via_bearer_path(
    session: AsyncSession,
    *,
    source: EventSource,
    event_id: str,
    bearer_secret: str,
    client_ip: str,
) -> tuple[bool, str, Optional[str]]:
    """Mirror V1 GET /events/{id}: Bearer match + IP + ownership, then build outcome.

    Returns ``(ok, detail, state)``.
    """
    matched_sources = await find_sources_for_bearer(session, bearer_secret)
    if not matched_sources:
        return False, "查结局鉴权失败：来源密钥无法通过 Bearer 校验（等同 V1 401）", None
    if not any(str(s.source_key) == str(source.source_key) for s in matched_sources):
        return (
            False,
            "查结局鉴权失败：密钥未匹配到本源（等同 V1 401/404）",
            None,
        )

    ip_ok, ip_rule = evaluate_ip_policy(
        client_ip, getattr(source, "ip_policy_json", None)
    )
    if not ip_ok:
        return (
            False,
            f"查结局 IP 未允许（客户端 {client_ip}，规则：{ip_rule or 'default_deny'}；等同 V1 403）",
            None,
        )

    event = await session.get(InboundEvent, event_id)
    if event is None or str(event.source_key) != str(source.source_key):
        return False, "查结局失败：没有这条本源事件（等同 V1 404）", None

    outcome = build_event_outcome(event)
    runs = outcome.get("runs") or []
    state = (runs[0].get("state") if runs else None) or None
    detail = f"查结局通（Bearer+IP）；state={state or 'n/a'}"
    if state in (None, "queued"):
        detail += "（结局待执行——自检不等待 Agent 跑完）"
    return True, detail, state if isinstance(state, str) else None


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
    if not bool(getattr(source, "enabled", True)):
        return _fail_prereq(
            "来源已停用；请先启用后再验通（停用时对方入站也会失败）",
            probe_external_id,
        )

    secret_ref = (getattr(source, "secret_ref", None) or "").strip()
    mapping_spec = getattr(source, "mapping_spec", None)
    if not secret_ref:
        return _fail_prereq(
            "未配置来源密钥，请先轮换/设置密钥",
            probe_external_id,
        )
    if not mapping_spec:
        return _fail_prereq(
            "没有已发布映射；请试投通过后发布，运行时不会使用草稿",
            probe_external_id,
        )

    steps.append(
        _step(
            "prerequisites",
            ok=True,
            title="来源与映射",
            detail="来源已启用；已发布映射；密钥已配置",
        )
    )

    # --- IP (ingest path) ---
    try:
        matched = assert_ip_allowed(client_ip, getattr(source, "ip_policy_json", None))
        steps.append(
            _step(
                "ip_policy",
                ok=True,
                title="IP 策略",
                detail=(
                    f"探针客户端 IP {client_ip} 已允许（规则：{matched}）。"
                    "说明：门户自检 IP 与对接方出口 IP 可能不同，对方仍须跑导出脚本验证。"
                ),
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
    route_patterns = await _load_route_type_patterns(session, str(source.source_key))
    payload = build_probe_payload(
        mapping_spec=mapping_spec,
        route_type_patterns=route_patterns,
        probe_external_id=probe_external_id,
        body=body if isinstance(body, dict) else None,
    )
    body_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    try:
        secret = await get_secret(secret_ref)
    except Exception as exc:  # noqa: BLE001
        logger.warning("integration probe get_secret failed: %s", exc, exc_info=True)
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail="无法解析来源密钥，请重新轮换密钥后再试",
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
    except (EventVerifyError, IpPolicyError, EventSourceNotFound, ValueError) as exc:
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail=_human_exc(exc),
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
                detail="入站失败，请查看服务日志",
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
    stored = await session.get(InboundEvent, event_id)
    stored_external = str(getattr(stored, "external_id", "") or "") if stored else ""
    if not stored_external.startswith(PROBE_EXTERNAL_ID_PREFIX):
        steps.append(
            _step(
                "ingest",
                ok=False,
                title="入站验签",
                detail=(
                    f"入站成功但落库 external_id={stored_external!r} "
                    f"不以 {PROBE_EXTERNAL_ID_PREFIX} 开头。"
                    "请把映射的 external_id 指到样例里的 id 字段，或在验通时传入匹配映射的 body。"
                ),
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
            event_id=event_id,
            probe_external_id=probe_external_id,
        )

    steps.append(
        _step(
            "ingest",
            ok=True,
            title="入站验签",
            detail=(
                f"成功；event_id={event_id}；external_id={stored_external}"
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

    # --- outcome: same Bearer + IP path as V1 ---
    outcome_ok, outcome_detail, _state = await _outcome_via_bearer_path(
        session,
        source=source,
        event_id=event_id,
        bearer_secret=secret,
        client_ip=client_ip,
    )
    steps.append(
        _step(
            "outcome",
            ok=outcome_ok,
            title="查结局",
            detail=outcome_detail,
        )
    )

    overall = all((s.ok and not s.skipped) for s in steps)
    return IntegrationProbeResult(
        ok=overall,
        steps=steps,
        event_id=event_id,
        probe_external_id=probe_external_id,
    )
