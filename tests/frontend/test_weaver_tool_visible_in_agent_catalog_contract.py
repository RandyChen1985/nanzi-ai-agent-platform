"""泛微取数工具：走系统工具管理（sys_api_tools），不进智能体内置勾选硬编码清单。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AGENT_MGMT = ROOT / "frontend/src/views/AgentManagement.vue"
GROUPING = ROOT / "frontend/src/utils/toolGrouping.ts"
MYSQL_SEED = ROOT / "db-prod/V250-register-weaver-workflow-detail-api-tool.sql"
PG_SEED = ROOT / "db-prod-pg/V150-register-weaver-workflow-detail-api-tool.sql"

pytestmark = pytest.mark.no_infrastructure


def test_get_weaver_workflow_detail_is_not_hardcoded_builtin_available_tool():
    """与 jira_search 同口径：清单来自 toolApi.list()，不写死在 availableTools。"""
    source = AGENT_MGMT.read_text(encoding="utf-8")
    assert 'name: "get_weaver_workflow_detail"' not in source
    # 规则归 skill，不在 Agent 勾选清单强调业务规则工具
    assert 'name: "run_travel_rule_checks"' not in source


def test_get_weaver_workflow_detail_seeded_as_sys_api_tool():
    mysql = MYSQL_SEED.read_text(encoding="utf-8")
    pg = PG_SEED.read_text(encoding="utf-8")
    for text in (mysql, pg):
        assert "sys_api_tools" in text
        assert "get_weaver_workflow_detail" in text
        assert "internal://get_weaver_workflow_detail" in text
        assert "request_id" in text
        assert "oa-portal-oidc" in text or "OidcAuthorization" in text


def test_get_weaver_groups_under_data_fetch_capability():
    grouping = GROUPING.read_text(encoding="utf-8")
    assert "data_fetch" in grouping
    assert "数据获取" in grouping
    assert "weaver" in grouping or "get_weaver" in grouping
    # 不得再归办公协作
    assert "weaver', 'workflow_detail', 'travel_rule'" not in grouping
    assert "feishu', 'weaver" not in grouping
