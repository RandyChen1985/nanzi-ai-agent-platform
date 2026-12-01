"""get_weaver_workflow_detail 作为系统 API 工具种子的契约（对标 jira_search）。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "app/services/ai/tools/registry.py"
MYSQL_SEED = ROOT / "db-prod/V250-register-weaver-workflow-detail-api-tool.sql"
PG_SEED = ROOT / "db-prod-pg/V150-register-weaver-workflow-detail-api-tool.sql"

pytestmark = pytest.mark.no_infrastructure


def test_runtime_keeps_python_impl_like_jira_pattern():
    """UI 走 sys_api_tools；执行仍优先静态 registry（与 jira_search 相同）。"""
    text = REGISTRY.read_text(encoding="utf-8")
    assert "get_weaver_workflow_detail" in text
    assert '"get_weaver_workflow_detail": get_weaver_workflow_detail' in text or (
        "'get_weaver_workflow_detail': get_weaver_workflow_detail" in text
    )


def test_seed_files_exist_and_pair():
    assert MYSQL_SEED.is_file(), f"missing {MYSQL_SEED.name}"
    assert PG_SEED.is_file(), f"missing {PG_SEED.name}"
    mysql = MYSQL_SEED.read_text(encoding="utf-8")
    pg = PG_SEED.read_text(encoding="utf-8")
    assert "get_weaver_workflow_detail" in mysql and "get_weaver_workflow_detail" in pg
    assert "group_name" in mysql.lower() or "数据获取" in mysql
    assert "数据获取" in pg or "group_name" in pg.lower()
