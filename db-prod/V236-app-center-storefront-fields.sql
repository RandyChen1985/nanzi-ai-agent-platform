-- =====================================================================
-- 应用中心商店分发字段：打开方式 / 可见范围 / SSO / 版本号（MySQL）
-- 依据：docs/superpowers/specs/2026-11-23-app-center-proto-alignment.md B1/B2
-- 创建时间：2026-11-23
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- 幂等：MySQL 8.0 没有 ADD COLUMN IF NOT EXISTS；apply_sql.py 按语句粒度忽略 1060。
-- =====================================================================

SET NAMES utf8mb4;

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `open_mode` VARCHAR(16) NOT NULL DEFAULT 'route'
    COMMENT '打开方式：route/tab/iframe';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `visibility_mode` VARCHAR(16) NOT NULL DEFAULT 'all'
    COMMENT '可见范围：all/dept/role';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `visibility_scope` VARCHAR(256) NULL
    COMMENT '可见范围明细（部门或角色）';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `sso_enabled` TINYINT(1) NOT NULL DEFAULT 1
    COMMENT '外链是否声明 SSO 免登';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `version_label` VARCHAR(32) NULL
    COMMENT '展示用版本号，如 v1.0.0';
