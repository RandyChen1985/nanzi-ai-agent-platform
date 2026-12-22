"""删除 Header / 系统参数后，保存工具必须清掉对应凭据绑定。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.secret import SecretBinding, UserSecret
from app.services.secrets import center


class _AsyncSessionAdapter:
    """把同步 sqlite 会话包成 center 需要的 await 形状，测试不连任何真实库。"""

    def __init__(self, session: Session):
        self.session = session

    async def execute(self, stmt):
        return self.session.execute(stmt)

    async def delete(self, row):
        self.session.delete(row)

    async def commit(self):
        self.session.commit()

    async def flush(self):
        self.session.flush()


def _new_session() -> Session:
    engine = create_engine("sqlite://")
    SecretBinding.__table__.create(engine)
    UserSecret.__table__.create(engine)
    return Session(engine)


def _add_secret(session: Session) -> UserSecret:
    secret = UserSecret(
        id="secret-1",
        owner_scope="user",
        owner_id="user-1",
        secret_key="demo.token",
        name="Demo Token",
        secret_type="credential",
        value_encrypted="ciphertext",
    )
    session.add(secret)
    session.commit()
    return secret


def _tool(
    *,
    method: str = "GET",
    url: str = "https://api.example.com/x",
    names: list[str],
    headers: dict | None = None,
):
    schema = {
        "type": "object",
        "properties": {},
        "x-nanzi-system-params": [
            {"name": name, "type": "string", "source": "credential"} for name in names
        ],
    }
    return SimpleNamespace(
        id="tool-1",
        method=method,
        url_template=url,
        headers=json.dumps(headers or {}, ensure_ascii=False),
        parameter_schema=json.dumps(schema, ensure_ascii=False),
    )


def _seed(session: Session) -> None:
    rows = [
        # 被删除的 Header
        SecretBinding(
            id="b-header-deleted", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="header:PRIVATE-TOKEN", bound_by_user_id="",
        ),
        # 被删除的系统级参数
        SecretBinding(
            id="b-param-deleted", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="query:111", bound_by_user_id="",
        ),
        # 仍然存在且仍声明为凭据来源的参数
        SecretBinding(
            id="b-param-kept", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="query:default", bound_by_user_id="",
        ),
        # 仍然存在的 Header
        SecretBinding(
            id="b-header-kept", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="header:X-Trace", bound_by_user_id="",
        ),
        # 其他消费者 / 其他工具不能被误删
        SecretBinding(
            id="b-other-consumer", secret_id="same-secret", consumer_type="mcp_server",
            consumer_id="tool-1", slot="header:PRIVATE-TOKEN", bound_by_user_id="",
        ),
        SecretBinding(
            id="b-other-tool", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-2", slot="header:PRIVATE-TOKEN", bound_by_user_id="",
        ),
    ]
    session.add_all(rows)
    session.commit()


def test_prune_removes_deleted_api_tool_slots_and_keeps_valid_bindings():
    session = _new_session()
    _seed(session)
    tool = _tool(
        names=["default"],
        headers={"X-Trace": "${CREDENTIAL:x-trace}"},
    )

    removed = asyncio.run(center.prune_api_tool_orphan_bindings(_AsyncSessionAdapter(session), tool))

    assert removed == 2
    slots = set(
        session.execute(
            select(SecretBinding.slot).where(
                SecretBinding.consumer_type == "api_tool",
                SecretBinding.consumer_id == "tool-1",
            )
        ).scalars().all()
    )
    assert slots == {"query:default", "header:X-Trace"}
    # 其他消费者 / 其他工具的绑定不受影响
    assert session.get(SecretBinding, "b-other-consumer") is not None
    assert session.get(SecretBinding, "b-other-tool") is not None
    # 再保存一次不能误删，也不能崩溃
    assert asyncio.run(center.prune_api_tool_orphan_bindings(_AsyncSessionAdapter(session), tool)) == 0
    session.close()


def test_prune_still_cleans_when_all_credential_params_are_deleted():
    session = _new_session()
    session.add(
        SecretBinding(
            id="b-only-param", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="query:default", bound_by_user_id="",
        )
    )
    session.commit()

    removed = asyncio.run(
        center.prune_api_tool_orphan_bindings(
            _AsyncSessionAdapter(session),
            _tool(names=[], headers={}),
        )
    )

    assert removed == 1
    assert session.get(SecretBinding, "b-only-param") is None
    session.close()


def test_update_endpoint_prunes_after_slot_migration():
    """必须先迁移再清理，否则 URL/方法变化时还处于旧槽位的有效绑定会被误删。"""
    import inspect

    from app.api.portal.endpoints import tools as tools_endpoints

    source = inspect.getsource(tools_endpoints.update_tool)
    assert "prune_api_tool_orphan_bindings" in source
    assert source.index("migrate_api_tool_param_slots") < source.index("prune_api_tool_orphan_bindings")


def test_migrate_then_prune_keeps_binding_after_method_and_url_change():
    """URL/方法变化后先迁移再清理，原本有效的绑定应保留在新槽位上。"""
    session = _new_session()
    session.add(
        SecretBinding(
            id="b-moved", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="query:default", bound_by_user_id="",
        )
    )
    session.commit()
    adapter = _AsyncSessionAdapter(session)
    changed_tool = _tool(
        method="POST",
        url="https://api.example.com/{default}",
        names=["default"],
    )

    moved = asyncio.run(center.migrate_api_tool_param_slots(adapter, changed_tool))
    assert moved == 1
    assert session.get(SecretBinding, "b-moved").slot == "path:default"

    assert asyncio.run(center.prune_api_tool_orphan_bindings(adapter, changed_tool)) == 0
    assert session.get(SecretBinding, "b-moved") is not None
    session.close()


def test_prune_removes_header_binding_when_value_is_no_longer_a_credential():
    """Header 被改成字面量后注入层不会再用它，绑定也应按当前位置的口径失效。"""
    session = _new_session()
    session.add(
        SecretBinding(
            id="b-literal-header", secret_id="same-secret", consumer_type="api_tool",
            consumer_id="tool-1", slot="header:X-API-Key", bound_by_user_id="",
        )
    )
    session.commit()

    removed = asyncio.run(
        center.prune_api_tool_orphan_bindings(
            _AsyncSessionAdapter(session),
            _tool(names=[], headers={"X-API-Key": "literal-token"}),
        )
    )

    assert removed == 1
    assert session.get(SecretBinding, "b-literal-header") is None
    session.close()


def test_prune_writes_unbind_audit_with_actor_and_reason(monkeypatch):
    session = _new_session()
    _add_secret(session)
    session.add(
        SecretBinding(
            id="b-audited", secret_id="secret-1", consumer_type="api_tool",
            consumer_id="tool-1", slot="header:Old-Key", bound_by_user_id="",
        )
    )
    session.commit()
    calls = []

    async def fake_audit(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(center, "_audit", fake_audit)
    removed = asyncio.run(
        center.prune_api_tool_orphan_bindings(
            _AsyncSessionAdapter(session),
            _tool(names=[], headers={}),
            actor_id="actor-1",
        )
    )

    assert removed == 1
    assert len(calls) == 1
    call = calls[0]
    assert call["action"] == "unbind"
    assert call["actor_id"] == "actor-1"
    assert call["secret"].id == "secret-1"
    assert call["secret"].secret_key == "demo.token"
    assert call["detail"]["reason"] == "config_cleanup"
    assert call["detail"]["slot"] == "header:Old-Key"
    session.close()


def test_prune_defers_audit_when_outer_transaction_has_not_committed(monkeypatch):
    session = _new_session()
    _add_secret(session)
    session.add(
        SecretBinding(
            id="b-deferred-audit", secret_id="secret-1", consumer_type="api_tool",
            consumer_id="tool-1", slot="header:Old-Key", bound_by_user_id="",
        )
    )
    session.commit()
    calls = []

    async def fake_audit(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(center, "_audit", fake_audit)
    drafts = []
    removed = asyncio.run(
        center.prune_api_tool_orphan_bindings(
            _AsyncSessionAdapter(session),
            _tool(names=[], headers={}),
            commit=False,
            actor_id="actor-2",
            audit_drafts=drafts,
        )
    )

    assert removed == 1
    assert len(drafts) == 1
    assert calls == [], "外层事务未提交前不能先写独立审计"

    session.commit()
    asyncio.run(center.flush_binding_prune_audits(drafts, actor_id="actor-2"))

    assert len(calls) == 1
    assert calls[0]["action"] == "unbind"
    assert calls[0]["actor_id"] == "actor-2"
    session.close()


def test_import_endpoint_flushes_deferred_audits_after_commit():
    import inspect

    from app.api.portal.endpoints import tool_bundles

    source = inspect.getsource(tool_bundles.import_tools)
    assert "flush_binding_prune_audits" in source
    assert source.index("await db.commit()") < source.index("flush_binding_prune_audits")
