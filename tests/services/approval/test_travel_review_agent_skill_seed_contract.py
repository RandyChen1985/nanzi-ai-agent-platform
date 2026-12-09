from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
MYSQL_V3 = ROOT / "db-prod" / "V245-travel-review-skill-tools-agent.sql"
PG_V3 = ROOT / "db-prod-pg" / "V145-travel-review-skill-tools-agent.sql"
MYSQL_SCRIPTS = ROOT / "db-prod" / "V251-travel-review-fetch-tool-and-skill-scripts.sql"
PG_SCRIPTS = ROOT / "db-prod-pg" / "V151-travel-review-fetch-tool-and-skill-scripts.sql"


@pytest.mark.parametrize("sql_path", [MYSQL_V3, PG_V3], ids=["mysql-v3", "postgresql-v3"])
def test_travel_review_agent_v3_migration_exists(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "v3-travel-review-skill-tools" in text
    assert "travel-review-checklist" in text


@pytest.mark.parametrize("sql_path", [MYSQL_SCRIPTS, PG_SCRIPTS], ids=["mysql", "postgresql"])
def test_travel_review_agent_fetch_tool_and_skill_scripts_migration(sql_path: Path):
    """取数=工具；规则=技能脚本。Agent 挂 get_weaver + exec_command，不挂业务规则工具。"""
    assert sql_path.is_file(), f"迁移脚本必须存在: {sql_path}"
    text = sql_path.read_text(encoding="utf-8")
    code_lines = "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("--")
    )
    assert "v3-travel-review-skill-tools" in text
    assert "get_weaver_workflow_detail" in code_lines
    assert "exec_command" in code_lines
    assert "travel-review-checklist" in code_lines
    assert "route-approval-travel-review" in code_lines
    assert "scripts/run_travel_rule_checks.py" in code_lines
    # 业务规则工具不得挂进 tools 数组（注释可提旧名）
    assert "JSON_ARRAY('get_weaver_workflow_detail', 'exec_command')" in code_lines or (
        "'[\"get_weaver_workflow_detail\",\"exec_command\"]'" in code_lines
        or '\'["get_weaver_workflow_detail","exec_command"]\'' in code_lines
    )
    tools_assign = [
        ln
        for ln in code_lines.splitlines()
        if "tools" in ln.lower() and ("JSON_ARRAY" in ln or "jsonb" in ln.lower() or "[" in ln)
    ]
    assert tools_assign, "migration must assign tools"
    joined = "\n".join(tools_assign)
    assert "run_travel_rule_checks" not in joined


def test_travel_events_route_template_removed_context_auto_assembled():
    """路由提示词模板已废弃：任务说明在 agent 系统提示词（DB 迁移），事件上下文自动组装。"""
    from app.services.approval import travel_events as te

    assert not hasattr(te, "TRAVEL_REVIEW_PROMPT_TEMPLATE")

    msg = te.build_travel_review_user_message(
        event_type="approval.travel_review",
        summary="预审",
        detail={"request_id": "2107180", "fields": {"出差说明": "不应塞进 prompt"}},
    )
    assert msg.startswith("事件上下文：")
    assert "类型：approval.travel_review" in msg
    assert "外部单号：travel-review:2107180" in msg
    assert "摘要：预审" in msg
    # 任务说明不在事件上下文里（在 agent 系统提示词）
    assert "get_weaver_workflow_detail" not in msg
    assert "不应塞进 prompt" not in msg
