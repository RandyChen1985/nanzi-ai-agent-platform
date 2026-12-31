-- =============================================================================
-- V250: 工作台视图分享（MySQL）
--
-- 背景：让用户把工作台视图分享给指定人、部门或角色。接收人确认后保存为
-- 自己工作台下的独立视图；分享的是视图布局与组件配置，不包含数据。
--
-- 设计：
--   * portal_workbench_view_shares：一次分享动作 + 一份不可变视图快照 + 原始目标。
--   * portal_workbench_view_share_recipients：按启用账号解析、去重后的逐人状态。
--   * 不建物理外键，沿用部门和近期工作台表的惯例；用户删除由 management.delete_user
--     应用层清理。
--   * 接收人表按 share_id + target_user_id 唯一，防止同一批次重复插入同一接收人。
--
-- 幂等：IF NOT EXISTS，可重复执行。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `portal_workbench_view_shares` (
  `id`              VARCHAR(36)  NOT NULL COMMENT '分享批次 ID（UUID）',
  `source_user_id`  BIGINT       NOT NULL COMMENT '分享人用户 ID（ai_agent_users.id）',
  `source_view_id`  VARCHAR(64)  NOT NULL COMMENT '分享时来源工作台视图 ID',
  `name`            VARCHAR(32)  NOT NULL COMMENT '分享时的视图名称快照',
  `snapshot_json`   JSON         NOT NULL COMMENT '不可变视图快照（id/name/preset/widgets）',
  `message`         VARCHAR(120) NULL COMMENT '附言，最多 120 字',
  `targets_json`    JSON         NOT NULL COMMENT '原始分享目标摘要（user/department/role）',
  `created_at`      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_wb_view_share_source` (`source_user_id`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工作台视图分享批次';

CREATE TABLE IF NOT EXISTS `portal_workbench_view_share_recipients` (
  `id`               VARCHAR(36) NOT NULL COMMENT '接收人记录 ID（UUID）',
  `share_id`         VARCHAR(36) NOT NULL COMMENT '所属分享批次 ID',
  `target_user_id`   BIGINT      NOT NULL COMMENT '接收人用户 ID',
  `status`           VARCHAR(16) NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING 待保存、ACCEPTED 已保存',
  `accepted_view_id` VARCHAR(64) NULL COMMENT '接收人侧保存出的工作台视图 ID',
  `created_at`       DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `responded_at`     DATETIME    NULL COMMENT '接受并保存时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_portal_workbench_view_share_recipient` (`share_id`, `target_user_id`),
  KEY `idx_wb_view_share_recipients_share` (`share_id`, `status`),
  KEY `idx_wb_view_share_recipients_target` (`target_user_id`, `status`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='工作台视图分享逐接收人状态';
