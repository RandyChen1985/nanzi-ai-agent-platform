from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "app" / "services" / "ai" / "skill_seeds" / "seres-poc"
SKILL = SKILL_DIR / "SKILL.md"
DEMO = SKILL_DIR / "references" / "demo-cases.md"
OUTPUT = SKILL_DIR / "references" / "output-contract.md"
PG = ROOT / "db-prod-pg" / "V156-seed-seres-poc-agent-and-route.sql"
MYSQL = ROOT / "db-prod" / "V256-seed-seres-poc-agent-and-route.sql"

_WORKFLOW_IN_DESCRIPTION = re.compile(
    r"先调用|强制流程|get_weaver_workflow_detail|必须调用|scripts/",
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


def test_seres_poc_skill_covers_both_workflows():
    assert SKILL.is_file()
    text = SKILL.read_text(encoding="utf-8")
    assert "name: seres-poc" in text
    assert "赛力斯POC" in text
    assert "ai_summary" in text
    assert "demo-cases.md" in text
    assert "商务定点" in text
    assert "通用版" in text or "请示/报告" in text
    assert "100003460000595896" in text
    assert "100003460000213896" in text

    description = _parse_frontmatter_description(text)
    assert description.startswith("Use when")
    assert "赛力斯POC" in description
    assert not _WORKFLOW_IN_DESCRIPTION.search(description)

    assert DEMO.is_file()
    demo = DEMO.read_text(encoding="utf-8")
    assert "赛力斯POC" in demo
    assert "BG-CG-20260525004391" in demo
    assert "XK-恒岳研发体系-20230601-128659" in demo
    assert "不要调用 `get_weaver_workflow_detail`" in demo

    assert OUTPUT.is_file()
    out = OUTPUT.read_text(encoding="utf-8")
    assert "【AI摘要】" in out
    assert "结论：" in out


def test_ensure_platform_skill_seeds_includes_seres_poc(tmp_path):
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    installed = ensure_platform_skill_seeds(str(tmp_path))
    assert "seres-poc" in installed
    assert (tmp_path / "seres-poc" / "SKILL.md").is_file()
    assert (tmp_path / "seres-poc" / "references" / "demo-cases.md").is_file()


@pytest.mark.parametrize("sql_path", [PG, MYSQL], ids=["postgresql", "mysql"])
def test_seres_poc_agent_and_route_migration(sql_path: Path):
    assert sql_path.is_file(), f"migration missing: {sql_path}"
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    assert "sys-agent-seres-poc" in code
    assert "赛力斯POC" in code
    assert "v1-seres-poc" in code
    assert "seres-poc" in code
    assert "get_weaver_workflow_detail" in code
    assert "approval-seres-poc" in code
    assert "approval.seres_poc" in code
    assert "route-approval-seres-poc" in code
    assert "100003460000595896" in code
    assert "100003460000213896" in code
    assert "exec_command" not in code
