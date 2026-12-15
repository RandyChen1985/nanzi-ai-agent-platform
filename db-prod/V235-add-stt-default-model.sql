-- V235: 新增系统默认语音识别模型配置项 stt_model_name（agent 分组）
--
-- 背景：支持 AI 聊天输入框的语音转文字（Speech-to-Text）能力闭环。
-- 管理员在模型管理注册 stt 类型模型并在此配置为默认语音模型后，聊天输入框自动显示语音输入按钮；
-- 留空或所选模型被停用时，自动隐藏语音输入按钮。

INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
('stt_model_name', '', 'AI 聊天输入框默认语音转文字（STT）模型；留空或对应模型停用时自动隐藏语音输入入口', 'agent', 0);
