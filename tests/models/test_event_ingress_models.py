"""事件入站 ORM 冒烟：表名、必填列、唯一约束与默认值。"""

from __future__ import annotations

from app.models.event_ingress import EventRoute, EventSource, InboundEvent


def test_event_ingress_models_use_stable_tables_and_required_columns():
    assert EventSource.__tablename__ == "ai_event_sources"
    assert InboundEvent.__tablename__ == "ai_inbound_events"
    assert EventRoute.__tablename__ == "ai_event_routes"

    assert {
        "id",
        "source_key",
        "name",
        "enabled",
        "verify_header",
        "verify_prefix",
        "secret_ref",
        "mapping_spec",
        "mapping_draft",
        "created_at",
        "updated_at",
    } <= set(EventSource.__table__.columns.keys())

    assert {
        "id",
        "source_key",
        "external_id",
        "type",
        "subject",
        "summary",
        "detail",
        "link",
        "status",
        "route_hits",
        "dispatch",
        "raw_hash",
        "raw_preview",
    } <= set(InboundEvent.__table__.columns.keys())

    assert {
        "id",
        "source_key",
        "type_pattern",
        "dispatch_mode",
        "target_agent_id",
        "priority",
        "enabled",
    } <= set(EventRoute.__table__.columns.keys())
    # 路由提示词模板字段已废弃删列
    assert "prompt_template" not in set(EventRoute.__table__.columns.keys())


def test_inbound_event_unique_constraint_and_route_defaults():
    unique_names = {
        c.name for c in InboundEvent.__table__.constraints if c.name
    }
    assert "uk_inbound_event_source_external" in unique_names

    assert EventSource.__table__.c.source_key.unique is True
    assert EventRoute.__table__.c.dispatch_mode.server_default.arg == "direct"
    assert EventRoute.__table__.c.priority.server_default.arg == "100"
    assert EventRoute.__table__.c.source_key.nullable is True


def test_event_source_has_ip_policy_json():
    assert hasattr(EventSource, "ip_policy_json")


def test_outcome_query_log_model():
    from app.models.event_ingress import EventOutcomeQueryLog

    assert EventOutcomeQueryLog.__tablename__ == "ai_event_outcome_query_logs"
