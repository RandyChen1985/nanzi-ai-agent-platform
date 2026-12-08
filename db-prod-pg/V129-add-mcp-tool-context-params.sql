-- =======================================================================
-- V129: MCP 工具支持「上下文属性」参数自动注入（PostgreSQL）
-- =======================================================================
-- 与 MySQL V231-add-mcp-tool-context-params.sql 保持一致。
-- 在 sys_mcp_tool_cache 增加 context_params 列（JSON 对象字符串），记录
-- 「参数名 -> {user.xxx}」映射；声明过的参数从模型可见 Schema 中移除，
-- 运行时由后端按当前登录用户自动取值并按参数声明类型强转后注入。
-- =======================================================================

ALTER TABLE sys_mcp_tool_cache
    ADD COLUMN IF NOT EXISTS context_params TEXT NULL;

COMMENT ON COLUMN sys_mcp_tool_cache.context_params
    IS '值由用户上下文属性自动注入的参数映射，JSON 对象（参数名 -> {user.xxx}）';
