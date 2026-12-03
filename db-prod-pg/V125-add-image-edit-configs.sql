-- V125: 系统设置「图像」分组新增改图协议与改图模型两个配置项（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V225-add-image-edit-configs.sql 同一结构、同一语义。
--
-- 背景与设计取舍见 MySQL 侧文件头：改图协议默认 openai_chat（保持升级前行为），
-- 改图模型默认空串（跟随生图模型 image_model）。
--
-- 幂等：ON CONFLICT DO NOTHING，重复执行不会覆盖管理员已保存的值。

INSERT INTO system_configs (key, value, description, category, is_secret) VALUES
(
    'image_api_format_edit',
    'openai_chat',
    '改图接口格式。openai_chat=聊天接口（/chat/completions，图片以 base64 放进 messages[].image_url，兼容性最广，默认值）；openai_images_edits=OpenAI 原生编辑端点（/images/edits，multipart 上传图片文件）；qwen_images_edits=通义千问兼容格式（/images/edits，JSON 的 input.messages，面向百炼 qwen-image 编辑模型）。与生图的 image_api_format 相互独立。',
    'image',
    FALSE
),
(
    'image_model_edit',
    '',
    '改图模型 id。留空表示跟随生图模型（image_model）；填写后改图与「测试改图」单独使用该模型。改图模型必须能接收图片输入，只支持文生图的模型会在改图时失败。可从网关模型列表选择，也允许手填。',
    'image',
    FALSE
)
ON CONFLICT (key) DO NOTHING;
