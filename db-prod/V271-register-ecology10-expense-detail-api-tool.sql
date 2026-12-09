-- V271: 将 get_ecology10_expense_detail 登记为系统 API 工具（工具管理可见）
-- 与 get_weaver_workflow_detail 同口径：sys_api_tools 负责 UI/启停/分组；
-- 运行时仍走平台 Python 实现（internal:// 占位，静态注册表优先命中）。
-- 业务取数工具不走「内置工具」口径——它属于集成能力，应在工具管理页可管理。

INSERT INTO `sys_api_tools` (
    `id`,
    `name`,
    `description`,
    `method`,
    `url_template`,
    `headers`,
    `parameter_schema`,
    `is_active`,
    `group_name`,
    `created_at`,
    `updated_at`
) VALUES (
    'tool-ecology10-expense-detail',
    'get_ecology10_expense_detail',
    '按 E10 流程 requestId 拉取报销单据详情（主单+费用明细+附件+审批流水）。插件中心代持凭证取数，不暴露令牌。',
    'POST',
    'internal://get_ecology10_expense_detail',
    '{}',
    '{"type":"object","properties":{"request_id":{"type":"string","description":"E10 流程数字 ID（19 位纯数字）"},"userid":{"type":"string","description":"可选，E10 操作人 userid；缺省用插件管理配置的 default_userid"}},"required":["request_id"]}',
    1,
    '数据获取',
    CURRENT_TIMESTAMP,
    CURRENT_TIMESTAMP
)
ON DUPLICATE KEY UPDATE
    `description` = VALUES(`description`),
    `method` = VALUES(`method`),
    `url_template` = VALUES(`url_template`),
    `parameter_schema` = VALUES(`parameter_schema`),
    `is_active` = 1,
    `group_name` = VALUES(`group_name`),
    `updated_at` = CURRENT_TIMESTAMP;
