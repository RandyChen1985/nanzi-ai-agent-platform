#!/usr/bin/env python3
"""差旅预审确定性规则检查（技能 scripts）。

用法：
  python scripts/run_travel_rule_checks.py '<detail-json>'
  echo '<detail-json>' | python scripts/run_travel_rule_checks.py

stdout 仅一行 JSON：{ok, rule_checks, llm_check_ids, error?}
实现复用平台 ``travel_review.build_agent_prompt_payload``，禁止在本脚本另写一套规则。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _ensure_app_importable() -> None:
    try:
        import app  # noqa: F401
        return
    except ImportError:
        pass
    here = Path(__file__).resolve()
    for parent in here.parents:
        marker = parent / "app" / "services" / "approval" / "travel_review.py"
        if marker.is_file():
            sys.path.insert(0, str(parent))
            return


def _parse_detail(raw: str) -> tuple[dict[str, Any] | None, str | None]:
    text = (raw or "").strip()
    if not text:
        return {}, None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"detail JSON 解析失败: {exc}"
    if not isinstance(parsed, dict):
        return None, "detail JSON 必须是对象"
    return parsed, None


def main() -> int:
    raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    detail, err = _parse_detail(raw)
    if err:
        print(json.dumps({"ok": False, "rule_checks": [], "llm_check_ids": [], "error": err}, ensure_ascii=False))
        return 1

    assert detail is not None
    try:
        _ensure_app_importable()
        from app.services.approval.travel_review import build_agent_prompt_payload

        payload = build_agent_prompt_payload(detail)
        print(
            json.dumps(
                {
                    "ok": True,
                    "rule_checks": payload.get("rule_checks") or [],
                    "llm_check_ids": payload.get("llm_check_ids") or [],
                },
                ensure_ascii=False,
            )
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        print(
            json.dumps(
                {
                    "ok": False,
                    "rule_checks": [],
                    "llm_check_ids": [],
                    "error": str(exc),
                },
                ensure_ascii=False,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
