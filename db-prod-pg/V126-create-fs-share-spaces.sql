-- V126: 团队共享空间与目录级授权（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V226-create-fs-share-spaces.sql 同结构、同语义、同名索引。
--
-- 为什么不建外键、为什么 rel_path 只建空间维度索引、slug 为何与 name 分开存：
-- 见 MySQL 侧文件头（两侧理由必须完全相同，否则两套库的清理责任会不一致）。

CREATE TABLE IF NOT EXISTS ai_fs_share_spaces (
  id VARCHAR(36) PRIMARY KEY,
  slug VARCHAR(64) NOT NULL,
  name VARCHAR(120) NOT NULL,
  owner_user_id BIGINT NOT NULL,
  description VARCHAR(255) DEFAULT NULL,
  status SMALLINT NOT NULL DEFAULT 1,
  created_at TIMESTAMP DEFAULT NULL,
  updated_at TIMESTAMP DEFAULT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fs_share_spaces_slug ON ai_fs_share_spaces (slug);
CREATE INDEX IF NOT EXISTS idx_fs_share_spaces_owner ON ai_fs_share_spaces (owner_user_id);

CREATE TABLE IF NOT EXISTS ai_fs_share_grants (
  id BIGSERIAL PRIMARY KEY,
  space_id VARCHAR(36) NOT NULL,
  rel_path VARCHAR(512) NOT NULL DEFAULT '',
  target_type VARCHAR(16) NOT NULL,
  target_id BIGINT NOT NULL,
  include_children BOOLEAN NOT NULL DEFAULT FALSE,
  permission VARCHAR(16) NOT NULL DEFAULT 'read',
  created_by BIGINT DEFAULT NULL,
  created_at TIMESTAMP DEFAULT NULL,
  updated_at TIMESTAMP DEFAULT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fs_share_grants_target
  ON ai_fs_share_grants (space_id, rel_path, target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_fs_share_grants_space ON ai_fs_share_grants (space_id);
CREATE INDEX IF NOT EXISTS idx_fs_share_grants_target ON ai_fs_share_grants (target_type, target_id);

COMMENT ON TABLE ai_fs_share_spaces IS '团队共享空间';
COMMENT ON COLUMN ai_fs_share_spaces.slug IS '磁盘目录名，创建时冻结，不随改名变化';
COMMENT ON COLUMN ai_fs_share_spaces.status IS '0=停用 1=启用';
COMMENT ON TABLE ai_fs_share_grants IS '团队空间目录级授权';
COMMENT ON COLUMN ai_fs_share_grants.rel_path IS '相对空间根，空串=空间根';
COMMENT ON COLUMN ai_fs_share_grants.target_type IS 'user / dept / role';
COMMENT ON COLUMN ai_fs_share_grants.include_children IS '仅 dept：是否含下级部门';
COMMENT ON COLUMN ai_fs_share_grants.permission IS 'read / write';
