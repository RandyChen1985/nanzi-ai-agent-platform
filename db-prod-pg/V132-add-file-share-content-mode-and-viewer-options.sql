-- V132: 文件分享新增「内容模式」与「访客页展示项」两列（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V234-add-file-share-content-mode-and-viewer-options.sql
-- 一一对应：列名、类型语义、默认值必须逐项一致。背景与设计说明见该文件头部注释。
--
-- 幂等：ADD COLUMN IF NOT EXISTS + 可重复设置的 COMMENT ON COLUMN。
-- 存量行 content_mode 落到 'snapshot'（与改造前语义一致），viewer_options 保持 NULL
-- （代码侧解释为「全部默认」），两列都无需回填。

ALTER TABLE "ai_file_shares"
    ADD COLUMN IF NOT EXISTS "content_mode" VARCHAR(16) NOT NULL DEFAULT 'snapshot';

COMMENT ON COLUMN "ai_file_shares"."content_mode"
    IS '内容模式: snapshot=快照(创建时冻结指纹), live=跟随源文件最新内容';

ALTER TABLE "ai_file_shares"
    ADD COLUMN IF NOT EXISTS "viewer_options" JSON NULL;

COMMENT ON COLUMN "ai_file_shares"."viewer_options"
    IS '访客页展示项(7 个布尔)；NULL 等价于全部默认，即标准页';
