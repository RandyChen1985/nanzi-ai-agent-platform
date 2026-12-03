-- V225: 系统设置「图像」分组新增改图协议与改图模型两个配置项（MySQL）
--
-- 与 PostgreSQL 侧 db-prod-pg/V125-add-image-edit-configs.sql 同一结构、同一语义。
--
-- 背景：此前改图（edit_image 工具与「测试改图」）只能走聊天接口——把图片 base64 塞进
-- messages[].image_url，没有第二条路。现在按接口规范支持三档改图协议，并允许改图单独
-- 指定模型（例如生图用 Qwen-Image，改图换成能吃图输入的编辑模型）。
--
-- 两个刻意的取舍：
--
--   1. 改图协议默认 openai_chat。这是升级前的唯一实现，默认值必须保持原行为：
--      新版本部署后不改任何配置，改图与测试改图的结果和升级前完全一致。
--      默认写成 /images/edits 会让「没配过的人」直接踩到一条可能不存在的端点。
--
--   2. 改图模型默认空串 = 跟随生图模型（image_model）。改图与生图本来就常共用同一个
--      多模态模型；强制填两次只会让「只有一个模型可用」的部署被迫复制一份配置，
--      日后改模型还要记得改两处。读取侧用 resolve_edit_model 做回退，
--      设置页据此显示「跟随生图模型 / 已单独指定」。
--
-- 幂等：INSERT IGNORE，重复执行不会覆盖管理员已保存的值。
--
-- 硬约束：description 是 VARCHAR(255)，文案必须 ≤255 字。首版 266 字时 MySQL 的
-- INSERT IGNORE 只回一条 warning、把说明从中间截断就存进去了（导入看着是成功的），
-- PG 则直接报错整文件回滚。两侧文案必须同时守住 255。

INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
(
    'image_api_format_edit',
    'openai_chat',
    '改图接口格式。openai_chat=聊天接口（/chat/completions，图片以 base64 放进 messages[].image_url，默认）；openai_images_edits=OpenAI 原生编辑端点（/images/edits，multipart 上传图片文件）；qwen_images_edits=通义千问格式（/images/edits，JSON 的 input.messages，面向百炼 qwen-image）。与生图的 image_api_format 相互独立。',
    'image',
    0
),
(
    'image_model_edit',
    '',
    '改图模型 id。留空表示跟随生图模型（image_model）；填写后改图与「测试改图」单独使用该模型。改图模型必须能接收图片输入，只支持文生图的模型会在改图时失败。可从网关模型列表选择，也允许手填。',
    'image',
    0
);
