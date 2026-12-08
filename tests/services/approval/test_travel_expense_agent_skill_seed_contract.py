"""差旅报销 Agent / 事件源 / 技能种子契约。"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
MYSQL_TOOL = ROOT / "db-prod" / "V252-register-named-sql-query-api-tool.sql"
PG_TOOL = ROOT / "db-prod-pg" / "V152-register-named-sql-query-api-tool.sql"
MYSQL_AGENT = ROOT / "db-prod" / "V253-seed-travel-expense-review-agent.sql"
PG_AGENT = ROOT / "db-prod-pg" / "V153-seed-travel-expense-review-agent.sql"
MYSQL_ROUTE = ROOT / "db-prod" / "V254-seed-travel-expense-event-route.sql"
PG_ROUTE = ROOT / "db-prod-pg" / "V154-seed-travel-expense-event-route.sql"
MYSQL_MD_PROMPT = ROOT / "db-prod" / "V264-travel-expense-markdown-ai-summary.sql"
PG_MD_PROMPT = ROOT / "db-prod-pg" / "V164-travel-expense-markdown-ai-summary.sql"
MYSQL_E10_TOOL = ROOT / "db-prod" / "V265-travel-expense-e10-detail-tool.sql"
PG_E10_TOOL = ROOT / "db-prod-pg" / "V165-travel-expense-e10-detail-tool.sql"
MYSQL_NODE_PROMPT = ROOT / "db-prod" / "V266-event-node-prompt-and-payload-passthrough.sql"
PG_NODE_PROMPT = ROOT / "db-prod-pg" / "V166-event-node-prompt-and-payload-passthrough.sql"
MYSQL_EXPENSE_SEED = ROOT / "db-prod" / "V267-seed-expense-review-agent-and-route.sql"
PG_EXPENSE_SEED = ROOT / "db-prod-pg" / "V167-seed-expense-review-agent-and-route.sql"
SKILL_DIR = ROOT / "app/services/ai/skill_seeds/travel-expense-review-checklist"
SKILL = SKILL_DIR / "SKILL.md"
EXPENSE_SKILL_DIR = ROOT / "app/services/ai/skill_seeds/expense-review-checklist"


@pytest.mark.parametrize("sql_path", [MYSQL_TOOL, PG_TOOL], ids=["mysql", "pg"])
def test_named_sql_tool_migration(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "run_named_sql_query" in text
    assert "fee-control-mysql-readonly" in text
    assert "internal://run_named_sql_query" in text


@pytest.mark.parametrize("sql_path", [MYSQL_AGENT, PG_AGENT], ids=["mysql", "pg"])
def test_travel_expense_agent_seed(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("--")
    )
    assert "sys-agent-travel-expense-review" in text
    assert "travel-expense-review-checklist" in code
    assert "get_weaver_workflow_detail" not in code


@pytest.mark.parametrize("sql_path", [MYSQL_ROUTE, PG_ROUTE], ids=["mysql", "pg"])
def test_travel_expense_event_route_seed(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "approval-travel-expense-review" in text
    assert "approval.travel_expense_review" in text
    assert "sys-agent-travel-expense-review" in text


def test_expense_skill_exists():
    assert SKILL.is_file()
    skill = SKILL.read_text(encoding="utf-8")
    assert "get_ecology10_expense_detail" in skill
    assert "userid" in skill
    assert "field_values" in skill
    assert "KSC" in skill
    # 规则时代脚本已清理：技能只保留 SKILL.md + references/output-contract.md
    assert not (SKILL_DIR / "scripts").exists()
    assert (SKILL_DIR / "references" / "output-contract.md").is_file()


def test_ensure_refreshes_expense_skill_references(tmp_path):
    """已安装技能的 references 须被种子覆盖刷新。"""
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    dest = tmp_path / "travel-expense-review-checklist"
    (dest / "references").mkdir(parents=True)
    (dest / "SKILL.md").write_text("# stub\n", encoding="utf-8")
    stale = dest / "references" / "output-contract.md"
    stale.write_text("# stale\n", encoding="utf-8")

    ensure_platform_skill_seeds(str(tmp_path))
    text = stale.read_text(encoding="utf-8")
    assert "【报销摘要】" in text
    assert "# stale" not in text


def test_expense_prompt_template():
    """提示词不硬编码格式细节（规格在技能 output-contract.md），只留行为与校验器契约。"""
    from app.services.approval import travel_expense_events as tee

    for tpl in (tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE, tee.TRAVEL_EXPENSE_SYSTEM_PROMPT):
        assert "get_ecology10_expense_detail" in tpl
        assert "output-contract.md" in tpl
        assert "userid" in tpl
        assert "顶层字段" in tpl
    assert "{subject}" in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert "travel-expense-review-checklist" in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert "run_named_sql_query" not in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    # 格式细节不硬编码在提示词里
    assert "费用类型" not in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "color:red" not in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    # 三态枚举是结论卡输出契约，必须留在提示词
    assert "违规拦截" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert tee.TRAVEL_EXPENSE_AGENT_ID_DEFAULT == "sys-agent-travel-expense-review"
    assert tee.TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT == "-801"


def test_event_prompt_passthrough_placeholders_and_mapping():
    """节点提示词 {detail} 与事件负载 {raw_preview} 透传；mapping 落 detail 列。"""
    from app.services.approval import travel_events as tev
    from app.services.approval import travel_expense_events as tee

    for tpl in (tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE, tev.TRAVEL_REVIEW_PROMPT_TEMPLATE):
        assert "节点要求：{detail}" in tpl
        assert "事件负载：{raw_preview}" in tpl
    assert tee.TRAVEL_EXPENSE_MAPPING_SPEC.get("detail") == "$.detail"
    assert tev.TRAVEL_REVIEW_MAPPING_SPEC.get("detail") == "$.detail"
    assert tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE.index("节点要求") > tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE.index("摘要：{summary}")


@pytest.mark.parametrize("sql_path", [MYSQL_MD_PROMPT, PG_MD_PROMPT], ids=["mysql", "pg"])
def test_travel_expense_markdown_prompt_migration(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "ai_summary" in text
    assert "v1-travel-expense-review" in text
    assert "route-approval-travel-expense-review" in text


@pytest.mark.parametrize("sql_path", [MYSQL_E10_TOOL, PG_E10_TOOL], ids=["mysql", "pg"])
def test_travel_expense_e10_detail_tool_migration(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    assert "get_ecology10_expense_detail" in code
    assert "v1-travel-expense-review" in code
    assert "run_named_sql_query" not in code
    assert "exec_command" not in code
    assert "{subject}" in code
    assert "output-contract.md" in code
    assert "userid" in code


@pytest.mark.parametrize("sql_path", [MYSQL_NODE_PROMPT, PG_NODE_PROMPT], ids=["mysql", "pg"])
def test_event_node_prompt_migration(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    assert "节点要求：{detail}" in code
    assert "事件负载：{raw_preview}" in code
    assert '"detail":"$.detail"' in code
    assert "route-approval-travel-review" in code
    assert "approval-travel-expense-review" in code
    assert "route-approval-seres-poc" in code  # 清理下线业务线
    assert "DELETE" in code


@pytest.mark.parametrize("sql_path", [MYSQL_EXPENSE_SEED, PG_EXPENSE_SEED], ids=["mysql", "pg"])
def test_expense_review_agent_and_route_seed(sql_path: Path):
    """费用报销审核：智能体 + 路由种子（来源沿用事件中心 ravel-expense-reimbursement）。"""
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    assert "sys-agent-expense-review" in code
    assert "expense-review-checklist" in code
    assert "get_ecology10_expense_detail" in code
    assert "ravel-expense-reimbursement" in code
    assert "route-ravel-expense-reimbursement" in code
    assert "费用报销审核" in code  # type_pattern 对齐事件中心 type
    assert "output-contract.md" in code
    assert "userid" in code
    assert "节点要求：{detail}" in code
    assert "run_named_sql_query" not in code
    assert "UPDATE `ai_event_sources`" in code or "UPDATE ai_event_sources" in code


def test_expense_skill_documents_markdown_ai_summary():
    """两个技能各写各的格式：差旅（KSCCL）四列+过滤；费用（KSCBX）五列+共计行。"""
    travel_skill = SKILL.read_text(encoding="utf-8")
    travel_contract = (
        SKILL_DIR / "references" / "output-contract.md"
    ).read_text(encoding="utf-8")
    expense_skill = (EXPENSE_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    expense_contract = (
        EXPENSE_SKILL_DIR / "references" / "output-contract.md"
    ).read_text(encoding="utf-8")

    for text in (travel_skill, travel_contract):
        assert "【报销摘要】" in text
        assert "【费用明细】" in text
        assert "AI总结" in text and "顶层字段" in text
        assert "userid" in text
    # 格式规格（红字/千分位/列/过滤）在 output-contract.md，SKILL 只引用
    for text in (travel_contract,):
        assert "color:red" in text
        assert "千分位" in text
        assert "费用类型" in text
        assert "申请报销金额 > 0" in text or "申请报销金额>0" in text
        assert "空值" in text and "`-`" in text
    for text in (expense_skill, expense_contract):
        assert "【报销摘要】" in text
        assert "【费用明细】" in text
        assert "AI总结" in text and "顶层字段" in text
        assert "userid" in text
    for text in (expense_contract,):
        assert "color:red" in text
        assert "千分位" in text
        assert "费用承担部门" in text and "预算占用月份" in text
        assert "共计" in text and "条明细" in text
        assert "序号" in text
        assert "空值" in text and "`-`" in text
    assert "output-contract.md" in travel_skill
    assert "output-contract.md" in expense_skill


def test_normalize_flow_id_and_lean_detail():
    from app.services.approval import travel_expense_events as tee
    from app.services.ai.sql_query_packages import SqlPackageError

    fid = tee.normalize_expense_flow_id("1333564294337576960")
    detail = tee.lean_expense_ingest_detail(
        request_id="-1332950", flow_id=fid, workflow_id="-801"
    )
    assert detail["flow_id"] == fid
    assert detail["request_id"] == "-1332950"
    assert detail["workflow_id"] == "-801"
    with pytest.raises(SqlPackageError):
        tee.normalize_expense_flow_id("-1332950")
