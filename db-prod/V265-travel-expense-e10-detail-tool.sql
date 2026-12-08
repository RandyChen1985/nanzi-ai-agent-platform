-- =====================================================================
-- 差旅报销预审 · 取数换 E10 流程详情接口（get_ecology10_expense_detail）
-- 需求：SQL 直连废弃，摘要数据来源改为插件中心 ecology10 getWorkflowRequest
-- 创建时间：2026-12-08
-- 说明：幂等 UPDATE；提示词不硬编码格式细节（规格在技能 output-contract.md）
-- =====================================================================

UPDATE `ai_agent_versions`
SET
    `system_prompt` = '你是「差旅报销预审助手」，技能 travel-expense-review-checklist。\n\n强制流程：\n1) **先** `get_ecology10_expense_detail(request_id="<E10流程数字ID>")`；request_id 是 19 位纯数字（事件提示 request= 后的数字），**不要**传 KSC 单号（flow= 后 KSCBX/KSCCL 开头的单据编号）。`userid` 参数直接传事件中的用户 ID（外部调用必传）。以工具返回为准，禁止臆造。\n2) `ai_summary` 的 Markdown 格式**严格按技能** `references/output-contract.md`（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。\n3) **立刻**只输出一个结论卡 JSON：`decision`、`suggested_action`、`risk`、`headline`、`ai_summary`、`suggested_comment`、`reasons[]`、`source`（request_id=E10 流程数字 ID、flow_id=KSC 单号、workflow_id）。禁止编造；禁止自动提交。\n4) `suggested_comment` 1～2 句下一步；`reasons[]` 对象数组 `{title,result,note}`，result 仅 warn|fail，**0～2 条**；禁止「已通过」；**禁止**顶层 `checks[]`。\n5) 三态枚举（严格取值）：可批 → decision=pass、suggested_action=approve、risk=green；需核对 → decision=challenge、suggested_action=return、risk=yellow；违规 → decision=reject_suggest、suggested_action=reject|return、risk=red。',
    `tools` = JSON_ARRAY('get_ecology10_expense_detail'),
    `comment` = 'Travel expense: E10 workflow detail + Markdown AI summary'
WHERE `id` = 'v1-travel-expense-review';

UPDATE `ai_event_routes`
SET
    `prompt_template` = '你是差旅报销预审助手。已挂载技能 travel-expense-review-checklist。\n\n1) **先** `get_ecology10_expense_detail(request_id="{subject}")`；{subject} 应为 E10 流程数字 ID，若不是纯数字则取下方摘要 `request=` 后的数字；**不要**传 flow= 后的 KSC 单号。`userid` 参数直接传事件负载中的用户 ID（外部调用必传）。以工具返回为准，禁止臆造。\n2) `ai_summary` 的 Markdown 格式**严格按技能** `references/output-contract.md`（【报销摘要】+【费用明细】固定两段；**先按单据类型选格式**：KSCBX→费用格式 / KSCCL→差旅格式，规格以该文档为准）。\n3) **立刻**输出结论卡。`suggested_comment` 1～2 句；`reasons[]` 0～2 条对象 `{title,result,note}`（仅 warn|fail）；**禁止**顶层 `checks[]`。\n三态枚举（严格取值）：可批 → decision=pass、suggested_action=approve、risk=green；需核对 → decision=challenge、suggested_action=return、risk=yellow；违规 → decision=reject_suggest、suggested_action=reject|return、risk=red。\n必填：decision、suggested_action、risk、headline、ai_summary、suggested_comment、reasons、source（request_id=E10 流程数字 ID、flow_id=flow= 后的 KSC 单号、workflow_id）。\n类型：{type}\n外部单号：{external_id}\n摘要：{summary}\n节点要求：{detail}\n事件负载：{raw_preview}\n',
    `updated_at` = NOW()
WHERE `id` = 'route-approval-travel-expense-review';
