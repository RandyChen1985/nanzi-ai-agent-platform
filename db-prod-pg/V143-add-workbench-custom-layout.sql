-- =============================================================================
-- V143: 个人工作台自定义布局表（PostgreSQL）
--
-- 与 MySQL V245 一一对应：表名、列名、索引名、语义逐项一致。
-- 背景与设计说明见 db-prod/V245-add-workbench-custom-layout.sql 头部注释。
-- =============================================================================

CREATE TABLE IF NOT EXISTS portal_workbench_layouts (
  id             BIGSERIAL    PRIMARY KEY,
  user_id        BIGINT       NOT NULL,
  active_view_id VARCHAR(64)  NOT NULL DEFAULT 'default',
  layout_json    JSONB        NOT NULL,
  schema_version INTEGER      NOT NULL DEFAULT 1,
  created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_portal_workbench_layouts_user
  ON portal_workbench_layouts (user_id);

CREATE INDEX IF NOT EXISTS idx_portal_workbench_layouts_updated
  ON portal_workbench_layouts (updated_at);

COMMENT ON TABLE  portal_workbench_layouts IS '个人工作台自定义布局配置';
COMMENT ON COLUMN portal_workbench_layouts.user_id        IS '所属用户 ID（ai_agent_users.id）';
COMMENT ON COLUMN portal_workbench_layouts.active_view_id IS '当前激活的工作台视图 ID';
COMMENT ON COLUMN portal_workbench_layouts.layout_json    IS '多视图与卡片布局定义（views[]）';
COMMENT ON COLUMN portal_workbench_layouts.schema_version IS '布局 JSON 结构版本号';
