"""MCP 工具「上下文属性」参数自动注入全链路单元测试。

覆盖：
1. 用户变量占位符解析（含本次补齐的 ``{user.email}`` 与敏感键拦截）；
2. ``McpToolFactory.create_tool`` Schema 裁剪：移除凭据与上下文参数，且上下文参数不生成 ``choice_field``；
3. ``apply_mcp_context_params`` 运行期注入：从 ``AgentContext.user_dimensions`` / ``user_info`` 取值、
   按远端 JSON Schema（含 Optional anyOf）强类型转换、强制覆盖模型伪造值、空值统一拦截报错、
   且**绝不**注册进返回值脱敏列表 ``injected_values()``；
4. ``validate_and_clean_context_params`` 与 ``_sync_mcp_context_params``：校验参数存在性/标量类型/互斥，
   以及多值凭据保存（``context_params=None``）时保留既有上下文属性不被误清；
5. ``McpToolFactory._execute`` 端到端验证：正常调用自动注入发往远端，缺值时在调用远端前拦截。
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.core.context import AgentContext, set_agent_context
from app.services.ai.tools.mcp_factory import (
    McpToolFactory,
    apply_mcp_context_params,
    context_param_map,
)
from app.services.ai.tools.user_placeholders import (
    UserPlaceholderError,
    parse_single_user_placeholder,
    resolve_user_variables,
)
from app.services.secrets.redact import injected_values, reset_injected

pytestmark = pytest.mark.no_infrastructure


REMOTE_SCHEMA = {
    "type": "object",
    "properties": {
        "api_key": {"type": "string", "title": "API Key"},
        "operator": {"type": "string", "title": "Operator"},
        "operator_email": {"type": "string", "title": "Operator Email"},
        "user_id": {"anyOf": [{"type": "integer"}, {"type": "null"}], "title": "User ID"},
        "emp_no": {"type": "string", "title": "Employee No"},
        "note": {"type": "string", "title": "Note"},
        "payload": {"type": "object", "title": "Payload"},
        "optional_payload": {"anyOf": [{"type": "object"}, {"type": "null"}], "title": "Optional Payload"},
    },
    "required": ["api_key", "operator", "user_id", "note"],
}


def _make_tool_record(
    *,
    credential_params: list[str] | None = None,
    context_params: dict[str, str] | None = None,
    schema: dict | None = None,
):
    return SimpleNamespace(
        id="tool-1",
        server_id="server-1",
        tool_name="echo_mcp:echo",
        tool_description="回显测试工具",
        parameter_schema=json.dumps(schema or REMOTE_SCHEMA, ensure_ascii=False),
        credential_params=(
            json.dumps(credential_params, ensure_ascii=False)
            if credential_params is not None
            else None
        ),
        context_params=(
            json.dumps(context_params, ensure_ascii=False)
            if context_params is not None
            else None
        ),
    )


class TestUserPlaceholderContract:
    def test_parse_single_placeholder_accepts_core_and_extra_keys(self):
        assert parse_single_user_placeholder("{user.id}") == "id"
        assert parse_single_user_placeholder("{user.email}") == "email"
        assert parse_single_user_placeholder("  {user.employee_no} ") == "employee_no"

    def test_parse_single_placeholder_rejects_template_and_sensitive_keys(self):
        assert parse_single_user_placeholder("prefix:{user.user_name}") is None
        assert parse_single_user_placeholder("{user.user_name}-{user.dept_code}") is None
        assert parse_single_user_placeholder("plain_text") is None
        assert parse_single_user_placeholder("{user.password}") is None
        assert parse_single_user_placeholder("{user.api_key}") is None
        assert parse_single_user_placeholder("{user.access_token}") is None

    def test_resolve_user_variables_includes_real_email_and_isolates_top_level_meta(self):
        vars_ = resolve_user_variables(
            {
                "id": "42",
                "user_name": "zhangsan",
                "real_name": "张三",
                "email": "zhangsan@nanzi.ai",
                "dept_code": "rd_platform",
                "org_path": "/main/rd_platform/",
                "role": "developer",
                # 认证/会话元数据在 user_info 顶层，绝不能被当成 {user.xxx} 暴露
                "session_id": "sess-secret-123",
                "auth_type": "portal_cookie",
                "extra_data": {
                    "employee_no": "EMP-0042",
                    "blank_field": "   ",
                    "empty_field": "",
                    "level_zero": 0,
                    "secret_token": "should_be_ignored",
                },
            }
        )
        assert vars_["id"] == 42
        assert vars_["user_id"] == 42
        assert vars_["email"] == "zhangsan@nanzi.ai"
        assert vars_["employee_no"] == "EMP-0042"
        assert vars_["level_zero"] == 0
        assert "blank_field" not in vars_
        assert "empty_field" not in vars_
        assert "secret_token" not in vars_
        assert "session_id" not in vars_
        assert "auth_type" not in vars_


class TestMcpSchemaPruning:
    def test_context_params_hidden_without_choice_field(self):
        from app.services.ai.runtime.agentscope.chat import legacy_tools_to_openai_schemas

        record = _make_tool_record(
            credential_params=["api_key"],
            context_params={
                "operator": "{user.user_name}",
                "operator_email": "{user.email}",
                "user_id": "{user.id}",
            },
        )
        tool = McpToolFactory.create_tool(record)

        # 模型可见的 mcp_input_schema 剔除凭据参数和上下文参数
        props = tool.mcp_input_schema["properties"]
        assert "api_key" not in props
        assert "operator" not in props
        assert "operator_email" not in props
        assert "user_id" not in props
        assert "note" in props

        # required 同步剔除，只剩 note
        assert tool.mcp_input_schema.get("required") == ["note"]

        # 只有凭据参数生成 choice_field，上下文参数绝不生成
        assert "secret_choice_api_key" in props
        assert "secret_choice_operator" not in props
        assert "secret_choice_operator_email" not in props
        assert "secret_choice_user_id" not in props

        # 导出给 OpenAI/LLM 的 schema 同样一致
        openai_params = legacy_tools_to_openai_schemas([tool])[0]["function"]["parameters"]
        assert "operator" not in openai_params["properties"]
        assert "secret_choice_operator" not in openai_params["properties"]
        assert "secret_choice_api_key" in openai_params["properties"]
        assert "note" in openai_params["properties"]

    def test_corrupted_context_params_json_is_ignored_safely(self):
        record = _make_tool_record()
        record.context_params = "{broken json"
        assert context_param_map(record) == {}


class TestMcpContextInjectionRuntime:
    def test_injects_from_agent_context_with_type_coercion_and_no_redaction(self):
        reset_injected()
        record = _make_tool_record(
            context_params={
                "operator": "{user.user_name}",
                "operator_email": "{user.email}",
                "user_id": "{user.id}",
                "emp_no": "{user.employee_no}",
            }
        )
        ctx = AgentContext(
            agent_id="agent-1",
            agent_name="测试助手",
            user_id=108,
            user_dimensions={
                "id": 108,
                "user_name": "admin",
                "email": "cexlong@163.com",
                "dept_code": "main",
                "employee_no": "EMP-0108",
            },
        )
        set_agent_context(ctx)
        try:
            # 即使模型试图硬传伪造值，也必须被上下文属性强制覆盖
            result = apply_mcp_context_params(
                record,
                {"operator": "fake_user", "note": "hello"},
            )
            assert result["operator"] == "admin"
            assert result["operator_email"] == "cexlong@163.com"
            assert result["user_id"] == 108 and isinstance(result["user_id"], int)
            assert result["emp_no"] == "EMP-0108"
            assert result["note"] == "hello"
            # 上下文属性绝不能注册进脱敏列表（防止 admin / main 误伤业务输出）
            assert injected_values() == ()
        finally:
            set_agent_context(None)
            reset_injected()

    def test_missing_context_attribute_always_raises_even_for_optional_param(self):
        record = _make_tool_record(
            context_params={
                "emp_no": "{user.real_name}",  # emp_no 在 REMOTE_SCHEMA 中是非必填
            }
        )
        with pytest.raises(UserPlaceholderError) as exc_info:
            apply_mcp_context_params(
                record,
                {"note": "hello"},
                user_info={"user_id": 1, "user_name": "admin", "real_name": ""},
            )
        assert "emp_no" in str(exc_info.value)
        assert "{user.real_name}" in str(exc_info.value)

    def test_incompatible_target_type_raises_clear_error(self):
        record = _make_tool_record(
            context_params={"user_id": "{user.user_name}"}
        )
        with pytest.raises(ValueError, match="需要 integer 类型"):
            apply_mcp_context_params(
                record,
                {"note": "hello"},
                user_info={"user_id": 1, "user_name": "admin"},
            )

    def test_same_user_fallback_merges_context_while_cross_user_is_isolated(self):
        record = _make_tool_record(
            context_params={"operator": "{user.user_name}", "operator_email": "{user.email}"}
        )
        ctx = AgentContext(
            agent_id="agent-1",
            agent_name="测试助手",
            user_id=9,
            user_dimensions={
                "id": 9,
                "user_name": "ctx_user",
                "email": "ctx@nanzi.ai",
            },
        )
        set_agent_context(ctx)
        try:
            # 同用户仅传入 user_id 时，能从上下文安全补齐缺失属性
            merged = apply_mcp_context_params(record, {}, user_info={"user_id": "9"})
            assert merged["operator"] == "ctx_user"
            assert merged["operator_email"] == "ctx@nanzi.ai"

            # 跨用户显式传入不同 user_id 时，绝不继承上下文中另一用户的属性
            with pytest.raises(UserPlaceholderError):
                apply_mcp_context_params(
                    record,
                    {},
                    user_info={"user_id": "10", "user_name": "other_user"},
                )
        finally:
            set_agent_context(None)

    def test_current_user_variables_merges_same_user_and_isolates_cross_user(self):
        from app.services.ai.tools.user_placeholders import current_user_variables
        from app.utils.context import current_user_info

        # AgentContext.user_dimensions 缺少 email，而同用户的 current_user_info 有 email
        ctx = AgentContext(
            agent_id="agent-1",
            agent_name="测试助手",
            user_id=9,
            user_dimensions={"id": 9, "user_name": "ctx_user"},
        )
        set_agent_context(ctx)
        token = current_user_info.set(
            {"user_id": 9, "user_name": "ctx_user", "email": "ctx@nanzi.ai"}
        )
        try:
            merged = current_user_variables()
            assert merged["user_name"] == "ctx_user"
            assert merged["email"] == "ctx@nanzi.ai"
        finally:
            current_user_info.reset(token)

        # 跨用户时，不把 current_user_info 的 email 混入另一用户的 AgentContext
        token2 = current_user_info.set(
            {"user_id": 99, "user_name": "other", "email": "other@nanzi.ai"}
        )
        try:
            isolated = current_user_variables()
            assert isolated["user_name"] == "ctx_user"
            assert "email" not in isolated
        finally:
            current_user_info.reset(token2)
            set_agent_context(None)

    @pytest.mark.asyncio
    async def test_mcp_tool_execute_injects_context_params_end_to_end(self):
        record = _make_tool_record(
            context_params={
                "operator": "{user.user_name}",
                "user_id": "{user.id}",
            }
        )
        tool = McpToolFactory.create_tool(record)
        captured: dict = {}

        async def _fake_stream(**kwargs):
            captured.update(kwargs)
            yield {"ok": True}

        ctx = AgentContext(
            agent_id="agent-1",
            agent_name="测试助手",
            user_id=7,
            user_dimensions={
                "id": 7,
                "user_name": "alice",
                "email": "alice@nanzi.ai",
            },
        )
        set_agent_context(ctx)
        try:
            with patch(
                "app.services.ai.tools.mcp_factory.stream_remote_tool_with_progress",
                side_effect=_fake_stream,
            ):
                results = []
                async for chunk in tool.coroutine(api_key="k", note="hi"):
                    results.append(chunk)
            assert results == [{"ok": True}]
            assert captured["arguments"]["operator"] == "alice"
            assert captured["arguments"]["user_id"] == 7
            assert captured["arguments"]["note"] == "hi"
        finally:
            set_agent_context(None)

    @pytest.mark.asyncio
    async def test_mcp_tool_execute_blocks_before_remote_call_when_attr_missing(self):
        record = _make_tool_record(context_params={"operator": "{user.real_name}"})
        tool = McpToolFactory.create_tool(record)
        mock_stream = MagicMock()

        ctx = AgentContext(
            agent_id="agent-1",
            agent_name="测试助手",
            user_id=1,
            user_dimensions={"id": 1, "user_name": "admin", "real_name": None},
        )
        set_agent_context(ctx)
        try:
            with patch(
                "app.services.ai.tools.mcp_factory.stream_remote_tool_with_progress",
                mock_stream,
            ):
                with pytest.raises(UserPlaceholderError):
                    async for _ in tool.coroutine(api_key="k", user_id=1, note="hi"):
                        pass
            mock_stream.assert_not_called()
        finally:
            set_agent_context(None)


class TestContextParamsValidationAndSync:
    def test_validate_and_clean_context_params_rules(self):
        from app.api.portal.endpoints.mcp import validate_and_clean_context_params

        record = _make_tool_record()

        cleaned = validate_and_clean_context_params(
            record,
            {"operator": " {user.user_name} ", "user_id": "{user.id}"},
            credential_names={"api_key"},
        )
        assert cleaned == {"operator": "{user.user_name}", "user_id": "{user.id}"}

        # 未知参数拒绝
        with pytest.raises(HTTPException) as exc1:
            validate_and_clean_context_params(record, {"not_exist": "{user.id}"})
        assert exc1.value.status_code == 400

        # 对象类型（含 Pydantic v2 anyOf Optional[dict]）均拒绝，且报错给出真实类型
        with pytest.raises(HTTPException) as exc2:
            validate_and_clean_context_params(record, {"payload": "{user.user_name}"})
        assert exc2.value.status_code == 400
        assert "object" in exc2.value.detail

        with pytest.raises(HTTPException) as exc2b:
            validate_and_clean_context_params(record, {"optional_payload": "{user.user_name}"})
        assert exc2b.value.status_code == 400
        assert "object" in exc2b.value.detail

        # 与凭据参数互斥
        with pytest.raises(HTTPException) as exc3:
            validate_and_clean_context_params(
                record,
                {"api_key": "{user.user_name}"},
                credential_names={"api_key"},
            )
        assert exc3.value.status_code == 400

        # 非单一占位符或敏感键拒绝
        with pytest.raises(HTTPException) as exc4:
            validate_and_clean_context_params(record, {"operator": "prefix:{user.user_name}"})
        assert exc4.value.status_code == 400

        with pytest.raises(HTTPException) as exc5:
            validate_and_clean_context_params(record, {"operator": "{user.password}"})
        assert exc5.value.status_code == 400

        # 扁平 JSON Schema（无 properties 包装）同样可校验通过
        flat_record = _make_tool_record(
            schema={"operator": {"type": "string"}, "user_id": {"type": "integer"}}
        )
        assert validate_and_clean_context_params(
            flat_record, {"operator": "{user.user_name}", "user_id": "{user.id}"}
        ) == {"operator": "{user.user_name}", "user_id": "{user.id}"}

    @pytest.mark.asyncio
    async def test_sync_mcp_context_params_multi_value_preserves_existing_and_evicts_overlap(self):
        from app.api.portal.endpoints.secrets import _sync_mcp_context_params

        tool = _make_tool_record(
            context_params={
                "operator": "{user.user_name}",
                "api_key": "{user.email}",
            }
        )
        server = SimpleNamespace(id="server-1", scope="global", user_id=1)

        fake_db = AsyncMock()
        r1 = MagicMock()
        r1.scalar_one_or_none.return_value = tool
        r2 = MagicMock()
        r2.scalar_one_or_none.return_value = server
        fake_db.execute.side_effect = [r1, r2]

        # 多值凭据页保存（context_params=None），把 api_key 绑进了凭据：
        # 必须保留 operator，同时仅剔除冲突的 api_key。
        kept = await _sync_mcp_context_params(
            fake_db,
            tool_id="tool-1",
            server_id="server-1",
            context_params=None,
            credential_names=["api_key"],
            user_info={"user_id": "1", "role": "admin"},
        )
        assert kept == {"operator": "{user.user_name}"}
        assert json.loads(tool.context_params) == {"operator": "{user.user_name}"}
