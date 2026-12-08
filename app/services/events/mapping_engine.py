"""Deterministic inbound event mapping (no IO, no LLM).

Maps a raw webhook JSON body into zero or more StandardEvent records using
published MappingSpec paths and templates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

_SUMMARY_MAX_LEN = 200
_TEMPLATE_PATH_RE = re.compile(r"\{(\$?[\w.]+)\}")


@dataclass(frozen=True)
class MappingSpec:
    """Published field-mapping configuration for one event source."""

    external_id: str
    type_template: str
    subject: Optional[str] = None
    summary: Optional[str] = None
    detail: Optional[str] = None
    link: Optional[str] = None
    ping_when: Optional[Mapping[str, Any]] = None


@dataclass(frozen=True)
class StandardEvent:
    """Normalized inbound event produced by apply_mapping."""

    external_id: Optional[str]
    type: str
    subject: Optional[str] = None
    summary: Optional[str] = None
    detail: Optional[str] = None
    link: Optional[str] = None


def _normalize_path(path: str) -> list[str]:
    """Split a ``$.a.b`` or ``a.b`` path into segment keys."""
    cleaned = path.strip()
    if cleaned.startswith("$."):
        cleaned = cleaned[2:]
    elif cleaned == "$":
        return []
    elif cleaned.startswith("$"):
        cleaned = cleaned[1:].lstrip(".")
    if not cleaned:
        return []
    return [seg for seg in cleaned.split(".") if seg]


def extract_path(raw: Any, path: str) -> Any:
    """Walk ``raw`` along a simple dotted JSON path. Missing → None."""
    if not path:
        return None
    cur: Any = raw
    for key in _normalize_path(path):
        if isinstance(cur, Mapping) and key in cur:
            cur = cur[key]
        else:
            return None
    return cur


def _to_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    return str(value)


def _render_template(template: str, raw: Mapping[str, Any]) -> str:
    """Replace ``{$.path}`` / ``{path}`` placeholders; leave other text intact."""

    def _repl(match: re.Match[str]) -> str:
        value = extract_path(raw, match.group(1))
        if value is None:
            return ""
        return str(value)

    return _TEMPLATE_PATH_RE.sub(_repl, template)


def _is_ping(raw: Mapping[str, Any], ping_when: Optional[Mapping[str, Any]]) -> bool:
    if not ping_when:
        return False
    path = ping_when.get("path")
    if not path:
        return False
    equals = ping_when.get("equals")
    return extract_path(raw, str(path)) == equals


def _truncate_summary(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if len(value) <= _SUMMARY_MAX_LEN:
        return value
    return value[:_SUMMARY_MAX_LEN]


def _resolve_external_id(template_or_path: str, raw: Mapping[str, Any]) -> Optional[str]:
    """external_id 支持复合模板与纯路径。

    模板（含 ``{...}`` 占位，如 ``travel-expense:{request_id}:{flow_id}:{run_id}``）走
    与 ``type_template`` 同款渲染；纯路径（如 ``$.flow_id``）保持取值行为。
    复合键把流水号（run_id）编进幂等键，同单号换流水号即可任意重跑。
    """
    text = str(template_or_path or "")
    if "{" in text:
        rendered = _render_template(text, raw).strip()
        return rendered or None
    return _to_optional_str(extract_path(raw, text))


def apply_mapping(raw: dict, spec: MappingSpec) -> list[StandardEvent]:
    """Apply a published MappingSpec to raw JSON. Empty list = ping / no event."""
    if _is_ping(raw, spec.ping_when):
        return []

    event_type = _render_template(spec.type_template, raw)
    summary = None
    if spec.summary is not None:
        summary = _truncate_summary(_to_optional_str(extract_path(raw, spec.summary)))

    subject = None
    if spec.subject is not None:
        subject = _to_optional_str(extract_path(raw, spec.subject))

    detail = None
    if spec.detail is not None:
        detail = _to_optional_str(extract_path(raw, spec.detail))

    link = None
    if spec.link is not None:
        link = _to_optional_str(extract_path(raw, spec.link))

    return [
        StandardEvent(
            external_id=_resolve_external_id(spec.external_id, raw),
            type=event_type,
            subject=subject,
            summary=summary,
            detail=detail,
            link=link,
        )
    ]
