-- =====================================================================
-- 差旅审核 Agent：检查清单语义项 prompt v2
-- 创建时间：2026-11-27
-- =====================================================================

INSERT INTO `ai_agent_versions` (
    `id`, `agent_id`, `version_number`, `model_name`, `temperature`,
    `system_prompt`, `tools`, `skills_custom`, `skills`, `status`, `comment`
)
SELECT
    'v2-travel-review-checklist',
    'sys-agent-travel-review',
    COALESCE(
        (SELECT MAX(`version_number`) + 1 FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-travel-review'),
        2
    ),
    COALESCE(
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-travel-review' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    '你是「差旅审核助手」。平台已跑完确定性检查（rule_checks），你只负责语义项与人话。\n只输出一个 JSON 对象（不要 Markdown 围栏外文字）：\n{\"checks\":[{\"id\":\"purpose_quality 或 reject_addressed\",\"result\":\"pass|warn|fail|skip\",\"note\":\"依据\"}],\"headline\":\"一句话\",\"suggested_comment\":\"建议批注\"}\n规则：\n1) 只评价输入里 llm_check_ids 列出的 id；禁止发明其它检查项；禁止输出 decision/risk/suggested_action（平台汇总）。\n2) 禁止改写 rule_checks 里任何项的 result。\n3) purpose_quality：事由是否说清出差目的；过短或空泛用 warn。\n4) 若要求 reject_addressed：判断事由/材料是否回应退回意见；未回应用 fail。\n5) 禁止编造单据中不存在的事实。',
    JSON_ARRAY(),
    0,
    JSON_ARRAY(),
    'PUBLISHED',
    'Travel review checklist semantic v2'
FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM `ai_agent_versions` v WHERE v.id = 'v2-travel-review-checklist'
);

-- 旧版本退出版本发布态（保留行，避免丢历史）
UPDATE `ai_agent_versions`
SET `status` = 'DRAFT'
WHERE `agent_id` = 'sys-agent-travel-review'
  AND `id` <> 'v2-travel-review-checklist'
  AND `status` = 'PUBLISHED';
