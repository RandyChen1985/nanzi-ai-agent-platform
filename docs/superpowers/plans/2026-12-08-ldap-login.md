# LDAP / AD 目录登录接入 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 接入企业 AD 目录（`ldaps://`）作为登录方式，把「登录相关」配置收进新的「登录选项」分组，新增目录用户同步（手动 + 定时）与全平台登录日志。

**Architecture:** 认证走标准的两段 bind —— 先用服务账号在根 DN 下检索出用户 DN，再用用户自己的 DN + 密码重新 bind 验证；通过后复用现有 `_issue_portal_session_cookie` / 2FA / 权限聚合链路，只在最后一步与其它登录方式汇合。新增 `auth_source` 列作为「目录账号禁止本地密码」的判据，并对内置 `admin` 做三层硬保护。

**Tech Stack:** FastAPI + SQLAlchemy 2.x async + Pydantic 2、`ldap3`（纯 Python，同步库，需 `asyncio.to_thread`）、MySQL/PostgreSQL 双迁移、APScheduler（复用现有实例）、Vue 3 + TS + Tailwind。

> ## ⚠️ 已失效的段落（2026-12-08 修订，实施后按业务口径调整）
>
> 本计划是**执行当时的快照**，其中下列内容已被推翻，**不要照着实现**：
>
> | 原计划 | 现状 |
> | --- | --- |
> | Task 8 的 **JIT 首次登录自动建号**、`provision_mode=jit` 分支 | **登录不再建号**：认证通过但平台无账号 → 401 `NOT_PROVISIONED`。账号只由「同步 LDAP 用户」创建 |
> | Task 8 的 **`auth_source` 兜底归位**（登录时把 local 改成 ldap） | 归位只由同步执行（干跑 + 人工确认），登录是只读的 |
> | Task 11 的 **D10 拦截**（目录账号禁止本地密码 / 改密 / 重置） | **改为两条通道并存**：本地 Tab 校验 `password_hash`，LDAP Tab 校验域密码，`auth_source` 只记录来源 |
> | Task 11 的 **保护账号豁免 D10** | D10 已不存在，「豁免」这个概念随删 |
> | Task 17 参数页的账号策略（用户过滤器 / 字段映射 / 账号处理策略 / 保护账号） | 全部移到**同步抽屉**；参数页只保留连接信息 |
>
> 以 spec 的 D1 / D10 / D15 / D16 / D20 / D22 / D23 与本文档顶部的规格链接为准。

**规格：** [`docs/superpowers/specs/2026-12-08-ldap-login-design.md`](../specs/2026-12-08-ldap-login-design.md)
**原型：** [`prototypes/2026-12-08-ldap-login-options.html`](../../../prototypes/2026-12-08-ldap-login-options.html)

---

## 执行约定（先读这段）

1. **本项目禁止 Agent 自己 `git commit`**。每个 Task 以「跑测试 → 汇报改了哪些文件 + 验证结果」结束，提交由用户决定。计划里刻意**不写 commit 步骤**。
2. **不执行 `./dev.sh`、不跑部署脚本、不执行迁移 SQL**。迁移只新增 SQL 文件，是否执行由用户决定。
3. **测试连的是真实开发库，没有隔离**。造数据必须用可识别前缀（`ldaptest_` / `ldap_jit_`），清理时 `where(...)` 精确限定到本测试自己造的行。禁止无 `WHERE` 的 `delete()` —— `tests/conftest.py` 有钩子会直接抛错。
4. 后端测试：`pytest tests/api/portal/test_xxx.py -v`。前端契约：`pytest --confcutdir=tests/frontend tests/frontend/test_xxx.py`。类型检查：`cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`（**不要用 `pnpm exec vue-tsc`**）。
5. 迁移编号已确认：MySQL `V232`、PostgreSQL `V130`。**两套列名、索引名必须一致**。
6. 实施前先确认 `admin` 有本地密码：
   `SELECT user_name, LENGTH(password_hash) FROM ai_agent_users WHERE user_name='admin';` 结果必须 > 0。

---

## 文件结构（先锁定边界）

| 文件 | 职责 | 新建/修改 |
| --- | --- | --- |
| `db-prod/V232-add-ldap-login-and-auth-source.sql` | `auth_source` 列、登录日志表、22 项配置、4 项改组 | 新建 |
| `db-prod-pg/V130-add-ldap-login-and-auth-source.sql` | 同上（PG 语法） | 新建 |
| `app/models/user.py` | `User.auth_source` 列 + 3 个常量 | 修改 |
| `app/models/login_log.py` | 登录日志 ORM | 新建 |
| `app/services/login_log_service.py` | 写入（旁路化）/ 查询 / 清理 | 新建 |
| `app/services/ldap_service.py` | 连接、检索、bind 校验、属性映射、属性探测、保护账号判定 | 新建 |
| `app/services/auth_service.py` | `authenticate_ldap_user`、`verify_user_password` 拦截、`generate_api_key` 加参数 | 修改 |
| `app/services/ldap_sync_service.py` | 同步（create / refresh / 归位）与结果汇总 | 新建 |
| `app/api/portal/endpoints/auth.py` | `/ldap/login`、`/ldap/test`、`/ldap/probe-attributes`、公开配置字段 | 修改 |
| `app/api/portal/endpoints/management.py` | `/ldap-users`、`/ldap-sync`、`/ldap-sync-config`、`/login-logs` | 修改 |
| `app/services/ai/scheduler_service.py` | `reschedule_ldap_user_sync` + 执行体 | 修改 |
| `frontend/src/views/SystemConfig.vue` | 「登录选项」分组（5 段） | 修改 |
| `frontend/src/views/Login.vue` | LDAP Tab | 修改 |
| `frontend/src/views/Users.vue` | 「来源」列、同步入口、登录日志 tab | 修改 |
| `frontend/src/components/LdapUserSyncDrawer.vue` | 同步抽屉（自动 + 手动双模式） | 新建 |
| `frontend/src/components/LoginLogPanel.vue` | 登录日志查询面板 | 新建 |
| `frontend/src/views/PersonalCenter.vue` | 目录账号密码卡片 | 修改 |
| `requirements.txt` | `ldap3` | 修改 |

---

# Phase A · 迁移与配置归组

## Task 1: 数据库迁移（MySQL + PostgreSQL）

**Files:**
- Create: `db-prod/V232-add-ldap-login-and-auth-source.sql`
- Create: `db-prod-pg/V130-add-ldap-login-and-auth-source.sql`

- [ ] **Step 1: 写 MySQL 迁移**

```sql
-- V232: LDAP 登录 + 账号来源 + 登录日志 + 登录选项配置分组
-- 说明：只加列/建表/改 category，不刷历史数据。auth_source 存量一律 local，
--       由「同步归位」与「首次 LDAP 登录兜底」后续改写。

ALTER TABLE `ai_agent_users`
  ADD COLUMN `auth_source` VARCHAR(16) NOT NULL DEFAULT 'local'
  COMMENT '账号来源: local=平台本地, ldap=目录同步/自动建号, sso=SSO同步' AFTER `role`;

ALTER TABLE `ai_agent_users`
  ADD INDEX `idx_ai_agent_users_auth_source` (`auth_source`);

CREATE TABLE IF NOT EXISTS `ai_agent_login_logs` (
  `id`          BIGINT       NOT NULL AUTO_INCREMENT,
  `user_id`     INT          NULL COMMENT '认证通过且匹配到本地账号时才有值',
  `user_name`   VARCHAR(64)  NOT NULL COMMENT '登录名（小写归一）',
  `auth_method` VARCHAR(16)  NOT NULL COMMENT 'local/sso/ldap/apikey',
  `login_type`  VARCHAR(16)  NULL COMMENT '子方式: ad/local/ldap',
  `success`     TINYINT      NOT NULL COMMENT '1成功 0失败',
  `reason`      VARCHAR(48)  NULL COMMENT '失败原因码，成功为 NULL',
  `client_ip`   VARCHAR(50)  NULL,
  `user_agent`  VARCHAR(255) NULL,
  `detail`      VARCHAR(500) NULL,
  `created_at`  DATETIME     NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_login_logs_created` (`created_at`),
  KEY `idx_login_logs_user` (`user_name`),
  KEY `idx_login_logs_method` (`auth_method`),
  KEY `idx_login_logs_success` (`success`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录日志';

-- 既有登录相关配置归入 login 分组
UPDATE `system_configs` SET `category` = 'login'
 WHERE `key` IN ('yovole_sso_enabled','hide_login_apikey',
                 'user_registration_enabled','password_expire_days');

-- 新增 18 项（category='login'）
INSERT IGNORE INTO `system_configs` (`key`, `value`, `description`, `category`, `is_secret`) VALUES
('ldap_enabled','false','LDAP/AD 目录登录总开关。关闭时登录接口拒绝、登录页隐藏、同步入口隐藏','login',0),
('ldap_server_url','','目录服务地址，如 ldaps://10.20.30.11:636','login',0),
('ldap_base_dn','','用户与组织根 DN，如 OU=晋景新能,DC=evsgreenwise,DC=cn','login',0),
('ldap_bind_dn','','连接账号 DN，仅用于检索用户','login',0),
('ldap_bind_password','','连接账号密码','login',1),
('ldap_tls_verify','false','是否校验 LDAPS 证书。内网自签证书需关闭','login',0),
('ldap_timeout','10','目录连接与查询超时（秒）','login',0),
('ldap_user_filter','(&(objectClass=user)(sAMAccountName={login}))','用户检索过滤器，{login} 替换为输入的登录名','login',0),
('ldap_attr_map','{"user_name":"sAMAccountName","real_name":"displayName","remark":"distinguishedName","email":"mail","extra_data":{"mobile":"telephoneNumber","title":"title","department":"department","employee_id":"employeeID"}}','平台字段 ← 目录属性映射（JSON）','login',0),
('ldap_provision_mode','jit','认证通过但平台无账号时的处理: jit=自动建号 reject=拒绝','login',0),
('ldap_initial_status','enabled','JIT 建号的初始状态: enabled=直接启用 pending=待审核','login',0),
('ldap_default_business_roles','[]','JIT 建号时分配的业务角色 ID 列表（JSON 数组）','login',0),
('ldap_refresh_profile_on_login','true','每次登录用目录资料补空字段','login',0),
('ldap_only_enabled_accounts','true','只允许目录中被启用的账号登录','login',0),
('ldap_protected_users','','额外保护的用户名（逗号分隔）。admin 已由代码硬保护','login',0),
('ldap_sync_schedule','off','目录用户同步周期: off/hourly/daily/weekly','login',0),
('ldap_sync_scope','both','同步范围: both/create_only/refresh_only','login',0),
('login_log_retention_days','180','登录日志保留天数','login',0);
```

- [ ] **Step 2: 写 PostgreSQL 迁移**

```sql
-- V130: 同 V232（PostgreSQL）
ALTER TABLE ai_agent_users
  ADD COLUMN IF NOT EXISTS auth_source VARCHAR(16) NOT NULL DEFAULT 'local';
COMMENT ON COLUMN ai_agent_users.auth_source IS '账号来源: local=平台本地, ldap=目录同步/自动建号, sso=SSO同步';
CREATE INDEX IF NOT EXISTS idx_ai_agent_users_auth_source ON ai_agent_users (auth_source);

CREATE TABLE IF NOT EXISTS ai_agent_login_logs (
  id          BIGSERIAL    PRIMARY KEY,
  user_id     INTEGER      NULL,
  user_name   VARCHAR(64)  NOT NULL,
  auth_method VARCHAR(16)  NOT NULL,
  login_type  VARCHAR(16)  NULL,
  success     SMALLINT     NOT NULL,
  reason      VARCHAR(48)  NULL,
  client_ip   VARCHAR(50)  NULL,
  user_agent  VARCHAR(255) NULL,
  detail      VARCHAR(500) NULL,
  created_at  TIMESTAMP    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_logs_created ON ai_agent_login_logs (created_at);
CREATE INDEX IF NOT EXISTS idx_login_logs_user ON ai_agent_login_logs (user_name);
CREATE INDEX IF NOT EXISTS idx_login_logs_method ON ai_agent_login_logs (auth_method);
CREATE INDEX IF NOT EXISTS idx_login_logs_success ON ai_agent_login_logs (success);

UPDATE system_configs SET category = 'login'
 WHERE key IN ('yovole_sso_enabled','hide_login_apikey',
               'user_registration_enabled','password_expire_days');

INSERT INTO system_configs (key, value, description, category, is_secret) VALUES
('ldap_enabled','false','LDAP/AD 目录登录总开关','login',FALSE),
('ldap_server_url','','目录服务地址','login',FALSE),
('ldap_base_dn','','用户与组织根 DN','login',FALSE),
('ldap_bind_dn','','连接账号 DN','login',FALSE),
('ldap_bind_password','','连接账号密码','login',TRUE),
('ldap_tls_verify','false','是否校验 LDAPS 证书','login',FALSE),
('ldap_timeout','10','连接与查询超时（秒）','login',FALSE),
('ldap_user_filter','(&(objectClass=user)(sAMAccountName={login}))','用户检索过滤器','login',FALSE),
('ldap_attr_map','{"user_name":"sAMAccountName","real_name":"displayName","remark":"distinguishedName","email":"mail","extra_data":{"mobile":"telephoneNumber","title":"title","department":"department","employee_id":"employeeID"}}','字段映射','login',FALSE),
('ldap_provision_mode','jit','无账号时: jit/reject','login',FALSE),
('ldap_initial_status','enabled','JIT 初始状态','login',FALSE),
('ldap_default_business_roles','[]','JIT 默认业务角色','login',FALSE),
('ldap_refresh_profile_on_login','true','登录补空字段','login',FALSE),
('ldap_only_enabled_accounts','true','只允许启用账号','login',FALSE),
('ldap_protected_users','','额外保护的用户名','login',FALSE),
('ldap_sync_schedule','off','同步周期','login',FALSE),
('ldap_sync_scope','both','同步范围','login',FALSE),
('login_log_retention_days','180','登录日志保留天数','login',FALSE)
ON CONFLICT (key) DO NOTHING;
```

- [ ] **Step 3: 自检两份迁移的一致性**

人工核对：列数、列名、索引名、18 个配置键在两份文件中完全一致。
特别检查 `ldap_attr_map` 的 JSON 字符串在 MySQL 与 PG 里都没有被转义破坏。

- [ ] **Step 4: 汇报**

列出两个新文件路径 + 18 个配置键清单，等用户决定何时执行迁移。

---

## Task 2: ORM 与配置读取封装

**Files:**
- Modify: `app/models/user.py:15-47`
- Create: `app/models/login_log.py`
- Create: `app/services/ldap_config.py`
- Test: `tests/services/test_ldap_config.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_ldap_config.py
import pytest
from app.services.ldap_config import LdapConfig, load_ldap_config


@pytest.mark.asyncio
async def test_load_ldap_config_defaults_when_missing():
    """未配置时所有字段回落到默认值，且 enabled=False。"""
    cfg = await load_ldap_config()
    assert isinstance(cfg, LdapConfig)
    assert cfg.enabled is False
    assert cfg.timeout == 10
    assert cfg.provision_mode == "jit"
    assert cfg.initial_status == "enabled"
    assert cfg.attr_map["user_name"] == "sAMAccountName"


def test_ldap_config_missing_required_fields():
    """必填未配齐时 missing_required 列出字段名，用于前端藏 Tab。"""
    cfg = LdapConfig(enabled=True, server_url="", base_dn="", bind_dn="", bind_password="")
    assert set(cfg.missing_required()) == {"ldap_server_url", "ldap_base_dn", "ldap_bind_dn", "ldap_bind_password"}


def test_ldap_config_parse_server_url():
    cfg = LdapConfig(server_url="ldaps://10.20.30.11:636")
    assert cfg.parse_server() == ("10.20.30.11", 636, True)

    cfg2 = LdapConfig(server_url="ldap://10.20.30.11")
    assert cfg2.parse_server() == ("10.20.30.11", 389, False)


def test_protected_users_always_contains_admin():
    cfg = LdapConfig(protected_users="root, Ops-Svc")
    assert "admin" in cfg.protected_users_set()
    assert "root" in cfg.protected_users_set()
    assert "ops-svc" in cfg.protected_users_set()
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/services/test_ldap_config.py -v`
Expected: FAIL —— `ModuleNotFoundError: No module named 'app.services.ldap_config'`

- [ ] **Step 3: 加 ORM 列与常量**

`app/models/user.py`，在 `role` 列之后加：

```python
    # 账号来源。D10：auth_source='ldap' 的账号禁止在平台设/用本地密码，
    # 否则 AD 停用后仍能从「本地账号」Tab 登录，绕过目录。
    AUTH_SOURCE_LOCAL = "local"
    AUTH_SOURCE_LDAP = "ldap"
    AUTH_SOURCE_SSO = "sso"

    auth_source = Column(
        String(16),
        nullable=False,
        default=AUTH_SOURCE_LOCAL,
        server_default=AUTH_SOURCE_LOCAL,
        index=True,
        comment="账号来源: local=平台本地, ldap=目录同步/自动建号, sso=SSO同步",
    )
```

> 注意：类属性常量与 `Column` 同名会冲突，**常量名带 `AUTH_SOURCE_` 前缀**（如上），不要写成 `LOCAL = "local"` 后又在实例上读 `user.LOCAL`。

`app/models/login_log.py`：

```python
from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, SmallInteger, String

from app.core.orm import Base


class LoginLog(Base):
    """登录日志。所有登录方式、成功与失败一律记录（D12）。

    独立于 ai_agent_access_logs：那边的 request_params 会脱敏，
    失败原因落不进去，且量级差两个数量级。
    """

    __tablename__ = "ai_agent_login_logs"

    id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, nullable=True, comment="认证通过且匹配到本地账号时才有值")
    user_name = Column(String(64), nullable=False, index=True, comment="登录名（小写归一）")
    auth_method = Column(String(16), nullable=False, index=True, comment="local/sso/ldap/apikey")
    login_type = Column(String(16), nullable=True, comment="子方式: ad/local/ldap")
    success = Column(SmallInteger, nullable=False, index=True, comment="1成功 0失败")
    reason = Column(String(48), nullable=True, comment="失败原因码，成功为 NULL")
    client_ip = Column(String(50), nullable=True)
    user_agent = Column(String(255), nullable=True)
    detail = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now, index=True)
