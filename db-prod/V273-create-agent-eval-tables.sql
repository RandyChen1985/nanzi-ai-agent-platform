-- V273: 补建智能体评测表（MySQL）
--
-- 与 PostgreSQL 侧 db-prod-pg/V173-create-agent-eval-tables.sql 一一对应。
-- 背景：upstream conftest 的测试清理清单引用 ai_agent_eval_sets /
-- ai_agent_eval_runs 但迁移未跟上，缺表导致测试清理抛错连锁失败。
--
-- 幂等：CREATE TABLE IF NOT EXISTS，可重复执行。

CREATE TABLE IF NOT EXISTS `ai_agent_eval_sets` (
    `id` CHAR(36) NOT NULL PRIMARY KEY,
    `agent_id` VARCHAR(64) NOT NULL,
    `name` VARCHAR(255) NOT NULL DEFAULT '',
    `description` TEXT NULL,
    `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY `idx_ai_agent_eval_sets_agent` (`agent_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `ai_agent_eval_runs` (
    `id` CHAR(36) NOT NULL PRIMARY KEY,
    `agent_id` VARCHAR(64) NOT NULL,
    `eval_set_id` CHAR(36) NULL,
    `status` VARCHAR(32) NOT NULL DEFAULT 'pending',
    `summary` TEXT NULL,
    `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY `idx_ai_agent_eval_runs_agent` (`agent_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
