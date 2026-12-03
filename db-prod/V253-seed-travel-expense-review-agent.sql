-- =====================================================================
-- 种子：差旅报销预审 Agent（sys-agent-travel-expense-review）
-- 取数：run_named_sql_query；规则：travel-expense-review-checklist + exec_command
-- =====================================================================

INSERT IGNORE INTO `ai_agents` (
    `id`, `name`, `display_name`, `description`, `capabilities`, `agent_type`,
    `is_system`, `is_enabled`, `sort_order`
) VALUES (
    'sys-agent-travel-expense-review',
    'travel-expense-review',
    '差旅报销预审助手',
    '智能审批中心：差旅报销（费控 flowId / workflowId=-801）产出与出差申请同构的预审结论卡；只建议，不自动提交。取数走命名只读 SQL，禁止用 Portal 负号当费控键。',
    JSON_ARRAY('approval', 'travel_expense_review', 'expense_review'),
    'GENERAL',
    1,
    1,
    86
);

INSERT INTO `ai_agent_versions` (
    `id`, `agent_id`, `version_number`, `model_name`, `temperature`,
    `system_prompt`, `tools`, `skills_custom`, `skills`, `status`, `comment`
)
SELECT
    'v1-travel-expense-review',
    'sys-agent-travel-expense-review',
    1,
    COALESCE(
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-travel-review' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-chat' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    '你是「差旅报销预审助手」，已挂载技能 travel-expense-review-checklist。\n\n强制流程：\n1) **必须先调用** `run_named_sql_query(package=\"kingcloud-travel-expense\", query=\"travel_claim\", params=''{\"flow_id\":\"<费控flowId或KSCCL>\"}'')`。flow_id 来自摘要/外部单号；禁止用 Portal 负号。\n2) 再执行技能脚本 `python scripts/run_travel_expense_rule_checks.py ''<tool-json>''`（Bash/exec_command）。\n3) 只采信工具/脚本 JSON；rule 项以脚本为准；`ok=false` 时可 degraded 但 checks 非空。\n4) 仅对脚本 `llm_check_ids` 做语义判定。\n5) 输出**完整**结论卡 JSON（与出差预审同构）。\n\n只输出一个 JSON 对象，须含：`decision`、`suggested_action`、`risk`、`confidence`、`headline`、`suggested_comment`、`checks[]`、`reasons[]`、`source`（含 request_id、flow_id、workflow_id）。\n三态：通过→green/approve；需关注→yellow/return；不通过→red/reject|return。禁止编造单据事实。',
    JSON_ARRAY('run_named_sql_query', 'exec_command'),
    0,
    JSON_ARRAY('travel-expense-review-checklist'),
    'PUBLISHED',
    'Travel expense: named SQL fetch + skill scripts'
FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM `ai_agent_versions` v WHERE v.id = 'v1-travel-expense-review'
);

UPDATE `ai_agent_versions`
SET `status` = 'DRAFT'
WHERE `agent_id` = 'sys-agent-travel-expense-review'
  AND `id` <> 'v1-travel-expense-review'
  AND `status` = 'PUBLISHED';