```

- [ ] **Step 4: 写配置封装**

`app/services/ldap_config.py`：

```python
"""LDAP 配置的读取与解析。

所有 ldap_* 配置都是 category='login' 的单值键（D7：只支持单套目录）。
这里集中做「DB 字符串 → 结构化对象」的转换，避免各调用点各自解析出不同语义。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from app.services.config_service import ConfigService

logger = logging.getLogger(__name__)

#: 内置硬保护的账号。不随配置变化 —— 配置被误清空也不能失守（D21）。
BUILTIN_PROTECTED_USERS = frozenset({"admin"})

#: 平台用户表里可映射的核心字段（与「同步第三方用户」同构）
CORE_FIELDS = ("user_name", "real_name", "remark", "email")

DEFAULT_ATTR_MAP = {
    "user_name": "sAMAccountName",
    "real_name": "displayName",
    "remark": "distinguishedName",
    "email": "mail",
    "extra_data": {
        "mobile": "telephoneNumber",
        "title": "title",
        "department": "department",
        "employee_id": "employeeID",
    },
}


def _as_bool(raw: Optional[str], default: bool) -> bool:
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("true", "1", "yes", "on")


def _as_int(raw: Optional[str], default: int, lo: int, hi: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


@dataclass
class LdapConfig:
    enabled: bool = False
    server_url: str = ""
    base_dn: str = ""
    bind_dn: str = ""
    bind_password: str = ""
    tls_verify: bool = False
    timeout: int = 10
    user_filter: str = "(&(objectClass=user)(sAMAccountName={login}))"
    attr_map: Dict = field(default_factory=lambda: dict(DEFAULT_ATTR_MAP))
    provision_mode: str = "jit"
    initial_status: str = "enabled"
    default_business_roles: List[int] = field(default_factory=list)
    refresh_profile_on_login: bool = True
    only_enabled_accounts: bool = True
    protected_users: str = ""
    sync_schedule: str = "off"
    sync_scope: str = "both"

    # ---- 派生 ----

    def parse_server(self) -> Tuple[str, int, bool]:
        """返回 (host, port, use_ssl)。非法地址抛 ValueError。"""
        raw = (self.server_url or "").strip()
        if not raw:
            raise ValueError("ldap_server_url 未配置")
        parsed = urlparse(raw if "//" in raw else f"//{raw}")
        scheme = (parsed.scheme or "ldaps").lower()
        if scheme not in ("ldap", "ldaps"):
            raise ValueError(f"ldap_server_url 协议不支持: {scheme!r}")
        host = parsed.hostname
        if not host:
            raise ValueError(f"ldap_server_url 解析不出主机: {raw!r}")
        use_ssl = scheme == "ldaps"
        port = parsed.port or (636 if use_ssl else 389)
        return host, int(port), use_ssl

    def missing_required(self) -> List[str]:
        """返回缺失的必填项键名，用于前端决定是否渲染登录 Tab。"""
        missing = []
        if not (self.server_url or "").strip():
            missing.append("ldap_server_url")
        if not (self.base_dn or "").strip():
            missing.append("ldap_base_dn")
        if not (self.bind_dn or "").strip():
            missing.append("ldap_bind_dn")
        if not (self.bind_password or "").strip():
            missing.append("ldap_bind_password")
        return missing

    def protected_users_set(self) -> frozenset:
        extra = {
            item.strip().lower()
            for item in (self.protected_users or "").split(",")
            if item.strip()
        }
        return BUILTIN_PROTECTED_USERS | extra

    def is_protected(self, user_name: str) -> bool:
        return (user_name or "").strip().lower() in self.protected_users_set()

    def extra_field_map(self) -> Dict[str, str]:
        raw = self.attr_map.get("extra_data") or {}
        return {k: v for k, v in raw.items() if v}

    def search_attr(self) -> str:
        return (self.attr_map.get("user_name") or "sAMAccountName").strip()


def _parse_attr_map(raw: Optional[str]) -> Dict:
    if not raw:
        return dict(DEFAULT_ATTR_MAP)
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("ldap_attr_map 不是合法 JSON，回落默认映射: %r", raw[:120])
        return dict(DEFAULT_ATTR_MAP)
    merged = dict(DEFAULT_ATTR_MAP)
    merged.update({k: v for k, v in data.items() if k in ("user_name", "real_name", "remark", "email")})
    extra = data.get("extra_data")
    if isinstance(extra, dict):
        merged["extra_data"] = {k: v for k, v in extra.items() if v}
    return merged


async def load_ldap_config() -> LdapConfig:
    """从 ConfigService 读取并结构化。任一键缺失都回落默认值，不抛异常。"""
    keys = (
        "ldap_enabled", "ldap_server_url", "ldap_base_dn", "ldap_bind_dn",
        "ldap_bind_password", "ldap_tls_verify", "ldap_timeout", "ldap_user_filter",
        "ldap_attr_map", "ldap_provision_mode", "ldap_initial_status",
        "ldap_default_business_roles", "ldap_refresh_profile_on_login",
        "ldap_only_enabled_accounts", "ldap_protected_users",
        "ldap_sync_schedule", "ldap_sync_scope",
    )
    raw: Dict[str, str] = {}
    for key in keys:
        value = await ConfigService.get(key)
        if value is not None:
            raw[key] = value

    try:
        roles = json.loads(raw.get("ldap_default_business_roles") or "[]")
        if not isinstance(roles, list):
            roles = []
        roles = [int(x) for x in roles]
    except (TypeError, ValueError):
        roles = []

    return LdapConfig(
        enabled=_as_bool(raw.get("ldap_enabled"), False),
        server_url=(raw.get("ldap_server_url") or "").strip(),
        base_dn=(raw.get("ldap_base_dn") or "").strip(),
        bind_dn=(raw.get("ldap_bind_dn") or "").strip(),
        bind_password=raw.get("ldap_bind_password") or "",
        tls_verify=_as_bool(raw.get("ldap_tls_verify"), False),
        timeout=_as_int(raw.get("ldap_timeout"), 10, 1, 60),
        user_filter=(raw.get("ldap_user_filter") or DEFAULT_ATTR_MAP and raw.get("ldap_user_filter"))
        or "(&(objectClass=user)(sAMAccountName={login}))",
        attr_map=_parse_attr_map(raw.get("ldap_attr_map")),
        provision_mode=(raw.get("ldap_provision_mode") or "jit").strip().lower(),
        initial_status=(raw.get("ldap_initial_status") or "enabled").strip().lower(),
        default_business_roles=roles,
        refresh_profile_on_login=_as_bool(raw.get("ldap_refresh_profile_on_login"), True),
        only_enabled_accounts=_as_bool(raw.get("ldap_only_enabled_accounts"), True),
        protected_users=raw.get("ldap_protected_users") or "",
        sync_schedule=(raw.get("ldap_sync_schedule") or "off").strip().lower(),
        sync_scope=(raw.get("ldap_sync_scope") or "both").strip().lower(),
    )
```

- [ ] **Step 5: 跑测试**

Run: `pytest tests/services/test_ldap_config.py -v`
Expected: 4 passed

- [ ] **Step 6: 汇报**

---

# Phase B · 登录日志（不依赖 LDAP，可先独立上线）

## Task 3: 登录日志服务

**Files:**
- Create: `app/services/login_log_service.py`
- Test: `tests/services/test_login_log_service.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_login_log_service.py
import pytest
from sqlalchemy import select, delete

from app.core.orm import AsyncSessionLocal
from app.models.login_log import LoginLog
from app.services.login_log_service import LoginLogService

PREFIX = "ldaptest_log_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(LoginLog).where(LoginLog.user_name.like(f"{PREFIX}%")))
        await s.commit()


@pytest.mark.asyncio
async def test_record_success_and_failure():
    await _cleanup()
    await LoginLogService.record(
        user_name=f"{PREFIX}alice", auth_method="ldap", success=True, client_ip="10.0.0.1"
    )
    await LoginLogService.record(
        user_name=f"{PREFIX}alice", auth_method="ldap", success=False,
        reason="bad_credential", client_ip="10.0.0.1",
    )
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            select(LoginLog).where(LoginLog.user_name == f"{PREFIX}alice").order_by(LoginLog.id)
        )).scalars().all()
    assert len(rows) == 2
    assert rows[0].success == 1 and rows[0].reason is None
    assert rows[1].success == 0 and rows[1].reason == "bad_credential"
    await _cleanup()


@pytest.mark.asyncio
async def test_record_swallows_errors(monkeypatch):
    """写入失败绝不影响登录：record 不向上抛。"""
    class Boom:
        def __init__(self, *a, **kw):
            raise RuntimeError("db down")

    monkeypatch.setattr("app.services.login_log_service.AsyncSessionLocal", Boom)
    # 不抛异常即通过
    await LoginLogService.record(user_name="x", auth_method="local", success=True)


@pytest.mark.asyncio
async def test_user_name_normalized_lowercase():
    await _cleanup()
    await LoginLogService.record(user_name=f"{PREFIX}Alice", auth_method="local", success=True)
    async with AsyncSessionLocal() as s:
        row = (await s.execute(
            select(LoginLog).where(LoginLog.user_name == f"{PREFIX}alice")
        )).scalar_one()
    assert row.user_name == f"{PREFIX}alice"
    await _cleanup()
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/services/test_login_log_service.py -v`
Expected: FAIL —— `ModuleNotFoundError`

- [ ] **Step 3: 实现**

```python
# app/services/login_log_service.py
"""登录日志写入与查询（D12）。

写入是**旁路**：独立 session、任何异常只记 WARNING、绝不向上抛。
登录是主链路，日志不能变成它的单点故障。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, select

from app.core.orm import AsyncSessionLocal
from app.models.login_log import LoginLog

logger = logging.getLogger(__name__)

MAX_UA_BYTES = 255
MAX_DETAIL_BYTES = 500


def _clip(value: Optional[str], max_bytes: int) -> Optional[str]:
    if not value:
        return None
    raw = str(value).replace("\x00", "")
    encoded = raw.encode("utf-8")
    if len(encoded) <= max_bytes:
        return raw
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


class LoginLogService:
    @staticmethod
    async def record(
        *,
        user_name: str,
        auth_method: str,
        success: bool,
        user_id: Optional[int] = None,
        login_type: Optional[str] = None,
        reason: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> None:
        """写一条登录日志。失败不抛异常、不改写返回值。"""
        try:
            async with AsyncSessionLocal() as session:
                session.add(
                    LoginLog(
                        user_id=user_id,
                        user_name=(user_name or "").strip().lower()[:64],
                        auth_method=auth_method,
                        login_type=login_type,
                        success=1 if success else 0,
                        reason=None if success else (reason or None),
                        client_ip=(client_ip or None),
                        user_agent=_clip(user_agent, MAX_UA_BYTES),
                        detail=_clip(detail, MAX_DETAIL_BYTES),
                        created_at=datetime.now(),
                    )
                )
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - 旁路，绝不能影响登录
            logger.warning("写入登录日志失败（不影响登录）: user=%s method=%s err=%r",
                           user_name, auth_method, exc)

    @staticmethod
    async def query(
        *,
        user_name: Optional[str] = None,
        auth_method: Optional[str] = None,
        success: Optional[bool] = None,
        reason: Optional[str] = None,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        cursor_id: Optional[int] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """按条件分页查询。游标分页（id 倒序），不用 OFFSET。"""
        limit = max(1, min(200, limit))
        async with AsyncSessionLocal() as session:
            stmt = select(LoginLog)
            if user_name:
                keyword = f"%{user_name.strip().lower()}%"
                stmt = stmt.where(LoginLog.user_name.like(keyword))
            if auth_method:
                stmt = stmt.where(LoginLog.auth_method == auth_method)
            if success is not None:
                stmt = stmt.where(LoginLog.success == (1 if success else 0))
            if reason:
                stmt = stmt.where(LoginLog.reason == reason)
            if start:
                stmt = stmt.where(LoginLog.created_at >= start)
            if end:
                stmt = stmt.where(LoginLog.created_at <= end)
            if cursor_id:
                stmt = stmt.where(LoginLog.id < cursor_id)

            rows = (
                await session.execute(stmt.order_by(LoginLog.id.desc()).limit(limit + 1))
            ).scalars().all()

            has_more = len(rows) > limit
            page = rows[:limit]
            return {
                "items": [
                    {
                        "id": r.id,
                        "user_id": r.user_id,
                        "user_name": r.user_name,
                        "auth_method": r.auth_method,
                        "login_type": r.login_type,
                        "success": bool(r.success),
                        "reason": r.reason,
                        "client_ip": r.client_ip,
                        "user_agent": r.user_agent,
                        "detail": r.detail,
                        "created_at": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else None,
                    }
                    for r in page
                ],
                "next_cursor": page[-1].id if (has_more and page) else None,
            }

    @staticmethod
    async def purge_expired(retention_days: int) -> int:
        """删除超过保留期的记录，返回删除行数。"""
        days = max(1, min(3650, int(retention_days)))
        cutoff = datetime.now() - timedelta(days=days)
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                delete(LoginLog).where(LoginLog.created_at < cutoff)
            )
            await session.commit()
            return int(result.rowcount or 0)
```

- [ ] **Step 4: 跑测试**

Run: `pytest tests/services/test_login_log_service.py -v`
Expected: 3 passed

- [ ] **Step 5: 汇报**

---

## Task 4: 接入四个登录入口

**Files:**
- Modify: `app/api/portal/endpoints/auth.py`（`/login` 两个分支、`/sso/login`、`/login/2fa`）
- Test: `tests/api/portal/test_login_logs.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/portal/test_login_logs.py
import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.login_log import LoginLog

PREFIX = "ldaptest_lg_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(LoginLog).where(LoginLog.user_name.like(f"{PREFIX}%")))
        await s.commit()


@pytest.mark.asyncio
async def test_local_login_failure_is_logged(client: AsyncClient):
    await _cleanup()
    resp = await client.post(
        "/api/portal/auth/login",
        json={"username": f"{PREFIX}nobody", "password": "wrong-pass-123"},
    )
    assert resp.status_code in (401, 403)
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            select(LoginLog).where(LoginLog.user_name == f"{PREFIX}nobody")
        )).scalars().all()
    assert len(rows) == 1
    assert rows[0].auth_method == "local"
    assert rows[0].success == 0
    await _cleanup()


