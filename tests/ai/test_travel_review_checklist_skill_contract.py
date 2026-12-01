from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "app" / "services" / "ai" / "skill_seeds" / "travel-review-checklist"
SKILL = SKILL_DIR / "SKILL.md"
CATALOG = SKILL_DIR / "references" / "check-catalog.md"
SCRIPT = SKILL_DIR / "scripts" / "run_travel_rule_checks.py"

RULE_CHECK_IDS = (
    "form_is_travel",
    "prior_reject",
    "purpose_present",
    "itinerary_present",
    "date_consistency",
    "project_meta",
    "attachment_hint",
)
LLM_CHECK_IDS = ("purpose_quality", "reject_addressed")

_WORKFLOW_IN_DESCRIPTION = re.compile(
    r"先调用|强制流程|get_weaver_workflow_detail|run_travel_rule_checks|必须调用|scripts/",
    re.IGNORECASE,
)


def _parse_frontmatter_description(text: str) -> str:
    if not text.lstrip().startswith("---"):
        raise AssertionError("SKILL.md missing YAML frontmatter")
    end = text.find("---", 3)
    assert end > 0, "SKILL.md frontmatter not closed"
    block = text[3:end]
    for line in block.splitlines():
        if line.strip().startswith("description:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError("SKILL.md missing description frontmatter")


def test_travel_review_checklist_skill_owns_rules_via_script():
    assert SKILL.is_file()
    text = SKILL.read_text(encoding="utf-8")
    assert "name: travel-review-checklist" in text
    assert "get_weaver_workflow_detail" in text
    assert "scripts/run_travel_rule_checks.py" in text
    assert "exec_command" in text or "Bash" in text
    assert "purpose_quality" in text
    assert "reject_addressed" in text

    description = _parse_frontmatter_description(text)
    assert description.startswith("Use when"), "description must be triggering conditions only"
    assert not _WORKFLOW_IN_DESCRIPTION.search(
        description
    ), "description must not summarize workflow"

    assert SCRIPT.is_file(), "技能规则脚本必须存在"
    script = SCRIPT.read_text(encoding="utf-8")
    assert "build_agent_prompt_payload" in script

    assert CATALOG.is_file()
    catalog = CATALOG.read_text(encoding="utf-8")
    assert "get_weaver_workflow_detail" in catalog
    assert "scripts/run_travel_rule_checks.py" in catalog
    for cid in RULE_CHECK_IDS + LLM_CHECK_IDS:
        assert cid in catalog, f"check-catalog must list {cid}"


def test_ensure_platform_skill_seeds_includes_travel_review_checklist(tmp_path):
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    installed = ensure_platform_skill_seeds(str(tmp_path))
    assert "travel-review-checklist" in installed
    assert (tmp_path / "travel-review-checklist" / "SKILL.md").is_file()
    skill_text = (tmp_path / "travel-review-checklist" / "SKILL.md").read_text(encoding="utf-8")
    assert "get_weaver_workflow_detail" in skill_text
    assert "scripts/run_travel_rule_checks.py" in skill_text
    assert (tmp_path / "travel-review-checklist" / "scripts" / "run_travel_rule_checks.py").is_file()
    assert ensure_platform_skill_seeds(str(tmp_path)) == []
