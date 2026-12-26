-- =============================================================================
-- V247: 个人工作台「我的模板」表（MySQL）
--
-- 背景：工作台视图调到满意后，希望存成自己的模板，之后新建视图可以直接复用。
--   「我的模板」与系统预设模板不同：它属于某个用户，保存的是当前视图的
--   widgets[]（组件类型、标题、宽度、高度与配置），不能修改其它用户的视图。
--
-- 设计：
--   * 每用户可保存多份模板；同用户内模板名唯一。
--   * template_json 只存 {widgets: [...]}，写入前走与布局相同的白名单清洗。
--   * 不建物理外键，与平台近期迁移脚本一致；schema_version 预留未来结构升级。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `portal_workbench_templates` (
  `id`             BIGINT       NOT NULL AUTO_INCREMENT,
  `user_id`        BIGINT       NOT NULL COMMENT '所属用户 ID（ai_agent_users.id）',
  `name`           VARCHAR(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT '模板名称（同一用户内唯一，大小写敏感）',
  `template_json`  JSON         NOT NULL COMMENT '模板组件定义（widgets[]）',
  `schema_version` INT          NOT NULL DEFAULT 1 COMMENT '模板 JSON 结构版本号',
  `created_at`     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at`     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_portal_workbench_templates_user_name` (`user_id`, `name`),
  KEY `idx_portal_workbench_templates_user_updated` (`user_id`, `updated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人工作台「我的模板」';
