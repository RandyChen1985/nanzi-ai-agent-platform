-- db-prod/V243-event-ip-policy-and-outcome-query-logs.sql
ALTER TABLE `ai_event_sources`
  ADD COLUMN `ip_policy_json` JSON NULL
  COMMENT '有序 IP 策略 [{pattern,action}]；空/NULL=未配置拒绝'
  AFTER `owner_user_id`;

UPDATE `ai_event_sources`
SET `ip_policy_json` = JSON_ARRAY(JSON_OBJECT('pattern', '0.0.0.0', 'action', 'allow'))
WHERE `ip_policy_json` IS NULL;

CREATE TABLE IF NOT EXISTS `ai_event_outcome_query_logs` (
  `id` CHAR(36) NOT NULL,
  `event_id` VARCHAR(36) NULL,
  `source_key` VARCHAR(64) NULL,
  `http_status` INT NOT NULL,
  `deny_reason` VARCHAR(32) NULL,
  `matched_rule` VARCHAR(128) NULL,
  `event_status` VARCHAR(32) NULL,
  `client_ip` VARCHAR(64) NULL,
  `user_agent` VARCHAR(512) NULL,
  `created_at` DATETIME NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_outcome_query_event_created` (`event_id`, `created_at`),
  KEY `idx_outcome_query_source_created` (`source_key`, `created_at`),
  KEY `idx_outcome_query_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;