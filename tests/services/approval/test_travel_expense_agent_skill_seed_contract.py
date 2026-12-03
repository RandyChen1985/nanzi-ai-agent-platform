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
SKILL = (
    ROOT
    / "app/services/ai/skill_seeds/travel-expense-review-checklist/SKILL.md"
)
SCRIPT = (
    ROOT
    / "app/services/ai/skill_seeds/travel-expense-review-checklist/scripts"
    / "run_travel_expense_rule_checks.py"
)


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
    assert "run_named_sql_query" in code
    assert "exec_command" in code
    assert "travel-expense-review-checklist" in code
    assert "get_weaver_workflow_detail" not in code


@pytest.mark.parametrize("sql_path", [MYSQL_ROUTE, PG_ROUTE], ids=["mysql", "pg"])
def test_travel_expense_event_route_seed(sql_path: Path):
    assert sql_path.is_file()
    text = sql_path.read_text(encoding="utf-8")
    assert "approval-travel-expense-review" in text
    assert "approval.travel_expense_review" in text
    assert "sys-agent-travel-expense-review" in text
    assert "run_named_sql_query" in text


def test_expense_skill_and_script_exist():
    assert SKILL.is_file()
    skill = SKILL.read_text(encoding="utf-8")
    assert "run_named_sql_query" in skill
    assert "kingcloud-travel-expense" in skill
    assert "flowId" in skill or "flow_id" in skill
    assert "KSCCL" in skill
    assert SCRIPT.is_file()


def test_ensure_repairs_expense_skill_missing_scripts(tmp_path):
    """半装技能（仅有 SKILL.md）时须补齐 scripts，不能因目录已存在永久跳过。"""
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    dest = tmp_path / "travel-expense-review-checklist"
    dest.mkdir()
    (dest / "SKILL.md").write_text("# stub\n", encoding="utf-8")
    assert not (dest / "scripts").exists()

    ensure_platform_skill_seeds(str(tmp_path))
    assert (
        dest / "scripts" / "run_travel_expense_rule_checks.py"
    ).is_file()


def test_ensure_refreshes_expense_skill_scripts(tmp_path):
    """已安装技能的 scripts/references 须被种子覆盖刷新。"""
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    dest = tmp_path / "travel-expense-review-checklist"
    (dest / "scripts").mkdir(parents=True)
    (dest / "SKILL.md").write_text("# stub\n", encoding="utf-8")
    stale = dest / "scripts" / "run_travel_expense_rule_checks.py"
    stale.write_text("# stale\n", encoding="utf-8")

    ensure_platform_skill_seeds(str(tmp_path))
    text = stale.read_text(encoding="utf-8")
    assert "B05" in text
    assert "# stale" not in text
    assert (dest / "references" / "business-rules.md").is_file()


def test_expense_prompt_template():
    from app.services.approval import travel_expense_events as tee

    assert "run_named_sql_query" in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert "travel-expense-review-checklist" in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert "脚本优先" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "purpose_quality" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "invoice_title_semantic" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT  # 禁止发明
    assert "script_input_path" in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert "script_input_path" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "工具只取数" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "display_checks" in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert "display_checks" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "禁止" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT and "平铺" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    assert "{detail}" not in tee.TRAVEL_EXPENSE_PROMPT_TEMPLATE
    assert tee.TRAVEL_EXPENSE_AGENT_ID_DEFAULT == "sys-agent-travel-expense-review"
    assert tee.TRAVEL_EXPENSE_WORKFLOW_ID_DEFAULT == "-801"


def test_expense_skill_documents_display_checks_grouping():
    skill = SKILL.read_text(encoding="utf-8")
    assert "display_checks" in skill
    assert "金额与发票" in skill
    assert "取数完整" in skill
    assert "每张单据" in skill
    assert "不得增删" in skill


