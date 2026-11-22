-- =====================================================================
-- 应用中心 Phase 2：catalog 能力声明 + 执行记录（MySQL）
-- 依据：docs/superpowers/specs/2026-11-22-app-center-detailed-design.md §9.2 §9.3
-- 创建时间：2026-11-22
-- 注意事项：本脚本仅由 Agent 生成，不得自动执行，请由用户手工导入更新到数据库。
-- 幂等：MySQL 8.0 没有 ADD COLUMN IF NOT EXISTS；apply_sql.py 按语句粒度忽略 1060。
--       CREATE TABLE IF NOT EXISTS 可重复执行。
-- =====================================================================

SET NAMES utf8mb4;

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `app_type` VARCHAR(32) NOT NULL DEFAULT 'internal'
    COMMENT 'internal/external/native/api_only/event_only';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `external_url` VARCHAR(512) NULL
    COMMENT '外链型 App 的入口 URL';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `bound_event_topics` TEXT NULL
    COMMENT '订阅的事件主题 JSON 数组';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `api_key_enabled` TINYINT(1) NOT NULL DEFAULT 0
    COMMENT '是否允许 API Key 接入';

ALTER TABLE `ai_app_catalog`
  ADD COLUMN `invoke_timeout_seconds` INT NOT NULL DEFAULT 25
    COMMENT '通道②调用超时秒数';

CREATE TABLE IF NOT EXISTS ai_app_executions (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    execution_id VARCHAR(128) NOT NULL,
    app_id VARCHAR(64) NOT NULL,
    agent_id VARCHAR(64) NULL,
    user_id BIGINT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    prompt_hash VARCHAR(64) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME NULL,
    UNIQUE KEY uk_exec_id (execution_id),
    KEY idx_exec_app_user (app_id, user_id, created_at),
    KEY idx_exec_status (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='应用中心通道②执行记录';