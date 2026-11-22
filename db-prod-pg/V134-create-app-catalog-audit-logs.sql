-- =====================================================================
-- 应用中心 catalog 变更审计（PostgreSQL）
-- 变更原因：飞书式治理——上架/启停/绑定须长期可查。
-- 依据：docs/release/app-center-publish-security.md
-- 创建时间：2026-11-20
-- =====================================================================

CREATE TABLE IF NOT EXISTS "ai_app_catalog_audit_logs" (
    "id" BIGSERIAL PRIMARY KEY,
    "app_id" VARCHAR(64) NOT NULL,
    "action" VARCHAR(64) NOT NULL,
    "user_id" BIGINT NULL,
    "user_name" VARCHAR(64) NULL,
    "status_code" INTEGER NOT NULL DEFAULT 200,
    "detail" JSONB NULL,
    "client_ip" VARCHAR(50) NULL,
    "error_message" TEXT NULL,
    "created_at" TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS "idx_acal_app_created"
    ON "ai_app_catalog_audit_logs" ("app_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_acal_action_created"
    ON "ai_app_catalog_audit_logs" ("action", "created_at");
CREATE INDEX IF NOT EXISTS "idx_acal_created"
    ON "ai_app_catalog_audit_logs" ("created_at");

COMMENT ON TABLE "ai_app_catalog_audit_logs" IS '应用中心目录/运行/绑定变更审计';
COMMENT ON COLUMN "ai_app_catalog_audit_logs"."action" IS 'listing|runtime|binding 等';
