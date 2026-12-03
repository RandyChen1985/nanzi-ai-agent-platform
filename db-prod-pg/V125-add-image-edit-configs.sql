-- V125: 系统设置「图像」分组新增改图协议与改图模型两个配置项（PostgreSQL）
--
-- 与 MySQL 侧 db-prod/V225-add-image-edit-configs.sql 同一结构、同一语义。
--
-- 背景与设计取舍见 MySQL 侧文件头：改图协议默认 openai_chat（保持升级前行为），
-- 改图模型默认空串（跟随生图模型 image_model）。
--
-- 幂等：ON CONFLICT DO NOTHING，重复执行不会覆盖管理员已保存的值。
--
-- 硬约束：description 是 VARCHAR(255)，文案必须 ≤255 字（见 V0-baseline 建表）。
-- 超长时 PG 直接报 value too long for type character varying(255)，整文件回滚（本次
-- 首版就是 266 字撞在这条上）；MySQL 侧 INSERT IGNORE 更阴——只留一条 warning，
-- 把说明从中间截断落库，导入显示成功但内容已经缺了一半。两侧文案必须同时守住 255。

INSERT INTO system_configs (key, value, description, category, is_secret) VALUES
(
    'image_api_format_edit',
    'openai_chat',
    '改图接口格式。openai_chat=聊天接口（/chat/completions，图片以 base64 放进 messages[].image_url，默认）；openai_images_edits=OpenAI 原生编辑端点（/images/edits，multipart 上传图片文件）；qwen_images_edits=通义千问格式（/images/edits，JSON 的 input.messages，面向百炼 qwen-image）。与生图的 image_api_format 相互独立。',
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
