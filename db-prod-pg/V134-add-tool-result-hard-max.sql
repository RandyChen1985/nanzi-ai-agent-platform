-- V134: 新增工具结果上限相关配置（agent_context 分组）
--
-- 与 MySQL V236 迁移链保持一致，一次写入两项：
--   1) tool_result_hard_max_chars：平台侧字符兜底上限（默认 1000000 字符）；
--   2) agentscope_tool_result_limit：AgentScope 单条工具结果 token 上限（默认 65536）。
-- 背景：平台此前在 64Ki 字符处直接截断平台包装工具的结果，尾部丢弃且无副本；
-- 现在平台只保留防内存爆的字符绝对上限，正常超长交给 AgentScope 按 token 卸载到
-- 工作区文件；AgentScope 的 token 阈值也在系统配置页可调。已有值不覆盖。

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
    ('tool_result_hard_max_chars', '1000000', '平台侧单个工具结果的绝对上限（字符），仅兜底防超大返回；正常超长由 AgentScope 按 token 卸载到工作区文件（默认 1000000）', 'agent_context', FALSE),
    ('agentscope_tool_result_limit', '65536', 'AgentScope 单条工具结果的 token 上限（默认 65536）；超过后框架把尾部写入工作区文件', 'agent_context', FALSE)
ON CONFLICT ("key") DO NOTHING;
