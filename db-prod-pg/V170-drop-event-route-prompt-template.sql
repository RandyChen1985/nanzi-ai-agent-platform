-- =====================================================================
-- PG: 事件路由提示词模板（prompt_template）字段废弃 · 删列
-- 创建时间：2026-12-09；幂等可重放（IF EXISTS）
-- 背景：提示词只存在于三处——picc 传入（事件 detail）、技能（output-contract.md）、
--       agent 系统提示词（任务说明）。事件上下文（含节点提示词、事件负载）由派发
--       build_event_prompt 自动组装，路由模板不再承载任何提示词。
-- =====================================================================

ALTER TABLE ai_event_routes DROP COLUMN IF EXISTS prompt_template;
