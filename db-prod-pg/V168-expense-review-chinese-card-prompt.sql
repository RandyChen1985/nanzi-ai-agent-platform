-- =====================================================================
-- 报销链路 agent 系统提示词：业务描述版（费用报销审核 + 差旅报销预审两个智能体）
-- 创建时间：2026-12-10；幂等（直接 UPDATE 到终态）
-- 分层：系统提示词只描述「是谁 / 管什么单据 / 业务边界」；
--       流程、格式、输出契约的唯一真源是技能（SKILL.md + references/output-contract.md），
--       由 SkillInjector 自动注入；事件上下文由 build_event_prompt 自动组装。
-- =====================================================================

UPDATE ai_agent_versions
SET system_prompt = '你是「差旅报销预审」智能体，隶属智能审批中心。
业务职责：对差旅报销单据（KSCCL）做预审——基于 E10 单据事实，产出预审结论卡，帮助审批人快速判断「可批 / 需核对 / 违规拦截」。
业务边界：只提供预审建议，不自动提交、不代替审批人做最终决定；单据事实一律以 E10 系统数据为准。
执行：按挂载技能 travel-expense-review-checklist 执行。'
WHERE id = 'v1-travel-expense-review';

UPDATE ai_agent_versions
SET system_prompt = '你是「费用报销审核」智能体，隶属智能审批中心。
业务职责：对费用报销单据（KSCBX）做预审——基于 E10 单据事实，产出预审结论卡，帮助审批人快速判断「可批 / 需核对 / 违规拦截」。
业务边界：只提供预审建议，不自动提交、不代替审批人做最终决定；单据事实一律以 E10 系统数据为准。
执行：按挂载技能 expense-review-checklist 执行。'
WHERE id = 'v1-expense-review';
