# OAuth2 登录方式设计

日期：2026-12-28
原型：`prototypes/2026-12-28-oauth2-login.html`

## 目标

在「系统配置 › 登录选项」中，LDAP / AD 配置段之后、微信小程序微端之前，新增一个**标准 OAuth2 授权码（Authorization Code）**登录方式。登录页新增「OAuth2 登录」页签。v1 只支持单个 OAuth2 提供方，不解析 OIDC 的 ID Token / JWKS。

## 已确认口径

- 默认账号策略：**仅允许已开通账号**（`oauth2_auto_provision=false`）。
- 开启「首次登录自动创建账号」后，**默认业务角色**与**初始状态**都可配置。
- 首次登录按 `preferred_username` 匹配平台 `user_name`（字段可配）；找不到时，**仅在邮箱已验证（`email_verified` 为真）时**用邮箱兜底匹配。
- 用户在平台开启两步验证时，OAuth2 登录仍进入平台 2FA 流程（与 LDAP 对齐）。
- 登录日志新增 `auth_method=oauth2`。
- 系统配置项放在 LDAP / AD 之后：`oauth2_enabled` 开关 + 内联配置，关闭时只保留一行入口。

## 配置项

所有配置都在 `system_configs` 的 `login` 分组。`oauth2_client_secret` 标记 `is_secret=1`，写入前用平台 Fernet 密钥加密，带 `oauth2secret:v1:` 前缀；读取时解密。配置中心对密钥类的脱敏掩码逻辑保持生效。

| 键 | 默认值 | 说明 |
|---|---|---|
| `oauth2_enabled` | `false` | 登录总开关 |
| `oauth2_authorization_endpoint` | 空 | 授权端点 |
| `oauth2_token_endpoint` | 空 | Token 端点 |
| `oauth2_userinfo_endpoint` | 空 | UserInfo JSON 端点 |
| `oauth2_client_id` | 空 | Client ID |
| `oauth2_client_secret` | 空 | Client Secret（加密保存） |
| `oauth2_scopes` | `profile email` | 空格分隔 |
| `oauth2_identity_claim` | `sub` | 外部唯一标识字段，用于身份绑定 |
| `oauth2_login_claim` | `preferred_username` | 首次登录匹配字段 |
| `oauth2_name_claim` | `name` | 显示名字段 |
| `oauth2_email_claim` | `email` | 邮箱字段 |
| `oauth2_email_verified_claim` | 空 | 邮箱验证标志字段；留空按最终邮箱字段推导（`email` → `email_verified`，`contact.email` → `contact.email_verified`） |
| `oauth2_auto_provision` | `false` | 是否首次登录自动建号 |
| `oauth2_default_business_roles` | `[]` | 自动建号分配的默认业务角色 ID（JSON 数组） |
| `oauth2_initial_status` | `enabled` | 自动建号初始状态：`enabled` / `disabled` |

回调地址不落库：由「平台对外访问地址」（`app_public_url`，回退 `APP_PUBLIC_URL`）拼出 `/api/portal/auth/oauth2/callback`；没有对外地址时 OAuth2 登录不可用。

## 流程与端点

新增 `/api/portal/auth/oauth2` 路由组：

1. `GET /login?next=...`
   - 校验开关、必填配置和对外地址；不满足时 302 回 `/login?oauth2_error=oauth2_not_configured`。
   - 生成 state 与 PKCE（S256），把 `verifier / next / redirect_uri` 存入 Redis（TTL 10 分钟，`auth:oauth2:state:<state>`）。
   - state 同时写入 HttpOnly、SameSite=Lax 的临时 cookie（`oauth2_state`），回调时比对，防止登录 CSRF。
   - 302 跳到授权端点，带 `response_type=code`、`client_id`、`redirect_uri`、`scope`、`state`、`code_challenge`、`code_challenge_method=S256`。
2. `GET /callback?code=...&state=...`
   - 校验 state cookie == query state，再原子消费 Redis 中的 state（`GETDEL`）；失败回 `/login?oauth2_error=oauth2_invalid_state`。
   - 服务端用 `code + client_secret + code_verifier` 换 access_token；不跟随重定向，校验 2xx、JSON 与 `access_token`。
   - 服务端用 `Authorization: Bearer <token>` 读取 UserInfo JSON，按配置的字段路径（点号访问嵌套对象）提取身份。
   - 身份匹配顺序：已有绑定 → 登录匹配字段找 `user_name` → 已验证邮箱兜底→ 按账号策略处理。
   - 成功后写绑定表的 `last_login_at`。没有 2FA 时下发 HttpOnly 会话 cookie 并 302 回 `/login?oauth2=1&next=...`；有 2FA 时不发会话 cookie，把 2FA 临时票据与待绑定上下文写进 HttpOnly 的 `oauth2_2fa_pending` cookie（5 分钟），302 回 `/login?oauth2_2fa=1&next=...`。会话签发完成后再记录成功登录日志。
3. `GET /2fa-context`
   - 读 `oauth2_2fa_pending` cookie，返回待验证用户名（只读，不返回票据）；前端据此进入已有 2FA 表单。
4. 既有 `POST /api/portal/auth/login/2fa`
   - `two_factor_token` 改为可选；未传时从 `oauth2_2fa_pending` cookie 取。成功通过既有 2FA 校验后才提交首次 OAuth2 绑定、清掉该 cookie，再走既有会话下发逻辑。
5. `POST /2fa/cancel`
   - 删除 HttpOnly 待验证 cookie，并清理 2FA 票据与待绑定上下文，供登录页取消 OAuth2 2FA 后返回 OAuth2 页签。

