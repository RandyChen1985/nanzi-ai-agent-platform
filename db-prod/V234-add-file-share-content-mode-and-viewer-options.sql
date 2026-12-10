-- =============================================================================
-- V234: 文件分享新增「内容模式」与「访客页展示项」两列（MySQL）
--
-- 背景：文件分享此前只有一种语义——创建时冻结路径、大小、内容指纹，源文件一改
-- 链接就死。还在更新的报表根本没法用，用户只能反复重新分享。同时访客页固定
-- 展示平台 logo、分享人、真实文件名、大小类型与有效期倒计时，分享给外部客户时
-- 等于把平台账号体系一起给出去了。
--
-- 设计（详见 docs/superpowers/specs/2026-12-10-file-share-live-mode-design.md §3）：
--   * content_mode  VARCHAR(16) NOT NULL DEFAULT 'snapshot'
--        snapshot = 现状语义（指纹冻结），live = 跟随源文件最新内容。
--        历史行默认即为快照，语义与改造前逐字节一致，**无需回填**。
--        只影响「内容是否变化」的判定，路径/归属校验两种模式完全相同。
--   * viewer_options JSON NULL
--        访客页 7 个展示开关；NULL 等价于「全部默认」（标准页）。
--        选 JSON 而不是 7 个布尔列：这些开关只整组读写、从不参与 SQL 过滤，
--        以后加开关不必再改表。默认值在代码里单点定义（DEFAULT_VIEWER_OPTIONS），
--        不依赖列默认值——否则「列默认」与「代码默认」会出现两份口径。
--
-- 幂等：两条独立 ALTER TABLE，重复执行时 apply_sql.py 按语句粒度忽略 1060（列已存在）。
-- 两列在模型里紧跟在 watermark_enabled 之后，物理位置用 AFTER 对齐（存量表里
-- watermark_enabled 是最后一个列，故这两列落在表尾）。
-- =============================================================================

ALTER TABLE `ai_file_shares`
  ADD COLUMN `content_mode` VARCHAR(16) NOT NULL DEFAULT 'snapshot'
    COMMENT '内容模式: snapshot=快照(创建时冻结指纹), live=跟随源文件最新内容'
    AFTER `watermark_enabled`;

ALTER TABLE `ai_file_shares`
  ADD COLUMN `viewer_options` JSON NULL
    COMMENT '访客页展示项(7 个布尔)；NULL 等价于全部默认，即标准页'
    AFTER `content_mode`;
