# LDAP / AD 目录登录接入设计

日期：2026-12-08
状态：设计已与用户逐条确认（22 条决策），待评审后进入实施
原型：[`prototypes/2026-12-08-ldap-login-options.html`](../../../prototypes/2026-12-08-ldap-login-options.html)

## 1. 背景

平台目前有两种外部认证：

- **SSO 统一认证**（`app/services/auth_service.py:1348` `authenticate_sso_user`）：调远程
  `SSO_API_URL` 校验口令，通过后按 `user_name` 匹配本地账号，未开通返回 `error_not_found`。
- **本地账号密码**（`app/services/auth_service.py:1197` `verify_user_password`）：bcrypt。

两者都不满足「直接对接企业 AD 目录」的诉求：SSO 依赖中间那层统一认证中心，而客户现场
目前只能提供 `ldaps://` 目录地址、一个连接账号和根 DN：

```
ldaps://dc.example.com:636
OU=总部,DC=example,DC=com
CN=ldap-reader,CN=ServiceAccounts,DC=example,DC=com
```

同时，参数设置里与「登录」相关的配置散落在两个分组：

| 配置键 | 现所在分组 | 文件 |
| --- | --- | --- |
| `yovole_sso_enabled` | `other` | `db-prod/V65-add_sso_config_toggle.sql` |
| `hide_login_apikey` | `general` | `db-prod/V147-add_hide_login_apikey_config.sql` |
| `user_registration_enabled` | `general` | `db-prod/V162-add-user-self-registration-config.sql` |
| `password_expire_days` | `general` | `db-prod/V148-add_user_password_updated_at_and_config.sql` |

## 2. 目标

1. 参数设置新增「登录选项」分组（`category='login'`），收纳上述 4 项既有配置。
2. 该分组内新增一整套 LDAP 配置（连接、字段映射、账号处理、同步周期）。
3. 登录页新增「LDAP 登录」Tab，与 SSO / 本地账号 / API Key 并列。
4. 用户管理新增「同步 LDAP 用户」抽屉：自动同步 + 手动同步（新建账号 / 仅更新资料）—— **账号的唯一创建/更新入口**。
5. 引入账号来源（`auth_source`），记录账号从哪来；本地密码与目录密码是两条独立通道。
6. **无论 LDAP 怎么配，内置 `admin` 都能用本地密码登录平台。**
7. 新增登录日志表，并在「用户管理」tab 栏加「登录日志」查询页，全平台四种登录方式的成败可审计。

## 3. 非目标

| 不做 | 原因 |
| --- | --- |
| OU → 部门树同步 | 部门唯一真源仍是「部门管理」；同步要处理改名漂移、删除保护、手工部门共存，工作量约等于再做一个模块（D2/D14） |
| AD 安全组（`memberOf`）→ 平台角色映射 | 同步时手选角色即可，多组命中的优先级规则太容易出错（D8） |
| 目录查不到的人自动禁用本地账号 | 离职者本来就登不进来；误判代价是把全员下线（D9/D19） |
| 多套目录（多域 / 子公司各一套） | 现场只有一套（D7） |
| 待审核自助注册流程改造 | 现有流程不动 |

## 4. 已确认决策

