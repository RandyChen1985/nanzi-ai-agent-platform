-- V127: 新增「工具结果长度」相关配置（agent_context 分组）
--
-- 与 MySQL V228 迁移链保持一致。背景：
--   1. 展示口径：会话「执行过程」里给用户看的工具输出上限（原写死 500 字符）；
--   2. 上下文口径：工具结果带进下一轮对话时的长度（原单条 800、清单型 3400、整轮合计 4000）。
-- 原值偏紧，表现为「第二轮追问时模型看不到上一轮查询的完整结果」，因此改为可配。
--
-- 同时把上下文压缩摘录的预算从 1200 提到 4000（压缩后单条配额 = 总预算 / 8）。
-- 冲突时只保留已有值，不覆盖管理员手工调整过的配置。

INSERT INTO "system_configs" ("key", "value", "description", "category", "is_secret") VALUES
    ('tool_log_display_max_chars', '4000', '会话「执行过程」里工具输出最多显示多少字符（默认 4000）', 'agent_context', FALSE),
    ('tool_run_text_plain_max_chars', '8000', '单个工具结果带入下一轮对话的字符上限（默认 8000）', 'agent_context', FALSE),
    ('tool_run_text_catalog_max_chars', '8000', '清单类工具结果（技能、数据集等列表）的单条带入上限（默认 8000）', 'agent_context', FALSE),
    ('tool_run_text_total_max_chars', '32000', '一轮问答里所有工具结果带入下一轮对话的合计上限（默认 32000）', 'agent_context', FALSE)
ON CONFLICT ("key") DO NOTHING;

UPDATE "system_configs"
SET "value" = '4000',
    "updated_at" = CURRENT_TIMESTAMP
WHERE "key" = 'agent_context_compaction_max_chars'
  AND "value" = '1200';

-- 顺带把这句只讲实现细节的功能说明改成人话（只改 description，不动管理员已调的值）
UPDATE "system_configs"
SET "description" = '对话过长时把早期历史压缩成一份摘录，这里控制摘录正文最多多少字符（默认 4000）',
    "updated_at" = CURRENT_TIMESTAMP
WHERE "key" = 'agent_context_compaction_max_chars';
