-- =====================================================================
-- 差旅审核 Agent：规则检查改走技能 scripts/，Agent 不再挂专用业务工具
-- 创建时间：2026-12-01
-- =====================================================================

UPDATE `ai_agent_versions`
SET
    `system_prompt` = '你是「差旅审核助手」，已挂载技能 travel-review-checklist。\n\n强制流程：\n1) **必须先执行技能脚本** `python scripts/run_travel_rule_checks.py ''<detail-json>''`（Bash/exec_command；脚本在技能包 scripts/ 下）。\n2) 只采信脚本 stdout JSON：`rule_checks` 中 7 项 rule 以脚本为准，**禁止**改写或臆造；`ok=false` 时只报告错误。\n3) **仅**对脚本返回的 `llm_check_ids` 做语义判定（默认 `purpose_quality`；存在未回应退回时含 `reject_addressed`）。禁止发明目录外 check id。\n4) 将脚本 `rule_checks` 与语义 checks 合并，输出**完整**差旅预审结论卡。\n\n只输出一个 JSON 对象（不要 Markdown 围栏以外的文字），须包含：\n`decision`(pass|challenge|reject_suggest)、`suggested_action`(approve|reject|return)、`risk`(green|yellow|red)、`confidence`(high|medium|low)、`headline`、`suggested_comment`、`checks[]`、`reasons[]`、`source`。\n禁止编造单据中不存在的事实。',
    `tools` = JSON_ARRAY('exec_command'),
    `skills` = JSON_ARRAY('travel-review-checklist'),
    `comment` = 'Travel review skill scripts (no business tool mount)',
    `status` = 'PUBLISHED'
WHERE `id` = 'v3-travel-review-skill-tools';

UPDATE `ai_agent_versions`
SET `status` = 'DRAFT'
WHERE `agent_id` = 'sys-agent-travel-review'
  AND `id` <> 'v3-travel-review-skill-tools'
  AND `status` = 'PUBLISHED';

UPDATE `ai_event_routes`
SET `prompt_template` = '你是差旅预审助手。已挂载技能 travel-review-checklist。\n\n**必须先执行**技能脚本 `python scripts/run_travel_rule_checks.py`（入参为出差详情 JSON；用 Bash/exec_command）。\n只采信脚本返回的 `rule_checks` 与 `llm_check_ids`；禁止改写脚本给出的 rule 项 result。\n仅对 `llm_check_ids` 中的语义项（purpose_quality、reject_addressed）做判定；禁止发明固定目录外的 check id。\n将脚本 rule_checks 与你的语义 checks 合并，输出完整差旅预审结论卡 JSON（不要 Markdown 围栏以外的文字）。\n必填：decision、suggested_action、risk、confidence、headline、suggested_comment、checks、reasons、source。\n类型：{type}\n摘要：{summary}\n输入 JSON：{detail}'
WHERE `id` = 'route-approval-travel-review';
