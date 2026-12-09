"""MCP 参数「上下文属性」注入前后端契约测试。

校验：
1. 内置用户属性补齐 `{user.email}`，并提供工具上下文参数解析与当前用户预览辅助函数；
2. `McpContextAttrPicker.vue`（方案 A）具备搜索、内置/扩展分组、当前用户实时值预览与 Teleport 浮层；
3. `McpServerRegistry.vue` 弹窗 Tab 更新为「单值配置 / 多值凭据」，下拉提供「上下文属性」，
   提交 `bindings/batch` 同步传递 `context_params`，卡片区分凭据与上下文芯片；
4. `SecretFieldMappingPanel.vue` 保护已配上下文属性的参数不被多值自动匹配/保存误覆盖；
5. `McpToolTester.vue` 隐藏上下文参数并展示当前登录用户实时解析预览；
6. MySQL 与 PostgreSQL 迁移 SQL 均已补齐 `sys_mcp_tool_cache.context_params`。
"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_user_variables_includes_email_and_mcp_helpers():
    src = _read("frontend/src/utils/userVariables.ts")
    assert "{ label: '邮箱', value: '{user.email}' }" in src
    assert "export const parseMcpContextParams" in src
    assert "export const resolveCurrentUserVariableValues" in src


def test_context_attr_picker_component_contract():
    src = _read("frontend/src/components/mcp/McpContextAttrPicker.vue")
    assert "BUILTIN_USER_VARIABLES" in src
    assert "collectExtraDataVariables" in src
    assert "<Teleport to=\"body\">" in src
    assert "内置用户属性" in src
    assert "extra_data 扩展字段" in src
    assert "当前用户为空" in src


def test_mcp_registry_param_modal_supports_context_attribute():
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "type ParamSource = 'model' | 'cred' | 'rule' | 'context'" in src
    assert "tab === 'single' ? '单值配置' : '多值凭据'" in src
    assert 'value="context"' in src
    assert "isComplexParamType(paramMarkTarget.tool, name)" in src
    assert "<McpContextAttrPicker" in src
    assert "context_params: nextContexts" in src
    assert ":context-params=\"paramSavedContextMap\"" in src
    assert "服务端注入 · 上下文" in src
    assert "isContextParam(tool, paramName)" in src


def test_multi_value_panel_preserves_context_params():
    src = _read("frontend/src/components/secrets/SecretFieldMappingPanel.vue")
    assert "contextParams?: Record<string, string>" in src
    assert "props.contextParams?.[param]" in src
    assert "保留上下文属性" in src
    assert "上下文注入 ·" in src


def test_mcp_tool_tester_hides_and_previews_context_params():
    src = _read("frontend/src/components/system/McpToolTester.vue")
    assert "parseMcpContextParams" in src
    assert "!(key in contextParams.value)" in src
    assert "个参数由上下文属性自动注入" in src


def test_both_mysql_and_pg_migrations_add_context_params():
    mysql_sql = _read("db-prod/V231-add-mcp-tool-context-params.sql")
    pg_sql = _read("db-prod-pg/V129-add-mcp-tool-context-params.sql")
    assert "ALTER TABLE sys_mcp_tool_cache" in mysql_sql
    assert "ADD COLUMN context_params TEXT NULL" in mysql_sql
    assert "ALTER TABLE sys_mcp_tool_cache" in pg_sql
    assert "ADD COLUMN IF NOT EXISTS context_params TEXT NULL" in pg_sql
