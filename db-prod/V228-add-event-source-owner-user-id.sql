-- V224: ai_event_sources 增加 owner_user_id（派发智能体时的执行身份）（MySQL）
--
-- 与 PostgreSQL 侧 db-prod-pg/V124-add-event-source-owner-user-id.sql 同一结构、同一语义。
-- Worker 拉起 Agent 时优先用此用户（对齐定时任务按 owner 执行）；未设置时回退
-- 环境变量 EVENT_DISPATCH_USER_ID。

SET @db := DATABASE();

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_event_sources'
      AND COLUMN_NAME = 'owner_user_id'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_event_sources` ADD COLUMN `owner_user_id` BIGINT NULL COMMENT ''事件来源所有者；异步派发 Agent 时作为会话用户身份''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @idx := (
    SELECT COUNT(*)
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_event_sources'
      AND INDEX_NAME = 'idx_event_sources_owner_user'
);
SET @sql := IF(
    @idx = 0,
    'ALTER TABLE `ai_event_sources` ADD INDEX `idx_event_sources_owner_user` (`owner_user_id`)',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
