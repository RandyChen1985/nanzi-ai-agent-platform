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
MYSQL_CARD_PROMPT = ROOT / "db-prod" / "V268-expense-review-chinese-card-prompt.sql"
PG_CARD_PROMPT = ROOT / "db-prod-pg" / "V168-expense-review-chinese-card-prompt.sql"
MYSQL_DROP_TEMPLATE = ROOT / "db-prod" / "V270-drop-event-route-prompt-template.sql"
PG_DROP_TEMPLATE = ROOT / "db-prod-pg" / "V170-drop-event-route-prompt-template.sql"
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
    """agent 系统提示词只留任务说明；结论卡字段/枚举/结构的唯一契约在技能 output-contract.md。"""
    from app.services.approval import travel_expense_events as tee

    sys_prompt = tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "get_ecology10_expense_detail" in sys_prompt
    assert "output-contract.md" in sys_prompt
    assert "userid" in sys_prompt
    assert "travel-expense-review-checklist" in sys_prompt
    assert "结论卡" in sys_prompt and "JSON" in sys_prompt
    # 字段清单/三态枚举/结构约束/checks 禁令不再进提示词（唯一契约指向 output-contract.md）
    for banned in (
        "违规拦截",
        "三态枚举",
        "必填",
        "决策",
        "建议动作",
        "一句话结论",
        "建议批注",
        "风险点",
        "溯源",
        "顶层字段",
        "suggested_action",
        "reasons",
        "checks",
    ):
        assert banned not in sys_prompt, banned
    # 事件模板常量已删除（路由不再携带提示词模板）
    assert not hasattr(tee, "TRAVEL_EXPENSE_PROMPT_TEMPLATE")
    # 格式细节不硬编码在提示词里
    assert "费用类型" not in sys_prompt
    assert "color:red" not in sys_prompt
    assert "run_named_sql_query" not in sys_prompt
    assert tee.TRAVEL_EXPENSE_AGENT_ID_DEFAULT == "sys-agent-travel-expense-review"
    assert tee.TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT == "-801"


def test_event_prompt_passthrough_placeholders_and_mapping():
    """节点提示词 detail 与事件负载 raw_preview 必达 prompt（派发自动组装）；mapping 落 detail 列。"""
    from types import SimpleNamespace

    from app.services.approval import travel_events as tev
    from app.services.approval import travel_expense_events as tee
    from app.services.events import dispatch_worker as dw

    assert tee.TRAVEL_EXPENSE_MAPPING_SPEC.get("detail") == "$.detail"
    assert tev.TRAVEL_REVIEW_MAPPING_SPEC.get("detail") == "$.detail"
    prompt = dw.build_event_prompt(
        SimpleNamespace(
            id="",
            source_key="",
            external_id="travel-expense:1:2:3",
            type="approval.travel_expense_review",
            subject="",
            summary="差旅报销预审",
            detail="重点核对发票与行程",
            link="",
            raw_preview='{"request_id":"1296345035503763456","workflow_id":"1294597808582926337"}',
        )
    )
    assert prompt.startswith("事件上下文：")
    assert "节点要求：重点核对发票与行程" in prompt
    assert "1294597808582926337" in prompt
    assert "外部单号：travel-expense:1:2:3" in prompt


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
    assert "output-contract.md" in code
    assert "userid" in code
    # 提示词瘦身：字段清单/三态枚举不进种子；路由不再写提示词模板
    assert "违规拦截" not in code
    assert "三态枚举" not in code
    assert "prompt_template" not in code
    assert "route-approval-travel-expense-review" not in code


@pytest.mark.parametrize("sql_path", [MYSQL_NODE_PROMPT, PG_NODE_PROMPT], ids=["mysql", "pg"])
def test_event_node_prompt_migration(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    # 节点提示词/事件负载透传由派发 build_event_prompt 自动组装承载：
    # 迁移只落 mapping（detail 列），不再写路由提示词模板
    assert '"detail":"$.detail"' in code
    assert "prompt_template" not in code
    assert "节点要求：{detail}" not in code
    assert "approval-travel-expense-review" in code
    assert "approval-travel-review" in code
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
    assert "run_named_sql_query" not in code
    # 路由种子不带提示词模板；提示词瘦身（字段清单/三态枚举唯一契约在技能）
    assert "prompt_template" not in code
    assert "节点要求：{detail}" not in code
    assert "违规拦截" not in code
    assert "三态枚举" not in code
    assert "UPDATE `ai_event_sources`" in code or "UPDATE ai_event_sources" in code


@pytest.mark.parametrize("sql_path", [MYSQL_CARD_PROMPT, PG_CARD_PROMPT], ids=["mysql", "pg"])
def test_card_prompt_converge_migration(sql_path: Path):
    """两个 agent 的系统提示词收敛为瘦身版（对跑过旧胖文本的库统一刷）。"""
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "v1-travel-expense-review" in text
    assert "v1-expense-review" in text
    assert "output-contract.md" in text
    assert "违规拦截" not in text
    assert "三态枚举" not in text
    assert "suggested_action" not in text
    assert "prompt_template" not in text


@pytest.mark.parametrize("sql_path", [MYSQL_DROP_TEMPLATE, PG_DROP_TEMPLATE], ids=["mysql", "pg"])
def test_drop_route_prompt_template_migration(sql_path: Path):
    """路由提示词模板列废弃：删列迁移（MySQL/PG 双份，幂等可重放）。"""
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "ai_event_routes" in text
    assert "DROP COLUMN" in text
    assert "prompt_template" in text


def test_expense_skill_documents_markdown_ai_summary():
    """文档分工：格式规格全在 output-contract.md；SKILL.md 只留任务说明 + 指向唯一契约。"""
    travel_skill = SKILL.read_text(encoding="utf-8")
    travel_contract = (
        SKILL_DIR / "references" / "output-contract.md"
    ).read_text(encoding="utf-8")
    expense_skill = (EXPENSE_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    expense_contract = (
        EXPENSE_SKILL_DIR / "references" / "output-contract.md"
    ).read_text(encoding="utf-8")

    for skill in (travel_skill, expense_skill):
        assert "AI总结" in skill
        assert "output-contract.md" in skill  # 只指向唯一契约
        assert "userid" in skill and "get_ecology10_expense_detail" in skill
        assert "color:red" not in skill  # 格式细节不硬编码在 SKILL
    for contract in (travel_contract, expense_contract):
        assert "【报销摘要】" in contract
        assert "【费用明细】" in contract
        assert "AI总结" in contract
        assert "禁止" in contract  # 展示内容只在 AI总结（顶层不再有独立结论/建议/风险字段）
        assert "userid" in contract
        # 格式规格（红字/千分位/空值）只在 output-contract.md
        assert "color:red" in contract
        assert "千分位" in contract
        assert "空值" in contract and "`-`" in contract
        # A/B 差异规格齐全：B（KSCCL）四列+过滤；A（KSCBX）五列+序号/共计行
        assert "费用类型" in contract
        assert "申请报销金额 > 0" in contract or "申请报销金额>0" in contract
        assert "费用承担部门" in contract and "预算占用月份" in contract
        assert "共计" in contract and "条明细" in contract
        assert "序号" in contract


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
