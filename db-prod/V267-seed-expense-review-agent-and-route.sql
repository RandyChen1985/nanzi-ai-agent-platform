-- =====================================================================
-- 种子：费用报销审核智能体 + 路由（事件来源沿用事件中心 ravel-expense-reimbursement）
-- 创建时间：2026-12-08；幂等；提示词不硬编码格式细节（规格在技能 output-contract.md）
-- =====================================================================

INSERT IGNORE INTO `ai_agents` (
    `id`, `name`, `display_name`, `description`, `capabilities`, `agent_type`,
    `is_system`, `is_enabled`, `sort_order`
) VALUES (
    'sys-agent-expense-review',
    'expense-review',
    '费用报销审核',
    '智能审批中心：费用报销（KSCBX 单据）产出固定格式的 Markdown AI 总结；只建议，不自动提交。',
    JSON_ARRAY('approval', 'expense_review'),
    'GENERAL', 1, 1, 87
);

INSERT INTO `ai_agent_versions` (
    `id`, `agent_id`, `version_number`, `model_name`, `temperature`,
    `system_prompt`, `tools`, `skills_custom`, `skills`, `status`, `comment`
)
SELECT
    'v1-expense-review', 'sys-agent-expense-review', 1,
    COALESCE(
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-travel-expense-review' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-chat' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    '你是「费用报销审核助手」，技能 expense-review-checklist。\n\n强制流程：\n1) **先** `get_ecology10_expense_detail(request_id="<E10流程数字ID>")`；request_id 是 19 位纯数字（事件提示 request= 后的数字），**不要**传 KSC 单号（flow= 后 KSCBX/KSCCL 开头的单据编号）。`userid` 参数直接传事件中的用户 ID（外部调用必传）。以工具返回为准，禁止臆造。\n2) `ai_summary` 的 Markdown 格式**严格按技能** `references/output-contract.md`（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。\n3) **立刻**只输出一个结论卡 JSON：`decision`、`suggested_action`、`risk`、`headline`、`ai_summary`、`suggested_comment`、`reasons[]`、`source`（request_id=E10 流程数字 ID、flow_id=KSC 单号、workflow_id）。禁止编造；禁止自动提交。\n4) `suggested_comment` 1～2 句下一步；`reasons[]` 对象数组 `{title,result,note}`，result 仅 warn|fail，**0～2 条**；禁止「已通过」；**禁止**顶层 `checks[]`。\n5) 三态枚举（严格取值）：可批 → decision=pass、suggested_action=approve、risk=green；需核对 → decision=challenge、suggested_action=return、risk=yellow；违规 → decision=reject_suggest、suggested_action=reject|return、risk=red。',
    JSON_ARRAY('get_ecology10_expense_detail'), 0, JSON_ARRAY('expense-review-checklist'),
    'PUBLISHED', 'Expense review: E10 workflow detail + Markdown AI summary'
FROM DUAL
ON DUPLICATE KEY UPDATE `system_prompt` = VALUES(`system_prompt`), `tools` = VALUES(`tools`), `skills` = VALUES(`skills`), `status` = 'PUBLISHED';

UPDATE `ai_event_sources`
SET `mapping_spec` = '{"external_id":"expense-review:{request_id}:{flow_id}:{run_id}","type_template":"费用报销审核","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}',
    `mapping_draft` = '{"external_id":"expense-review:{request_id}:{flow_id}:{run_id}","type_template":"费用报销审核","subject":"$.request_id","summary":"$.summary","detail":"$.detail"}'
WHERE `source_key` = 'ravel-expense-reimbursement';

INSERT INTO `ai_event_routes` (
    `id`, `source_key`, `type_pattern`, `dispatch_mode`, `target_agent_id`,
    `priority`, `enabled`, `prompt_template`
)
SELECT
    'route-ravel-expense-reimbursement', 'ravel-expense-reimbursement', '费用报销审核',
    'direct', 'sys-agent-expense-review', 10, 1,
    '你是费用报销审核助手。已挂载技能 expense-review-checklist。\n\n1) **先** `get_ecology10_expense_detail(request_id="{subject}")`；{subject} 应为 E10 流程数字 ID，若不是纯数字则取下方摘要 `request=` 后的数字；**不要**传 flow= 后的 KSC 单号。`userid` 参数直接传事件负载中的用户 ID（外部调用必传）。以工具返回为准，禁止臆造。\n2) `ai_summary` 的 Markdown 格式**严格按技能** `references/output-contract.md`（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。\n3) **立刻**输出结论卡。`suggested_comment` 1～2 句；`reasons[]` 0～2 条对象 `{title,result,note}`（仅 warn|fail）；**禁止**顶层 `checks[]`。\n三态枚举（严格取值）：可批 → decision=pass、suggested_action=approve、risk=green；需核对 → decision=challenge、suggested_action=return、risk=yellow；违规 → decision=reject_suggest、suggested_action=reject|return、risk=red。\n必填：decision、suggested_action、risk、headline、ai_summary、suggested_comment、reasons、source（request_id=E10 流程数字 ID、flow_id=flow= 后的 KSC 单号、workflow_id）。\n类型：{type}\n外部单号：{external_id}\n摘要：{summary}\n节点要求：{detail}\n事件负载：{raw_preview}\n'
FROM DUAL
ON DUPLICATE KEY UPDATE `prompt_template` = VALUES(`prompt_template`), `target_agent_id` = VALUES(`target_agent_id`);