| # | 决策 | 关键理由 |
| --- | --- | --- |
| D1 | 认证通过但平台无账号 → **拒绝**；账号只由「同步 LDAP 用户」创建 | 登录与账号管理分开：登录只回答「能不能进」，不产生任何数据变更（2026-12-08 修订，推翻原 JIT 方案） |
| D2 | 不同步 OU 成部门树，同步时把 OU 写进 `remark` | 部门人工维护 |
| D3 | SSO 与 LDAP 完全独立 | 不共用连接/缓存/凭据，关掉任一方另一方照常 |
| D4 | 注册开关 `user_registration_enabled` 归入登录选项 | 属于「谁可以进来」 |
| D5 | 密码修改周期 `password_expire_days` 归入登录选项 | 属于本地账号密码策略 |
| D6 | 证书校验**默认关闭**（`ldap_tls_verify=false`），开关保留 | 内网自签证书 |
| D7 | 单套目录，配置平铺单值键 | 不引入列表/路由结构 |
| D8 | 角色手选，不做 AD 组映射 | 规则简单可控 |
| D9 | 停用只拦新登录，不踢已有会话 | 与现有 SSO 一致 |
| D10 | ~~目录账号禁止本地密码~~ → **改为：两条通道并存**（2026-12-08 修订） | 同一账号可用本地密码走「本地账号」Tab、用域密码走「LDAP 登录」Tab；`auth_source` 只记录来源，不限制登录方式 |
| D11 | 新增 `ai_agent_users.auth_source`（`local`/`ldap`/`sso`） | 拦截判据 + 文案 + 展示 |
| D12 | 登录日志**独立建表** `ai_agent_login_logs` + **用户管理**新增「登录日志」tab | 访问日志的 `request_params` 会脱敏，失败原因落不进去；账号/审核/绑定/登录放同一页更顺手 |
| D13 | 同步抽屉支持「仅更新资料」模式 | 改名/换部门要能同步回来 |
| D14 | 更新资料不改部门挂靠，只更新备注 OU 文本 | `dept_code` 只能由 `DepartmentService` 维护 |
| D15 | 同步建号参数：系统身份固定「普通用户」、初始状态可配（enabled/pending）、可配默认业务角色 | `ldap_provision_mode` 随之废弃 |
| D16 | 同步建号**绝不复活**已存在且 `status != 1` 的账号 | 防「平台禁用 + AD 仍启用」被同步覆盖成启用 |
| D17 | 字段映射沿用「同步第三方用户」交互：左侧平台字段、右侧目录属性下拉 | 不手填、选项由探测得来 |
| D18 | 同步支持定时（关闭/每小时/每天 02:00/每周一 02:00），复用第三方同步调度器 | 不新造调度 |
| D19 | 定时同步也**不**自动禁用本地账号 | 只做「补新人 + 改资料」 |
| D20 | 存量账号归位：**只由同步**批量标 `ldap`（干跑 + 人工确认） | 归位只是改「来源」标记；不影响登录方式（D10 已修订） |
| D21 | 保护账号（`admin` 等）在 LDAP 全链路被忽略 | AD 里有同名 `admin` 就能进超管 |
| D22 | 保护账号：目录四条路径全跳过 + **不计入登录失败锁定** | 防超管被锁死（DoS）；「对 D10 豁免」一层随 D10 修订自动失效 |
| D23 | 同步建号：`users.role` 固定 `user`，权限由**业务角色**多选兑现 | 同步建号不该顺带给人管理员身份 |

## 5. 数据模型

### 5.1 新增列

```sql
-- db-prod/V232-add_user_auth_source.sql
ALTER TABLE ai_agent_users
  ADD COLUMN auth_source VARCHAR(16) NOT NULL DEFAULT 'local'
  COMMENT '账号来源: local=平台本地, ldap=目录同步建号, sso=SSO 同步（仅记录来源，不限制登录方式）'
  AFTER role;

CREATE INDEX idx_ai_agent_users_auth_source ON ai_agent_users (auth_source);
```

```sql
-- db-prod-pg/V130-add_user_auth_source.sql
ALTER TABLE ai_agent_users
  ADD COLUMN IF NOT EXISTS auth_source VARCHAR(16) NOT NULL DEFAULT 'local';
COMMENT ON COLUMN ai_agent_users.auth_source IS '账号来源: local=平台本地, ldap=目录同步建号, sso=SSO 同步（仅记录来源，不限制登录方式）';
CREATE INDEX IF NOT EXISTS idx_ai_agent_users_auth_source ON ai_agent_users (auth_source);
```

迁移**只加列不刷数据**：存量全部保持 `local`，由 D20 的同步归位与首次登录兜底负责改写。
`ALTER TABLE ADD COLUMN ... DEFAULT` 在 MySQL 8 与 PG 11+ 都是元数据级操作，不锁表复制。

### 5.2 登录日志表

```sql
-- db-prod/V232 与 db-prod-pg/V130 同批次创建
CREATE TABLE IF NOT EXISTS ai_agent_login_logs (
  id          BIGINT       NOT NULL AUTO_INCREMENT,
  user_id     INT          NULL COMMENT '认证通过且已匹配到本地账号时才有值',
  user_name   VARCHAR(64)  NOT NULL COMMENT '用户输入或映射得到的登录名（小写）',
  auth_method VARCHAR(16)  NOT NULL COMMENT 'local / sso / ldap / apikey',
  login_type  VARCHAR(16)  NULL COMMENT '子方式：ad / local / ldap',
  success     TINYINT      NOT NULL COMMENT '1 成功 / 0 失败',
  reason      VARCHAR(48)  NULL COMMENT '失败原因码，成功为 NULL',
  client_ip   VARCHAR(50)  NULL,
  user_agent  VARCHAR(255) NULL COMMENT '截断到 255 字节',
  detail      VARCHAR(500) NULL COMMENT '补充信息，如 sso loginType、LDAP 返回码',
  created_at  DATETIME     NOT NULL,
  PRIMARY KEY (id),
  KEY idx_login_logs_created (created_at),
  KEY idx_login_logs_user (user_name),
  KEY idx_login_logs_method (auth_method),
  KEY idx_login_logs_success (success)
);
```

