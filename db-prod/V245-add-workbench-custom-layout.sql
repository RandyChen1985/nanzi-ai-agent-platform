-- =============================================================================
-- V245: 个人工作台自定义布局表（MySQL）
--
-- 背景（prototypes/2026-12-26-workbench-customizable.html）：
--   `/dashboard/workbench` 重构为方案 A（12 栏自由网格自定义工作台），
--   支持用户维护多个自定义视图、拖拽排布卡片、添加固化报表指标卡、
--   嵌入平台文件/目录分享网页与外部看板、快捷入口与个人便签。
--
-- 设计：
--   * 每用户一行，按 user_id 建唯一索引；未自定义过的老用户无记录，接口返回默认布局。
--   * 存主库而非 Redis，避免缓存清空丢失用户的看板配置、便签和自定义视图。
--   * 不建物理外键，保持与平台近期迁移脚本一致；schema_version 预留未来结构升级。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `portal_workbench_layouts` (
  `id`             BIGINT       NOT NULL AUTO_INCREMENT,
  `user_id`        BIGINT       NOT NULL COMMENT '所属用户 ID（ai_agent_users.id）',
  `active_view_id` VARCHAR(64)  NOT NULL DEFAULT 'default' COMMENT '当前激活的工作台视图 ID',
  `layout_json`    JSON         NOT NULL COMMENT '多视图与卡片布局定义（views[]）',
  `schema_version` INT          NOT NULL DEFAULT 1 COMMENT '布局 JSON 结构版本号',
  `created_at`     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_portal_workbench_layouts_user` (`user_id`),
  KEY `idx_portal_workbench_layouts_updated` (`updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人工作台自定义布局配置';
