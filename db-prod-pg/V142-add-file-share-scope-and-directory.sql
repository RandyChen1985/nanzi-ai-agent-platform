-- V142: 文件分享支持团队空间与目录分享（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V244-add-file-share-scope-and-directory.sql 一一对应：
-- 列名、类型语义、默认值逐项一致。背景与设计说明见该文件头部注释。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + CREATE INDEX IF NOT EXISTS + 可重复的 COMMENT。
-- 历史行落在 'personal' / 'file'，无需回填。

ALTER TABLE "ai_file_shares"
    ADD COLUMN IF NOT EXISTS "source_scope" VARCHAR(16) NOT NULL DEFAULT 'personal';

COMMENT ON COLUMN "ai_file_shares"."source_scope"
    IS 'personal / team：个人工作区，还是团队空间';

ALTER TABLE "ai_file_shares"
    ADD COLUMN IF NOT EXISTS "team_space_id" VARCHAR(36) NULL;

COMMENT ON COLUMN "ai_file_shares"."team_space_id"
    IS '团队空间 ai_fs_share_spaces.id；source_scope=team 时有值';

ALTER TABLE "ai_file_shares"
    ADD COLUMN IF NOT EXISTS "share_kind" VARCHAR(16) NOT NULL DEFAULT 'file';

COMMENT ON COLUMN "ai_file_shares"."share_kind"
    IS 'file / directory：分享单个文件，还是整个目录（整站式）';

CREATE INDEX IF NOT EXISTS "idx_ai_file_shares_team_space"
    ON "ai_file_shares" ("team_space_id");
