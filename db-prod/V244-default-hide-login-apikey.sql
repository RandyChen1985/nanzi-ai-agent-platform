-- V244: 默认关闭门户登录页 /login 的 API Key 登录（UI 隐藏 + 接口拒绝）
UPDATE `system_configs`
SET
  `value` = 'true',
  `description` = '是否隐藏并禁用登录页的 API Key 登录。开启后登录页不展示 API Key 选项卡，且 POST /api/portal/auth/login 携带 api_key 将被拒绝；接口鉴权（X-API-Key）不受影响。'
WHERE `key` = 'hide_login_apikey';