@pytest.mark.asyncio
async def test_api_key_failure_is_logged(client: AsyncClient):
    await _cleanup()
    resp = await client.post("/api/portal/auth/login", json={"api_key": "invalid_key_ldaptest"})
    assert resp.status_code == 401
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(
            select(LoginLog).where(LoginLog.auth_method == "apikey").order_by(LoginLog.id.desc()).limit(1)
        )).scalars().all()
    assert rows and rows[0].success == 0
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/api/portal/test_login_logs.py -v`
Expected: FAIL —— 查不到日志行

- [ ] **Step 3: 在 `/login` 的 API Key 分支记录**

`auth.py` 的 `login()` 中，API Key 校验失败处（`detail="无效的 API Key"` 之前）：

```python
        user = await AuthService.verify_api_key(request.api_key, db=db)
        if not user:
            await LoginLogService.record(
                user_name=(request.api_key or "")[:16] or "unknown",
                auth_method="apikey",
                success=False,
                reason="invalid_api_key",
                client_ip=_client_ip(http_request),
                user_agent=http_request.headers.get("user-agent"),
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的 API Key")

        # 成功也要记（D12：所有方式、成功与失败一律记录）
        await LoginLogService.record(
            user_name=user.get("user_name") or "",
            user_id=int(user["user_id"]) if user.get("user_id") else None,
            auth_method="apikey",
            success=True,
            client_ip=_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
        )
```

- [ ] **Step 4: 在 `/login` 的密码分支记录**

在 `result = await AuthService.verify_user_password(...)` 之后、各分支返回之前插入统一记录：

```python
        result = await AuthService.verify_user_password(request.username, password, db=db)
        if result["status"] == "fail":
            await AuthService.record_login_failure(request.username)
        await LoginLogService.record(
            user_name=request.username,
            user_id=int(result["user"]["user_id"]) if result.get("user") else None,
            auth_method="local",
            success=(result["status"] == "success"),
            reason=None if result["status"] == "success" else result["status"],
            client_ip=_client_ip(http_request),
            user_agent=http_request.headers.get("user-agent"),
        )
```

- [ ] **Step 5: 在 `/sso/login` 入口记录**

在 `result = await AuthService.authenticate_sso_user(...)` 之后：

```python
    await LoginLogService.record(
        user_name=request.username,
        user_id=int(result["user"]["user_id"]) if result.get("user") else None,
        auth_method="sso",
        login_type=request.login_type or sso_login_capabilities()["default_type"],
        success=(result["status"] == "success"),
        reason=None if result["status"] == "success" else result["status"],
        client_ip=_client_ip(http_request),
        user_agent=http_request.headers.get("user-agent"),
    )
```

- [ ] **Step 6: 加 `_client_ip` 辅助函数**

在 `auth.py` 顶部工具区加（复用现有 `AuthService.resolve_client_ip`）：

```python
def _client_ip(request: Request) -> str:
    """取真实客户端 IP。登录日志与失败锁定共用同一套判定，避免两处口径不一致。"""
    try:
        return AuthService.resolve_client_ip(request) or ""
    except Exception:  # noqa: BLE001 - 记录日志用的辅助，不能反过来影响登录
        return request.client.host if request.client else ""
```

- [ ] **Step 7: 导入**

`auth.py` 顶部加：

```python
from app.services.login_log_service import LoginLogService
```

- [ ] **Step 8: 跑测试**

Run: `pytest tests/api/portal/test_login_logs.py -v`
Expected: 2 passed

- [ ] **Step 9: 回归认证测试**

Run: `pytest tests/api/portal/test_auth.py -v`
Expected: 全 passed（若原本就有失败，记录基线后只对比新增失败）

- [ ] **Step 10: 汇报**

---

## Task 5: 登录日志查询接口 + 前端 tab

**Files:**
- Modify: `app/api/portal/endpoints/management.py`
- Create: `frontend/src/components/LoginLogPanel.vue`
- Modify: `frontend/src/views/Users.vue`
- Test: `tests/api/portal/test_login_logs_api.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/portal/test_login_logs_api.py
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_list_login_logs_requires_permission(client: AsyncClient, valid_api_key: str):
    """普通用户没有 element:user:view，应 403。"""
    resp = await client.get("/api/portal/management/login-logs", headers={"X-API-Key": valid_api_key})
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_list_login_logs_ok(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/login-logs?limit=10",
        headers={"X-API-Key": admin_api_key},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "items" in data and "next_cursor" in data
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/api/portal/test_login_logs_api.py -v`
Expected: FAIL —— 404

- [ ] **Step 3: 实现查询端点**

`management.py` 追加：

```python
class LoginLogQuery(BaseModel):
    user_name: Optional[str] = None
    auth_method: Optional[str] = None
    success: Optional[bool] = None
    reason: Optional[str] = None
    start: Optional[str] = None       # "YYYY-MM-DD HH:MM:SS"
    end: Optional[str] = None
    cursor_id: Optional[int] = None
    limit: int = 50


@router.get("/login-logs", summary="查询登录日志")
async def list_login_logs(
    user_name: Optional[str] = None,
    auth_method: Optional[str] = None,
    success: Optional[bool] = None,
    reason: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    cursor_id: Optional[int] = None,
    limit: int = 50,
    admin: dict = Depends(require_permission("element", "element:user:view")),
):
    from datetime import datetime as _dt

    from app.services.login_log_service import LoginLogService

    def _parse(raw: Optional[str]):
        if not raw:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return _dt.strptime(raw, fmt)
            except ValueError:
                continue
        return None

    data = await LoginLogService.query(
        user_name=user_name,
        auth_method=auth_method,
        success=success,
        reason=reason,
        start=_parse(start),
        end=_parse(end),
        cursor_id=cursor_id,
        limit=limit,
    )
    return {"status": "success", "data": data}


@router.get("/login-logs/export", summary="导出登录日志 CSV")
async def export_login_logs(
    user_name: Optional[str] = None,
    auth_method: Optional[str] = None,
    success: Optional[bool] = None,
    reason: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    admin: dict = Depends(require_permission("element", "element:user:view")),
):
    """导出 CSV。上限 5 万行，超出只导出最新 5 万并提示。"""
    import csv
    import io
    from datetime import datetime as _dt

    from fastapi.responses import StreamingResponse

    from app.services.login_log_service import LoginLogService

    def _parse(raw: Optional[str]):
        if not raw:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return _dt.strptime(raw, fmt)
            except ValueError:
                continue
        return None

    rows = []
    cursor = None
    while len(rows) < 50000:
        page = await LoginLogService.query(
            user_name=user_name, auth_method=auth_method, success=success, reason=reason,
            start=_parse(start), end=_parse(end), cursor_id=cursor, limit=200,
        )
        rows.extend(page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break

    buffer = io.StringIO()
    buffer.write("\ufeff")  # BOM：Excel 直接双击打开不乱码
    writer = csv.writer(buffer)
    writer.writerow(["时间", "用户", "方式", "结果", "原因", "IP", "客户端"])
    for row in rows:
        writer.writerow([
            row["created_at"], row["user_name"], row["auth_method"],
            "成功" if row["success"] else "失败", row["reason"] or "",
            row["client_ip"] or "", row["user_agent"] or "",
        ])
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="login-logs.csv"'},
    )
```

- [ ] **Step 4: 跑接口测试**

Run: `pytest tests/api/portal/test_login_logs_api.py -v`
Expected: 2 passed

- [ ] **Step 5: 写前端面板组件**

`frontend/src/components/LoginLogPanel.vue` 结构（照原型 ⑤）：

```vue
<template>
  <div class="space-y-4">
    <!-- 筛选条 -->
    <div class="flex flex-wrap items-center gap-2">
      <input v-model="filters.user_name" placeholder="搜索用户名" class="..." @keyup.enter="reload" />
      <select v-model="filters.auth_method" class="...">
        <option value="">全部方式</option>
        <option value="ldap">LDAP 登录</option>
        <option value="sso">SSO 登录</option>
        <option value="local">本地账号</option>
        <option value="apikey">API Key</option>
      </select>
      <select v-model="filters.success" class="...">
        <option value="">全部结果</option>
        <option :value="true">仅成功</option>
        <option :value="false">仅失败</option>
      </select>
      <select v-model="filters.reason" class="...">
        <option value="">失败原因：全部</option>
        <option v-for="r in REASON_OPTIONS" :key="r.value" :value="r.value">{{ r.label }}</option>
      </select>
      <button class="..." @click="reload">查询</button>
    </div>

    <!-- 明细表 -->
    <table class="min-w-full text-sm">
      <thead>…时间 / 用户 / 方式 / 结果 / 原因 / IP / 客户端…</thead>
      <tbody>
        <tr v-for="row in items" :key="row.id">
          <td class="font-mono text-xs">{{ row.created_at }}</td>
          <td>{{ row.user_name }}</td>
          <td><span :class="methodClass(row.auth_method)">{{ methodLabel(row.auth_method) }}</span></td>
          <td><span :class="row.success ? 'text-emerald-600' : 'text-rose-600'">{{ row.success ? '成功' : '失败' }}</span></td>
          <td>{{ reasonLabel(row.reason) }}</td>
          <td class="font-mono text-xs">{{ row.client_ip }}</td>
          <td class="text-xs text-gray-400">{{ row.user_agent }}</td>
        </tr>
      </tbody>
    </table>

    <div class="flex justify-between items-center text-xs text-gray-500">
      <span>共 {{ items.length }} 条（当前页）</span>
      <button v-if="nextCursor" class="..." @click="loadMore">下一页</button>
    </div>
  </div>
</template>
```

`REASON_OPTIONS` 与 `reasonLabel()` 必须与后端 §9 的 reason 码一一对应，**中文展示而不是显示内部码**：

```ts
const REASON_OPTIONS = [
  { value: 'bad_credential', label: '用户名或密码错误' },
  { value: 'not_provisioned', label: '未开通账号' },
  { value: 'account_disabled', label: '账号已禁用' },
  { value: 'account_disabled_in_dir', label: '目录已停用该账号' },
  { value: 'protected_account', label: '保护账号不允许目录登录' },
  { value: 'dir_unreachable', label: '目录服务不可达' },
  { value: 'bad_config', label: '登录服务配置有误' },
  { value: 'filter_ambiguous', label: '检索到多个同名账号' },
  { value: 'login_disabled', label: 'LDAP 登录已关闭' },
  { value: 'too_many_requests', label: '登录过于频繁' },
  { value: 'invalid_api_key', label: '无效的 API Key' },
  { value: '2fa_failed', label: '两步验证失败' },
  { value: 'error_no_password', label: '账号未设置密码' },
  { value: 'pending_review', label: '待审核' },
]
```

- [ ] **Step 6: 接到 Users.vue 的 tab 栏**

`Users.vue` 现有 tab（用户列表 / 待审核 / 微信绑定）追加第四项：

```vue
<button
  @click="activeTab = 'login_logs'"
  :class="activeTab === 'login_logs' ? 'text-primary border-primary' : 'text-gray-500 border-transparent'"
  class="px-3 py-2 text-sm font-semibold border-b-2 transition-colors"
>
  登录日志
</button>
```

内容区：

```vue
<div v-else-if="activeTab === 'login_logs'">
  <LoginLogPanel />
</div>
```

- [ ] **Step 7: 类型检查**

Run: `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
Expected: 无新增错误

- [ ] **Step 8: 汇报**

---

# Phase C · LDAP 服务层

## Task 6: 连接、检索与 bind 校验

**Files:**
- Create: `app/services/ldap_service.py`
- Modify: `requirements.txt`
- Test: `tests/services/test_ldap_service.py`

- [ ] **Step 1: 加依赖**

`requirements.txt` 追加一行（与其他依赖同区段、保持字母序）：

```
ldap3==2.9.1
```

安装：`pip install ldap3==2.9.1`

- [ ] **Step 2: 写失败测试（纯逻辑 + mock）**

```python
# tests/services/test_ldap_service.py
import pytest

from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapService, LdapError, escape_filter_value


def test_escape_filter_value_blocks_rfc4515_injection():
    assert escape_filter_value("a*b") == "a\\2ab"
    assert escape_filter_value("a(b)c") == "a\\28b\\29c"
    assert escape_filter_value("x\\y") == "x\\5cy"


def _cfg(**kw):
    base = dict(
        enabled=True,
        server_url="ldaps://10.0.0.1:636",
        base_dn="OU=T,DC=x,DC=cn",
        bind_dn="CN=svc,DC=x,DC=cn",
        bind_password="p",
    )
    base.update(kw)
    return LdapConfig(**base)


@pytest.mark.asyncio
async def test_empty_password_rejected_without_bind(monkeypatch):
    """空密码必须直接拒绝，且不发起任何 bind（LDAP 空密码=匿名绑定会成功）。"""
    called = {"bind": 0}

    def fake_connect(*a, **kw):
        called["bind"] += 1
        raise AssertionError("不应建立连接")

    monkeypatch.setattr("app.services.ldap_service._open_connection", fake_connect)
    with pytest.raises(LdapError) as exc:
        await LdapService.authenticate(_cfg(), "wangmin", "")
    assert exc.value.reason == "bad_credential"
    assert called["bind"] == 0


@pytest.mark.asyncio
async def test_protected_user_rejected_before_bind(monkeypatch):
    called = {"bind": 0}

    def fake_connect(*a, **kw):
        called["bind"] += 1
        raise AssertionError("不应建立连接")

    monkeypatch.setattr("app.services.ldap_service._open_connection", fake_connect)
    with pytest.raises(LdapError) as exc:
        await LdapService.authenticate(_cfg(), "Admin", "whatever")
    assert exc.value.reason == "protected_account"
    assert called["bind"] == 0
```

- [ ] **Step 3: 运行确认失败**

Run: `pytest tests/services/test_ldap_service.py -v`
Expected: FAIL —— `ModuleNotFoundError`

- [ ] **Step 4: 实现**

```python
# app/services/ldap_service.py
"""LDAP / AD 目录访问。

ldap3 是**同步库**，所有调用都必须包在 asyncio.to_thread 里 ——
直接在事件循环里跑，目录一慢就会把所有请求一起卡住（与 sso_user.py 同样的坑）。

认证走两段 bind：
  1. 服务账号 bind → 在 base_dn 下检索出目标用户的 DN
  2. 用该 DN + 用户自己的密码重新 bind（必须新建连接，不能复用上一条）
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from ldap3 import ALL, BASE, NONE, SUBTREE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException, LDAPSocketOpenError
from ldap3.utils.conv import escape_filter_chars

from app.services.ldap_config import LdapConfig

logger = logging.getLogger(__name__)

#: userAccountControl 的「账号已停用」位
_UAC_ACCOUNTDISABLE = 0x0002

_PROBE_ATTRS = [
    "sAMAccountName", "userPrincipalName", "cn", "displayName", "mail",
    "telephoneNumber", "mobile", "title", "department", "employeeID",
    "distinguishedName", "userAccountControl",
]


class LdapError(Exception):
    """带 reason 码的目录异常。reason 取值见 spec §9。"""

    def __init__(self, reason: str, message: str = "", *, detail: str = ""):
        super().__init__(message or reason)
        self.reason = reason
        self.detail = detail


def escape_filter_value(raw: str) -> str:
    """RFC4515 转义，防止用户输入把过滤器结构改掉。"""
    return escape_filter_chars(raw or "")


@dataclass
class LdapUser:
    dn: str
    attributes: Dict[str, Any]

    def first(self, attr: str) -> str:
        if not attr:
            return ""
        value = self.attributes.get(attr)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        return "" if value is None else str(value)

    def is_disabled(self) -> bool:
        raw = self.first("userAccountControl")
        try:
            return bool(int(raw) & _UAC_ACCOUNTDISABLE)
        except (TypeError, ValueError):
            return False


def _build_tls(cfg: LdapConfig) -> Tls:
    validate = ssl.CERT_REQUIRED if cfg.tls_verify else ssl.CERT_NONE
    return Tls(validate=validate, version=ssl.PROTOCOL_TLS_CLIENT)


def _open_connection(
    cfg: LdapConfig, *, user: Optional[str], password: Optional[str]
) -> Connection:
    """同步建立并 bind 一个连接。异常统一翻译成 LdapError。"""
    try:
        host, port, use_ssl = cfg.parse_server()
    except ValueError as exc:
        raise LdapError("bad_config", str(exc)) from exc

    server = Server(
        host,
        port=port,
        use_ssl=use_ssl,
        tls=_build_tls(cfg) if use_ssl else None,
        get_info=NONE,
        connect_timeout=cfg.timeout,
    )
    conn = Connection(
        server,
        user=user,
        password=password,
        auto_bind=False,
        receive_timeout=cfg.timeout,
        raise_exceptions=False,
    )
    try:
        ok = conn.bind()
    except LDAPSocketOpenError as exc:
        raise LdapError("dir_unreachable", "目录服务不可达", detail=str(exc)) from exc
    except LDAPException as exc:
        raise LdapError("bad_config", "目录绑定异常", detail=str(exc)) from exc

    if not ok:
        desc = (conn.result or {}).get("description") or ""
        message = (conn.result or {}).get("message") or ""
        conn.unbind()
        raise LdapError("bad_credential", "绑定失败", detail=f"{desc} {message}".strip())
    return conn


def _search_user(
    cfg: LdapConfig, conn: Connection, login: str
) -> Optional[LdapUser]:
    """在 base_dn 子树下检索用户。返回 None 表示 0 条。多条时抛 filter_ambiguous。"""
    target = cfg.search_attr()
    user_filter = (cfg.user_filter or "").replace("{login}", escape_filter_value(login))
    # 过滤器里没写 {login} 的话自动补一个，避免「配漏了就搜出全表」
    if "{login}" not in (cfg.user_filter or ""):
        user_filter = f"(&{user_filter}({target}={escape_filter_value(login)}))"

    try:
        ok = conn.search(
            search_base=cfg.base_dn,
            search_filter=user_filter,
            search_scope=SUBTREE,
            attributes=_PROBE_ATTRS,
            size_limit=2,
            time_limit=cfg.timeout,
        )
    except LDAPException as exc:
        raise LdapError("bad_config", "目录检索异常", detail=str(exc)) from exc

    if not ok or not conn.entries:
        return None
    if len(conn.entries) > 1:
        raise LdapError(
            "filter_ambiguous",
            "检索到多个同名账号",
            detail=f"filter={user_filter}",
        )
    entry = conn.entries[0]
    return LdapUser(dn=entry.entry_dn, attributes=dict(entry.entry_attributes_as_dict))


class LdapService:
    # ---------------- 认证 ----------------

    @staticmethod
    async def authenticate(cfg: LdapConfig, login: str, password: str) -> LdapUser:
        """完整认证。成功返回目录用户；失败抛 LdapError。"""
        login = (login or "").strip()
        # 1) 空密码死拦：LDAP 会把它当匿名绑定并返回成功
        if not login or not password:
            raise LdapError("bad_credential", "用户名或密码为空")
        # 2) 保护账号在发起任何连接之前就拦掉（D21）
        if cfg.is_protected(login):
            raise LdapError("protected_account", "保护账号不允许目录登录")

        missing = cfg.missing_required()
        if missing:
            raise LdapError("bad_config", "LDAP 配置不完整", detail=",".join(missing))

        # 3) 服务账号 bind + 检索
        user = await asyncio.to_thread(LdapService._bind_and_search_sync, cfg, login)
        if user is None:
            raise LdapError("bad_credential", "用户名或密码错误")
        if cfg.only_enabled_accounts and user.is_disabled():
            raise LdapError("account_disabled_in_dir", "目录中该账号已停用")

        # 4) 用用户自己的 DN 重新 bind（必须新连接）
        await asyncio.to_thread(LdapService._verify_password_sync, cfg, user.dn, password)
        return user

    @staticmethod
    def _bind_and_search_sync(cfg: LdapConfig, login: str) -> Optional[LdapUser]:
        conn = _open_connection(cfg, user=cfg.bind_dn, password=cfg.bind_password)
        try:
            return _search_user(cfg, conn, login)
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _verify_password_sync(cfg: LdapConfig, user_dn: str, password: str) -> None:
        conn = _open_connection(cfg, user=user_dn, password=password)
        try:
            return None
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001
                pass

    # ---------------- 测试连接 / 属性探测 ----------------

    @staticmethod
    async def test_connection(cfg: LdapConfig) -> Dict[str, Any]:
        """分步回报，便于定位是 DNS / TLS / bind / 检索 哪一步坏了。"""
        return await asyncio.to_thread(LdapService._test_connection_sync, cfg)

    @staticmethod
    def _test_connection_sync(cfg: LdapConfig) -> Dict[str, Any]:
        steps: List[Dict[str, Any]] = []

        def mark(name: str, ok: bool, detail: str = "") -> None:
            steps.append({"step": name, "ok": ok, "detail": detail})

        try:
            host, port, use_ssl = cfg.parse_server()
        except ValueError as exc:
            mark("parse_url", False, str(exc))
            return {"ok": False, "steps": steps}

        mark("parse_url", True, f"{host}:{port} ssl={use_ssl}")

        try:
            conn = _open_connection(cfg, user=cfg.bind_dn, password=cfg.bind_password)
        except LdapError as exc:
            mark("bind", False, f"{exc.reason}: {exc.detail or exc}")
            return {"ok": False, "steps": steps}
        mark("bind", True)

        try:
            users = _search_user(cfg, conn, "a")  # 只是探一下子树可检索
            mark("search", True, "可达")
            count = LdapService._count_users_sync(cfg, conn)
            mark("count", True, f"{count} 个用户对象")
            probe = LdapService._probe_entries_sync(cfg, conn)
            return {"ok": True, "steps": steps, "user_count": count, "samples": probe}
        except LdapError as exc:
            mark("search", False, f"{exc.reason}: {exc.detail or exc}")
            return {"ok": False, "steps": steps}
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _count_users_sync(cfg: LdapConfig, conn: Connection) -> int:
        conn.search(
            search_base=cfg.base_dn,
            search_filter="(objectClass=user)",
            search_scope=SUBTREE,
            attributes=["distinguishedName"],
            paged_size=500,
        )
        total = len(conn.entries)
        cookie = conn.result.get("controls", {}).get("1.2.840.113556.1.4.319", {}).get("value", {}).get("cookie")
        while cookie:
            conn.search(
                search_base=cfg.base_dn,
                search_filter="(objectClass=user)",
                search_scope=SUBTREE,
                attributes=["distinguishedName"],
                paged_size=500,
                paged_cookie=cookie,
            )
            total += len(conn.entries)
            cookie = conn.result.get("controls", {}).get("1.2.840.113556.1.4.319", {}).get("value", {}).get("cookie")
        return total

    @staticmethod
    def _probe_entries_sync(cfg: LdapConfig, conn: Connection) -> List[Dict[str, str]]:
        conn.search(
            search_base=cfg.base_dn,
            search_filter="(objectClass=user)",
            search_scope=SUBTREE,
            attributes=_PROBE_ATTRS,
            size_limit=3,
        )
        out = []
        for entry in conn.entries:
            row = {"dn": entry.entry_dn}
            for attr in _PROBE_ATTRS:
                try:
                    value = entry[attr].value
                except Exception:  # noqa: BLE001 - 属性缺失常态
                    value = None
                if value not in (None, "", []):
                    row[attr] = str(value[0] if isinstance(value, (list, tuple)) else value)
            out.append(row)
        return out

    @staticmethod
    async def probe_attributes(cfg: LdapConfig) -> Dict[str, Any]:
        """返回一棵样例用户的全部属性，供前端下拉选映射。"""
        return await asyncio.to_thread(LdapService._probe_attributes_sync, cfg)

    @staticmethod
    def _probe_attributes_sync(cfg: LdapConfig) -> Dict[str, Any]:
        conn = _open_connection(cfg, user=cfg.bind_dn, password=cfg.bind_password)
        try:
            conn.search(
                search_base=cfg.base_dn,
                search_filter="(objectClass=user)",
                search_scope=SUBTREE,
                attributes=["*"],   # 探测要拿全部属性，不能只拿固定清单
                size_limit=1,
            )
            if not conn.entries:
                raise LdapError("bad_config", "根 DN 下没有可读的用户对象，检查 base_dn 是否指向组织 OU")
            entry = conn.entries[0]
            attrs = {
                name: str(value[0] if isinstance(value, (list, tuple)) and value else (value or ""))
                for name, value in entry.entry_attributes_as_dict.items()
            }
            return {"dn": entry.entry_dn, "attributes": attrs, "count": len(attrs)}
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001
                pass

    # ---------------- 同步拉取 ----------------

    @staticmethod
    async def list_users(cfg: LdapConfig, limit: int = 2000) -> List[LdapUser]:
        return await asyncio.to_thread(LdapService._list_users_sync, cfg, limit)

    @staticmethod
    def _list_users_sync(cfg: LdapConfig, limit: int) -> List[LdapUser]:
        conn = _open_connection(cfg, user=cfg.bind_dn, password=cfg.bind_password)
        try:
            users: List[LdapUser] = []
            conn.search(
                search_base=cfg.base_dn,
                search_filter="(&(objectClass=user)(objectCategory=person))",
                search_scope=SUBTREE,
                attributes=_PROBE_ATTRS,
                paged_size=500,
            )
            cookie = None
            while True:
                for entry in conn.entries:
                    users.append(
                        LdapUser(dn=entry.entry_dn, attributes=dict(entry.entry_attributes_as_dict))
                    )
                    if len(users) >= limit:
                        return users
                cookie = conn.result.get("controls", {}).get(
                    "1.2.840.113556.1.4.319", {}
                ).get("value", {}).get("cookie")
                if not cookie:
                    return users
                conn.search(
                    search_base=cfg.base_dn,
                    search_filter="(&(objectClass=user)(objectCategory=person))",
                    search_scope=SUBTREE,
                    attributes=_PROBE_ATTRS,
                    paged_size=500,
                    paged_cookie=cookie,
                )
        except LDAPException as exc:
            raise LdapError("bad_config", "目录检索异常", detail=str(exc)) from exc
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001
                pass
```

> 实现时把 `ALL_ATTRIBUTES if False else ["*"]` 直接写成 `attributes=["*"]` —— 这是给读者的提示：探测要拿全部属性，不能只拿固定清单。

- [ ] **Step 5: 跑测试**

Run: `pytest tests/services/test_ldap_service.py -v`
Expected: 3 passed

- [ ] **Step 6: 打真实目录手工验证（可选，需要网络可达）**

```bash
python - <<'PY'
import asyncio
from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapService

cfg = LdapConfig(
    enabled=True,
    server_url="ldaps://10.20.30.11:636",
    base_dn="OU=晋景新能,DC=evsgreenwise,DC=cn",
    bind_dn="CN=ldap-laplace-svr-user,CN=ServiceAccounts,DC=evsgreenwise,DC=cn",
    bind_password="<密码>",
    tls_verify=False,
)
print(asyncio.run(LdapService.test_connection(cfg)))
PY
```

Expected: `{'ok': True, 'user_count': 237, 'samples': [...]}`

- [ ] **Step 7: 汇报**

---

## Task 7: 属性映射与 JIT 建号数据准备

**Files:**
- Modify: `app/services/ldap_service.py`
- Test: `tests/services/test_ldap_mapping.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_ldap_mapping.py
from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapUser, map_user_fields


def _cfg(**kw):
    base = dict(enabled=True, server_url="ldaps://h:636", base_dn="OU=T,DC=x,DC=cn",
                bind_dn="CN=s,DC=x,DC=cn", bind_password="p")
    base.update(kw)
    return LdapConfig(**base)


def test_map_core_fields_and_extra():
    cfg = _cfg()
    user = LdapUser(dn="CN=王敏,OU=研发部,OU=技术中心,OU=晋景新能,DC=evsgreenwise,DC=cn", attributes={
        "sAMAccountName": ["WangMin"],
        "displayName": ["王敏"],
        "mail": ["wangmin@evsgreenwise.cn"],
        "telephoneNumber": ["13800138000"],
        "title": ["高级研发工程师"],
        "department": ["研发部"],
        "employeeID": ["J001284"],
    })
    data = map_user_fields(cfg, user)
    assert data["user_name"] == "wangmin"          # 小写归一
    assert data["real_name"] == "王敏"
    assert data["email"] == "wangmin@evsgreenwise.cn"
    assert data["remark"].startswith("LDAP Sync: ")
    assert "技术中心" in data["remark"]
    assert data["extra_data"]["mobile"] == "13800138000"
    assert data["extra_data"]["employee_id"] == "J001284"


def test_remark_truncated_to_255():
    cfg = _cfg()
    long_dn = "CN=x," + ",".join(f"OU=部门{i}" for i in range(60)) + ",DC=x"
    user = LdapUser(dn=long_dn, attributes={"sAMAccountName": ["x"]})
    assert len(map_user_fields(cfg, user)["remark"]) <= 255


def test_ou_path_parsed_in_reverse():
    cfg = _cfg()
    user = LdapUser(dn="CN=王敏,OU=研发部,OU=技术中心,OU=晋景新能,DC=evsgreenwise,DC=cn",
                    attributes={"sAMAccountName": ["wangmin"]})
    remark = map_user_fields(cfg, user)["remark"]
    assert remark == "LDAP Sync: 晋景新能 / 技术中心 / 研发部"
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/services/test_ldap_mapping.py -v`
Expected: FAIL —— `ImportError: cannot import name 'map_user_fields'`

- [ ] **Step 3: 实现映射函数**

在 `ldap_service.py` 追加：

```python
def parse_ou_path(dn: str, *, base_dn: str = "") -> str:
    """从 DN 里抽 OU 层级，按「上层 → 下层」输出。

    CN=王敏,OU=研发部,OU=技术中心,OU=晋景新能,DC=evsgreenwise,DC=cn
      → 晋景新能 / 技术中心 / 研发部
    base_dn 用于剔除根 OU（避免备注里出现所有人都一样的根节点）。
    """
    parts: List[str] = []
    for segment in (dn or "").split(","):
        segment = segment.strip()
        if segment.upper().startswith("OU="):
            parts.append(segment[3:])
    parts.reverse()

    base_ou = ""
    for segment in (base_dn or "").split(","):
        segment = segment.strip()
        if segment.upper().startswith("OU="):
            base_ou = segment[3:]
            break
    if base_ou and parts and parts[0] == base_ou:
        parts = parts[1:]
    return " / ".join(parts)


def map_user_fields(cfg: LdapConfig, user: LdapUser) -> Dict[str, Any]:
    """把目录属性映射成平台用户字段。纯函数，不查库、不写库。"""
    attr_map = cfg.attr_map
    user_name = user.first(attr_map.get("user_name") or "sAMAccountName").strip().lower()[:50]
    real_name = user.first(attr_map.get("real_name") or "displayName").strip()[:50] or user_name
    email = user.first(attr_map.get("email") or "mail").strip()[:254]

    remark_attr = attr_map.get("remark") or "distinguishedName"
    if remark_attr.lower() == "distinguishedname":
        ou_path = parse_ou_path(user.dn, base_dn=cfg.base_dn)
        remark = f"LDAP Sync: {ou_path}" if ou_path else "LDAP Sync"
    else:
        remark = f"LDAP Sync: {user.first(remark_attr)}".strip()
    remark = remark[:255]

    extra_data = {
        key: user.first(attr)
        for key, attr in cfg.extra_field_map().items()
        if user.first(attr)
    }

    return {
        "user_name": user_name,
        "real_name": real_name,
        "email": email or None,
        "remark": remark,
        "extra_data": extra_data,
    }
```

- [ ] **Step 4: 跑测试**

Run: `pytest tests/services/test_ldap_mapping.py -v`
Expected: 3 passed

- [ ] **Step 5: 汇报**

---

# Phase D · 认证链路

## Task 8: `authenticate_ldap_user`（含 JIT 建号与来源归位）

**Files:**
- Modify: `app/services/auth_service.py`（新增方法；`generate_api_key` 加参数）
- Test: `tests/services/test_authenticate_ldap_user.py`

- [ ] **Step 1: 给 `generate_api_key` 加 `auth_source` 参数**

`auth_service.py:74` 的签名追加（放在 `business_role_ids` 之后）：

```python
        auth_source: str = "local",
```

并在构造 `User(...)` 时补：

```python
            new_user = User(
                user_name=user_name,
                real_name=real_name,
                email=email,
                api_key_encrypted=encrypted_key,
                api_key_hash=hashed_key,
                role=role,
                dept_code=dept_code,
                org_path=org_path,
                extra_data=extra_data,
                remark=remark,
                status=status,
                auth_source=auth_source,
            )
```

> 不传默认 `"local"`，既有调用方行为不变。JIT 与 LDAP 同步必须传 `"ldap"` ——
> 建完号再 UPDATE 会留下「账号已建、来源仍是 local」的窗口期，而 `auth_source`
> 正是 D10 的拦截判据，那个窗口期等于拦截失效。

- [ ] **Step 2: 写失败测试**

```python
# tests/services/test_authenticate_ldap_user.py
import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services import auth_service as auth_mod
from app.services.auth_service import AuthService
from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapError, LdapUser

PREFIX = "ldaptest_jit_"


async def _cleanup(names):
    async with AsyncSessionLocal() as s:
        if names:
            await s.execute(delete(User).where(User.user_name.in_(names)))
        else:
            await s.execute(delete(User).where(User.user_name.like(f"{PREFIX}%")))
        await s.commit()


def _cfg(**kw):
    base = dict(enabled=True, server_url="ldaps://h:636", base_dn="OU=T,DC=x,DC=cn",
                bind_dn="CN=s,DC=x,DC=cn", bind_password="p", provision_mode="jit")
    base.update(kw)
    return LdapConfig(**base)


def _user(name, **attrs):
    base = {"sAMAccountName": [name], "displayName": [name.upper()], "mail": [f"{name}@x.cn"]}
    base.update(attrs)
    return LdapUser(dn=f"CN={name},OU=研发部,OU=技术中心,OU=T,DC=x,DC=cn", attributes=base)


@pytest.fixture
def patch_cfg(monkeypatch):
    def _apply(cfg):
        async def fake_load():
            return cfg
        monkeypatch.setattr(auth_mod, "load_ldap_config", fake_load)
    return _apply


@pytest.mark.asyncio
async def test_jit_creates_user_with_ldap_source(monkeypatch, patch_cfg):
    await _cleanup(None)
    patch_cfg(_cfg())

    async def fake_auth(cfg, login, password):
        return _user(f"{PREFIX}alice")

    monkeypatch.setattr("app.services.ldap_service.LdapService.authenticate", fake_auth)
    monkeypatch.setattr(auth_mod.LdapService, "authenticate", fake_auth, raising=False)

    result = await AuthService.authenticate_ldap_user(f"{PREFIX}alice", "pw-123456")
    assert result["status"] == "success"
    async with AsyncSessionLocal() as s:
        user = (await s.execute(
            select(User).where(User.user_name == f"{PREFIX}alice")
        )).scalar_one()
    assert user.auth_source == "ldap"
    assert user.password_hash is None
    assert user.role == "user"
    assert user.status == 1
    await _cleanup(None)


@pytest.mark.asyncio
async def test_jit_rejects_when_account_disabled(monkeypatch, patch_cfg):
    await _cleanup(None)
    patch_cfg(_cfg())
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name == f"{PREFIX}bob"))
        s.add(User(user_name=f"{PREFIX}bob", role="user", status=0, auth_source="local"))
        await s.commit()

    async def fake_auth(cfg, login, password):
        return _user(f"{PREFIX}bob")

    monkeypatch.setattr(auth_mod.LdapService, "authenticate", fake_auth, raising=False)

    result = await AuthService.authenticate_ldap_user(f"{PREFIX}bob", "pw-123456")
    assert result["status"] == "error_disabled"
    await _cleanup(None)


@pytest.mark.asyncio
async def test_reject_mode_does_not_create_user(monkeypatch, patch_cfg):
    await _cleanup(None)
    patch_cfg(_cfg(provision_mode="reject"))

    async def fake_auth(cfg, login, password):
        return _user(f"{PREFIX}carol")

    monkeypatch.setattr(auth_mod.LdapService, "authenticate", fake_auth, raising=False)

    result = await AuthService.authenticate_ldap_user(f"{PREFIX}carol", "pw-123456")
    assert result["status"] == "error_not_found"
    async with AsyncSessionLocal() as s:
        row = (await s.execute(
            select(User).where(User.user_name == f"{PREFIX}carol")
        )).scalar_one_or_none()
    assert row is None
    await _cleanup(None)


@pytest.mark.asyncio
async def test_existing_local_user_promoted_to_ldap_source(monkeypatch, patch_cfg):
    """D20 兜底归位：存量 local 账号首次 LDAP 登录后标为 ldap。"""
    await _cleanup(None)
    patch_cfg(_cfg())
    async with AsyncSessionLocal() as s:
        s.add(User(user_name=f"{PREFIX}dave", role="user", status=1, auth_source="local"))
        await s.commit()

    async def fake_auth(cfg, login, password):
        return _user(f"{PREFIX}dave")

    monkeypatch.setattr(auth_mod.LdapService, "authenticate", fake_auth, raising=False)

    result = await AuthService.authenticate_ldap_user(f"{PREFIX}dave", "pw-123456")
    assert result["status"] == "success"
    async with AsyncSessionLocal() as s:
        user = (await s.execute(
            select(User).where(User.user_name == f"{PREFIX}dave")
        )).scalar_one()
    assert user.auth_source == "ldap"
    await _cleanup(None)
```

- [ ] **Step 3: 运行确认失败**

Run: `pytest tests/services/test_authenticate_ldap_user.py -v`
Expected: FAIL —— `AttributeError: type object 'AuthService' has no attribute 'authenticate_ldap_user'`

- [ ] **Step 4: 实现 `authenticate_ldap_user`**

在 `auth_service.py` 中 `authenticate_sso_user` 之后追加：

```python
    # ---------------- LDAP ----------------

    @staticmethod
    async def authenticate_ldap_user(
        username: str,
        password: str,
        db: Optional[AsyncSession] = None,
    ) -> dict:
        """目录认证 + JIT 建号 + 来源归位。

        返回结构与 authenticate_sso_user 一致，端点层可共用同一套后续处理。
        """
        from app.services.ldap_config import load_ldap_config
        from app.services.ldap_service import LdapError, LdapService, map_user_fields

        cfg = await load_ldap_config()
        if not cfg.enabled:
            return {"status": "login_disabled", "message": "LDAP 登录已关闭"}

        login = (username or "").strip().lower()
        if cfg.is_protected(login):
            logger.warning("LDAP 登录命中保护账号，已拒绝: %s", login)
            return {"status": "protected_account", "message": "该账号不支持目录登录"}

        try:
            ldap_user = await LdapService.authenticate(cfg, login, password)
        except LdapError as exc:
            logger.info("LDAP 认证失败: user=%s reason=%s detail=%s", login, exc.reason, exc.detail)
            mapping = {
                "bad_credential": ("fail", "用户名或密码错误"),
                "account_disabled_in_dir": ("error_disabled_in_dir", "该账号已在企业目录中停用，请联系 IT"),
                "protected_account": ("protected_account", "该账号不支持目录登录"),
                "dir_unreachable": ("service_unavailable", "登录服务暂时不可用，请稍后重试或联系管理员"),
                "bad_config": ("service_unavailable", "登录服务配置有误，请联系管理员"),
                "filter_ambiguous": ("service_unavailable", "登录服务暂时不可用，请联系管理员"),
            }
            status, message = mapping.get(exc.reason, ("fail", "用户名或密码错误"))
            return {"status": status, "message": message, "reason": exc.reason}

        fields = map_user_fields(cfg, ldap_user)
        if not fields["user_name"]:
            return {"status": "fail", "message": "用户名或密码错误", "reason": "bad_credential"}

        session, is_local = await AuthService._get_session(db)
        try:
            result = await session.execute(
                select(User).where(func.lower(User.user_name) == fields["user_name"])
            )
            user = result.scalar_one_or_none()

            if user is None:
                if cfg.provision_mode != "jit":
                    logger.warning("LDAP 认证通过但平台未开通账号: %s", fields["user_name"])
                    return {"status": "error_not_found", "message": "请联系管理员开通系统权限",
                            "reason": "not_provisioned"}
                user = await AuthService._create_ldap_user(session, cfg, fields)
                logger.info("LDAP JIT 建号: user_name=%s user_id=%s", user.user_name, user.id)
            else:
                if user.status != USER_STATUS_ENABLED:
                    logger.warning("LDAP 认证通过但本地账号不可用: user=%s status=%s",
                                   user.user_name, user.status)
                    return {"status": "error_disabled", "message": "账户已被禁用",
                            "reason": "account_disabled"}
                if user.auth_source != "ldap" and not cfg.is_protected(user.user_name):
                    user.auth_source = "ldap"   # D20 兜底归位
                if cfg.refresh_profile_on_login:
                    AuthService._fill_empty_profile(user, fields)

            await session.commit()
            await session.refresh(user)

            logger.info("LDAP 登录成功: user_name=%s user_id=%s role=%s",
                        user.user_name, user.id, user.role)
            return {
                "status": "success",
                "user": {
                    "user_id": str(user.id),
                    "user_name": user.user_name,
                    "real_name": user.real_name or user.user_name,
                    "email": user.email or "",
                    "role": user.role,
                    "dept_code": user.dept_code or "",
                    "org_path": user.org_path or "",
                    "extra_data": user.extra_data or "",
                    "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else None,
                    "remark": user.remark or "",
                    "two_factor_enabled": bool(user.two_factor_enabled),
                },
            }
        finally:
            if is_local:
                await session.close()

    @staticmethod
    async def _create_ldap_user(session, cfg, fields: dict) -> User:
        """JIT 建号。复用 generate_api_key 以拿到 API Key 并保证同事务提交。"""
        import json as _json

        from app.models.user import AUTH_SOURCE_LDAP
        from app.services.ldap_config import load_ldap_config as _noop  # noqa: F401 保留导入路径一致性

        email = None
        if fields.get("email"):
            try:
                email = AuthService.normalize_email(fields["email"], strict=False)
            except Exception:  # noqa: BLE001
                email = None
            if email and await AuthService.is_user_email_taken(email, db=session):
                logger.warning("LDAP JIT 建号邮箱冲突，已置空: user=%s email=%s",
                               fields["user_name"], email)
                email = None

        status = (
            USER_STATUS_ENABLED if cfg.initial_status != "pending" else USER_STATUS_PENDING_REVIEW
        )
        try:
            await AuthService.generate_api_key(
                user_name=fields["user_name"],
                role="user",                       # D23：系统身份固定普通用户
                real_name=fields["real_name"],
                remark=fields["remark"],
                extra_data=_json.dumps(fields["extra_data"], ensure_ascii=False)
                if fields["extra_data"] else None,
                status=status,
                email=email,
                business_role_ids=cfg.default_business_roles or None,
                auth_source=AUTH_SOURCE_LDAP,
                db=session,
            )
        except Exception as exc:
            # 并发登录可能同时命中「账号已存在」：重查一次交给上层按「已存在」分支处理
            if "Duplicate entry" in str(exc) and "user_name" in str(exc).lower():
                raise
            # 邮箱唯一约束冲突：降级为不写邮箱重试一次，不能让共享邮箱把整条登录打死
            if AuthService.is_email_unique_violation(exc):
                logger.warning("LDAP JIT 建号邮箱冲突，改以空邮箱重试: user=%s",
                               fields["user_name"])
                await AuthService.generate_api_key(
                    user_name=fields["user_name"], role="user", real_name=fields["real_name"],
                    remark=fields["remark"], status=status, email=None,
                    extra_data=_json.dumps(fields["extra_data"], ensure_ascii=False)
                    if fields["extra_data"] else None,
                    business_role_ids=cfg.default_business_roles or None,
                    auth_source=AUTH_SOURCE_LDAP, db=session,
                )
            else:
                raise

        result = await session.execute(
            select(User).where(func.lower(User.user_name) == fields["user_name"])
        )
        created = result.scalar_one()
        logger.info("LDAP JIT 建号完成: user_name=%s user_id=%s auth_source=%s",
                    created.user_name, created.id, created.auth_source)
        return created

    @staticmethod
    def _fill_empty_profile(user: User, fields: dict) -> None:
        """仅补空字段，不覆盖管理员手工改过的值。"""
        if not user.real_name and fields.get("real_name"):
            user.real_name = fields["real_name"]
        if not user.email and fields.get("email"):
            try:
                user.email = AuthService.normalize_email(fields["email"], strict=False)
            except Exception:  # noqa: BLE001
                pass
        if not user.remark and fields.get("remark"):
            user.remark = fields["remark"]
```

- [ ] **Step 5: 补导入**

`auth_service.py` 顶部已有 `from sqlalchemy import select, update, delete, func`，确认 `func` 已导入（没有则补）。
新增 `from app.models.user import AUTH_SOURCE_LDAP`（或在使用处局部导入）。

- [ ] **Step 6: 跑测试**

Run: `pytest tests/services/test_authenticate_ldap_user.py -v`
Expected: 4 passed

- [ ] **Step 7: 汇报**

---

## Task 9: `/auth/ldap/login` 端点与公开配置

**Files:**
- Modify: `app/api/portal/endpoints/auth.py`
- Test: `tests/api/portal/test_ldap_login_api.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/portal/test_ldap_login_api.py
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_ldap_login_403_when_disabled(client: AsyncClient, monkeypatch):
    async def fake_get(key, default=None):
        return "false" if key == "ldap_enabled" else None

    monkeypatch.setattr("app.services.config_service.ConfigService.get", staticmethod(fake_get))
    resp = await client.post("/api/portal/auth/ldap/login",
                             json={"username": "wangmin", "password": "x"})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_public_config_exposes_ldap_flags(client: AsyncClient):
    resp = await client.get("/api/portal/auth/config/public")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "ldap_enabled" in data
    assert "ldap_login_available" in data
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/api/portal/test_ldap_login_api.py -v`
Expected: FAIL —— 404

- [ ] **Step 3: 实现端点**

`auth.py` 追加（放在 `/sso/login` 之后）：

```python
class LdapLoginRequest(BaseModel):
    username: str = Field(..., description="企业账号（登录名）")
    password: str = Field(..., description="域密码")


@router.post("/ldap/login", summary="LDAP / AD 目录登录")
async def ldap_login(
    http_request: Request,
    request: LdapLoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ldap_config import load_ldap_config
    from app.services.login_log_service import LoginLogService

    cfg = await load_ldap_config()
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="LDAP 登录已关闭，请联系管理员")

    login = (request.username or "").strip().lower()

    # 保护账号不参与失败计数（D22 第③层）：否则任何人拿 admin + 错密码连打就能锁死超管
    protected = cfg.is_protected(login)
    if not protected and await AuthService.is_login_locked(login):
        await LoginLogService.record(
            user_name=login, auth_method="ldap", success=False, reason="too_many_requests",
            client_ip=_client_ip(http_request), user_agent=http_request.headers.get("user-agent"),
        )
        raise HTTPException(
            status_code=429,
            detail=f"登录失败次数过多，请在 {AuthService.LOGIN_FAILURE_WINDOW_SECONDS // 60} 分钟后重试",
        )

    result = await AuthService.authenticate_ldap_user(login, request.password, db=db)
    ok = result["status"] == "success"

    await LoginLogService.record(
        user_name=login,
        user_id=int(result["user"]["user_id"]) if result.get("user") else None,
        auth_method="ldap",
        login_type="ldap",
        success=ok,
        reason=None if ok else result.get("reason") or result["status"],
        client_ip=_client_ip(http_request),
        user_agent=http_request.headers.get("user-agent"),
    )

    if not ok:
        if result["status"] == "fail" and not protected:
            await AuthService.record_login_failure(login)
        status_map = {
            "fail": 401,
            "error_not_found": 401,
            "error_disabled": 403,
            "error_disabled_in_dir": 401,
            "protected_account": 403,
            "service_unavailable": 503,
            "login_disabled": 403,
        }
        raise HTTPException(status_code=status_map.get(result["status"], 401),
                            detail=result["message"])

    if not protected:
        await AuthService.clear_login_failures(login)

    user = result["user"]
    user_id = int(user["user_id"])

    if user.get("two_factor_enabled"):
        token = await AuthService.create_2fa_pending_token(user_id)
        return {
            "status": "two_factor_required",
            "data": {
                "two_factor_required": True,
                "two_factor_token": token,
                "user_name": user["user_name"],
                "real_name": user.get("real_name") or user["user_name"],
            },
        }

    api_key = await AuthService.get_decrypted_api_key(user_id, db=db)
    if not api_key:
        raise HTTPException(500, "User has no valid API Key for session")

    await _issue_portal_session_cookie(http_request, response, user_id, user, db, api_key)
    await AuthService.record_user_login(user_id, db=db)

    from app.services.permission_service import PermissionService

    perms = await PermissionService(db).get_user_permissions(user_id)
    return {
        "status": "success",
        "data": {
            **user,
            "permissions": perms.permissions.model_dump(),
            **await _ui_mode_payload(db, user_id),
        },
    }
```

- [ ] **Step 4: 公开配置加两个字段**

`get_public_config()` 的返回值补：

```python
    from app.services.ldap_config import load_ldap_config

    ldap_cfg = await load_ldap_config()
    ldap_enabled = bool(ldap_cfg.enabled)
    ldap_login_available = ldap_enabled and not ldap_cfg.missing_required()
```

返回体加：

```python
            "ldap_enabled": ldap_enabled,
            "ldap_login_available": ldap_login_available,
```

- [ ] **Step 5: 跑测试**

Run: `pytest tests/api/portal/test_ldap_login_api.py -v`
Expected: 2 passed

- [ ] **Step 6: 汇报**

---

## Task 10: 登录页 LDAP Tab

**Files:**
- Modify: `frontend/src/views/Login.vue`
- Test: `tests/frontend/test_ldap_login_tab_contract.py`

- [ ] **Step 1: 写前端契约测试**

```python
# tests/frontend/test_ldap_login_tab_contract.py
"""登录页 LDAP Tab 契约。写法参照 test_sso_login_type_contract.py。"""
from pathlib import Path

LOGIN_VUE = Path("frontend/src/views/Login.vue")


def _source() -> str:
    return LOGIN_VUE.read_text(encoding="utf-8")


def test_ldap_tab_registered_first():
    src = _source()
    assert "id: 'ldap'" in src or 'id: "ldap"' in src
    # LDAP 必须排在 sso 之前
    assert src.index("id: 'ldap'") < src.index("id: 'sso'")


def test_ldap_tab_gated_by_availability():
    src = _source()
    assert "ldapLoginAvailable" in src
    assert "ldap_login_available" in src


def test_ldap_submit_hits_ldap_endpoint():
    src = _source()
    assert "/auth/ldap/login" in src
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_ldap_login_tab_contract.py -v`
Expected: FAIL

- [ ] **Step 3: 改 Login.vue**

`LOGIN_TAB_OPTIONS` 改为：

```ts
const LOGIN_TAB_OPTIONS = [
  { id: 'ldap', name: 'LDAP 登录' },
  { id: 'sso', name: 'SSO 登录' },
  { id: 'password', name: '本地账号' },
  { id: 'apikey', name: 'API Key' },
] as const
```

新增状态与过滤条件：

```ts
/** LDAP 是否可登：配置齐全才渲染 Tab，避免「点了必然失败」的入口。 */
const ldapLoginAvailable = ref(false)

const loginTabs = computed(() =>
  LOGIN_TAB_OPTIONS.filter((t) => {
    if (t.id === 'ldap') return ldapLoginAvailable.value
    if (t.id === 'sso') return ssoEnabled.value && showSsoFromBranding.value
    if (t.id === 'apikey') return !hideLoginApiKey.value
    return true
  }),
)
```

`fetchPublicConfig` 里补：

```ts
ldapLoginAvailable.value = response.data.data?.ldap_login_available === true
```

新增 LDAP 表单区（`activeTab === 'ldap'`）与提交函数：

```ts
const ldapUsername = ref('')
const ldapPassword = ref('')

async function handleLdapLogin() {
  if (!ldapLoginAvailable.value) {
    error.value = 'LDAP 登录已关闭，请联系管理员'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const response = await axios.post('/api/portal/auth/ldap/login', {
      username: ldapUsername.value.trim(),
      password: ldapPassword.value,
    })
    if (response.data?.status === 'two_factor_required') {
      twoFactorToken.value = response.data.data.two_factor_token
      showTwoFactor.value = true
      return
    }
    handleLoginSuccess(response.data.data)
  } catch (e: any) {
    const detail = e.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : 'LDAP 登录失败，请稍后重试'
  } finally {
    loading.value = false
  }
}
```

模板部分（与现有 sso pane 同结构）：

```vue
<div v-if="activeTab === 'ldap'" class="space-y-4">
  <div class="text-xs text-gray-500 flex items-center gap-2">
    <span class="px-1.5 py-0.5 rounded bg-violet-50 text-violet-600 border border-violet-200">直连域控</span>
    用办公电脑的账号密码，由企业目录服务直接校验
  </div>
  <div>
    <label class="block text-xs font-semibold text-gray-700 mb-1">企业账号</label>
    <input v-model="ldapUsername" class="..." placeholder="例如 chenxiaolong" @keyup.enter="handleLdapLogin" />
  </div>
  <div>
    <label class="block text-xs font-semibold text-gray-700 mb-1">域密码</label>
    <input v-model="ldapPassword" type="password" class="..." placeholder="与登录办公电脑相同的密码" @keyup.enter="handleLdapLogin" />
  </div>
  <button :disabled="loading || !ldapUsername || !ldapPassword" class="..." @click="handleLdapLogin">
    {{ loading ? '登录中…' : '登 录' }}
  </button>
  <p class="text-xs text-gray-400">
    还没有平台账号？直接用域账号登录即可 —— 认证通过后会自动为你开通。
  </p>
</div>
```

- [ ] **Step 4: 跑契约测试**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_ldap_login_tab_contract.py -v`
Expected: 3 passed

- [ ] **Step 5: 回归登录页既有契约**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_login_apikey_tab_flash_contract.py tests/frontend/test_sso_login_type_contract.py -v`
Expected: 全 passed（LDAP 插到第一位后，原有「默认选中 sso」的断言可能需要同步调整 —— 若失败，按新顺序更新断言并在汇报里说明）

- [ ] **Step 6: 类型检查**

Run: `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
Expected: 无新增错误

- [ ] **Step 7: 汇报**

---

# Phase E · 账号守卫

## Task 11: `auth_source` 拦截与保护账号豁免

**Files:**
- Modify: `app/services/auth_service.py`（`verify_user_password`）
- Modify: `app/api/portal/endpoints/auth.py`（`/me/password`、`/password-reset/request`）
- Test: `tests/services/test_auth_source_guard.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_auth_source_guard.py
import pytest
from sqlalchemy import delete

from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services.auth_service import AuthService

PREFIX = "ldaptest_guard_"


async def _mk(name, *, auth_source, password=None, role="user"):
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name == name))
        user = User(user_name=name, role=role, status=1, auth_source=auth_source)
        if password:
            user.password_hash = AuthService.get_password_hash(password)
        s.add(user)
        await s.commit()