`GET /api/portal/auth/config/public` 增加 `oauth2_enabled` 与 `oauth2_login_available`（开关打开 + 必填项齐全 + 有对外地址）。

## 数据模型

新增表 `ai_agent_oauth2_bindings`：

- `id` 主键
- `user_id` → `ai_agent_users.id`（外键，ON DELETE CASCADE）
- `provider`：授权端点规范化后的 SHA-256 指纹（前 32 位），更换 IdP 后不会误用旧绑定
- `subject`：外部唯一标识（默认 `sub`）
- `created_at` / `last_login_at`
- 唯一约束 `(provider, subject)`，`user_id` 索引

迁移：MySQL `db-prod/V249-add-oauth2-login.sql`、PostgreSQL `db-prod-pg/V147-add-oauth2-login.sql`（建表 + 15 个配置键，重复执行安全）。

## 账号匹配与自动建号

- 已有绑定：按 `(provider, subject)` 找用户；用户不存在时清掉失效绑定再按首次登录处理。
- 只保护内置保护账号 `admin`（按用户名，大小写不敏感），不允许其 OAuth2 自动登录或绑定；普通系统管理员（`users.role == "admin"`）允许 OAuth2 登录。
- 首次登录：
  - `oauth2_login_claim` 指向邮箱字段（或该字段配置为 `email`）时要求配置的邮箱验证标志为真，按登录字段本身的邮箱值匹配 `ai_agent_users.email`，不会改用另一个 `email_claim`。
  - 否则先用该字段值匹配 `user_name`（大小写不敏感）；找不到且邮箱已验证时，再用邮箱兜底。
  - 匹配到用户后写绑定；账号被停用 / 待审核时拒绝且不写绑定；若该账号开启了平台 2FA，首次绑定延后到 2FA 通过后再提交。
- 未匹配到用户：
  - `oauth2_auto_provision=false` → 失败原因 `not_provisioned`。
  - 开启时创建账号：系统身份固定普通用户（`role=user`），`auth_source=oauth2`；用户、角色关系与身份绑定同一事务提交，不会留下半成品；初始状态由 `oauth2_initial_status` 决定（即使 disabled 也已绑定，管理员启用后可直接登录）；默认业务角色只在数据库中存在且不是 `admin` 角色时分配；真实姓名取配置的显示名字段；邮箱只有已验证且不冲突时才写入；用户名由匹配字段派生，清理非法字符，冲突时追加基于 subject 的短哈希，且不会取内置保护账号名。
- 并发：绑定插入撞唯一约束时回滚并读取胜出的绑定，返回对应账号，避免并发首次登录 500。
- 成功后把绑定 `last_login_at` 更新为当前时间。

## 前端

- `LoginOptionsPanel.vue`：在 LDAP 配置段之后、微信小程序微端之前插入 `oauth2_enabled` 开关及内联配置（复用 `ConfigRow` / `SwitchField`，角色用 `RolePicker`）。关闭开关时整段隐藏；保存/状态沿用现有参数页机制。
- `SystemConfig.vue`：把 OAuth2 键纳入 `LOGIN_PARAM_PAGE_KEYS`，OAuth2 专属键在开关关闭（以及自动建号关闭时的子项）从搜索/命令面板中排除；回调地址改由后端 `/api/portal/system/configs/oauth2/meta` 按真实对外地址返回，不再用浏览器当前域名猜测。
- `LoginOptionsPanel.vue`：提供「用当前配置测试登录」按钮，要求配置已保存且必填齐全，成功后提示会切换当前浏览器账号；角色加载增加明确的加载/失败/空态，并过滤 `admin` 业务角色。
- `configSchema.ts`：登记 login 分组的分区、中文名、默认值与门控。
- `Login.vue`：新增 `OAuth2 登录` 页签（LDAP 之后，是否显示由 `oauth2_login_available` 决定），点击整页跳后台登录端点；处理 `/login?oauth2=1`（调 `/me` 恢复前端登录态）、`?oauth2_2fa=1`（调 2fa-context 并切到既有 2FA 表单）、`?oauth2_error=`（可读文案）。成功与 2FA 回调在首帧即进入整页完成态，不先渲染登录表单。页签区视觉使用短标签 `LDAP / OAuth2 / SSO / 本地账号 / API Key`，`title` / `aria-label` 保留完整名称，五个页签保持单行。
- `LoginLogPanel.vue`：新增 OAuth2 筛选、方法标签/颜色和失败原因文案。
- `Users.vue`：账号来源徽章显示 OAuth2。

## 安全边界

- Client Secret 只在服务端使用，写入前加密；不回显完整值。
- state 一次性、10 分钟 TTL，并与 HttpOnly cookie 绑定；PKCE 固定 S256。
- 回调地址由服务端从对外地址生成，不接受请求参数覆盖；token/userinfo 请求不跟随重定向。
- 不记录 Token、Secret、UserInfo 原文；日志只记状态与原因码。
- `next` 只接受站内相对路径（以单个 `/` 开头、非 `//`、不含反斜杠），否则回到默认落地页。
- 未验证邮箱只用于展示/落库时的可选值，不参与账号匹配。
- OAuth2 只保护内置保护账号 `admin`（按用户名），普通系统管理员不再因 `users.role == "admin"` 被拒，可使用 OAuth2 登录。

## 非目标（v1）

- 多个 OAuth2 提供方、多个登录按钮
- OIDC Discovery / ID Token / JWKS 验签
- SAML
- 从身份提供方同步组织与角色
- 登录按钮文案自定义
