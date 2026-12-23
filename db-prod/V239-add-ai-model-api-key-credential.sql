-- =============================================================================
-- V239: 模型 API Key 支持从凭据中心选择（MySQL）
--
-- 新增可空列 ai_models.api_key_credential_id：保存系统共享凭据的引用 id。
-- 有值时运行时按凭据当前值解析，手动填写的 api_key 会被清空；没有值时沿用旧逻辑。
-- 不声明外键：凭据删除后模型保留引用并显示「凭据失效」，由管理员重新选择，
-- 而不是把模型连带删掉。
--
-- 幂等：普通 DDL，不使用「拼 SQL 字符串再执行」的动态写法。MySQL 8.0 没有
-- ADD COLUMN IF NOT EXISTS，靠仓库的 apply_sql.py 按语句粒度忽略
-- 1060（列已存在）/ 1061（索引名已存在）实现重放安全。
-- 列和索引分成两条语句：已执行过的库重放时列那句被跳过，索引仍能补上。
-- =============================================================================

ALTER TABLE `ai_models`
  ADD COLUMN `api_key_credential_id` VARCHAR(36) NULL
    COMMENT '引用的系统共享凭据 id（与 api_key 二选一）'
    AFTER `api_key`;

CREATE INDEX `idx_ai_models_api_key_credential_id` ON `ai_models` (`api_key_credential_id`);