async def _cleanup(names):
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name.in_(names)))
        await s.commit()


@pytest.mark.asyncio
async def test_ldap_account_cannot_use_local_password():
    name = f"{PREFIX}ldapuser"
    await _mk(name, auth_source="ldap", password="pw-123456")
    result = await AuthService.verify_user_password(name, "pw-123456")
    assert result["status"] == "error_ldap_managed"
    await _cleanup([name])


@pytest.mark.asyncio
async def test_protected_admin_can_use_local_password_even_if_ldap():
    """admin 即使被误标成 ldap，本地密码仍可用（D22 第②层）。"""
    await _mk("admin", auth_source="ldap", password="pw-123456", role="admin")
    result = await AuthService.verify_user_password("admin", "pw-123456")
    assert result["status"] == "success"
    # 还原 admin 为 local，避免污染开发库
    await _mk("admin", auth_source="local", password="pw-123456", role="admin")
```

> ⚠️ 该测试会改写开发库里的 `admin` 行。**执行前先备份**：
> `SELECT auth_source FROM ai_agent_users WHERE user_name='admin';`，
> 测试后按 Step 4 恢复。如果不想动真实 admin，把断言改成用一个
> `ldaptest_guard_admin` 命名的账号 + 临时把 `BUILTIN_PROTECTED_USERS`
> 用 monkeypatch 换成包含它的集合。

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/services/test_auth_source_guard.py -v`
Expected: FAIL —— 返回 success 而非 error_ldap_managed

