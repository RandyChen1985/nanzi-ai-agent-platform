-- V152: 登记 run_named_sql_query 为系统 API 工具（工具管理可见）

INSERT INTO sys_api_tools (
    id,
    name,
    description,
    method,
    url_template,
    headers,
    parameter_schema,
    is_active,
    group_name,
    created_at,
    updated_at
) VALUES (
    'pg-tool-named-sql-query',
    'run_named_sql_query',
    '执行预置命名只读 SQL。差旅报销包 kingcloud-travel-expense：query=travel_claim + params.flow_id（费控 snowflake/KSCCL）；禁止 Portal 负号。凭据约定 key：fee-control-mysql-readonly。',
    'POST',
    'internal://run_named_sql_query',
    '{}',
    '{"type":"object","properties":{"package":{"type":"string","description":"查询包 id，如 kingcloud-travel-expense"},"query":{"type":"string","description":"命名查询；travel_claim 为整单包"},"params":{"type":"string","description":"JSON 对象字符串，须含 flow_id"},"secret_key":{"type":"string","description":"可选，覆盖默认 MySQL 凭据 key","default":"fee-control-mysql-readonly"}},"required":["package","query"]}',
    TRUE,
    '数据获取',
    CURRENT_TIMESTAMP,
    CURRENT_TIMESTAMP
)
ON CONFLICT (name) DO UPDATE SET
    description = EXCLUDED.description,
    method = EXCLUDED.method,
    url_template = EXCLUDED.url_template,
    parameter_schema = EXCLUDED.parameter_schema,
    is_active = TRUE,
    group_name = EXCLUDED.group_name,
    updated_at = CURRENT_TIMESTAMP;
