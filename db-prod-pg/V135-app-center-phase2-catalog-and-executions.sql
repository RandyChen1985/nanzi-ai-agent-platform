-- =====================================================================
-- 应用中心 Phase 2：catalog 能力声明 + 执行记录（PostgreSQL）
-- 依据：docs/superpowers/specs/2026-11-22-app-center-detailed-design.md §9.2 §9.3
-- 创建时间：2026-11-22
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- 幂等：ADD COLUMN IF NOT EXISTS + CREATE TABLE IF NOT EXISTS + CREATE INDEX IF NOT EXISTS。
-- =====================================================================

ALTER TABLE "ai_app_catalog"
    ADD COLUMN IF NOT EXISTS "app_type" VARCHAR(32) NOT NULL DEFAULT 'internal',
    ADD COLUMN IF NOT EXISTS "external_url" VARCHAR(512) NULL,
    ADD COLUMN IF NOT EXISTS "bound_event_topics" TEXT NULL,
    ADD COLUMN IF NOT EXISTS "api_key_enabled" BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS "invoke_timeout_seconds" INTEGER NOT NULL DEFAULT 25;

COMMENT ON COLUMN "ai_app_catalog"."app_type"
    IS 'internal/external/native/api_only/event_only';
COMMENT ON COLUMN "ai_app_catalog"."external_url"
    IS '外链型 App 的入口 URL';
COMMENT ON COLUMN "ai_app_catalog"."bound_event_topics"
    IS '订阅的事件主题 JSON 数组';
COMMENT ON COLUMN "ai_app_catalog"."api_key_enabled"
    IS '是否允许 API Key 接入';
COMMENT ON COLUMN "ai_app_catalog"."invoke_timeout_seconds"
    IS '通道②调用超时秒数';

CREATE TABLE IF NOT EXISTS "ai_app_executions" (
    "id" BIGSERIAL PRIMARY KEY,
    "execution_id" VARCHAR(128) NOT NULL,
    "app_id" VARCHAR(64) NOT NULL,
    "agent_id" VARCHAR(64) NULL,
    "user_id" BIGINT NULL,
    "status" VARCHAR(32) NOT NULL DEFAULT 'pending',
    "prompt_hash" VARCHAR(64) NULL,
    "created_at" TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "finished_at" TIMESTAMP NULL,
    CONSTRAINT "uk_ai_app_executions_execution_id" UNIQUE ("execution_id")
);

CREATE INDEX IF NOT EXISTS "idx_exec_app_user"
    ON "ai_app_executions" ("app_id", "user_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_exec_status"
    ON "ai_app_executions" ("status", "created_at");

COMMENT ON TABLE "ai_app_executions" IS '应用中心通道②执行记录';