- [ ] **Step 3: 在 `verify_user_password` 最前面加判定**

`auth_service.py` 的 `verify_user_password`，在查库拿到 `user` 之后、状态判断之前插入：

```python
            # D10：目录账号禁止用本地密码登录（否则 AD 停用后可绕过目录）。
            # D22：保护账号豁免 —— admin 必须永远能靠本地密码进来。
            if user.auth_source == "ldap" and not _is_protected_user(user.user_name):
                logger.warning("目录账号尝试本地密码登录，已拒绝: user=%s", user.user_name)
                return {
                    "status": "error_ldap_managed",
                    "message": "该账号由企业目录管理，请使用 LDAP 登录",
                }
```

文件顶部辅助函数：

```python
def _is_protected_user(user_name: str) -> bool:
    """内置保护账号判定。读配置会引入 IO，这里只认硬编码集合 —— 登录路径必须轻。"""
    from app.services.ldap_config import BUILTIN_PROTECTED_USERS

    return (user_name or "").strip().lower() in BUILTIN_PROTECTED_USERS
```

> 配置里追加的保护账号（`ldap_protected_users`）不在此处生效是有意的：
> 登录热路径不查 ConfigService。那部分保护靠「登录时压根不走本地分支」+
> 「设密接口拦截」两层，不需要在密码校验里再读一次配置。