def test_expense_skill_keeps_rules_in_scripts_not_tools():
    skill = SKILL.read_text(encoding="utf-8")
    assert "不执行规则" in skill
    assert "规则只在 scripts" in skill
    assert "script_input_path" in skill
    # 规则入口仍是技能 scripts，不是平台业务工具名
    assert "scripts/run_travel_expense_rule_checks.py" in skill
    from app.services.approval import travel_expense_events as tee

    assert "run_travel_expense_rule_checks" not in (
        tee.ensure_travel_expense_agent.__doc__ or ""
    )
    # Agent 工具清单仍是取数 + 命令执行，不挂规则工具
    assert "run_named_sql_query" in tee.TRAVEL_EXPENSE_SYSTEM_PROMPT
    # 源码约定：tools 列表不含规则工具名
    import inspect

    src = inspect.getsource(tee.ensure_travel_expense_agent)
    assert 'tools = ["run_named_sql_query", "exec_command"]' in src
    assert "run_travel_expense_rule_checks" not in src.split("tools =")[1].split("\n")[0]


def test_expense_rule_script_b06_overseas_daily_cap():
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [
                {
                    "requestid": "1",
                    "overseas": "1",
                    "currency": "CNY",
                    "reimburser_name": "测试",
                }
            ],
            "travel_expenses": [
                {
                    "category": "其他类型",
                    "amount": "1600",
                    "currency": "CNY",
                    "remark": "餐饮开支1600",
                }
            ],
            "travel_itinerary": [{"allowance_days": "4"}],
            "travel_invoices": [],
            "travel_products": [],
            "travel_applications": [],
            "travel_payment": [],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    b06 = next(c for c in out["rule_checks"] if c["id"] == "B06_overseas_daily_cap")
    # 1600/4=400 CNY/天 ≈ 59.6 USD < 80 → pass
    assert b06["result"] == "pass"
    assert "未超标" in b06["note"]


def test_expense_rule_script_b04_ctrip_dup_fail():
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [{"requestid": "1", "reimburser_name": "张三"}],
            "travel_expenses": [
                {"category": "火车票", "amount": "100", "invoice_ids": "inv1"}
            ],
            "travel_applications": [{"number": "APP001"}],
            "travel_products": [
                {
                    "invoice_id": "inv1",
                    "rail_travel_date": "2026-11-10",
                    "rail_passenger_name": "张三",
                }
            ],
            "travel_ctrip_train": [
                {
                    "order_id": "O1",
                    "departure_date": "2026-11-10",
                    "passenger_name": "张三",
                    "matched_application_number": "APP001",
                }
            ],
            "travel_invoices": [],
            "travel_itinerary": [],
            "travel_payment": [],
        },
        "meta": {
            "flow_id": "1333564294337576960",
            "ctrip_train": {
                "application_numbers": ["APP001"],
                "dup_cutoff": "2026-12-01",
            },
        },
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["ok"] is False
    ctrip = next(c for c in out["rule_checks"] if c["id"] == "B04_ctrip_train_dup")
    assert ctrip["result"] == "fail"
    assert "重复报销" in ctrip["note"]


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


