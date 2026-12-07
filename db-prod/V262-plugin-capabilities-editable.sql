-- =====================================================================
-- 插件能力清单可编辑：ai_plugin_settings.capabilities_json
-- NULL = 使用代码注册表默认；非 NULL = 用户定制列表（可为空数组）
-- 创建时间：2026-12-07
-- =====================================================================

SET NAMES utf8mb4;

ALTER TABLE ai_plugin_settings
  ADD COLUMN capabilities_json JSON NULL COMMENT '可编辑能力清单；NULL 表示用注册表默认'
  AFTER last_probe_message;