- [ ] **Step 4: 跑测试 + 恢复 admin**

Run: `pytest tests/services/test_auth_source_guard.py -v`
Expected: 2 passed

恢复（若测试改写过 admin）：
```sql
UPDATE ai_agent_users SET auth_source='local' WHERE user_name='admin';
```

- [ ] **Step 5: 拦截设密与重置密码接口**

`auth.py` 的 `/me/password` 与 `/password-reset/request`，在拿到 `user` 之后插入同一段：

```python
    from app.services.auth_service import _is_protected_user  # 局部导入避免循环

    if getattr(user, "auth_source", "local") == "ldap" and not _is_protected_user(user.user_name):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该账号由企业目录管理，不支持在平台修改密码，请联系 IT",
        )
```

- [ ] **Step 6: 个人中心密码卡片适配**

`frontend/src/views/PersonalCenter.vue` 的密码卡片（约 1525 行起），
`userInfo.password_info.has_password` 分支之外增加「目录账号」分支：

```vue
<template v-if="isLdapManaged">
  <p class="text-xs mt-0.5 leading-relaxed text-gray-500">
    您的登录密码由企业目录（AD）统一管理，平台不保存也不修改域密码。
    如需变更，请联系 IT 服务台。
  </p>
</template>
<template v-else-if="userInfo.password_info?.has_password">
  <!-- 现有「距离上次修改已过 X 天」文案原样保留 -->
</template>
<template v-else>
  <!-- 现有「尚未设置登录密码」文案原样保留 -->
</template>
```

按钮区：

```vue
<button
  v-if="!isLdapManaged"
  type="button"
  @click="infoSubTab = 'security'"
  class="..."
>
  {{ userInfo.password_info?.has_password ? '去修改密码' : '去设置密码' }} →
</button>
<span v-else class="px-3 py-1.5 rounded-lg text-xs text-gray-400 border border-gray-200">无法在此修改</span>
```

计算属性：

```ts
const isLdapManaged = computed(() => userInfo.value?.auth_source === 'ldap')
```

> **后端要先把 `auth_source` 带出来**：`auth_service.py:235` 的 `_user_model_to_data()`
> 返回字典里加一行 `"auth_source": user.auth_source or "local",` ——
> `/auth/me`、`/auth/login`、`/auth/sso/login`、`/auth/ldap/login` 都走这个函数，改一处即可。
>
> 同时把 `password_expire_days` 的到期提醒（徽章 + 进度）在 `isLdapManaged` 时整块隐藏 ——
> 目录账号没有 `password_updated_at`，显示「已过 N 天」是在编造信息。

- [ ] **Step 7: 回归登录/密码相关测试**

Run: `pytest tests/api/portal/test_auth.py tests/services/ -k "auth or password" -v`
Expected: 无新增失败

- [ ] **Step 8: 汇报**

---

## Task 12: 测试连接与属性探测接口

**Files:**
- Modify: `app/api/portal/endpoints/auth.py`
- Test: `tests/api/portal/test_ldap_admin_api.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/portal/test_ldap_admin_api.py
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_ldap_test_requires_admin(client: AsyncClient, valid_api_key: str):
    resp = await client.post("/api/portal/auth/ldap/test", headers={"X-API-Key": valid_api_key})
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_ldap_test_returns_steps(client: AsyncClient, admin_api_key: str, monkeypatch):
    async def fake_test(cfg):
        return {"ok": False, "steps": [{"step": "parse_url", "ok": False, "detail": "未配置"}]}

    monkeypatch.setattr("app.services.ldap_service.LdapService.test_connection", staticmethod(fake_test))
    resp = await client.post("/api/portal/auth/ldap/test", headers={"X-API-Key": admin_api_key})
    assert resp.status_code == 200
    assert resp.json()["data"]["steps"][0]["step"] == "parse_url"
```

- [ ] **Step 2: 实现**

```python
@router.post("/ldap/test", summary="测试 LDAP 连接（管理员）")
async def ldap_test(
    admin: dict = Depends(require_permission("element", "element:system:edit")),
):
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapService

    cfg = await load_ldap_config()
    data = await LdapService.test_connection(cfg)
    return {"status": "success", "data": data}


@router.post("/ldap/probe-attributes", summary="读取目录属性样例（管理员）")
async def ldap_probe_attributes(
    admin: dict = Depends(require_permission("element", "element:system:edit")),
):
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapError, LdapService

    cfg = await load_ldap_config()
    try:
        data = await LdapService.probe_attributes(cfg)
    except LdapError as exc:
        raise HTTPException(status_code=400, detail=f"{exc.reason}: {exc.detail or exc}")
    return {"status": "success", "data": data}
```

> `require_permission` 的导入位置按 `auth.py` 现有写法（多数端点用 `Depends(require_permission("element", ...))`）。

- [ ] **Step 3: 跑测试**

Run: `pytest tests/api/portal/test_ldap_admin_api.py -v`
Expected: 2 passed

- [ ] **Step 4: 汇报**

---

# Phase F · 同步

## Task 13: 同步服务（建号 / 更新资料 / 来源归位）

