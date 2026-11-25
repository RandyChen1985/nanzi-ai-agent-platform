-- =====================================================================
-- 应用开放安全：能力包 / App 凭证哈希 / IP 白名单（MySQL）
-- 依据：docs/superpowers/specs/2026-11-24-app-open-api-security-design.md
-- 创建时间：2026-11-24
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- 幂等：MySQL 8.0 没有 ADD COLUMN IF NOT EXISTS；apply_sql.py 按语句粒度忽略 1060。
-- 复用已有 api_key_enabled、runtime_enabled，本脚本不改这两列。
-- =====================================================================

SET NAMES utf8mb4;

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `open_capability_packs_json` TEXT NULL
    COMMENT '已开通能力包 code 列表（JSON 数组，默认 []）';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `app_secret_hash` VARCHAR(128) NULL
    COMMENT 'App 凭证哈希；明文不入库';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `app_secret_prefix` VARCHAR(16) NULL
    COMMENT 'App 凭证展示前缀';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `app_ip_allowlist_json` TEXT NULL
    COMMENT '机器调用 IP/CIDR 白名单（JSON 数组，空名单拒绝）';
