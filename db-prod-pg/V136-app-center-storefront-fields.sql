-- =====================================================================
-- 应用中心商店分发字段：打开方式 / 可见范围 / SSO / 版本号（PostgreSQL）
-- 依据：docs/superpowers/specs/2026-11-23-app-center-proto-alignment.md B1/B2
-- 创建时间：2026-11-23
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- 幂等：ADD COLUMN IF NOT EXISTS。
-- =====================================================================

ALTER TABLE "ai_app_catalog"
    ADD COLUMN IF NOT EXISTS "open_mode" VARCHAR(16) NOT NULL DEFAULT 'route',
    ADD COLUMN IF NOT EXISTS "visibility_mode" VARCHAR(16) NOT NULL DEFAULT 'all',
    ADD COLUMN IF NOT EXISTS "visibility_scope" VARCHAR(256) NULL,
    ADD COLUMN IF NOT EXISTS "sso_enabled" BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS "version_label" VARCHAR(32) NULL;

COMMENT ON COLUMN "ai_app_catalog"."open_mode"
    IS '打开方式：route/tab/iframe';
COMMENT ON COLUMN "ai_app_catalog"."visibility_mode"
    IS '可见范围：all/dept/role';
COMMENT ON COLUMN "ai_app_catalog"."visibility_scope"
    IS '可见范围明细（部门或角色）';
COMMENT ON COLUMN "ai_app_catalog"."sso_enabled"
    IS '外链是否声明 SSO 免登';
COMMENT ON COLUMN "ai_app_catalog"."version_label"
    IS '展示用版本号，如 v1.0.0';