**Files:**
- Create: `app/services/ldap_sync_service.py`
- Test: `tests/services/test_ldap_sync_service.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_ldap_sync_service.py
import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.user import User
from app.services.ldap_config import LdapConfig
from app.services.ldap_service import LdapUser
from app.services.ldap_sync_service import LdapSyncService

PREFIX = "ldaptest_sync_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(User).where(User.user_name.like(f"{PREFIX}%")))
        await s.commit()


def _cfg(**kw):
    base = dict(enabled=True, server_url="ldaps://h:636", base_dn="OU=T,DC=x,DC=cn",
                bind_dn="CN=s,DC=x,DC=cn", bind_password="p")
    base.update(kw)
    return LdapConfig(**base)


def _u(name, real=None, mail=None, dept=None):
    attrs = {"sAMAccountName": [name], "displayName": [real or name.upper()]}
    if mail:
        attrs["mail"] = [mail]
    if dept:
        attrs["department"] = [dept]
    return LdapUser(dn=f"CN={name},OU=研发部,OU=技术中心,OU=T,DC=x,DC=cn", attributes=attrs)


@pytest.mark.asyncio
async def test_create_skips_protected(monkeypatch):
    await _cleanup()
    monkeypatch.setattr(LdapSyncService, "_load_directory",
                        staticmethod(lambda cfg, names=None: _fake_list([_u("admin"), _u(f"{PREFIX}a")])))
    result = await LdapSyncService.sync(create_names=["admin", f"{PREFIX}a"])
    assert any(item["user_name"] == "admin" and item["reason"] == "protected"
               for item in result["skipped"])
    await _cleanup()


@pytest.mark.asyncio
async def test_refresh_does_not_touch_role_or_password(monkeypatch):
    await _cleanup()
    async with AsyncSessionLocal() as s:
        s.add(User(user_name=f"{PREFIX}b", role="admin", status=1,
                   auth_source="ldap", real_name="旧名字",
                   password_hash="$2b$12$abcdefghijklmnopqrstuv"))
        await s.commit()

    monkeypatch.setattr(LdapSyncService, "_load_directory",
                        staticmethod(lambda cfg, names=None: _fake_list([_u(f"{PREFIX}b", real="新名字")])))
    result = await LdapSyncService.sync(refresh_names=[f"{PREFIX}b"])

    async with AsyncSessionLocal() as s:
        user = (await s.execute(select(User).where(User.user_name == f"{PREFIX}b"))).scalar_one()
    assert user.real_name == "新名字"
    assert user.role == "admin"                    # 不动角色
    assert user.password_hash                        # 不动密码
    assert result["updated"] == 1
    await _cleanup()


@pytest.mark.asyncio
async def test_retag_dry_run_does_not_write(monkeypatch):
    await _cleanup()
    async with AsyncSessionLocal() as s:
        s.add(User(user_name=f"{PREFIX}c", role="user", status=1, auth_source="local"))
        await s.commit()

    monkeypatch.setattr(LdapSyncService, "_load_directory",
                        staticmethod(lambda cfg, names=None: _fake_list([_u(f"{PREFIX}c")])))
    result = await LdapSyncService.retag_legacy(dry_run=True)
    assert f"{PREFIX}c" in result["would_tag"]

    async with AsyncSessionLocal() as s:
        user = (await s.execute(select(User).where(User.user_name == f"{PREFIX}c"))).scalar_one()
    assert user.auth_source == "local"             # 干跑不落库
    await _cleanup()


async def _fake_list(users):
    return users
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/services/test_ldap_sync_service.py -v`
Expected: FAIL —— `ModuleNotFoundError`

- [ ] **Step 3: 实现**

```python
# app/services/ldap_sync_service.py
"""目录用户同步：批量建号 / 仅更新资料 / 存量来源归位。

三条硬规则（spec D13/D14/D21）：
  - refresh 模式绝不动 role / password_hash / status / dept_code / org_path
  - 部门只写 remark 文本，不改挂靠（dept_code 只能由 DepartmentService 维护）
  - 保护账号全链路跳过，并在结果里回报 skipped: protected
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func, select

from app.core.orm import AsyncSessionLocal
from app.models.user import AUTH_SOURCE_LDAP, User
from app.services.auth_service import AuthService
from app.services.ldap_config import LdapConfig, load_ldap_config
from app.services.ldap_service import LdapService, LdapUser, map_user_fields

logger = logging.getLogger(__name__)


class LdapSyncService:
    # ---------------- 目录读取（独立方法便于测试打桩） ----------------

    @staticmethod
    async def _load_directory(cfg: LdapConfig, names: Optional[Iterable[str]] = None) -> List[LdapUser]:
        users = await LdapService.list_users(cfg)
        if not names:
            return users
        wanted = {str(n).strip().lower() for n in names}
        out = []
        for user in users:
            mapped = map_user_fields(cfg, user)
            if mapped["user_name"] in wanted:
                out.append(user)
        return out

    # ---------------- 建号 ----------------

    @staticmethod
    async def sync(
        *,
        create_names: Optional[List[str]] = None,
        refresh_names: Optional[List[str]] = None,
        role_ids: Optional[List[int]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        cfg = await load_ldap_config()
        result: Dict[str, Any] = {
            "created": 0, "updated": 0, "skipped": [], "failed": [], "dry_run": dry_run,
        }

        targets: List[LdapUser] = []
        if create_names:
            targets += await LdapSyncService._load_directory(cfg, create_names)
        if refresh_names:
            targets += await LdapSyncService._load_directory(cfg, refresh_names)

        async with AsyncSessionLocal() as session:
            for ldap_user in targets:
                fields = map_user_fields(cfg, ldap_user)
                name = fields["user_name"]
                if not name:
                    result["failed"].append({"user_name": "", "reason": "empty_user_name"})
                    continue
                if cfg.is_protected(name):
                    result["skipped"].append({"user_name": name, "reason": "protected"})
                    continue

                existing = (
                    await session.execute(
                        select(User).where(func.lower(User.user_name) == name)
                    )
                ).scalar_one_or_none()

                if existing is None:
                    if not create_names:
                        result["skipped"].append({"user_name": name, "reason": "not_created_here"})
                        continue
                    if dry_run:
                        result["created"] += 1
                        continue
                    try:
                        await AuthService._create_ldap_user(session, cfg, fields)
                        await session.commit()
                        result["created"] += 1
                    except Exception as exc:  # noqa: BLE001
                        await session.rollback()
                        logger.warning("LDAP 同步建号失败: user=%s err=%r", name, exc)
                        result["failed"].append({"user_name": name, "reason": "create_failed"})
                    continue

                if not refresh_names:
                    result["skipped"].append({"user_name": name, "reason": "already_exists"})
                    continue

                # 仅更新资料：不动 role / password_hash / status / dept_code / org_path
                changed = False
                if fields.get("real_name") and existing.real_name != fields["real_name"]:
                    existing.real_name = fields["real_name"]
                    changed = True
                if fields.get("email") and existing.email != fields["email"]:
                    if not await AuthService.is_user_email_taken(fields["email"], exclude_user_id=existing.id):
                        existing.email = fields["email"]
                        changed = True
                if fields.get("remark") and existing.remark != fields["remark"]:
                    existing.remark = fields["remark"]
                    changed = True
                if fields.get("extra_data"):
                    try:
                        current = json.loads(existing.extra_data or "{}")
                    except (TypeError, ValueError):
                        current = {}
                    merged = {**current, **fields["extra_data"]}
                    serialized = json.dumps(merged, ensure_ascii=False)
                    if serialized != (existing.extra_data or ""):
                        existing.extra_data = serialized
                        changed = True

                if not changed:
                    result["skipped"].append({"user_name": name, "reason": "no_change"})
                    continue
                if dry_run:
                    result["updated"] += 1
                    continue
                await session.commit()
                result["updated"] += 1

        logger.info("LDAP 同步完成: created=%s updated=%s skipped=%s failed=%s dry_run=%s",
                    result["created"], result["updated"], len(result["skipped"]),
                    len(result["failed"]), dry_run)
        return result

    # ---------------- 存量来源归位（D20） ----------------

    @staticmethod
    async def retag_legacy(*, dry_run: bool = True) -> Dict[str, Any]:
        """把「目录里存在且本地已开通」的 local 账号标为 ldap。

        目录里没有的（平台手工建的外部账号）一律跳过；保护账号永远跳过。
        password_hash 保留不删，只让登录路径失效 —— 出问题能立刻回滚。
        """
        cfg = await load_ldap_config()
        users = await LdapService.list_users(cfg)
        dir_names = {map_user_fields(cfg, u)["user_name"] for u in users if map_user_fields(cfg, u)["user_name"]}

        would_tag: List[str] = []
        skipped: List[Dict[str, str]] = []

        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(User).where(
                        User.auth_source == "local", User.status == 1
                    )
                )
            ).scalars().all()

            for user in rows:
                name = (user.user_name or "").lower()
                if cfg.is_protected(name):
                    skipped.append({"user_name": name, "reason": "protected"})
                    continue
                if name not in dir_names:
                    skipped.append({"user_name": name, "reason": "not_in_directory"})
                    continue
                would_tag.append(name)
                if not dry_run:
                    user.auth_source = AUTH_SOURCE_LDAP

            if not dry_run and would_tag:
                await session.commit()

        return {"would_tag": would_tag, "skipped": skipped, "dry_run": dry_run,
                "tagged": 0 if dry_run else len(would_tag)}
```

- [ ] **Step 4: 跑测试**

Run: `pytest tests/services/test_ldap_sync_service.py -v`
Expected: 3 passed

- [ ] **Step 5: 汇报**

---

## Task 14: 同步与归位的 HTTP 接口

**Files:**
- Modify: `app/api/portal/endpoints/management.py`
- Test: `tests/api/portal/test_ldap_sync_api.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/portal/test_ldap_sync_api.py
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_ldap_sync_requires_admin(client: AsyncClient, valid_api_key: str):
    resp = await client.post("/api/portal/management/ldap-sync",
                             json={"mode": "create", "user_names": []},
                             headers={"X-API-Key": valid_api_key})
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_ldap_sync_config_roundtrip(client: AsyncClient, admin_api_key: str):
    resp = await client.get("/api/portal/management/ldap-sync-config",
                            headers={"X-API-Key": admin_api_key})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "schedule" in data and "scope" in data
```

- [ ] **Step 2: 实现**

```python
class LdapSyncRequest(BaseModel):
    mode: str = Field("create", description="create / refresh")
    user_names: List[str] = Field(default_factory=list)
    role: str = Field("user", description="系统身份，固定 user")
    role_ids: Optional[List[int]] = None
    dry_run: bool = False


class LdapSyncConfigRequest(BaseModel):
    schedule: str = Field("off", description="off/hourly/daily/weekly")
    scope: str = Field("both", description="both/create_only/refresh_only")


@router.get("/ldap-users", summary="列出目录用户（管理员）")
async def list_ldap_users(
    admin: dict = Depends(require_permission("element", "element:user:edit")),
    db: AsyncSession = Depends(get_db_session),
):
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_service import LdapService, map_user_fields

    cfg = await load_ldap_config()
    users = await LdapService.list_users(cfg)
    names = [map_user_fields(cfg, u)["user_name"] for u in users]
    existing = set(
        (await db.execute(select(User.user_name).where(func.lower(User.user_name).in_(
            [n for n in names if n]
        )))).scalars().all()
    )
    existing_lower = {n.lower() for n in existing}

    items = []
    for user in users:
        fields = map_user_fields(cfg, user)
        name = fields["user_name"]
        items.append({
            **fields,
            "dn": user.dn,
            "is_synced": name in existing_lower,
            "disabled_in_dir": user.is_disabled(),
        })
    return {"status": "success", "data": {"items": items, "total": len(items)}}


@router.post("/ldap-sync", summary="同步目录用户（管理员）")
async def ldap_sync(
    body: LdapSyncRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    from app.services.ldap_sync_service import LdapSyncService

    if body.mode == "create":
        result = await LdapSyncService.sync(
            create_names=body.user_names, role_ids=body.role_ids, dry_run=body.dry_run
        )
    elif body.mode == "refresh":
        result = await LdapSyncService.sync(
            refresh_names=body.user_names, role_ids=body.role_ids, dry_run=body.dry_run
        )
    else:
        raise HTTPException(status_code=400, detail="mode 只支持 create / refresh")
    return {"status": "success", "data": result}


@router.post("/ldap-sync/retag-legacy", summary="存量账号来源归位（管理员）")
async def retag_legacy(body: dict, admin: dict = Depends(require_permission("element", "element:user:edit"))):
    from app.services.ldap_sync_service import LdapSyncService

    result = await LdapSyncService.retag_legacy(dry_run=bool(body.get("dry_run", True)))
    return {"status": "success", "data": result}


@router.get("/ldap-sync-config", summary="读取同步配置（管理员）")
async def get_ldap_sync_config(admin: dict = Depends(require_permission("element", "element:user:edit"))):
    from app.services.ldap_config import load_ldap_config

    cfg = await load_ldap_config()
    return {"status": "success", "data": {"schedule": cfg.sync_schedule, "scope": cfg.sync_scope}}


@router.put("/ldap-sync-config", summary="保存同步配置并注册定时任务（管理员）")
async def save_ldap_sync_config(
    body: LdapSyncConfigRequest,
    admin: dict = Depends(require_permission("element", "element:user:edit")),
):
    from app.services.config_service import ConfigService

    if body.schedule not in ("off", "hourly", "daily", "weekly"):
        raise HTTPException(status_code=400, detail="schedule 取值非法")
    if body.scope not in ("both", "create_only", "refresh_only"):
        raise HTTPException(status_code=400, detail="scope 取值非法")

    await ConfigService.set_config("ldap_sync_schedule", body.schedule,
                                   category="login", changed_by=admin.get("user_name", "admin"))
    await ConfigService.set_config("ldap_sync_scope", body.scope,
                                   category="login", changed_by=admin.get("user_name", "admin"))

    from app.services.ai.scheduler_service import scheduler_service

    await scheduler_service.reschedule_ldap_user_sync()
    return {"status": "success", "data": {"schedule": body.schedule, "scope": body.scope}}
```

- [ ] **Step 3: 跑测试**

Run: `pytest tests/api/portal/test_ldap_sync_api.py -v`
Expected: 2 passed

- [ ] **Step 4: 汇报**

---

## Task 15: 同步抽屉与用户列表「来源」列

**Files:**
- Create: `frontend/src/components/LdapUserSyncDrawer.vue`
- Modify: `frontend/src/views/Users.vue`

- [ ] **Step 1: 建抽屉组件**

结构对齐 `ThirdPartyUserSyncDrawer.vue`（右侧滑出、`max-w-3xl`），内部四段：

```vue
<!-- 1. 自动同步 -->
<section class="space-y-3">
  <div class="flex items-center justify-between">
    <h3 class="text-sm font-bold text-gray-800 border-l-4 border-primary pl-2">自动同步</h3>
    <Switch v-model="autoEnabled" @update:modelValue="onAutoToggle" />
  </div>
  <p class="text-xs text-gray-400">与「第三方用户同步」用同一个调度器，周期选项一致。</p>
  <div class="grid grid-cols-2 gap-2">
    <button v-for="opt in scheduleOptions" :key="opt.value" @click="pickSchedule(opt.value)"
            :disabled="!autoEnabled" class="...">{{ opt.label }}<span class="block text-xs opacity-70">{{ opt.desc }}</span></button>
  </div>
  <div class="grid grid-cols-2 gap-3">
    <div>
      <label class="text-xs text-gray-500">同步范围</label>
      <select v-model="syncScope" class="...">
        <option value="both">新建 + 更新资料</option>
        <option value="create_only">仅新建未开通的人</option>
        <option value="refresh_only">仅更新已有用户的资料</option>
      </select>
    </div>
    <div>
      <label class="text-xs text-gray-500">目录里查不到的人</label>
      <div class="text-sm text-gray-500 flex items-center gap-2">
        <span class="px-1.5 py-0.5 rounded bg-gray-100 text-gray-500 text-xs">不动本地账号</span>
        <span class="text-xs text-gray-400">固定行为</span>
      </div>
    </div>
  </div>
</section>

<!-- 2. 账号来源归位 -->
<section class="space-y-2">
  <h3 class="text-sm font-bold text-gray-800 border-l-4 border-primary pl-2">账号来源归位</h3>
  <p class="text-xs text-gray-500">目录里存在、本地仍是「本地」来源的账号，会被标为 LDAP —— 标记后不能再走本地密码登录。</p>
  <button class="text-sm text-primary font-medium" :disabled="tagging" @click="runRetag(true)">预览将标记名单</button>
  <div v-if="retagResult" class="rounded-lg bg-sky-50 border border-sky-200 p-3 text-xs">
    将标记 <strong>{{ retagResult.would_tag.length }}</strong> 人，跳过 {{ retagResult.skipped.length }} 人
  </div>
</section>

<!-- 3. 手动同步：双模式 -->
<section class="space-y-3">
  <h3 class="text-sm font-bold text-gray-800 border-l-4 border-primary pl-2">手动同步</h3>
  <div class="inline-flex bg-gray-100 rounded-full p-1">
    <button @click="mode = 'create'" :class="mode === 'create' ? 'bg-white text-primary shadow' : 'text-gray-500'">
      新建账号（{{ createCandidates.length }}）
    </button>
    <button @click="mode = 'refresh'" :class="mode === 'refresh' ? 'bg-white text-primary shadow' : 'text-gray-500'">
      仅更新资料（{{ refreshCandidates.length }}）
    </button>
  </div>
  <!-- 两张表：create 表列未开通的人；refresh 表列与目录不一致的人，左右对照 -->
</section>

<!-- 4. 底部：系统身份固定 + 业务角色多选 -->
<div class="px-6 py-4 bg-gray-50 border-t flex items-start gap-4 flex-wrap">
  <div>
    <label class="text-xs text-gray-400">系统身份</label>
    <div class="text-sm text-gray-500">普通用户 (user) · 固定</div>
  </div>
  <div class="flex-1 min-w-[260px]">
    <label class="text-xs text-gray-400">分配业务角色（可选）</label>
    <div class="flex flex-wrap gap-2">
      <label v-for="role in businessRoles" :key="role.id" class="...">
        <input type="checkbox" :value="role.id" v-model="pickedRoleIds" />
        {{ role.name }}
      </label>
    </div>
  </div>
  <button class="btn-primary" :disabled="!canSubmit" @click="submit">立即同步</button>
</div>
```

