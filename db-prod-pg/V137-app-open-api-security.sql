-- =====================================================================
-- 应用开放安全：能力包 / App 凭证哈希 / IP 白名单（PostgreSQL）
-- 依据：docs/superpowers/specs/2026-11-24-app-open-api-security-design.md
-- 创建时间：2026-11-24
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- 幂等：ADD COLUMN IF NOT EXISTS。
-- 复用已有 api_key_enabled、runtime_enabled，本脚本不改这两列。
-- =====================================================================

ALTER TABLE "ai_app_catalog"
    ADD COLUMN IF NOT EXISTS "open_capability_packs_json" JSONB NULL,
    ADD COLUMN IF NOT EXISTS "app_secret_hash" VARCHAR(128) NULL,
    ADD COLUMN IF NOT EXISTS "app_secret_prefix" VARCHAR(16) NULL,
    ADD COLUMN IF NOT EXISTS "app_ip_allowlist_json" JSONB NULL;

COMMENT ON COLUMN "ai_app_catalog"."open_capability_packs_json"
    IS '已开通能力包 code 列表（JSON 数组，默认 []）';
COMMENT ON COLUMN "ai_app_catalog"."app_secret_hash"
    IS 'App 凭证哈希；明文不入库';
COMMENT ON COLUMN "ai_app_catalog"."app_secret_prefix"
    IS 'App 凭证展示前缀';
COMMENT ON COLUMN "ai_app_catalog"."app_ip_allowlist_json"
    IS '机器调用 IP/CIDR 白名单（JSON 数组，空名单拒绝）';
