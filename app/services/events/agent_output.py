"""Normalize Agent 正文，供事件派发落库与 V1 查结局共用。"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional

_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _strip_fences(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    m = _FENCE_RE.search(raw)
    if m:
        return m.group(1).strip()
    return raw


def _extract_first_object_span(text: str) -> Optional[str]:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def coerce_json_object_text(text: str) -> Optional[str]:
    """若正文含 JSON 对象，返回紧凑纯 JSON 字符串；否则 None。"""
    raw = _strip_fences(text)
    if not raw:
        return None
    candidates = [raw]
    span = _extract_first_object_span(raw)
    if span and span not in candidates:
        candidates.append(span)
    if raw != (text or "").strip():
        # 围栏外仍可能夹杂说明文字，再扫原文
        outer = _extract_first_object_span((text or "").strip())
        if outer and outer not in candidates:
            candidates.append(outer)

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return None


def persist_agent_output_text(content_text: str) -> str:
    """落库用正文：能抽成 JSON 对象则落纯 JSON，否则保留原文（不截断）。"""
    raw = "" if content_text is None else str(content_text)
    pure = coerce_json_object_text(raw)
    return pure if pure is not None else raw


def outcome_run_summary(dispatch: Mapping[str, Any] | None) -> Optional[str]:
    """V1 ``runs[].summary``：优先全量 ``content``，可抽 JSON 则输出纯 JSON，不截断。"""
    if not isinstance(dispatch, Mapping):
        return None
    content = str(dispatch.get("content") or "").strip()
    summary = str(dispatch.get("summary") or "").strip()
    raw = content or summary
    if not raw:
        return None
    pure = coerce_json_object_text(raw)
    return pure if pure is not None else raw
