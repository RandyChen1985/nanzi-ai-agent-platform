-- glm-5.3（金山云）为强制思考模型：无法关闭 thinking。
-- 默认 max_output_tokens=4096 时，长提示（如数据门户 5 数据集目录）会把额度
-- 全部耗在 ThinkingBlock 上，正文为空，前端提示
-- 「AI 模型暂不可用，仍为基础场景目录：模型返回内容无效或未包含推荐问题」。
-- 这里标记思考能力/强制思考，并把输出上限抬到 16384，留给正文空间。

UPDATE ai_models
SET
    thinking_enable = 1,
    thinking_only = 1,
    max_output_tokens = 16384,
    updated_at = CURRENT_TIMESTAMP(6)
WHERE model_id = 'glm-5.3';
