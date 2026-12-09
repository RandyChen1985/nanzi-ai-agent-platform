-- =====================================================================
-- 报销链路两个智能体：skills_custom 置 true，让技能白名单生效
-- 创建时间：2026-12-09；幂等
-- 背景：版本配置了技能白名单（skills=[各自技能]）但 skills_custom=false，
--       白名单被忽略、实际全量挂载平台技能（含互相干扰的两个报销技能契约）。
--       白名单是硬边界，必须 skills_custom=true 才生效（skill_resolver）。
--       同步修正 travel_expense_events.py 创建版本时的 skills_custom。
-- =====================================================================

UPDATE `ai_agent_versions`
SET `skills_custom` = 1
WHERE `id` IN ('v1-expense-review', 'v1-travel-expense-review')
  AND `skills_custom` = 0;
