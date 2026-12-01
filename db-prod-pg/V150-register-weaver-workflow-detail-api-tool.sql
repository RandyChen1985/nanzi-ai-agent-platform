-- V150: 将 get_weaver_workflow_detail 登记为系统 API 工具（工具管理可见）
-- 与 jira_search 同口径：sys_api_tools 负责 UI/启停；运行时仍走平台 Python 实现（internal:// 占位）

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
    'pg-tool-weaver-workflow-detail',
    'get_weaver_workflow_detail',
    '按 requestId 拉取泛微/OA 流程详情。身份凭据约定 key：oa-portal-oidc（凭据中心绑到智能体或按 key 解析）。出差/报销等业务线共用本工具。',
    'POST',
    'internal://get_weaver_workflow_detail',
    '{}',
    '{"type":"object","properties":{"request_id":{"type":"string","description":"流程工单号 / business_key"},"secret_key":{"type":"string","description":"可选，覆盖默认 Portal OIDC 凭据 key（默认 oa-portal-oidc）","default":"oa-portal-oidc"}},"required":["request_id"]}',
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
