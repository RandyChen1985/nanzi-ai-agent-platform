-- =============================================================================
-- V141: 模型记录新增自定义请求头（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V243-add-model-custom-headers.sql 一一对应。
-- 存量模型保持 NULL；固定值整体以 Fernet 密文保存，凭据行只保存引用 id。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + 可重复设置的 COMMENT ON COLUMN。
-- =============================================================================

ALTER TABLE "ai_models"
    ADD COLUMN IF NOT EXISTS "custom_headers" TEXT;

COMMENT ON COLUMN "ai_models"."custom_headers"
    IS '加密后的模型自定义请求头 JSON 数组（固定值 / 上下文表达式 / 凭据引用）';
