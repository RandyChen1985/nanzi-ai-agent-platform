-- =============================================================================
-- V244: 文件分享支持团队空间与目录分享（MySQL）
--
-- 背景（docs/superpowers/specs/2026-12-26-team-space-file-share-design.md）：
--   1. 团队空间的文件 / 目录此前不能生成分享链接（目录授权可撤销，链接会绕过授权）。
--      现在放开的语义是：**创建与每次访客访问都按分享人当前的团队读权限复核**，
--      撤权即失效；因此记录上必须知道这条分享属于哪个团队空间。
--   2. 新增目录分享（整站式：index.html 优先，否则文件清单）。
--
-- 三列都只加列、不建物理外键、不回填：历史行落在 'personal' / 'file'，
-- 与改造前「只分享个人工作区单文件」的语义逐字节一致。
--
-- 幂等：逐条 ALTER TABLE，重复执行时 apply_sql.py 按语句粒度忽略
-- 1060（列已存在）与 1061（索引已存在）。
-- =============================================================================

ALTER TABLE `ai_file_shares`
  ADD COLUMN `source_scope` VARCHAR(16) NOT NULL DEFAULT 'personal'
    COMMENT 'personal / team：个人工作区，还是团队空间'
    AFTER `rel_path`;

ALTER TABLE `ai_file_shares`
  ADD COLUMN `team_space_id` VARCHAR(36) NULL
    COMMENT '团队空间 ai_fs_share_spaces.id；source_scope=team 时有值'
    AFTER `source_scope`;

ALTER TABLE `ai_file_shares`
  ADD COLUMN `share_kind` VARCHAR(16) NOT NULL DEFAULT 'file'
    COMMENT 'file / directory：分享单个文件，还是整个目录（整站式）'
    AFTER `team_space_id`;

ALTER TABLE `ai_file_shares`
  ADD INDEX `idx_ai_file_shares_team_space` (`team_space_id`);