写入**旁路化**：独立 session、失败只记 WARNING、**绝不影响登录结果**。
日志不能变成登录的单点故障。

容量参考：按每天 2000 次登录（含 API Key）估算，一年约 73 万行、约 120 MB，180 天保留期内完全可控。

### 5.3 配置项（`category='login'`，共 15 项新增 + 5 项既有键归组 = 20 项）

**平移 4 项**（只改 `category`，键名与值不动）：

| 键 | 原分组 | 默认值 |
| --- | --- | --- |
| `yovole_sso_enabled` | `other` | `false` |
| `hide_login_apikey` | `general` | `false` |
| `user_registration_enabled` | `general` | `false` |
| `password_expire_days` | `general` | `30` |

```sql
-- 归组（MySQL）
UPDATE system_configs SET category = 'login'
 WHERE `key` IN ('yovole_sso_enabled','hide_login_apikey','user_registration_enabled','password_expire_days');
```

**新增 18 项**：

| 键 | 默认值 | 类型 | 说明 |
| --- | --- | --- | --- |
| `ldap_enabled` | `false` | bool | 总开关。关闭时登录接口 403、Tab 隐藏、同步入口隐藏、定时任务注销 |
| `ldap_server_url` | `''` | str | `ldaps://dc.example.com:636`，只接受 `ldap://` / `ldaps://` |
| `ldap_base_dn` | `''` | str | `OU=总部,DC=example,DC=com` |
| `ldap_bind_dn` | `''` | str | `CN=ldap-laplace-svr-user,CN=ServiceAccounts,...` |
| `ldap_bind_password` | `''` | secret | `is_secret=1`，掩码回显、不改不覆盖（`config_service.py` 已有 `****` 跳过逻辑） |
| `ldap_tls_verify` | `false` | bool | `false` 时用 `ssl.CERT_NONE` |
| `ldap_timeout` | `10` | int | 秒，1–60 |
| `ldap_user_filter` | `(&(objectClass=user)(sAMAccountName={login}))` | str | `{login}` 占位符，替换值做 RFC4515 转义 |
| `ldap_attr_map` | 见下 | json | 见 5.3 |
| `ldap_provision_mode` | — | — | **已废弃**：登录不再建号，代码不读取（键保留仅为兼容历史数据） |
| `ldap_default_business_roles` | `[]` | json | 同步建号时分配的业务角色 ID 列表；`users.role` 恒为 `user`，见 D23 |
| `ldap_initial_status` | `enabled` | enum | `enabled`(1) / `pending`(2) |
| `ldap_refresh_profile_on_login` | — | — | **已废弃**：登录不再更新资料，补字段归同步 |
| `ldap_only_enabled_accounts` | `true` | bool | 读 `userAccountControl` 位 2（ACCOUNTDISABLE） |
| `ldap_protected_users` | ``（空） | csv | **只追加**；`admin` 由代码硬保护，默认无需填写 |
| `ldap_sync_schedule` | `off` | enum | `off` / `hourly` / `daily` / `weekly` |
| `ldap_sync_scope` | `both` | enum | `both` / `create_only` / `refresh_only` |
| `login_log_retention_days` | `180` | int | 登录日志保留天数，30–3650，每天凌晨清理 |

### 5.4 `ldap_attr_map` 结构

与「同步第三方用户」的 `field_map` + `extra_data_mappings` 同构：

```json
{
  "user_name": "sAMAccountName",
  "real_name": "displayName",
  "remark": "distinguishedName",
  "email": "mail",
  "extra_data": {
    "mobile": "telephoneNumber",
    "title": "title",
    "department": "department",
    "employee_id": "employeeID"
  }
}
```

- `user_name` **必填**，且同时决定登录框输入值去比哪个属性（`{login}` 由它推导，不再单独配置）。
- `remark` 选 `distinguishedName` 时，取 DN 中的 `OU=` 段拼成 `LDAP Sync: 技术中心 / 研发部` 写入。
- 值为空串或缺失表示不映射。

## 6. 接口

