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
PG_SEED = ROOT / "db-prod-pg" / "V156-seed-seres-poc-agent-and-route.sql"
MYSQL_SEED = ROOT / "db-prod" / "V256-seed-seres-poc-agent-and-route.sql"
PG_PATCH = ROOT / "db-prod-pg" / "V157-seres-poc-sample-only-no-oa.sql"
MYSQL_PATCH = ROOT / "db-prod" / "V257-seres-poc-sample-only-no-oa.sql"
PG_FAST = ROOT / "db-prod-pg" / "V158-seres-poc-point-lookup-fast-path.sql"
MYSQL_FAST = ROOT / "db-prod" / "V258-seres-poc-point-lookup-fast-path.sql"
PG_REASONS = ROOT / "db-prod-pg" / "V159-seres-poc-structured-reasons.sql"
MYSQL_REASONS = ROOT / "db-prod" / "V259-seres-poc-structured-reasons.sql"
PG_BIZ = ROOT / "db-prod-pg" / "V160-seres-poc-business-attention.sql"
MYSQL_BIZ = ROOT / "db-prod" / "V260-seres-poc-business-attention.sql"
CASES = SKILL_DIR / "references" / "cases"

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
    assert "禁止" in text and "get_weaver_workflow_detail" in text
    assert "只吃样例库" in text or "只读" in text

    description = _parse_frontmatter_description(text)
    assert description.startswith("Use when")
    assert "赛力斯POC" in description
    assert not _WORKFLOW_IN_DESCRIPTION.search(description)

    assert DEMO.is_file()
    demo = DEMO.read_text(encoding="utf-8")
    assert "赛力斯POC" in demo
    assert "索引" in demo or "cases/" in demo
    assert "BG-CG-20260525004391" in demo
    assert "BG-CG-20260422004288" in demo
    assert "XK-恒岳研发体系-20230601-128659" in demo
    assert "禁止" in demo and "get_weaver_workflow_detail" in demo
    assert "才调用 `get_weaver_workflow_detail`" not in demo
    # 索引应短；整票 detail 在 cases/
    assert len(demo.encode("utf-8")) < 50_000
    assert CASES.is_dir()
    case_files = list(CASES.glob("*.md"))
    assert len(case_files) >= 40
    assert (CASES / "BG-CG-20260422004288.md").is_file()
    assert (CASES / "XK-HYJT-20230601-128418.md").is_file()
    assert "BG-CG-" in "".join(p.name for p in case_files)
    assert any("XK-" in p.name for p in case_files)

    assert "写建议说明" in text
    assert "写四段意见" not in text
    assert "references/cases/" in text
    assert "禁止反复" in text or "read_skill_instruction" in text
    assert "不要再用「结论：/依据：/风险提示：/建议动作：」" in text or "禁止" in text

    assert OUTPUT.is_file()
    out = OUTPUT.read_text(encoding="utf-8")
    assert "【AI摘要】" in out
    assert "suggested_comment" in out
    assert "禁止" in out and "结论：" in out and "建议动作：" in out
    assert "cases/<request_id>" in out or "cases/<" in out
    assert "checks[]" in out or "检查清单" in out
    assert "关注点" in out or "reasons" in out
    assert "禁止" in text and "checks" in text
    assert "短建议" in out or "怎么做" in out
    # 方案 A：reasons 结构化检查卡（非顶层 checks[]）；须业务向、禁占位/附件噪音
    assert '"title"' in out and '"result"' in out and '"note"' in out
    assert "warn" in out and "fail" in out
    assert "对象数组" in out or "{title, result, note" in out or "`{title, result, note" in text
    assert "顶层 `checks[]`" in out or "禁止输出顶层" in out
    assert "业务实质" in out or "业务向" in out or "业务短句" in out
    assert "脱敏" in text or "脱敏" in out
    assert "流程标题为占位" in out and ("禁止" in out or "不要" in out)
    assert "XXXXXXX" in out
    assert "预算37.5万与表单29.25万不一致" in out or "询报价选定依据" in out
    assert "申请归口与事项主体不一致" in out or "1260万预算" in out
    # 样例驱动的信息结构：两类文种分行 + Markdown 摘要
    assert "通用请示" in out and "商务定点" in out
    assert "XXXXXXX" in out  # 通用标题占位 → 主题取内容简介
    assert "单价定点" in out
    assert "Markdown" in out
    assert "- **单据**：" in out
    assert "- **费用**：" in out
    assert "- **事项要点**：" in out
    assert "申请部门与内容简介" in out or "部门与内容简介" in out
    assert "XK-HYJT-20230601-128418" in out
    assert "BG-CG-20260423004452" in out
    assert "写 AI 摘要" in text and "Markdown" in text