关键逻辑：

```ts
const scheduleOptions = [
  { value: 'off', label: '关闭', desc: '不执行定时同步' },
  { value: 'hourly', label: '每小时', desc: '每小时整点执行' },
  { value: 'daily', label: '每天', desc: '每天凌晨 2:00' },
  { value: 'weekly', label: '每周', desc: '每周一凌晨 2:00' },
]

/** refresh 候选：只有和目录不一致的才出现，一致的不显示 —— 否则几百行里翻五个变更点没人看。 */
const refreshCandidates = computed(() =>
  directoryUsers.value.filter((u) => u.is_synced && hasDiff(u)),
)

async function submit() {
  const payload = {
    mode,
    user_names: pickedNames.value,
    role: 'user',
    role_ids: pickedRoleIds.value,
    dry_run: false,
  }
  const { data } = await axios.post('/api/portal/management/ldap-sync', payload)
  showToast(`新建 ${data.data.created} · 更新 ${data.data.updated} · 跳过 ${data.data.skipped.length}`, 'success')
  await loadDirectory()
}
```

- [ ] **Step 2: Users.vue 加入口与来源列**

「更多」菜单（现有 `同步 SSO 用户` 旁边）：

```vue
<button v-if="showLdapSync && canEditUser" @click="showLdapDrawer = true">
  同步 LDAP 用户
</button>
```

表格新增一列（放在「用户」之后）：

```vue
<th class="px-4 py-3 text-left text-xs font-semibold text-gray-500">来源</th>
...
<td class="px-4 py-3">
  <span :class="sourceClass(user.auth_source)">{{ sourceLabel(user.auth_source) }}</span>
</td>
```

```ts
const sourceLabel = (s?: string) => ({ ldap: 'LDAP', sso: 'SSO', local: '本地' }[s || 'local'] || '本地')
const sourceClass = (s?: string) => ({
  ldap: 'px-2 py-0.5 rounded text-xs bg-violet-50 text-violet-600 border border-violet-200',
  sso: 'px-2 py-0.5 rounded text-xs bg-primary/10 text-primary border border-primary/20',
  local: 'px-2 py-0.5 rounded text-xs bg-gray-100 text-gray-500 border border-gray-200',
}[s || 'local'])
```

`showLdapSync` 取自公开配置或 `ldap_sync_config` 接口，**LDAP 未启用时整项隐藏**。

- [ ] **Step 3: 类型检查**

Run: `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
Expected: 无新增错误

- [ ] **Step 4: 手测清单（用户在控制台执行）**

1. 打开抽屉 → 自动同步切「每天」→ 保存 → 后端日志出现 `system_ldap_user_sync` 注册。
2. 手动「新建账号」勾 2 人同步 → 用户列表出现 2 行，来源列显示 `LDAP`。
3. 「仅更新资料」只列出差异项。

- [ ] **Step 5: 汇报**

---

# Phase G · 定时同步

## Task 16: 调度器接入

**Files:**
- Modify: `app/services/ai/scheduler_service.py`
- Test: `tests/services/test_ldap_scheduler.py`

- [ ] **Step 1: 写失败测试（纯逻辑：周期 → cron）**

```python
# tests/services/test_ldap_scheduler.py
from app.services.ai.scheduler_service import _ldap_schedule_to_cron


def test_schedule_to_cron():
    assert _ldap_schedule_to_cron("off") is None
    assert _ldap_schedule_to_cron("hourly") == {"minute": 0}
    assert _ldap_schedule_to_cron("daily") == {"hour": 2, "minute": 0}
    assert _ldap_schedule_to_cron("weekly") == {"day_of_week": "mon", "hour": 2, "minute": 0}
    assert _ldap_schedule_to_cron("bogus") is None
```

- [ ] **Step 2: 实现**

照抄第三方同步的结构（`scheduler_service.py:1581` 与 `:2545`）：

```python
def _ldap_schedule_to_cron(schedule: str):
    if schedule == "hourly":
        return {"minute": 0}
    if schedule == "daily":
        return {"hour": 2, "minute": 0}
    if schedule == "weekly":
        return {"day_of_week": "mon", "hour": 2, "minute": 0}
    return None


async def _system_ldap_user_sync_job():
    """定时同步执行体。与第三方同步共用 APScheduler，但锁 key 独立。"""
    from app.services.ldap_config import load_ldap_config
    from app.services.ldap_sync_service import LdapSyncService
    from app.utils.platform_timezone import platform_now_naive

    cfg = await load_ldap_config()
    if not cfg.enabled:
        logger.info("LDAP 定时同步跳过：ldap_enabled=false")
        return

    lock_key = f"lock:system_ldap_user_sync:{platform_now_naive().strftime('%Y%m%d%H%M')}"
    token = await _acquire_redis_lock(lock_key, 600, label="ldap_user_sync")
    if not token:
        logger.info("LDAP 定时同步跳过：另一实例正在执行")
        return
    try:
        # 定时任务跑全量：把整棵目录拉下来，按 scope 决定做哪些动作。
        # sync() 的语义是「给了 names 就只处理这些名字，为 None 表示全量」——
        # 这里用空列表表示「这一侧不处理」，语义与手动同步保持一致。
        result = await LdapSyncService.sync(
            create_names=None if cfg.sync_scope in ("both", "create_only") else [],
            refresh_names=None if cfg.sync_scope in ("both", "refresh_only") else [],
        )
        logger.info("LDAP 定时同步完成: %s", result)
        if cfg.sync_scope in ("both", "create_only"):
            retag = await LdapSyncService.retag_legacy(dry_run=False)
            logger.info("LDAP 存量来源归位: tagged=%s skipped=%s",
                        retag.get("tagged"), len(retag.get("skipped") or []))
    except Exception:
        logger.exception("LDAP 定时同步失败")
    finally:
        await _release_redis_lock(lock_key, token, label="ldap_user_sync")
```

`scheduler_service` 类里加：

```python
    async def reschedule_ldap_user_sync(self, config=None):
        """按 ldap_sync_schedule 注册/移除定时任务（幂等）。"""
        if not self._scheduler:
            return

        from pytz import timezone

        from app.services.ldap_config import load_ldap_config

        tz = timezone(get_cached_platform_timezone())
        job_id = "system_ldap_user_sync"
        existing_job = self._scheduler.get_job(job_id)

        cfg = config or await load_ldap_config()
        cron_kwargs = _ldap_schedule_to_cron(cfg.sync_schedule) if cfg.enabled else None
        if not cron_kwargs:
            if existing_job:
                self._scheduler.remove_job(job_id)
                logger.info("LDAP 用户同步调度: disabled (removed job)")
            return

        trigger = CronTrigger(timezone=tz, **cron_kwargs)
        if existing_job and repr(existing_job.trigger) == repr(trigger):
            return
        if existing_job:
            self._scheduler.remove_job(job_id)
        self._scheduler.add_job(
            _system_ldap_user_sync_job, trigger=trigger, id=job_id,
            replace_existing=True, max_instances=1, coalesce=True,
        )
        logger.info("LDAP 用户同步调度已注册: schedule=%s", cfg.sync_schedule)
```

并在启动对账处（`scheduler_service.py:2172` 附近的 `reschedule_third_party_user_sync()` 调用旁）
补一行 `await self.reschedule_ldap_user_sync()`。

**同一个文件里再加一个登录日志清理任务**（保留期执行者）：

```python
async def _system_login_log_purge_job():
    """每天凌晨清理过期登录日志。读配置决定保留天数。"""
    from app.services.config_service import ConfigService
    from app.services.login_log_service import LoginLogService

    raw = await ConfigService.get("login_log_retention_days") or "180"
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = 180
    try:
        removed = await LoginLogService.purge_expired(days)
        logger.info("登录日志清理完成: retention_days=%s removed=%s", days, removed)
    except Exception:
        logger.exception("登录日志清理失败")
```

注册（在 `SchedulerService.start()` 里与其它系统任务一起，或在 `reschedule_ldap_user_sync`
末尾顺手注册一次 —— 它不随 LDAP 开关变化）：

```python
        purge_job_id = "system_login_log_purge"
        if not self._scheduler.get_job(purge_job_id):
            self._scheduler.add_job(
                _system_login_log_purge_job,
                trigger=CronTrigger(timezone=tz, hour=3, minute=10),
                id=purge_job_id,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            logger.info("登录日志清理调度已注册: 每天 03:10")
```

- [ ] **Step 3: 跑测试**

Run: `pytest tests/services/test_ldap_scheduler.py -v`
Expected: 1 passed

- [ ] **Step 4: 汇报**

---

# Phase H · 参数页与收尾

## Task 17: 参数设置「登录选项」分组

**Files:**
- Modify: `frontend/src/views/SystemConfig.vue`
- Test: `tests/frontend/test_login_options_group_contract.py`

- [ ] **Step 1: 写契约测试**

```python
# tests/frontend/test_login_options_group_contract.py
from pathlib import Path

SRC = Path("frontend/src/views/SystemConfig.vue")


def _src() -> str:
    return SRC.read_text(encoding="utf-8")


def test_login_group_registered():
    src = _src()
    assert "'login'" in src
    assert "登录选项" in src


def test_moved_keys_removed_from_general_order():
    """三个键已经从 general 的 order 数组里挪走，不要再排在那里。"""
    src = _src()
    general_block = src[src.index("if (category === 'general')"): src.index("if (category === 'metadata')")]
    for key in ("hide_login_apikey", "password_expire_days", "user_registration_enabled"):
        assert key not in general_block


def test_login_group_renders_five_sections():
    src = _src()
    for mark in ("登录方式总览", "SSO 统一认证", "LDAP / AD 目录服务", "本地账号：注册与密码策略", "登录日志"):
        assert mark in src
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_login_options_group_contract.py -v`
Expected: FAIL

- [ ] **Step 3: 注册分组**

`getCategoryLabel` 的 map 补：

```ts
    'login':         { short: '登录选项',    full: '登录选项 (Sign-in Options)' },
```

`CATEGORY_ICONS` 补（图标从 `@heroicons/vue/24/outline` 里选一个钥匙类）：

```ts
  'login':         KeyIcon,
```

`getVisibleItems` 里从 `general` 的 order 数组删除 `hide_login_apikey` / `password_expire_days` / `user_registration_enabled`，并新增：

```ts
  if (category === 'login') {
    const order = [
      'hide_login_apikey',
      'yovole_sso_enabled',
      'ldap_enabled',
      'ldap_server_url',
      'ldap_base_dn',
      'ldap_bind_dn',
      'ldap_bind_password',
      'ldap_tls_verify',
      'ldap_timeout',
      'ldap_user_filter',
      'ldap_attr_map',
      'ldap_provision_mode',
      'ldap_initial_status',
      'ldap_default_business_roles',
      'ldap_refresh_profile_on_login',
      'ldap_only_enabled_accounts',
      'ldap_protected_users',
      'ldap_sync_schedule',
      'ldap_sync_scope',
      'user_registration_enabled',
      'password_expire_days',
      'login_log_retention_days',
    ]
    list.sort((a, b) => {
      const idxA = order.indexOf(a.key)
      const idxB = order.indexOf(b.key)
      if (idxA !== -1 && idxB !== -1) return idxA - idxB
      if (idxA !== -1) return -1
      if (idxB !== -1) return 1
      return a.key.localeCompare(b.key)
    })
  }
```

- [ ] **Step 4: 分段渲染**

分组卡片内部按原型五段排：段标题用 `.section-title` 等价结构，`ldap_*` 配置项包在
`v-if="ldapEnabled"` 的容器里（**开关关闭时整段不渲染，不是置灰**）；纯 JSON 类字段
（`ldap_attr_map` / `ldap_default_business_roles`）走自定义控件，不落到默认的文本框分支：

```vue
<!-- LDAP 段：随总开关显隐 -->
<template v-if="ldapEnabled">
  <div class="border-t border-gray-100 pt-4 mt-2">
    <p class="text-xs font-semibold text-gray-700 mb-2">LDAP / AD 目录服务</p>
    <!-- 连接信息 + 字段映射（含「读取目录属性」按钮）+ 账号处理策略（含保护账号） -->
  </div>
</template>
<div v-else class="text-xs text-gray-400 py-2">打开上方 LDAP 开关后可配置连接信息与账号策略</div>
```

`ldapEnabled` 计算属性：

```ts
const ldapEnabled = computed(() =>
  (configGroups.value['login'] || []).find((i) => i.key === 'ldap_enabled')?.value === 'true',
)
```

- [ ] **Step 5: 跑契约测试 + 类型检查**

Run: `pytest --confcutdir=tests/frontend tests/frontend/test_login_options_group_contract.py tests/frontend/test_boolean_config_toggle_contract.py -v`
Expected: 全 passed

Run: `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
Expected: 无新增错误

- [ ] **Step 6: 汇报**

---

## Task 18: 收尾（依赖、文档、验收）

**Files:**
- Modify: `requirements.txt`（已在 Task 6 完成，此处只核对）
- Modify: `tests/CHECKLIST.md`
- Modify: `docs/superpowers/specs/2026-12-08-ldap-login-design.md`（若实施中偏离，回写）

- [ ] **Step 1: 核对依赖与镜像**

```bash
grep -n "ldap3" requirements.txt
grep -n "ldap-utils\|less\|lsof" docker/Dockerfile
```
Expected: 三行都在。

- [ ] **Step 2: 跑本轮相关测试范围**

```bash
pytest tests/services/test_ldap_config.py tests/services/test_ldap_service.py        tests/services/test_ldap_mapping.py tests/services/test_ldap_sync_service.py        tests/services/test_authenticate_ldap_user.py tests/services/test_auth_source_guard.py        tests/services/test_login_log_service.py tests/services/test_ldap_scheduler.py -v

pytest tests/api/portal/test_ldap_login_api.py tests/api/portal/test_ldap_admin_api.py        tests/api/portal/test_ldap_sync_api.py tests/api/portal/test_login_logs.py        tests/api/portal/test_login_logs_api.py -v

pytest --confcutdir=tests/frontend tests/frontend/test_ldap_login_tab_contract.py        tests/frontend/test_login_options_group_contract.py -v
```

Expected: 全部 passed。**不跑后端全量、不跑前端全量**（按项目约定）。

- [ ] **Step 3: 更新 `tests/CHECKLIST.md`**

新增一行，列出本轮全部改动文件、新建的迁移、原型路径、上表跑过的测试命令。

- [ ] **Step 4: 端到端验收（用户在控制台执行）**

按 spec §14 的 9 条上线检查清单逐条走；其中三条必须有明确结论：

1. `admin` 用**本地密码**能登录（LDAP 全开的情况下）。
2. AD 里存在同名 `admin` 时，用域密码登录平台超管**失败**。
3. 用户管理「登录日志」能查到刚才的成败记录，失败原因显示中文。

- [ ] **Step 5: 汇报最终结果**

列出：改动文件清单、跑过的测试及结果、未跑的测试及原因、需要用户执行的命令（迁移 + 重建镜像 + `./dev.sh`）。
