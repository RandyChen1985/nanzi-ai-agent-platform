-- =====================================================================
-- 插件开放权限清单可编辑：ai_plugin_settings.open_permissions_json
-- NULL = 使用代码注册表默认；非 NULL = 用户定制列表（可为空数组）
-- 创建时间：2026-12-10
-- =====================================================================

SET NAMES utf8mb4;

ALTER TABLE ai_plugin_settings
  ADD COLUMN open_permissions_json JSON NULL COMMENT '可编辑开放权限清单；NULL 表示用注册表默认'
  AFTER capabilities_json;