def test_ensure_platform_skill_seeds_includes_seres_poc(tmp_path):
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    installed = ensure_platform_skill_seeds(str(tmp_path))
    assert "seres-poc" in installed
    assert (tmp_path / "seres-poc" / "SKILL.md").is_file()
    assert (tmp_path / "seres-poc" / "references" / "demo-cases.md").is_file()
    seeded = (tmp_path / "seres-poc" / "references" / "demo-cases.md").read_text(
        encoding="utf-8"
    )
    assert "BG-CG-20260422004288" in seeded
    assert (tmp_path / "seres-poc" / "references" / "cases" / "BG-CG-20260422004288.md").is_file()


@pytest.mark.parametrize(
    "sql_path",
    [
        PG_SEED,
        MYSQL_SEED,
        PG_PATCH,
        MYSQL_PATCH,
        PG_FAST,
        MYSQL_FAST,
        PG_REASONS,
        MYSQL_REASONS,
        PG_BIZ,
        MYSQL_BIZ,
    ],
    ids=[
        "postgresql-seed",
        "mysql-seed",
        "postgresql-patch",
        "mysql-patch",
        "postgresql-fast-path",
        "mysql-fast-path",
        "postgresql-structured-reasons",
        "mysql-structured-reasons",
        "postgresql-business-attention",
        "mysql-business-attention",
    ],
)
def test_seres_poc_agent_and_route_migration(sql_path: Path):
    assert sql_path.is_file(), f"migration missing: {sql_path}"
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    assert "sys-agent-seres-poc" in code or "v1-seres-poc" in code
    assert "赛力斯POC" in code or "seres-poc" in code
    assert "approval.seres_poc" in code or "route-approval-seres-poc" in code
    assert "demo-cases" in code or "样例" in code or "cases/" in code or "reasons" in code
    assert "禁止" in code or "sample-only" in code or "point-lookup" in code or "structured" in code
    if sql_path in {PG_FAST, MYSQL_FAST}:
        assert "cases/" in code
        assert "read_skill" in code
    if sql_path in {PG_REASONS, MYSQL_REASONS}:
        assert "title" in code and "result" in code and "note" in code
        assert "对象数组" in code or "{title,result,note}" in code
        assert "checks[]" in code
    if sql_path in {PG_BIZ, MYSQL_BIZ}:
        assert "业务" in code
        assert "脱敏" in code
        assert "占位" in code or "XXXXXXX" in code
        assert "附件" in code
        assert "checks[]" in code
    # 运行时不再挂取数工具；种子/补丁里若出现工具名，只能是「禁止调用」文案
    if "JSON_ARRAY('get_weaver_workflow_detail')" in code:
        raise AssertionError("seres-poc must not mount get_weaver_workflow_detail")
    if "'[\"get_weaver_workflow_detail\"]'" in code or '"[\\"get_weaver_workflow_detail\\"]"' in code:
        raise AssertionError("seres-poc must not mount get_weaver_workflow_detail")
    if "['get_weaver_workflow_detail']" in code:
        raise AssertionError("seres-poc must not mount get_weaver_workflow_detail")
    assert "exec_command" not in code
