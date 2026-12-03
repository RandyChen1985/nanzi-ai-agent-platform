"""run_named_sql_query + kingcloud-travel-expense 包契约。"""
from __future__ import annotations

import json

import pytest

from app.services.ai.tools.registry import ToolRegistry

pytestmark = pytest.mark.no_infrastructure


def test_run_named_sql_query_registered_read_only():
    from app.services.ai.grounding.models import EvidenceType
    from app.services.ai.runtime.agentscope.tools import (
        READ_ONLY_TOOL_NAMES,
        infer_runtime_permission_scope,
    )
    from app.services.ai.tools.named_sql_query_tool import run_named_sql_query
    from app.services.ai.tools.registry import TOOL_EVIDENCE_TYPES

    assert "run_named_sql_query" in ToolRegistry._registry
    assert "run_named_sql_query" in READ_ONLY_TOOL_NAMES
    assert infer_runtime_permission_scope("run_named_sql_query", "static") == "read"
    assert TOOL_EVIDENCE_TYPES.get("run_named_sql_query") == frozenset(
        {EvidenceType.INTERNAL_DATA}
    )
    assert getattr(run_named_sql_query, "name", "") == "run_named_sql_query"


def test_expense_package_catalog_has_fee_datasets():
    from app.services.ai.sql_query_packages import list_package_ids, load_package, resolve_named_sql

    assert "kingcloud-travel-expense" in list_package_ids()
    pkg = load_package("kingcloud-travel-expense")
    fee = pkg["catalog"]["fee"]
    assert "travel_main" in fee
    assert "travel_expenses" in fee
    sql, meta = resolve_named_sql("kingcloud-travel-expense", "travel_main")
    assert "ft_clbxlcbd" in sql
    assert meta["kind"] == "named"
    # dwh_reader 对 eteams.* 无 SELECT 权；主表不得硬依赖
    assert "eteams." not in sql.lower()


def test_validate_flow_id_string_format():
    from app.services.ai.sql_query_packages import SqlPackageError, validate_flow_id

    # 与 Mozi 一致：须匹配费控请求 ID / KSCCL 字符串；Portal requestId 字符串不匹配
    with pytest.raises(SqlPackageError, match="报销请求ID|KSCCL"):
        validate_flow_id("-1332950")
    assert validate_flow_id("1333564294337576960") == "1333564294337576960"
    assert validate_flow_id("KSCCL26110300675").startswith("KSCCL")


def test_wrap_lookup_sql_passes_readonly_check_with_percent_s():
    """aiomysql 占位 %s 不得被 sqlglot 当成 Mod，否则费控取数永远只读校验失败。"""
    from app.services.ai.sql_query_packages import (
        pick_lookup_column,
        resolve_named_sql,
        wrap_lookup_sql,
    )
    from app.services.ai.tools.named_sql_query_tool import _assert_readonly

    sql, _ = resolve_named_sql("kingcloud-travel-expense", "travel_main")
    wrapped = wrap_lookup_sql(
        sql, lookup_column=pick_lookup_column("1333564294337576960")
    )
    assert "%s" in wrapped
    assert _assert_readonly(wrapped) == wrapped


@pytest.mark.asyncio
async def test_run_named_sql_query_rejects_invalid_flow_id_string():
    from app.services.ai.tools.named_sql_query_tool import run_named_sql_query

    raw = await run_named_sql_query.ainvoke(
        {
            "package": "kingcloud-travel-expense",
            "query": "travel_claim",
            "params": json.dumps({"flow_id": "-1332950"}),
        }
    )
    payload = json.loads(raw)
    assert payload["ok"] is False
    assert "报销请求ID" in payload["error"] or "KSCCL" in payload["error"]


@pytest.mark.asyncio
async def test_run_named_sql_query_bundle_mock(monkeypatch):
    from app.services.ai.tools import named_sql_query_tool as mod

    async def _fake_bundle(*, package_id, flow_id, secret_key):
        assert package_id == "kingcloud-travel-expense"
        assert flow_id == "1333564294337576960"
        return {
            "datasets": {
                "travel_main": [{"requestid": flow_id, "bill_number": "KSCCL26110300675"}],
                "travel_expenses": [{"amount": 100}],
            },
            "meta": {
                "package": package_id,
                "query": "travel_claim",
                "flow_id": flow_id,
                "lookup_column": "lookup_requestid",
                "secret_key": secret_key or "fee-control-mysql-readonly",
            },
        }

    async def _no_persist(_payload):
        return None

    monkeypatch.setattr(mod, "_run_fee_bundle", _fake_bundle)
    # 无会话上下文时落盘失败，回退为把 datasets 直接返回（仍不跑规则）
    monkeypatch.setattr(mod, "_persist_named_sql_payload_async", _no_persist)
    raw = await mod.run_named_sql_query.ainvoke(
        {
            "package": "kingcloud-travel-expense",
            "query": "travel_claim",
            "params": '{"flow_id":"1333564294337576960"}',
        }
    )
    payload = json.loads(raw)
    assert payload["ok"] is True
    assert payload["datasets"]["travel_main"][0]["requestid"] == "1333564294337576960"


@pytest.mark.asyncio
async def test_run_named_sql_query_persists_script_input_path(tmp_path, monkeypatch):
    """取数成功后落盘 script_input_path，回给模型的是短 meta，不塞整包 datasets。"""
    from app.services.ai.tools import named_sql_query_tool as mod

    async def _fake_bundle(*, package_id, flow_id, secret_key):
        return {
            "datasets": {
                "travel_main": [
                    {
                        "requestid": flow_id,
                        "purpose": "客户拜访",
                        "bill_number": "KSCCL26110300675",
                    }
                ],
                "travel_expenses": [{"amount": 100}],
            },
            "meta": {"package": package_id, "query": "travel_claim", "flow_id": flow_id},
        }

    async def _fake_persist(payload):
        assert payload["ok"] is True
        assert "datasets" in payload
        target = tmp_path / "named_sql_last.json"
        target.write_text(json.dumps(payload), encoding="utf-8")
        return mod.NAMED_SQL_SCRIPT_INPUT_REL

    monkeypatch.setattr(mod, "_run_fee_bundle", _fake_bundle)
    monkeypatch.setattr(mod, "_persist_named_sql_payload_async", _fake_persist)
    raw = await mod.run_named_sql_query.ainvoke(
        {
            "package": "kingcloud-travel-expense",
            "query": "travel_claim",
            "params": '{"flow_id":"1333564294337576960"}',
        }
    )
    payload = json.loads(raw)
    assert payload["ok"] is True
    assert "datasets" not in payload
    assert payload["meta"]["script_input_path"] == mod.NAMED_SQL_SCRIPT_INPUT_REL
    assert payload["meta"]["dataset_counts"]["travel_expenses"] == 1
    assert "客户拜访" in payload["meta"]["purpose_preview"]


def test_expense_rule_script_loads_file_path(tmp_path):
    """规则脚本支持 argv 文件路径（短 Bash），不要求粘贴 JSON。"""
    import subprocess
    import sys
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[3]
        / "app/services/ai/skill_seeds/travel-expense-review-checklist/scripts"
        / "run_travel_expense_rule_checks.py"
    )
    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [{"requestid": "1333564294337576960", "purpose": "x"}],
            "travel_expenses": [],
            "travel_itinerary": [],
            "travel_invoices": [],
            "travel_payment": [],
            "travel_applications": [],
            "travel_attachments": [],
            "travel_products": [],
            "travel_ctrip_train": [],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    f = tmp_path / "claim.json"
    f.write_text(json.dumps(payload), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script), str(f)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert "rule_checks" in out
