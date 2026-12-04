-- V255: ai_inbound_events 增加内部预审关联列（MySQL）
--
-- 与 PostgreSQL 侧 db-prod-pg/V155-internal-precheck-event-columns.sql 同一结构、同一语义。
-- 列均可空，旧事件留空；集成创建时写全并按 (producer_user_id, request_key) 幂等。

SET @db := DATABASE();

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'producer_user_id'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `producer_user_id` BIGINT NULL COMMENT ''集成 Key 解析出的用户''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'executor_user_id'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `executor_user_id` BIGINT NULL COMMENT ''校验后的任务主体''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'task_uuid'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `task_uuid` CHAR(36) NULL COMMENT ''picc 任务 UUID''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'request_key'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `request_key` CHAR(64) NULL COMMENT ''派发幂等键，64 位小写 hex''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'source_task_key'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `source_task_key` CHAR(64) NULL COMMENT ''源关系键''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'request_payload_hash'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `request_payload_hash` CHAR(64) NULL COMMENT ''规范业务参数 SHA-256''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND COLUMN_NAME = 'review_generation'
);
SET @sql := IF(
    @exists = 0,
    'ALTER TABLE `ai_inbound_events` ADD COLUMN `review_generation` INT NULL COMMENT ''预审轮次''',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @uk := (
    SELECT COUNT(*)
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = @db
      AND TABLE_NAME = 'ai_inbound_events'
      AND INDEX_NAME = 'uk_inbound_event_producer_request'
);
SET @sql := IF(
    @uk = 0,
    'ALTER TABLE `ai_inbound_events` ADD UNIQUE KEY `uk_inbound_event_producer_request` (`producer_user_id`, `request_key`)',
    'SELECT 1'
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;