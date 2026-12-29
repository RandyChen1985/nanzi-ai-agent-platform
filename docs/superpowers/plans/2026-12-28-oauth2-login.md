# OAuth2 登录 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在系统配置登录选项的 LDAP / AD 之后新增标准 OAuth2 授权码登录，并接入登录页、2FA、登录日志和账号自动创建。

**Architecture:** 后端新增 `oauth2_config.py`（配置解析、密钥加密、配置校验）与 `oauth2_login.py`（PKCE/state、Token 交换、UserInfo、绑定与建号），新增 `/api/portal/auth/oauth2` 端点组；前端在 `LoginOptionsPanel.vue`、`Login.vue`、`LoginLogPanel.vue` 接入；数据侧用 `ai_agent_oauth2_bindings` 表保存 provider 指纹 + subject → user_id 绑定。

**Tech Stack:** FastAPI、SQLAlchemy 2.x async、Pydantic 2、httpx、Redis、Vue 3 + TypeScript、pytest、vue-tsc。

---

### Task 1: 配置键、加密与迁移

**Files:**
- Create: `db-prod/V249-add-oauth2-login.sql`
- Create: `db-prod-pg/V147-add-oauth2-login.sql`
- Create: `app/services/oauth2_config.py`
- Create: `app/models/oauth2_binding.py`
- Modify: `app/services/config_service.py`（OAuth2 键校验 + client_secret 写入前加密）
- Test: `tests/services/test_oauth2_config.py`

- [ ] 写失败测试：默认值/必填项解析、Client Secret 加密往返、URL/枚举/角色 JSON 校验、`oauth2_enabled` 等配置键被 `validate_config_update` 接纳。
- [ ] 跑 `pytest tests/services/test_oauth2_config.py -q`，确认因模块不存在而失败。
- [ ] 实现配置模块、ORM 模型、迁移与 ConfigService 校验/加密；迁移中 client_secret 设 `is_secret=1`。
- [ ] 复跑测试通过，并确认 `db-prod` / `db-prod-pg` 迁移编号与内容一一对应。

### Task 2: 授权码状态、Token 交换与身份解析

**Files:**
- Create: `app/services/oauth2_login.py`
- Test: `tests/services/test_oauth2_login_service.py`

- [ ] 写失败测试：授权 URL 参数（含 PKCE S256）、state 一次性消费（FakeRedis）、`safe_next_path`、点号字段提取、未验证邮箱不作为匹配依据、`oauth2_login_claim=email` 要求已验证。
- [ ] 跑测试确认失败。
- [ ] 实现 PKCE、state（Redis GETDEL）、Token/UserInfo HTTP（不跟随重定向）、身份提取、绑定优先匹配与账号策略；自动建号使用 `AuthService.generate_api_key`、系统身份固定 `user`、`auth_source=oauth2`；绑定并发碰撞回滚重读。
- [ ] 复跑测试通过。

### Task 3: 登录端点与 2FA

**Files:**
- Create: `app/api/portal/endpoints/oauth2_auth.py`
- Modify: `app/api/portal/api.py`（挂到 `/auth/oauth2`）
- Modify: `app/api/portal/endpoints/auth.py`（公开配置增加 OAuth2 可用性；`/login/2fa` 支持 cookie 票据）
- Test: `tests/api/portal/test_oauth2_login_api.py`

- [ ] 写失败测试：公开配置字段、未配置时 `/oauth2/login` 重定向错误码、state 无效/回调取消的重定向、2FA cookie 路径下 `/login/2fa` 使用 cookie 票据（mock 服务层）。
- [ ] 跑测试确认失败。
- [ ] 实现 `/login`、`/callback`、`/2fa-context`；cookie 用 HttpOnly + SameSite=Lax + secure(request) + 限定 path；成功无 2FA 时下发既有会话并回 `/login?oauth2=1`；有 2FA 时写 `oauth2_2fa_pending` cookie 并回 `/login?oauth2_2fa=1`；失败带 `oauth2_error=<reason>` 回登录页并记录登录日志。
- [ ] 复跑测试通过。

### Task 4: 系统配置与登录页前端

**Files:**
- Modify: `frontend/src/constants/configSchema.ts`
- Modify: `frontend/src/views/SystemConfig.vue`
- Modify: `frontend/src/components/system/LoginOptionsPanel.vue`
- Modify: `frontend/src/views/Login.vue`
- Modify: `frontend/src/components/LoginLogPanel.vue`
- Modify: `frontend/src/views/Users.vue`
- Test: `tests/frontend/test_oauth2_login_contract.py`

- [ ] 写失败契约：配置页 OAuth2 在 LDAP 之后且 `oauth2_enabled` 门控；所有 OAuth2 键在 schema、`LOGIN_PARAM_PAGE_KEYS` 与面板渲染中一致；登录页 OAuth2 页签在 LDAP 之后、由 `oauth2_login_available` 控制、跳转后台登录端点；登录页处理 `oauth2=1` / `oauth2_2fa=1` / `oauth2_error`；2FA 请求允许空票据；日志与用户来源标签含 OAuth2。
- [ ] 跑 `pytest --confcutdir=tests/frontend tests/frontend/test_oauth2_login_contract.py -q`，确认失败。
- [ ] 实现配置分区/字段/角色选择/回调地址展示、搜索可见性、登录页 OAuth2 页签与 2FA/错误/落地处理、日志与来源标签。
- [ ] 复跑测试通过。

### Task 5: 迁移与回归验证

- [ ] 核对 `db-prod/V249-*` 与 `db-prod-pg/V147-*` 存在、表名/列名一致、配置键默认值与 `oauth2_config.py` 默认值一致。
- [ ] 跑后端定向：`pytest tests/services/test_oauth2_config.py tests/services/test_oauth2_login_service.py tests/api/portal/test_oauth2_login_api.py tests/services/test_sso_login_switches.py tests/services/test_authenticate_ldap_user.py tests/api/portal/test_ldap_login_api.py -q`
- [ ] 跑前端定向契约：`pytest --confcutdir=tests/frontend tests/frontend/test_oauth2_login_contract.py tests/frontend/test_login_options_group_contract.py tests/frontend/test_ldap_login_tab_contract.py tests/frontend/test_login_apikey_tab_flash_contract.py tests/frontend/test_sso_login_type_contract.py -q`
- [ ] 前端类型门禁：`cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
- [ ] 模板编译：`node tests/frontend/compile_vue_templates.cjs`
- [ ] 在 `tests/CHECKLIST.md` 追加实现与验证记录（未跑全量、未执行 `./dev.sh`、未提交 git）。

### Task 6: 文档同步与收尾

- [ ] 根据实现结果修正设计稿中的偏差；核查无未登记配置键。
- [ ] 向用户汇报改动文件、验证范围与未做项（未跑全量、未执行 `./dev.sh`、未提交 git）。
