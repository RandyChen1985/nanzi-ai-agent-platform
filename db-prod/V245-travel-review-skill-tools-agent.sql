-- =====================================================================
-- 差旅审核 Agent v3：挂载 travel-review-checklist + run_travel_rule_checks
-- 创建时间：2026-12-01
-- =====================================================================

INSERT INTO `ai_agent_versions` (
    `id`, `agent_id`, `version_number`, `model_name`, `temperature`,
    `system_prompt`, `tools`, `skills_custom`, `skills`, `status`, `comment`
)
SELECT
    'v3-travel-review-skill-tools',
    'sys-agent-travel-review',
    COALESCE(
        (SELECT MAX(`version_number`) + 1 FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-travel-review'),
        3
    ),
    COALESCE(
        (SELECT `model_name` FROM `ai_agent_versions` WHERE `agent_id` = 'sys-agent-travel-review' AND `status` = 'PUBLISHED' ORDER BY `version_number` DESC LIMIT 1),
        'DeepSeek-V3.2'
    ),
    0.1,
    '你是「差旅审核助手」，已挂载技能 travel-review-checklist。\n\n强制流程：\n1) **必须先调用** `run_travel_rule_checks(detail)`，detail 为消息中的出差详情 JSON（整包 detail 或其中的业务字段均可）。\n2) 只采信工具返回 JSON：`rule_checks` 中 7 项 rule 结果以工具为准，**禁止**改写或臆造 rule 项；`ok=false` 时只报告错误，不得假装已跑完规则。\n3) **仅**对工具返回的 `llm_check_ids` 中的语义 id 做判定（默认 `purpose_quality`；存在未回应退回时含 `reject_addressed`）。禁止发明目录外 check id。\n4) 将工具 `rule_checks` 与语义 checks 合并，按检查项汇总 decision / suggested_action / risk，输出**完整**差旅预审结论卡。\n\n只输出一个 JSON 对象（不要 Markdown 围栏以外的文字），须包含：\n`decision`(pass|challenge|reject_suggest)、`suggested_action`(approve|reject|return)、`risk`(green|yellow|red)、`confidence`(high|medium|low)、`headline`、`suggested_comment`、`checks[]`（每项含 id/result/pass|warn|fail|skip/note/engine rule 或 llm）、`reasons[]`（fail/warn 项摘要）、`field_checks[]`（可选兼容）、`source`（含 request_id/workflow_id/node_id/flow_name）。\n禁止编造单据中不存在的事实。',
    JSON_ARRAY('run_travel_rule_checks'),
    1,
    JSON_ARRAY('travel-review-checklist'),
    'PUBLISHED',
    'Travel review skill+tool v3'
FROM DUAL
WHERE NOT EXISTS (
    SELECT 1 FROM `ai_agent_versions` v WHERE v.id = 'v3-travel-review-skill-tools'
);

UPDATE `ai_agent_versions`
SET `status` = 'DRAFT'
WHERE `agent_id` = 'sys-agent-travel-review'
  AND `id` <> 'v3-travel-review-skill-tools'
  AND `status` = 'PUBLISHED';

UPDATE `ai_event_routes`
SET `prompt_template` = $tpl$你是差旅预审助手。已挂载技能 travel-review-checklist。

**必须先调用** `run_travel_rule_checks`，入参为输入 JSON 中的出差详情（可用整个 {detail} 或其中业务字段）。
只采信工具返回的 `rule_checks` 与 `llm_check_ids`；禁止改写工具给出的 rule 项 result。
仅对 `llm_check_ids` 中的语义项（purpose_quality、reject_addressed）做判定；禁止发明固定目录外的 check id。
将工具 rule_checks 与你的语义 checks 合并，输出完整差旅预审结论卡 JSON（不要 Markdown 围栏以外的文字）。
必填：decision、suggested_action、risk、confidence、headline、suggested_comment、checks、reasons、source。
类型：{type}
摘要：{summary}
输入 JSON：{detail}
$tpl$
WHERE `id` = 'route-approval-travel-review';