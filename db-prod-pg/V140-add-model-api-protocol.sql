-- =============================================================================
-- V140: 模型记录新增接口协议（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V242-add-model-api-protocol.sql 一一对应。
-- 存量模型默认继续按 chat_completions 调用；新模型可选 responses。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + 可重复设置的 COMMENT ON COLUMN。
-- =============================================================================

ALTER TABLE "ai_models"
    ADD COLUMN IF NOT EXISTS "api_protocol" VARCHAR(32) NOT NULL DEFAULT 'chat_completions';

COMMENT ON COLUMN "ai_models"."api_protocol"
    IS 'LLM 接口协议：chat_completions（默认） / responses';
