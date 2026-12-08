-- =====================================================================
-- 报销预审结论卡提示词中文化（费用报销审核 + 差旅报销预审两个智能体）
-- 创建时间：2026-12-08；幂等（REPLACE 对已替换内容为 no-op）
-- 背景：结论卡输出契约改全中文（决策/建议动作/风险/一句话结论/AI总结/建议批注/风险点/溯源），
--       事件中心 output 原样透传，字段结构由技能（output-contract.md）决定。
--       历史迁移 V265/V266/V267 中的提示词种子不改（历史快照），由本迁移统一刷成中文契约。
-- =====================================================================

UPDATE `ai_agent_versions`
SET `system_prompt` = REPLACE(REPLACE(REPLACE(REPLACE(`system_prompt`,
  '2) ai_summary 的 Markdown 格式',
  '2) AI总结 的 Markdown 格式'),
  '3) **立刻**只输出一个结论卡 JSON：decision、suggested_action、risk、headline、ai_summary、suggested_comment、reasons[]、source（request_id=E10 流程数字 ID、flow_id=KSC 单号、workflow_id）。',
  '3) **立刻**只输出一个结论卡 JSON：决策、建议动作、风险、一句话结论、AI总结、建议批注、风险点[]、溯源（流程数字ID=E10 流程数字 ID、单据编号=KSC 单号、工作流ID）。'),
  '4) suggested_comment 1～2 句下一步；reasons[] 对象数组 {title,result,note}，result 仅 warn|fail，**0～2 条**；禁止「已通过」；**禁止**顶层 checks[]。',
  '4) 建议批注 1～2 句下一步；风险点[] 对象数组 {问题,结论,依据}，结论仅「不通过|存疑」，**0～2 条**；禁止「已通过」；**禁止**任何其它顶层字段。'),
  '5) 三态枚举（严格取值）：可批 → decision=pass、suggested_action=approve、risk=green；需核对 → decision=challenge、suggested_action=return、risk=yellow；违规 → decision=reject_suggest、suggested_action=reject|return、risk=red。',
  '5) 三态枚举（严格取值）：可批 → 决策=可批、建议动作=通过、风险=绿；需核对 → 决策=需核对、建议动作=退回、风险=黄；违规 → 决策=违规拦截、建议动作=驳回|退回、风险=红。')
WHERE `agent_id` IN ('sys-agent-expense-review', 'sys-agent-travel-expense-review')
  AND `status` = 'PUBLISHED';
