-- =============================================================================
-- V137: 模型 API Key 支持从凭据中心选择（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V239-add-ai-model-api-key-credential.sql 一一对应：
--   ai_models 新增可空列 api_key_credential_id（系统共享凭据引用 id，与 api_key 二选一）。
--   不声明外键：凭据删除后保留引用，模型由管理员重新选择。
-- 幂等：普通 DDL，使用 PostgreSQL 原生的 IF NOT EXISTS（ADD COLUMN / CREATE INDEX），
-- 可直接重复执行，不需要任何动态 SQL。
-- =============================================================================

ALTER TABLE "ai_models"
    ADD COLUMN IF NOT EXISTS "api_key_credential_id" VARCHAR(36) NULL;

COMMENT ON COLUMN "ai_models"."api_key_credential_id"
    IS '引用的系统共享凭据 id（与 api_key 二选一）';

CREATE INDEX IF NOT EXISTS "idx_ai_models_api_key_credential_id"
    ON "ai_models" ("api_key_credential_id");
