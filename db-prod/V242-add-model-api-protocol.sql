-- =============================================================================
-- V242: 模型记录新增接口协议（MySQL）
--
-- 背景：同一模型网关可能只支持 Chat Completions 或 Responses 其中一种接口；
-- 平台默认继续按 Chat Completions 调用，存量模型不受影响。新增的模型可显式
-- 选择 Responses；模型管理页的「测试连接」与「检测协议」都会按所选协议请求。
--
-- 默认值保证旧数据与新请求缺省都走原有 Chat Completions 口径。
-- 幂等：重复执行时 apply_sql.py 按语句粒度忽略列已存在（1060）。
-- =============================================================================

ALTER TABLE `ai_models`
  ADD COLUMN `api_protocol` VARCHAR(32) NOT NULL DEFAULT 'chat_completions'
    COMMENT 'LLM 接口协议：chat_completions（默认） / responses'
    AFTER `type`;