### 6.1 认证

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/portal/auth/ldap/login` | 匿名 | 目录认证 + 会话下发 |
| POST | `/api/portal/auth/ldap/test` | 管理员 | 测试连接（分四步报错） |
| POST | `/api/portal/auth/ldap/probe-attributes` | 管理员 | 读一条样例用户，返回可用属性 + 示例值 |

`/auth/config/public` 增加字段：

```json
{ "ldap_enabled": true, "ldap_login_available": true }
```

`ldap_login_available = ldap_enabled && 必填配置齐全`，前端据此决定是否渲染 LDAP Tab
（配置不齐时不渲染，避免「点了必然失败」的入口）。

### 6.2 同步

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/portal/management/ldap-users` | 管理员 | 列目录用户，标注已开通/资料不一致/目录已停用 |
| POST | `/api/portal/management/ldap-sync` | 管理员 | `mode=create\|refresh`，`user_names[]`，`role`，`dry_run` |
| GET | `/api/portal/management/ldap-sync-config` | 管理员 | 读同步配置 + 上次执行结果 |
| PUT | `/api/portal/management/ldap-sync-config` | 管理员 | 写周期/范围并注册定时任务 |

### 6.3 登录日志

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/portal/management/login-logs` | `element:user:view` | 分页查询，支持 `user_name` / `auth_method` / `success` / `reason` / `start` / `end` 筛选 |
| GET | `/api/portal/management/login-logs/export` | `element:user:view` | 导出 CSV（同样筛选条件，上限 5 万行） |

查询键走 `(created_at, id)` 复合游标，不用 `OFFSET` —— 登录日志持续写入，
深分页时 `LIMIT 50 OFFSET 100000` 会在业务高峰拖慢库。

请求体示例（`ldap-sync`）：

```json
{ "mode": "create", "user_names": ["wangmin","lichengze"],
  "role": "user", "role_ids": [3], "dry_run": false }
```

`role` 写 `users.role`（`user`/`admin`），`role_ids` 写业务角色关系（`ai_agent_user_role_relations`）——
与 `/sso-sync` 的 `SsoSyncRequest` 同构。

响应必须回传逐人结果，不能只回 `{"success": 2}`：

```json
{ "created": 2, "updated": 0, "skipped": [{"user_name":"admin","reason":"protected"}],
  "failed": [{"user_name":"zhouyang","reason":"email_conflict"}] }
```

## 7. 核心流程

### 7.1 LDAP 认证（`POST /auth/ldap/login`）

```
1. ldap_enabled != true                        → 403 LOGIN_DISABLED
2. 必填配置缺失                                 → 403 LOGIN_NOT_CONFIGURED
3. 用户名为空 / 密码为空                        → 401 BAD_CREDENTIAL（空密码绝不 bind）
4. 用户名小写化后 ∈ 保护账号（含硬编码 admin）    → 403 PROTECTED_ACCOUNT
5. is_login_locked(username) 且不在保护名单      → 429 TOO_MANY_REQUESTS
6. service bind（bind_dn + bind_password）      → 失败 = DIR_UNREACHABLE / BAD_CONFIG
7. 在 base_dn 子树下按 user_filter 检索，size_limit=2
   ├─ 0 条   → 401 BAD_CREDENTIAL（不区分「账号不存在」与「密码错」）
   └─ ≥2 条  → 500 FILTER_AMBIGUOUS（过滤器写宽了，记 ERROR 日志）
8. only_enabled_accounts 且该账号 UAC 停用      → 401 ACCOUNT_DISABLED_IN_DIR
9. 新建 Connection，用用户的 DN + 用户密码 bind  → 失败 = 401 BAD_CREDENTIAL
10. 映射属性 → 按 lower(user_name) 查本地账号
    ├─ 不存在            → 401 NOT_PROVISIONED（**不建号**，账号只由同步创建）
    ├─ status == 2 待审核 → 403 PENDING_REVIEW
    └─ status == 0 禁用   → 403 ACCOUNT_DISABLED（不复活）