def test_expense_rule_script_emits_chinese_item_label():
    """对齐 Mozi：每条 rule_check 必须有中文 item_label，不能只靠英文 id。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [{"requestid": "1333564294337576960"}],
            "travel_expenses": [{"amount": 10, "expense_type": "住宿费", "bxje": 10}],
            "travel_invoices": [],
            "travel_itinerary": [],
            "travel_payment": [{"id": 1}],
            "travel_applications": [],
            "travel_attachments": [],
            "travel_products": [],
            "travel_ctrip_train": [],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    checks = out["rule_checks"]
    assert checks
    for c in checks:
        label = str(c.get("item_label") or "").strip()
        assert label, c
        assert any("\u4e00" <= ch <= "\u9fff" for ch in label), label
    by_id = {c["id"]: c for c in checks}
    assert by_id["flow_id_valid"]["item_label"] == "报销请求ID格式"
    assert by_id["main_present"]["item_label"] == "费控主表命中"
    # 映射表契约（即便本样例未触发住宿项，也保证脚本内默认文案对齐 Mozi）
    import importlib.util

    spec = importlib.util.spec_from_file_location("expense_rules", SCRIPT)
    assert spec and spec.loader
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    assert rules._ITEM_LABELS["B05_total"] == "住宿申请总额与超标扣减"
    assert rules._ITEM_LABELS["B04_ctrip_train_dup"] == "商旅火车订单重复"
    assert rules._item_label_for("B05_total") == "住宿申请总额与超标扣减"
    assert rules._item_label_for("B02_anything") == "行程日期"
    for c in checks:
        note = str(c.get("note") or "")
        assert len(note) >= 8, c
        assert not note.lower().startswith("rule"), c
        assert "费用行 " not in note
        assert "行程行 " not in note
        assert "收款行 " not in note
    assert "格式有效" in by_id["flow_id_valid"]["note"]
    assert "费用明细" in by_id["has_expenses"]["note"]


def test_expense_rule_script_smoke():
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [{"requestid": "1333564294337576960"}],
            "travel_expenses": [{"amount": 10}],
            "travel_invoices": [],
            "travel_itinerary": [],
            "travel_payment": [],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    ids = {c["id"] for c in out["rule_checks"]}
    assert "main_present" in ids
    assert out["llm_check_ids"] == ["purpose_quality"]
    assert "purpose_quality" in out["llm_check_ids"]
    # 无火车票申报时不强制出 B04-CTRIP；有脚本优先声明即可
    assert any(c.get("rule_id") for c in out["rule_checks"])


def test_expense_rule_script_flags_lodging_vs_meeting_invoice():
    """样例：住宿费挂会议费发票 → B05 需关注，不直接不通过。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [
                {
                    "requestid": "1333564294337576960",
                    "reimburser_name": "林心茹",
                    "overseas": "0",
                    "purpose": "测试税额",
                }
            ],
            "travel_expenses": [
                {
                    "row_id": "1",
                    "category": "住宿费",
                    "amount": "150000.00",
                    "invoice_ids": "1317617596358549505",
                }
            ],
            "travel_invoices": [
                {
                    "invoice_id": "1317617596358549505",
                    "total": "150000.00",
                    "seller": "北京信息化协会",
                }
            ],
            "travel_products": [
                {
                    "invoice_id": "1317617596358549505",
                    "content": "*生产生活服务*会议费",
                    "products": '[{"name":"*生产生活服务*会议费"}]',
                }
            ],
            "travel_itinerary": [],
            "travel_applications": [{"application_id": "a1"}],
            "travel_payment": [],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    b05 = [c for c in out["rule_checks"] if str(c.get("id", "")).startswith("B05_invoice_")]
    assert b05 and b05[0]["result"] == "warn"
    assert "会议费" in b05[0]["note"]
    lodging = next(c for c in out["display_checks"] if c["item_label"] == "住宿费")
    assert lodging["result"] == "warn"
    assert out["summary"]["verdict"]["decision"] == "attention"


