-- =====================================================================
-- 插件配置：默认 E10 操作人 userid（供 picc 集成访问门使用）
-- 需求：docs/superpowers/specs/2026-12-07-ecology10-picc-access-design.md
-- 创建时间：2026-12-07
-- =====================================================================

ALTER TABLE ai_plugin_settings
  ADD COLUMN IF NOT EXISTS default_userid VARCHAR(128) NULL;
