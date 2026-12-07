-- =====================================================================
-- 插件能力清单可编辑：ai_plugin_settings.capabilities_json
-- NULL = 使用代码注册表默认；非 NULL = 用户定制列表（可为空数组）
-- 创建时间：2026-12-07
-- =====================================================================

ALTER TABLE ai_plugin_settings
  ADD COLUMN IF NOT EXISTS capabilities_json JSON NULL;