def test_expense_rule_script_b05_lodging_qty_and_deduction():
    """住宿数量折算 + 申请总额扣减足以覆盖超标 → B05 pass。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [
                {
                    "requestid": "1",
                    "overseas": "0",
                    "currency": "CNY",
                    "reimburser_name": "测试",
                }
            ],
            "travel_expenses": [
                {
                    "category": "住宿费",
                    "amount": "900.00",
                    "invoice_ids": "inv1",
                    "currency": "CNY",
                }
            ],
            "travel_invoices": [
                {
                    "invoice_id": "inv1",
                    "total": "1000.00",
                    "seller": "北京如家酒店",
                    "currency": "CNY",
                }
            ],
            "travel_products": [
                {
                    "invoice_id": "inv1",
                    "seller_address": "北京市朝阳区某某路1号",
                    "products": '[{"name":"住宿费","qty":"2","muint":"晚"}]',
                }
            ],
            "travel_itinerary": [],
            "travel_applications": [{"application_id": "a1"}],
            "travel_payment": [],
            "travel_attachments": [],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    inv = next(c for c in out["rule_checks"] if c["id"] == "B05_invoice_inv1")
    total = next(c for c in out["rule_checks"] if c["id"] == "B05_total")
    # 2晚×500=1000；票面1000无逐票超标；申请900≤票面
    assert inv["result"] == "pass"
    assert total["result"] == "pass"
    assert "扣减" in total["note"] or "核验通过" in total["note"]


def test_expense_rule_script_b06_other_non_meal_and_receipt_inventory():
    """境外其他类型含签证 → B06_other_non_meal；附件登记 NOT_REQUESTED。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [
                {
                    "requestid": "1",
                    "overseas": "1",
                    "currency": "CNY",
                    "reimburser_name": "测试",
                }
            ],
            "travel_expenses": [
                {
                    "row_id": "e1",
                    "category": "其他类型",
                    "amount": "1800",
                    "currency": "CNY",
                    "remark": "餐饮开支1500；签证费",
                    "invoice_ids": "inv_meal,inv_visa",
                }
            ],
            "travel_itinerary": [{"allowance_days": "5"}],
            "travel_invoices": [
                {
                    "invoice_id": "inv_meal",
                    "total": "1500",
                    "seller": "某某餐厅",
                },
                {
                    "invoice_id": "inv_visa",
                    "total": "300",
                    "seller": "某某旅行签证中心",
                    "remark": "签证代办",
                },
            ],
            "travel_products": [
                {"invoice_id": "inv_meal", "content": "餐饮"},
                {"invoice_id": "inv_visa", "content": "签证服务费"},
            ],
            "travel_applications": [],
            "travel_payment": [],
            "travel_attachments": [
                {
                    "file_id": "f1",
                    "name": "水单.pdf",
                    "role": "消费凭证",
                    "expense_row_id": "e1",
                },
                {
                    "file_id": "f2",
                    "name": "发票原件.pdf",
                    "role": "发票原件",
                    "expense_row_id": "e1",
                },
            ],
        },
        "meta": {"flow_id": "1333564294337576960"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    b06 = next(c for c in out["rule_checks"] if c["id"] == "B06_overseas_daily_cap")
    nonmeal = next(c for c in out["rule_checks"] if c["id"] == "B06_other_non_meal")
    assert b06["result"] == "pass"
    assert "已扣除非餐" in b06["note"] or "餐饮费用1500" in b06["note"]
    assert nonmeal["result"] == "warn"
    assert "签证" in nonmeal["note"]
    assert out["receipt_policy"] == "manual_review"
    assert len(out["receipt_inventory"]) == 1
    assert out["receipt_inventory"][0]["read_state"] == "NOT_REQUESTED"
    assert out["receipt_inventory"][0]["name"] == "水单.pdf"


def test_expense_rule_script_b04_verified_whitelist_rail():
    """白名单 + 单张铁路票行程/金额齐全 → B04_verified_whitelist_rail pass。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [{"requestid": "1", "reimburser_name": "张宇"}],
            "travel_expenses": [
                {
                    "category": "火车票",
                    "amount": "180",
                    "invoice_ids": "inv_rail",
                }
            ],
            "travel_invoices": [
                {"invoice_id": "inv_rail", "total": "200", "number": "T1"}
            ],
            "travel_products": [
                {
                    "invoice_id": "inv_rail",
                    "rail_passenger_name": "张宇",
                    "rail_seat_type": "二等座",
                    "rail_travel_date": "2026-08-12",
                    "rail_departure_station": "北京南",
                    "rail_arrival_station": "上海虹桥",
                    "rail_train_number": "G1",
                }
            ],
            "travel_itinerary": [
                {
                    "actual_start": "2026-08-10",
                    "actual_end": "2026-08-15",
                    "cities": "北京,上海",
                }
            ],
            "travel_applications": [{"number": "APP001"}],
            "travel_payment": [],
            "travel_ctrip_train": [],
        },
        "meta": {
            "flow_id": "1333564294337576960",
            "ctrip_train": {"application_numbers": ["APP001"], "dup_cutoff": "2026-12-01"},
        },
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    verified = next(
        c for c in out["rule_checks"] if c["id"] == "B04_verified_whitelist_rail"
    )
    assert verified["result"] == "pass"
    assert "高管白名单" in verified["note"]
    assert "北京南" in verified["note"]


def test_expense_rule_script_display_checks_groups_by_basis():
    """财务清单按审核依据归类：固定项都返回；多笔金额合并为「金额与发票」。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [
                {
                    "requestid": "1335378827825512449",
                    "bill_number": "KSCCL26110800729",
                    "reimburser_name": "测试",
                    "overseas": "0",
                    "purpose": "骨干网建设替换至FC",
                }
            ],
            "travel_expenses": [
                {
                    "row_id": "e1",
                    "category": "住宿费",
                    "amount": "440.00",
                    "invoice_ids": "inv_hotel",
                },
                {
                    "row_id": "e2",
                    "category": "火车票",
                    "amount": "208.74",
                    "invoice_ids": "inv_train",
                },
                {
                    "row_id": "e3",
                    "category": "其他类型",
                    "amount": "5.45",
                    "invoice_ids": "inv_other",
                },
            ],
            "travel_invoices": [
                {"invoice_id": "inv_hotel", "total": "440.00", "seller": "如家"},
                {"invoice_id": "inv_train", "total": "208.74", "seller": "铁路"},
                {"invoice_id": "inv_other", "total": "5.45", "seller": "便利店"},
            ],
            "travel_products": [
                {
                    "invoice_id": "inv_hotel",
                    "content": "*住宿服务*住宿费",
                    "products": '[{"name":"*住宿服务*住宿费","qty":"1","muint":"晚"}]',
                    "seller_address": "杭州市西湖区",
                }
            ],
            "travel_itinerary": [
                {
                    "actual_start": "2026-11-08",
                    "actual_end": "2026-11-09",
                    "planned_start": "2026-11-08",
                    "planned_end": "2026-11-09",
                }
            ],
            "travel_applications": [
                {
                    "application_id": "a1",
                    "number": "APP1",
                    "start_date": "2026-11-08",
                    "end_date": "2026-11-09",
                }
            ],
            "travel_payment": [{"id": 1}],
            "travel_attachments": [],
            "travel_ctrip_train": [],
        },
        "meta": {"flow_id": "1335378827825512449"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert "summary" in out and "display_checks" in out
    labels = [c["item_label"] for c in out["display_checks"]]
    assert labels == [
        "取数完整",
        "行程日期",
        "住宿费",
        "飞机",
        "火车票",
        "金额与发票",
        "境外餐标",
        "其他类型",
        "出差事由",
    ]
    fetched = next(c for c in out["display_checks"] if c["item_label"] == "取数完整")
    assert fetched["result"] == "pass"
    purpose = next(c for c in out["display_checks"] if c["item_label"] == "出差事由")
    assert purpose["result"] == "pending"
    assert "骨干网建设替换至FC" in purpose["note"]
    assert "报销请求ID格式" not in labels
    assert "收款信息" not in labels
    assert "费用明细" not in labels
    # 多笔金额覆盖合并为一行
    amount_rows = [c for c in out["display_checks"] if c["item_label"] == "金额与发票"]
    assert len(amount_rows) == 1
    assert "B07_cover_" in " ".join(amount_rows[0].get("check_ids") or [])
    # 明细仍在 rule_checks
    assert len(out["rule_checks"]) > len(out["display_checks"])
    assert any(c["id"] == "flow_id_valid" for c in out["rule_checks"])
    # summary 与 display 同源
    assert out["summary"]["verdict"]["decision"] in ("pass", "attention", "fail")
    assert len(out["summary"]["items"]) == len(out["display_checks"])


def test_expense_rule_script_missing_hotel_invoice_defaults_to_pass():
    """没有住宿票时住宿项仍返回，判断默认通过，不记不通过。"""
    import json
    import subprocess
    import sys

    def _run(expenses, invoices):
        payload = {
            "ok": True,
            "datasets": {
                "travel_main": [
                    {
                        "requestid": "1335378827825512449",
                        "bill_number": "KSCCL26110800729",
                        "reimburser_name": "测试",
                        "overseas": "0",
                        "purpose": "骨干网建设",
                    }
                ],
                "travel_expenses": expenses,
                "travel_invoices": invoices,
                "travel_products": [],
                "travel_itinerary": [
                    {
                        "actual_start": "2026-11-08",
                        "actual_end": "2026-11-09",
                        "planned_start": "2026-11-08",
                        "planned_end": "2026-11-09",
                    }
                ],
                "travel_applications": [
                    {
                        "application_id": "a1",
                        "number": "APP1",
                        "start_date": "2026-11-08",
                        "end_date": "2026-11-09",
                    }
                ],
                "travel_payment": [{"id": 1}],
                "travel_attachments": [],
                "travel_ctrip_train": [],
            },
            "meta": {"flow_id": "1335378827825512449"},
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    for expenses, invoices in (
        (
            [
                {
                    "row_id": "e2",
                    "category": "火车票",
                    "amount": "208.74",
                    "invoice_ids": "inv_train",
                }
            ],
            [{"invoice_id": "inv_train", "total": "208.74", "seller": "铁路"}],
        ),
        (
            [
                {
                    "row_id": "e1",
                    "category": "住宿费",
                    "amount": "440.00",
                    "invoice_ids": "",
                }
            ],
            [],
        ),
    ):
        out = _run(expenses, invoices)
        lodging = next(c for c in out["display_checks"] if c["item_label"] == "住宿费")
        assert lodging["result"] == "pass"
        assert "默认通过" in lodging["note"]
        blob = json.dumps(out, ensure_ascii=False)
        assert "no_data" not in blob
        assert "检查项没有数据" not in blob
        assert out["summary"]["verdict"]["decision"] != "fail"
        assert all(c["result"] != "fail" for c in out["rule_checks"] if c.get("rule_id") == "B05")


def test_expense_rule_script_surfaces_n1_only_when_failed():
    """主表未命中时整单预审未完成，不把取数失败记成预审不通过。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [],
            "travel_expenses": [],
            "travel_invoices": [],
            "travel_itinerary": [],
            "travel_payment": [],
        },
        "meta": {"flow_id": "1335378827825512449"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    labels = [c["item_label"] for c in out["display_checks"]]
    assert "取数完整" in labels
    assert labels.count("取数完整") == 1
    n1 = next(c for c in out["display_checks"] if c["item_label"] == "取数完整")
    assert n1["result"] == "error"
    assert out["summary"]["verdict"]["decision"] == "incomplete"
    assert out["summary"]["verdict"]["label"] == "预审未完成"
    assert out["ok"] is False


def test_expense_rule_script_amount_over_face_fails_without_tolerance():
    """申报只要高于票面就不通过，不放过 1% 以内的差额。"""
    import json
    import subprocess
    import sys

    payload = {
        "ok": True,
        "datasets": {
            "travel_main": [
                {
                    "requestid": "1335378827825512449",
                    "reimburser_name": "测试",
                    "overseas": "0",
                }
            ],
            "travel_expenses": [
                {
                    "row_id": "e1",
                    "category": "火车票",
                    "amount": "100.50",
                    "invoice_ids": "inv_train",
                }
            ],
            "travel_invoices": [
                {"invoice_id": "inv_train", "total": "100.00", "seller": "铁路"}
            ],
            "travel_products": [],
            "travel_itinerary": [],
            "travel_applications": [],
            "travel_payment": [{"id": 1}],
        },
        "meta": {"flow_id": "1335378827825512449"},
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    cover = next(c for c in out["rule_checks"] if str(c["id"]).startswith("B07_cover_"))
    assert cover["result"] == "fail"
    amount = next(c for c in out["display_checks"] if c["item_label"] == "金额与发票")
    assert amount["result"] == "fail"
