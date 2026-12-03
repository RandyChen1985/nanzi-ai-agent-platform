-- =====================================================================
-- 种子：差旅报销事件来源 + 路由
-- approval-travel-expense-review → sys-agent-travel-expense-review
-- =====================================================================

INSERT INTO `ai_event_sources` (
    `id`,
    `source_key`,
    `name`,
    `description`,
    `enabled`,
    `verify_header`,
    `verify_prefix`,
    `secret_ref`,
    `mapping_spec`,
    `mapping_draft`,
    `owner_user_id`
) VALUES (
    'src-approval-travel-expense-review',
    'approval-travel-expense-review',
    '差旅报销预审',
    '智能审批中心内部入站：差旅报销预审（费控 flowId）。不走外部 HMAC；派发身份在试跑时写入 owner_user_id。查结局 Bearer 与出差来源分开 rotate。',
    1,
    'x-signature',
    NULL,
    NULL,
    NULL,
    NULL,
    NULL
)
ON DUPLICATE KEY UPDATE
    `name` = VALUES(`name`),
    `description` = VALUES(`description`),
    `enabled` = 1;

INSERT INTO `ai_event_routes` (
    `id`,
    `source_key`,
    `type_pattern`,
    `dispatch_mode`,
    `target_agent_id`,
    `priority`,
    `enabled`,
    `prompt_template`
)
SELECT
    'route-approval-travel-expense-review',
    'approval-travel-expense-review',
    'approval.travel_expense_review',
    'direct',
    'sys-agent-travel-expense-review',
    10,
    1,
    '你是差旅报销预审助手。已挂载技能 travel-expense-review-checklist。\n\n**必须先调用** `run_named_sql_query(package=\"kingcloud-travel-expense\", query=\"travel_claim\", params=…)`；flow_id 见摘要 flow= 或外部单号（去掉 travel-expense: 前缀中的费控段）。禁止 Portal 负号当费控键。\n**再执行** `python scripts/run_travel_expense_rule_checks.py`（Bash/exec_command）。\n合并后输出完整结论卡 JSON（与出差同构）。\n必填：decision、suggested_action、risk、confidence、headline、suggested_comment、checks、reasons、source。\n类型：{type}\n外部单号：{external_id}\n摘要：{summary}'
FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM `ai_event_routes` r WHERE r.`id` = 'route-approval-travel-expense-review'
);
