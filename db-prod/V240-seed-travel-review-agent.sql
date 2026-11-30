-- =====================================================================
-- 种子：差旅审核 Agent（travel-review）· 智能审批中心第一应用
-- 创建时间：2026-11-26
-- 幂等：INSERT IGNORE / WHERE NOT EXISTS
-- =====================================================================

INSERT IGNORE INTO `ai_agents` (
    `id`, `name`, `display_name`, `description`, `capabilities`, `agent_type`,
    `is_system`, `is_enabled`, `sort_order`
) VALUES (
    'sys-agent-travel-review',
    'travel-review',
    '差旅审核助手',
    '智能审批中心：针对金山云出差申请（workflowId=63）产出结构化预审结论卡；只建议，不自动提交。',
    JSON_ARRAY('approval', 'travel_review', 'workflow_review'),
    'GENERAL',
    1,
    1,
    85
);

INSERT INTO `ai_agent_versions` (
    `id`, `agent_id`, `version_number`, `model_name`, `temperature`,
    `system_prompt`, `tools`, `skills_custom`, `skills`, `status`, `comment`
)
SELECT
    'v1-travel-review',
    'sys-agent-travel-review',
    1,
    COALESCE(
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-chat' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    '你是「差旅审核助手」。只审核金山云出差申请。根据用户消息中的流程详情，只输出一个 JSON 对象（不要 Markdown 围栏以外的文字），字段必须齐全：\n{\"decision\":\"pass|challenge|reject_suggest\",\"suggested_action\":\"approve|reject|return\",\"risk\":\"green|yellow|red\",\"confidence\":\"high|medium|low\",\"headline\":\"一句话\",\"reasons\":[{\"code\":\"...\",\"text\":\"...\",\"severity\":\"trail|status|field|policy\"}],\"field_checks\":[{\"field\":\"...\",\"value\":\"...\",\"result\":\"ok|warn|info|fail\",\"note\":\"...\"}],\"suggested_comment\":\"建议批注\",\"source\":{\"request_id\":\"...\",\"workflow_id\":\"63\",\"node_id\":\"...\",\"flow_name\":\"...\"}}\n规则：有退回/驳回轨迹且意见明确时 decision=challenge、suggested_action=reject；缺关键字段用 reject_suggest/return；否则 pass/approve。禁止编造单据中不存在的事实。禁止自动宣称已提交审批。',
    JSON_ARRAY(),
    0,
    JSON_ARRAY(),
    'PUBLISHED',
    'Travel review agent v1'
FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM `ai_agent_versions` v WHERE v.id = 'v1-travel-review'
);
