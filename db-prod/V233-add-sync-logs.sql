-- =============================================================================
-- V233: 同步日志表（LDAP 目录同步与第三方用户同步共用）
--
-- 背景：两处同步此前只在接口响应里返回「这一次」的结果，历史一律不落库。
-- 管理员看不到「上次什么时候跑的、跑成什么样、失败了谁」，
-- 参数页也只能给一句「账号策略在同步抽屉里配」的纯引导文案。
--
-- 设计：
--   * 一张表装两种来源，用 source 区分 —— 两个抽屉共用同一套日志 UI 与查询接口。
--   * trigger_type 记录「定时还是手动」，排查「定时是不是没跑」时最关键。
--   * detail_json 存失败明细与人名列表，只在点开时读，列表页不解析。
--   * 写入走旁路：写失败只告警，绝不影响同步本身（与登录日志同一思路）。
--   * 保留 90 天，挂在每天 03:10 的审计维护任务里清理。
--
-- 注意：`trigger` 是 MySQL 保留字，列名用 `trigger_type`。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `ai_agent_sync_logs` (
  `id`            BIGINT       NOT NULL AUTO_INCREMENT,
  `source`        VARCHAR(32)  NOT NULL COMMENT '来源: ldap / third_party',
  `trigger_type`  VARCHAR(16)  NOT NULL COMMENT '触发方式: schedule / manual',
  `mode`          VARCHAR(32)  NOT NULL COMMENT '模式: create / refresh / both',
  `created`       INT          NOT NULL DEFAULT 0 COMMENT '新建账号数',
  `updated`       INT          NOT NULL DEFAULT 0 COMMENT '更新账号数',
  `skipped_count` INT          NOT NULL DEFAULT 0 COMMENT '跳过人数',
  `failed_count`  INT          NOT NULL DEFAULT 0 COMMENT '失败人数',
  `duration_ms`   INT          NOT NULL DEFAULT 0 COMMENT '耗时(毫秒)',
  `operator`      VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '操作人；定时任务记节点名或 system',
  `error_summary` VARCHAR(500) NOT NULL DEFAULT '' COMMENT '整体失败时的摘要（如目录不可达）',
  `detail_json`   MEDIUMTEXT   NULL COMMENT '失败明细与跳过原因分组，点开时才读',
  `created_at`    DATETIME     NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_sync_logs_source_created` (`source`, `created_at`),
  KEY `idx_sync_logs_created` (`created_at`),
  KEY `idx_sync_logs_trigger` (`trigger_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户同步日志（LDAP / 第三方共用）';