11. ⚠️ 登录到此为止：**不写任何账号数据**（不改来源、不改姓名/邮箱/备注）
12. 若 two_factor_enabled → 返回 two_factor_required 临时票据（复用 create_2fa_pending_token）
13. 否则 create_portal_session + record_user_login
14. 审计：request.state.audit_reason = "<reason>"（成功为 None）
```

> **登录是只读的（D1/D20 修订）**：账号的创建与更新全部由「同步 LDAP 用户」负责。
> 登录只回答「这个人能不能进」，不产生任何数据变更 —— 除了 `last_login_at` 与登录日志。

第 9 步**必须新建连接**。复用第 6 步的 service 连接去验证用户密码，会把服务账号的
认证状态覆盖掉，后续请求行为不可预测。

第 3 步的空密码拦截是硬性要求：LDAP 协议里「空密码 bind」会被服务端当作 **unauthenticated
bind 并返回成功**，这是最典型的 LDAP 登录漏洞。

### 7.2 同步建号（登录不做这件事）

**复用 `AuthService.generate_api_key`**（`auth_service.py:74`）而不是裸写 INSERT ——
它已经处理了 API Key 生成、`status`、`extra_data`、`business_role_ids` 的同事务提交，
并且**显式拒绝** `dept_code` / `org_path`（正是 D14 要求的）。

需要给它加一个参数：

```python
auth_source: str = "local",   # 新增；LDAP 同步建号时传 "ldap"
```

不加就只能在建号后再 UPDATE，存在「账号已建、来源仍是 local」的半成品窗口 ——
归位名单、来源徽章、审计都会读到错的来源。

参数映射，任一步失败都回滚：

| `generate_api_key` 参数 | 取值 |
| --- | --- |
| `user_name` | 映射取值，**小写化**，超 50 字符截断 |
| `real_name` | 映射取值，超 50 截断；空则回落 `user_name` |
| `email` | 映射取值 → `normalize_email(strict=False)`；**唯一冲突时置空并记 WARNING**（共享邮箱不能把整条登录打死） |
| `extra_data` | `json.dumps({mobile,title,department,employee_id} 中有值的项)` |
| `remark` | `"LDAP Sync: " + OU 路径`（从 `distinguishedName` 解析），超 255 截断 |
| `role` | 固定 `"user"`（D23，不提供管理员选项） |
| `status` | `ldap_initial_status`（enabled→1 / pending→2） |
| `password` | **不传**（目录账号没有本地密码，D10） |
| `business_role_ids` | `ldap_default_business_roles`（默认空 = 不分配） |
| `dept_code` / `org_path` | **不传**（该函数会拒绝，D14） |
| `auth_source` | `"ldap"`（本次新增参数） |

建号后如遇唯一约束冲突（并发登录），重新按 `lower(user_name)` 查一次并按「已存在」分支处理。
另记一条应用日志 `ldap_jit_created user_name=... user_id=...`。

### 7.3 同步（手动）

- **create 模式**：只列未开通的人，已开通的置灰不可选；勾选后批量建号（复用 7.2 的建号函数），角色由弹窗底部下拉统一指定。
- **refresh 模式**：只列**与目录不一致**的已开通用户，展示「平台当前值 / 目录中的值」；覆盖 `real_name` / `email` / `extra_data` / `remark` 的 OU 文本，**不动 role、password_hash、status、dept_code、org_path**。
- 两种模式都跳过保护账号，并在结果里回报 `skipped: protected`。
- **模式二额外动作**：把「目录里存在且本地已开通」的 `auth_source='local'` 账号批量标成 `'ldap'`（D20），提供 `dry_run` 先出名单。

### 7.4 同步（定时）

复用第三方同步的机制，新增 `scheduler_service.reschedule_ldap_user_sync()`：

| 环节 | 复用点 |
| --- | --- |
| 周期换算 | 与 `UserSyncService.schedule_to_cron` 同构：`hourly→{minute:0}`、`daily→{hour:2,minute:0}`、`weekly→{day_of_week:'mon',hour:2,minute:0}` |
| 注册 | `scheduler_service.py:2545` 同结构，`job_id='system_ldap_user_sync'` |
| 防并发 | Redis 锁 `lock:system_ldap_user_sync:{YYYYMMDDHHmm}` |
| 防丢任务 | 启动时 + 每 30s 对账重新注册（`scheduler_service.py:2172` 已有对账循环） |
| 时区 | `get_cached_platform_timezone()` |

执行内容按 `ldap_sync_scope`：`both` = create + refresh + 归位；`create_only` / `refresh_only` 只跑对应部分。
**不做**目录缺失账号的禁用（D19）。

## 8. 安全设计

### 8.1 保护账号（D21/D22）

代码内硬编码：

```python
# app/services/ldap_service.py
BUILTIN_PROTECTED_USERS = frozenset({"admin"})

def protected_users(cfg_protected: str) -> frozenset[str]:
    extra = {x.strip().lower() for x in (cfg_protected or "").split(",") if x.strip()}
    return BUILTIN_PROTECTED_USERS | extra
