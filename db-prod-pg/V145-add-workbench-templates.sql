-- =============================================================================
-- V145: 个人工作台「我的模板」表（PostgreSQL）
--
-- 与 MySQL V247 一一对应：表名、列名、索引名、语义逐项一致。
-- 背景与设计说明见 db-prod/V247-add-workbench-templates.sql 头部注释。
-- =============================================================================

CREATE TABLE IF NOT EXISTS portal_workbench_templates (
  id             BIGSERIAL    PRIMARY KEY,
  user_id        BIGINT       NOT NULL,
  name           VARCHAR(32)  NOT NULL,
  template_json  JSONB        NOT NULL,
  schema_version INTEGER      NOT NULL DEFAULT 1,
  created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_portal_workbench_templates_user_name
  ON portal_workbench_templates (user_id, name);

CREATE INDEX IF NOT EXISTS idx_portal_workbench_templates_user_updated
  ON portal_workbench_templates (user_id, updated_at);

COMMENT ON TABLE  portal_workbench_templates IS '个人工作台「我的模板」';
COMMENT ON COLUMN portal_workbench_templates.user_id        IS '所属用户 ID（ai_agent_users.id）';
COMMENT ON COLUMN portal_workbench_templates.name           IS '模板名称（同一用户内唯一，大小写敏感）';
COMMENT ON COLUMN portal_workbench_templates.template_json  IS '模板组件定义（widgets[]）';
COMMENT ON COLUMN portal_workbench_templates.schema_version IS '模板 JSON 结构版本号';
