-- =====================================================================
-- 插件开放权限清单可编辑：ai_plugin_settings.open_permissions_json
-- NULL = 使用代码注册表默认；非 NULL = 用户定制列表（可为空数组）
-- 创建时间：2026-12-10
-- =====================================================================

ALTER TABLE ai_plugin_settings
  ADD COLUMN IF NOT EXISTS open_permissions_json JSON NULL;