```

四条路径统一调用同一个判定：

| 路径 | 命中保护账号时的行为 |
| --- | --- |
| LDAP 登录 | 403 `PROTECTED_ACCOUNT`，**不发起任何 bind** |
| 同步建号 | 跳过，结果里回报 `skipped: protected` |
| 同步覆盖 | 跳过，结果里回报 `skipped: protected` |
| 来源归位 | 跳过，`auth_source` 保持 `local` |

### 8.2 两条登录通道并存（D10 修订）

**不做「目录账号禁止本地密码」的限制。** 同一账号可以两条路都走：

| 入口 | 校验对象 | 说明 |
| --- | --- | --- |
| 「本地账号」Tab | 平台 `password_hash` | 没设过密码 → `error_no_password`「尚未设置密码」 |
| 「LDAP 登录」Tab | 目录里的域密码 | 本地只存账号名，不存域密码 |
| API Key | 平台签发凭证 | 与上面两条无关 |

`auth_source`（`local` / `ldap` / `sso`）**只记录账号从哪来**，不参与任何登录决策，
也不再拦截设密码 / 改密码 / 重置密码。

**已知代价**：AD 里停用某人后，他仍可用本地密码从「本地账号」Tab 进入 ——
目录停用不再自动封死本地通道。要让账号彻底失效，走同步或管理员手工禁用本地账号。

### 8.3 失败锁定

- LDAP 登录失败复用 `AuthService.record_login_failure`（键为 `username.lower()`）。
- **保护账号不写入失败计数、也不读锁定状态**（D22 第③层）。否则任何人拿 `admin` + 错密码
  连打即可把超管锁 15 分钟，循环攻击 = 永久瘫痪。
- Redis 不可用时沿用现有 fail-open 行为（`_login_guard_redis` 已实现）。

### 8.4 登录日志

四个登录入口统一调用 `LoginLogService.record(...)`，**所有方式、成功与失败一律记录**（含 API Key 成功）：

| 入口 | `auth_method` | 备注 |
| --- | --- | --- |
| `POST /auth/ldap/login` | `ldap` | 失败带 `reason`（见 §9） |
| `POST /auth/sso/login` | `sso` | `login_type` 记 `ad` / `local` |
| `POST /auth/login`（密码） | `local` | 含待审核、账号禁用、LDAP 账号被拦等分支 |
| `POST /auth/login`（API Key） | `apikey` | 成功与失败**都记**；量级靠保留期（默认 180 天）与索引控制，不靠丢记录 |
| `POST /auth/login/2fa` | `2fa` | 失败 `reason=2fa_failed`；**尽量记真实登录名**（票据里有 user_id），只在票据本身失效时才用 `(2fa_pending)` 占位。用独立的 `2fa` 而不是「沿用首次认证方式」：审计要能一眼看出「密码已过、卡在动态码」，而那一步的 auth_method 在票据里没存 |

硬性约束：

- **密码任何形式都不入库、不入日志**（original / masked / length 都不写）。
- `user_agent` 截断到 255 字节，不存完整指纹。
- 写入失败只记 `WARNING`，**不抛异常、不回滚、不影响登录**。
- 与 `AccessLogMiddleware` 并存：访问日志照旧记录 API 调用，登录日志只管登录事件，两者互补不重复。

## 9. 错误码与用户可见文案

| 内部码 | HTTP | 用户可见文案 |
| --- | --- | --- |
| `BAD_CREDENTIAL` | 401 | 用户名或密码错误 |
| `NOT_PROVISIONED` | 401 | 目录认证通过，但平台未开通该账号，请联系管理员同步开通 |
| `ACCOUNT_DISABLED` | 403 | 账户已被禁用，请联系管理员 |
| `ACCOUNT_DISABLED_IN_DIR` | 401 | 该账号已在企业目录中停用，请联系 IT |
| `PROTECTED_ACCOUNT` | 403 | 该账号不支持目录登录，请使用本地账号登录 |
| `DIR_UNREACHABLE` | 503 | 登录服务暂时不可用，请稍后重试或联系管理员 |
| `BAD_CONFIG` | 503 | 登录服务配置有误，请联系管理员 |
| `LOGIN_DISABLED` | 403 | LDAP 登录已关闭，请联系管理员 |
| `TOO_MANY_REQUESTS` | 429 | 登录失败次数过多，请在 N 分钟后重试 |
| `PENDING_REVIEW` | 403 | 账号正在审核中，请等待管理员审核通过后再登录 |

「口令错」与「账号不存在」对外必须同一文案，避免账号枚举。

## 10. 前端改动

| 文件 | 改动 |
| --- | --- |
| `views/SystemConfig.vue` | 新增 `login` 分组标签「登录选项」+ 图标；`getVisibleItems` 的 `general` order 数组移出三个键、新增 `login` 分支；LDAP 段的自定义控件（测试连接、字段映射、保护账号） |
| `views/Login.vue` | `LOGIN_TAB_OPTIONS` 增加 `{ id:'ldap', name:'LDAP 登录' }` 并置于首位；`config/public` 读 `ldap_login_available`；LDAP 表单与新失败文案 |
| `views/Users.vue` | 「更多」加「同步 LDAP 用户」；列表新增「来源」列；tab 栏加「登录日志」（D12） |
| `components/LdapUserSyncDrawer.vue` | **新建**，结构对齐 `ThirdPartyUserSyncDrawer.vue`（自动同步段 + 手动同步双模式 + 账号来源归位） |
| `components/SourceColumnPicker.vue` | 复用（若要支持「目录属性」数据源，抽出一层 `options` 入参） |
| `views/PersonalCenter.vue` | 目录账号的密码卡片改为「由企业目录管理」，禁用改密表单 |
| `views/Users.vue`（登录日志 tab） | 现有 tab 栏（用户列表 / 待审核 / 微信绑定）追加「登录日志」，挂 `<LoginLogPanel />` |

**开关与表单的联动**（用户明确要求）：`ldap_enabled` / `yovole_sso_enabled` 为 `false` 时，
对应配置段**整段不渲染**（不是置灰），收起时在总览表该行下方给一句引导文字。

## 11. 实施顺序

按可独立验证的增量推进，每步都能单独跑起来：

1. **迁移**：`auth_source` 列 + `ai_agent_login_logs` 表 + 15 项配置 + 5 项改 `category`。此时功能不可用，但参数页能看到「登录选项」分组。
2. **`ldap_service.py`**：连接、检索、bind 校验、属性映射、属性探测。先写单测，再用手工脚本打真实目录验证。
3. **登录日志**：`LoginLogService` + `GET /management/login-logs` + `Users.vue` 的「登录日志」tab。**这一步不依赖 LDAP**，可以先插到现有四个登录入口上，独立上线验证一轮。
4. **认证接口**：`/ldap/login` + `/config/public` 字段 + 登录页 Tab。此时能登录，但同步还没有。
5. **保护账号**：目录四条路径跳过、失败锁定豁免。
6. **同步建号 + 来源归位**（登录只读，不参与建号）。
7. **同步接口 + 抽屉**（手动双模式 + 来源归位干跑 + 业务角色多选）。
8. **定时同步**：`reschedule_ldap_user_sync` + 配置写接口。
9. **收尾**：`requirements.txt` 加 `ldap3`，重建镜像，端到端验收。

第 3 步故意排在 LDAP 之前：登录日志对现有 SSO / 本地账号登录同样有价值，
先上它可以尽早暴露「写入阻塞登录」「原因码缺失」这类问题，避免和 LDAP 的问题混在一起排查。

## 12. 测试计划

### 后端

`tests/api/portal/test_ldap_auth.py`（新，与现有 `test_auth.py` 同级）：

- 空密码不发起 bind（mock `ldap_service`，断言未调用 `bind`）
- 目录返回 0 条 → 401 且文案为「用户名或密码错误」
- 目录返回 2 条 → 500 `FILTER_AMBIGUOUS`
- 未开通 + `provision_mode=reject` → 401 `NOT_PROVISIONED`
- 未开通 + `provision_mode=jit` → 建号成功、`auth_source='ldap'`、`password_hash IS NULL`
- 目录认证通过但平台无该账号 → 401 `NOT_PROVISIONED`，且**不创建任何账号**
- 登录不改动账号字段（来源 / 姓名 / 邮箱 / 备注全不动）
- 保护账号 `admin` + 目录里存在同名 → 403，且未发起 bind
- 保护账号连续失败 10 次 → **不被锁定**（`is_login_locked` 为 False）
- `ldap_enabled=false` → 403
- 目录不可达 → 503，且 `reason=dir_unreachable`

`tests/api/portal/test_ldap_sync.py`（新，与 `test_agent_management.py` 同级）：

- create 模式跳过保护账号并回报 `skipped`
- refresh 模式不动 `role` / `password_hash` / `status` / `dept_code`
- 来源归位 `dry_run` 只出名单不落库
- 归位跳过保护账号与目录中不存在的账号

`tests/api/portal/test_login_logs.py`（新）：

- 四个登录入口成功/失败各写一条，`auth_method` 与 `reason` 正确
- 密码字段不出现在任何列（断言 `detail` / `user_agent` 不含明文密码）
- 日志写入抛异常时，登录接口仍返回正常结果（旁路化验证）
- 分页游标：连续翻页不重不漏

`tests/services/test_auth_source_guard.py`（新）：

- `auth_source='ldap'` 且设了本地密码 → `verify_user_password` 返回 success（两条通道并存）
- `auth_source='ldap'` 且无本地密码 → 返回 `error_no_password`（提示去设密码）

### 前端契约

`tests/frontend/test_ldap_login_contract.py`（新，写法参照现有 `test_sso_login_type_contract.py`）：

- `LOGIN_TAB_OPTIONS` 含 `ldap` 且顺序在第一
- `ldap_login_available=false` 时不渲染 LDAP Tab
- 参数页 `login` 分组存在且 `general` 的 order 数组不再含被移走的三个键

**回归范围**：`tests/api/portal/test_auth.py`、`tests/services/` 中 auth 相关用例、
`tests/frontend/test_login_*` 与 `test_sso_login_type_contract.py`（登录页契约）、
以及参数页布尔开关契约 `test_boolean_config_toggle_contract.py`（`hide_login_apikey` 等键换了分组）。

## 13. 风险与回滚

| 风险 | 缓解 |
| --- | --- |
| `ldap_enabled=true` 但配置错，所有人登不进 | 保存时校验四项必填；`ldap_login_available` 不满足则不渲染 Tab；后端 403 而非 500 |
| 存量归位把 214 人标成 `ldap`，本地密码失效 | 干跑预览；只标记「目录里存在」的人；`password_hash` 保留不删 |
| 目录抖动导致登录雪崩 | 超时 10s；失败区分 `dir_unreachable`；管理员可随时 `ldap_enabled=false` 保底（本地账号仍可登录） |
| 超管被锁死 | D22 三层保障 + 上线前确认 `admin` 有本地密码 |

**回滚**：`ldap_enabled=false` 立即关闭入口；`auth_source` 是新增列，回滚代码后不影响既有逻辑
（无需回滚数据）；迁移不回退。

## 14. 上线检查清单

1. `docker/Dockerfile` 已含 `ldap-utils`（现场排障用），`requirements.txt` 已含 `ldap3` → 镜像已重建。
2. 容器内能连通目录：`ldapsearch -H ldaps://dc.example.com:636 -D '<bind_dn>' -w '<pwd>' -b '<base_dn>' '(sAMAccountName=admin)'`。
3. `ai_agent_users` 中 `user_name='admin'` 的 `password_hash` **非空**（`SELECT user_name, LENGTH(password_hash) FROM ai_agent_users WHERE user_name='admin';`）。
4. 参数页「登录选项」：连接测试通过、字段映射探测到属性、保存成功。
5. 登录页出现「LDAP 登录」Tab，用真实域账号登录成功。
6. 未同步过的人用域账号登录 → 提示「请联系管理员同步开通」，且**库里不会多出账号**。
7. 断言 `admin` 仍可用**本地密码**登录，且 AD 中存在同名账号时无法用域密码登录平台超管。
8. 同步抽屉手动跑一次 `dry_run`，核对归位名单里没有 `admin` 与外部账号。
9. 用户管理的「登录日志」tab 能查到刚才几次登录（含一次故意失败的），失败原因显示为中文而非内部码。

## 15. 部署与运维注意

1. **必须重建镜像**：`requirements.txt` 新增 `ldap3`，不重建则后端 `ImportError` 起不来。
2. **参数页的「测试连接」在后端容器里执行**，不是用户浏览器所在机器 —— 容器到
   `dc.example.com:636` 的网络策略必须先通。
3. **关闭 LDAP 前请注意**：`ldap_enabled=false` 时目录账号（无本地密码）会全部被挡在门外，
   这是预期行为（宁可锁住也不放行）。做目录维护前建议先在参数页公告栏告知，
   并确认 `admin` 的本地密码可用。
4. 定时同步与「第三方用户同步」共用同一个 APScheduler 实例，两个任务互不影响；
   任一任务异常只影响自身，Redis 锁粒度按分钟隔离。
