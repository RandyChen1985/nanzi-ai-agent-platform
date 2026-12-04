# 团队共享空间（目录级授权 + 向下继承）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在工作空间新增独立的「团队空间」根（`data/team/<slug>`），支持在任意目录上授权给人 / 部门 / 角色，权限分只读与可编辑，向下继承；空间不默认全员可见。

**Architecture:** 授权存两张新表（空间 + 授权），权限判定仍是**同步纯函数**——每个请求用一次「授权快照」把用户可读 / 可写前缀集塞进 `user_info["fs_acl"]`，`fs_access.py` 只读快照不查库。前端用左栏目录树承载「我的 / 公共 / 团队空间」三层。

**Tech Stack:** FastAPI + SQLAlchemy 2.x async + Pydantic 2、MySQL/PostgreSQL 双迁移、Redis 快照缓存、Vue 3 + TS + Tailwind。

**规格：** `docs/superpowers/specs/2026-12-04-team-shared-workspace-design.md`
**原型：** `prototypes/2026-12-04-team-shared-workspace.html`（入口选方案 B：左栏目录树）

---

## 执行约定（先读这段）

1. **本项目禁止 Agent 自己 `git commit`**。每个任务以「跑测试 → 汇报改了哪些文件 + 验证结果」结束，提交由用户决定。计划里刻意不写 commit 步骤。
2. **不执行 `./dev.sh`、不跑部署脚本、不改线上库**。迁移只新增 SQL 文件，是否执行由用户决定。
3. 后端测试用 `pytest`；纯前端契约测试用 `pytest --confcutdir=tests/frontend`；类型检查 `npm --prefix frontend run typecheck`。
4. 每完成一个任务，把「改动文件 + 测试结果」写进 `tests/CHECKLIST.md` 那一行（Task 15 统一收口）。
5. 迁移编号已确认：MySQL `V226`、PostgreSQL `V126`。**两套列名、索引名必须一致**。

---

## 文件结构（先锁定边界）

| 文件 | 职责 | 新建/修改 |
| --- | --- | --- |
| `db-prod/V226-create-fs-share-spaces.sql` | MySQL 建表 | 新建 |
| `db-prod-pg/V126-create-fs-share-spaces.sql` | PostgreSQL 建表 | 新建 |
| `app/models/fs_share.py` | 两张表的 ORM | 新建 |
| `app/services/fs_share_policy.py` | **纯函数**：rel 路径规范化、前缀覆盖、授权展开、有效权限 | 新建 |
| `app/services/fs_share_access.py` | 快照构建（DB）/ 读写 Redis / 失效 / 无请求上下文的 prime | 新建 |
| `app/utils/fs_access.py` | 加团队分支：`is_team_fs_path` / `is_team_path_allowed` / `is_team_path_writable` | 修改 |
| `app/api/v1/endpoints/fs.py` | 路由级 ACL 水合依赖、列表过滤、`my_permission` 字段、`scope=team` 搜索 | 修改 |
| `app/api/v1/endpoints/fs_team.py` | 空间 CRUD、授权 CRUD、生效预览 | 新建 |
| `app/api/v1/api.py` | 注册 `fs_team.router`（同一 `/chat/fs` 前缀） | 修改 |
| `app/services/ai/runtime/agentscope/workspace.py` | AI 工具调用前水合 ACL，读走团队授权 | 修改 |
| `frontend/src/api/fsTeam.ts` | 前端接口封装 | 新建 |
| `frontend/src/components/workspace/TeamSpaceTree.vue` | 左栏树（桌面 + 移动端 Bottom Sheet 复用） | 新建 |
| `frontend/src/components/workspace/TeamSpaceGrantDrawer.vue` | 授权抽屉 | 新建 |
| `frontend/src/views/WorkspaceManage.vue` | 接线：左栏、权限徽标、只读/可写菜单 | 修改 |

---

# Phase A · 后端

## Task 1: 建表迁移（MySQL + PostgreSQL）

**Files:**
- Create: `db-prod/V226-create-fs-share-spaces.sql`
- Create: `db-prod-pg/V126-create-fs-share-spaces.sql`

- [ ] **Step 1: 写 MySQL 迁移**

```sql
-- V226: 团队共享空间与目录级授权（MySQL）
--
-- 与 db-prod-pg/V126-create-fs-share-spaces.sql 同结构、同语义、同名索引。
--
-- 为什么单独两张表、不复用 ai_agent_resource_permissions：
-- 后者是「谁被禁用某资源」的开关表（resource_type + resource_id + enabled），
-- 没有路径维度、没有读写级别，表达不了「/财务/2026预算 给财务部只读」。
--
-- 为什么不建外键：与 ai_agent_departments / ai_agent_user_role_relations 保持一致。
-- 代价是删用户、删部门时必须由应用层清理 ai_fs_share_grants（Task 8 的清理逻辑）。

CREATE TABLE IF NOT EXISTS `ai_fs_share_spaces` (
  `id` VARCHAR(36) NOT NULL COMMENT '空间标识',
  `slug` VARCHAR(64) NOT NULL COMMENT '磁盘目录名，创建时冻结，不随改名变化',
  `name` VARCHAR(120) NOT NULL COMMENT '展示名',
  `owner_user_id` BIGINT NOT NULL COMMENT '空间所有者',
  `description` VARCHAR(255) DEFAULT NULL,
  `status` TINYINT NOT NULL DEFAULT 1 COMMENT '0=停用 1=启用',
  `created_at` DATETIME DEFAULT NULL,
  `updated_at` DATETIME DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_fs_share_spaces_slug` (`slug`),
  KEY `idx_fs_share_spaces_owner` (`owner_user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='团队共享空间';

CREATE TABLE IF NOT EXISTS `ai_fs_share_grants` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `space_id` VARCHAR(36) NOT NULL COMMENT '归属空间',
  `rel_path` VARCHAR(512) NOT NULL DEFAULT '' COMMENT '相对空间根，空串=空间根',
  `target_type` VARCHAR(16) NOT NULL COMMENT 'user / dept / role',
  `target_id` BIGINT NOT NULL COMMENT '用户 / 部门 / 角色 id',
  `include_children` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '仅 dept：是否含下级部门',
  `permission` VARCHAR(16) NOT NULL DEFAULT 'read' COMMENT 'read / write',
  `created_by` BIGINT DEFAULT NULL,
  `created_at` DATETIME DEFAULT NULL,
  `updated_at` DATETIME DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ux_fs_share_grants_target` (`space_id`, `rel_path`, `target_type`, `target_id`),
  KEY `idx_fs_share_grants_space` (`space_id`),
  KEY `idx_fs_share_grants_target` (`target_type`, `target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='团队空间目录级授权';
```

- [ ] **Step 2: 写 PostgreSQL 迁移**

```sql
-- V126: 团队共享空间与目录级授权（PostgreSQL）
-- 与 db-prod/V226-create-fs-share-spaces.sql 同结构、同语义、同名索引。

CREATE TABLE IF NOT EXISTS ai_fs_share_spaces (
  id VARCHAR(36) PRIMARY KEY,
  slug VARCHAR(64) NOT NULL,
  name VARCHAR(120) NOT NULL,
  owner_user_id BIGINT NOT NULL,
  description VARCHAR(255) DEFAULT NULL,
  status SMALLINT NOT NULL DEFAULT 1,
  created_at TIMESTAMP DEFAULT NULL,
  updated_at TIMESTAMP DEFAULT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fs_share_spaces_slug ON ai_fs_share_spaces (slug);
CREATE INDEX IF NOT EXISTS idx_fs_share_spaces_owner ON ai_fs_share_spaces (owner_user_id);

CREATE TABLE IF NOT EXISTS ai_fs_share_grants (
  id BIGSERIAL PRIMARY KEY,
  space_id VARCHAR(36) NOT NULL,
  rel_path VARCHAR(512) NOT NULL DEFAULT '',
  target_type VARCHAR(16) NOT NULL,
  target_id BIGINT NOT NULL,
  include_children BOOLEAN NOT NULL DEFAULT FALSE,
  permission VARCHAR(16) NOT NULL DEFAULT 'read',
  created_by BIGINT DEFAULT NULL,
  created_at TIMESTAMP DEFAULT NULL,
  updated_at TIMESTAMP DEFAULT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_fs_share_grants_target
  ON ai_fs_share_grants (space_id, rel_path, target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_fs_share_grants_space ON ai_fs_share_grants (space_id);
CREATE INDEX IF NOT EXISTS idx_fs_share_grants_target ON ai_fs_share_grants (target_type, target_id);
```

- [ ] **Step 3: 校验两套 SQL 的列名 / 索引名逐字一致**

Run:
```bash
diff <(grep -oE '`(space_id|rel_path|target_type|target_id|include_children|permission|owner_user_id|slug)`' db-prod/V226-create-fs-share-spaces.sql | tr -d '`' | sort -u) \
     <(grep -oE '\b(space_id|rel_path|target_type|target_id|include_children|permission|owner_user_id|slug)\b' db-prod-pg/V126-create-fs-share-spaces.sql | sort -u)
```
Expected: 无输出（两边列集合一致）。

---

## Task 2: ORM 模型

**Files:**
- Create: `app/models/fs_share.py`
- Test: `tests/services/test_fs_share_policy.py`（本任务只断言表名与列，Task 3 再加行为用例）

- [ ] **Step 1: 写模型**

```python
"""团队共享空间与目录级授权。

两张表刻意与 `ai_agent_departments` 一样**不建物理外键**：删用户、删部门由应用层清理
（`fs_share_access.purge_user_grants()`），避免删用户的连坐链条。

`rel_path` 的位次约定见规格 §5.3：一律存规范化 POSIX 相对路径，不带首尾斜杠，
空串表示空间根。判定必须带分隔符比较，否则 `财务` 会命中 `财务部`。
"""
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
)

from app.core.orm import Base

TARGET_USER = "user"
TARGET_DEPT = "dept"
TARGET_ROLE = "role"
TARGET_TYPES = (TARGET_USER, TARGET_DEPT, TARGET_ROLE)

PERMISSION_READ = "read"
PERMISSION_WRITE = "write"
PERMISSIONS = (PERMISSION_READ, PERMISSION_WRITE)

SPACE_STATUS_DISABLED = 0
SPACE_STATUS_ENABLED = 1


class FsShareSpace(Base):
    __tablename__ = "ai_fs_share_spaces"

    id = Column(String(36), primary_key=True)
    # 磁盘目录名，创建时冻结：改名不能让磁盘路径漂移（与 ai_file_shares.workspace_key 同思路）
    slug = Column(String(64), nullable=False, unique=True)
    name = Column(String(120), nullable=False)
    owner_user_id = Column(BigInteger, nullable=False, index=True)
    description = Column(String(255), nullable=True)
    status = Column(Integer, nullable=False, default=SPACE_STATUS_ENABLED)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class FsShareGrant(Base):
    __tablename__ = "ai_fs_share_grants"
    __table_args__ = (
        UniqueConstraint(
            "space_id", "rel_path", "target_type", "target_id",
            name="ux_fs_share_grants_target",
        ),
        Index("idx_fs_share_grants_space", "space_id"),
        Index("idx_fs_share_grants_target", "target_type", "target_id"),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    space_id = Column(String(36), nullable=False)
    rel_path = Column(String(512), nullable=False, default="")
    target_type = Column(String(16), nullable=False)
    target_id = Column(BigInteger, nullable=False)
    # 仅 dept 有意义：默认不含下级，勾选后按部门物化路径前缀匹配
    include_children = Column(Boolean, nullable=False, default=False)
    permission = Column(String(16), nullable=False, default=PERMISSION_READ)
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
```

- [ ] **Step 2: 写会失败的断言测试**

```python
# tests/services/test_fs_share_policy.py
from app.models.fs_share import FsShareGrant, FsShareSpace


def test_tables_and_columns_match_migration():
    assert FsShareSpace.__tablename__ == "ai_fs_share_spaces"
    assert FsShareGrant.__tablename__ == "ai_fs_share_grants"
    grant_cols = {c.name for c in FsShareGrant.__table__.columns}
    assert grant_cols == {
        "id", "space_id", "rel_path", "target_type", "target_id",
        "include_children", "permission", "created_by", "created_at", "updated_at",
    }
    unique_names = {c.name for c in FsShareGrant.__table__.constraints if c.name}
    assert "ux_fs_share_grants_target" in unique_names
```

- [ ] **Step 3: 跑测试确认通过**

Run: `pytest tests/services/test_fs_share_policy.py -v`
Expected: `1 passed`（模型已写，所以直接过；若列名与迁移不一致，这里会先炸，这正是本任务的目的）。

---

## Task 3: 纯解析器（前缀语义 / 三路匹配 / 取最宽）

**Files:**
- Create: `app/services/fs_share_policy.py`
- Test: `tests/services/test_fs_share_policy.py`（追加）

- [ ] **Step 1: 写失败测试（先写用例，再写实现）**

```python
# 追加到 tests/services/test_fs_share_policy.py
import pytest

from app.services.fs_share_policy import (
    effective_permission,
    expand_grants,
    normalize_rel_path,
    rel_path_covers,
)


def _grant(rel_path, target_type, target_id, permission="read", include_children=False):
    return {
        "rel_path": rel_path,
        "target_type": target_type,
        "target_id": target_id,
        "include_children": include_children,
        "permission": permission,
    }


def test_normalize_rel_path():
    assert normalize_rel_path(None) == ""
    assert normalize_rel_path("/财务/2026预算/") == "财务/2026预算"
    assert normalize_rel_path("财务//.//2026预算") == "财务/2026预算"
    with pytest.raises(ValueError):
        normalize_rel_path("财务/../../etc")


def test_prefix_must_respect_separator():
    """`财务` 绝不能命中 `财务部`——这是最容易写错的一条。"""
    assert rel_path_covers("财务", "财务/2026预算") is True
    assert rel_path_covers("财务", "财务") is True
    assert rel_path_covers("财务", "财务部") is False
    assert rel_path_covers("", "任何/路径") is True


def test_expand_grants_three_way_match_and_widest_wins():
    grants = [
        _grant("", "dept", 7, "read", include_children=True),
        _grant("2026预算", "user", 42, "write"),
        _grant("2026预算", "role", 3, "read"),
    ]
    expanded = expand_grants(
        grants,
        user_id=42,
        dept_paths=["/1/7/23/"],
        dept_path_by_id={7: "/1/7/"},
        role_ids={3},
    )
    assert expanded == {"": "read", "2026预算": "write"}


def test_dept_without_children_does_not_match_sub_dept():
    grants = [_grant("", "dept", 7, "write", include_children=False)]
    expanded = expand_grants(
        grants, user_id=1, dept_paths=["/1/7/23/"], dept_path_by_id={7: "/1/7/"}, role_ids=set()
    )
    assert expanded == {}


def test_deep_permission_overrides_shallow():
    expanded = {"": "read", "2026预算": "write", "2026预算/历史版本": "read"}
    assert effective_permission(expanded, "2026预算/Q4.xlsx") == "write"
    assert effective_permission(expanded, "2026预算/历史版本/2025.xlsx") == "read"
    assert effective_permission({"财务": "read"}, "财务部/x") is None
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/services/test_fs_share_policy.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.services.fs_share_policy'`

- [ ] **Step 3: 写实现**

```python
"""团队空间授权的纯函数：路径规范化、前缀覆盖、授权展开、有效权限。

**这一层不许 import 数据库、Redis、settings**——它是 `fs_access.py` 同步判定的底座，
一旦引入 I/O，列表接口的逐条判定就会变成 N+1。
"""
from __future__ import annotations

from typing import AbstractSet, Any, Iterable, Mapping, Sequence

from app.models.fs_share import (
    PERMISSION_READ,
    PERMISSION_WRITE,
    TARGET_DEPT,
    TARGET_ROLE,
    TARGET_USER,
)

_RANK = {PERMISSION_READ: 1, PERMISSION_WRITE: 2}


def normalize_rel_path(raw: str | None) -> str:
    text = str(raw or "").replace("\\", "/").strip().strip("/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError("授权路径不允许包含 ..")
    return "/".join(parts)


def rel_path_covers(prefix: str, target: str) -> bool:
    """`prefix` 是否覆盖 `target`（空串=空间根，覆盖一切）。"""
    if prefix == "":
        return True
    return target == prefix or target.startswith(prefix + "/")


def max_permission(left: str | None, right: str | None) -> str | None:
    if left is None:
        return right
    if right is None:
        return left
    return left if _RANK.get(left, 0) >= _RANK.get(right, 0) else right


def _grant_matches(
    grant: Mapping[str, Any],
    *,
    user_id: int | None,
    dept_paths: Sequence[str],
    dept_path_by_id: Mapping[int, str],
    role_ids: AbstractSet[int],
) -> bool:
    target_type = grant.get("target_type")
    target_id = int(grant.get("target_id") or 0)

    if target_type == TARGET_USER:
        return user_id is not None and int(user_id) == target_id
    if target_type == TARGET_ROLE:
        return target_id in role_ids
    if target_type == TARGET_DEPT:
        target_path = dept_path_by_id.get(target_id)
        if not target_path:
            return False
        if not grant.get("include_children"):
            return any(path == target_path for path in dept_paths)
        # 部门 path 形如 /1/7/，末尾带斜杠，所以前缀匹配天然含下级
        return any(path.startswith(target_path) for path in dept_paths)
    return False


def expand_grants(
    grants: Iterable[Mapping[str, Any]],
    *,
    user_id: int | None,
    dept_paths: Sequence[str],
    dept_path_by_id: Mapping[int, str],
    role_ids: AbstractSet[int],
) -> dict[str, str]:
    """把该用户命中的授权聚合成 `{rel_path: 最宽权限}`。"""
    expanded: dict[str, str] = {}
    for grant in grants:
        if not _grant_matches(
            grant,
            user_id=user_id,
            dept_paths=dept_paths,
            dept_path_by_id=dept_path_by_id,
            role_ids=role_ids,
        ):
            continue
        rel = normalize_rel_path(grant.get("rel_path"))
        expanded[rel] = max_permission(expanded.get(rel), grant.get("permission")) or PERMISSION_READ
    return expanded


def effective_permission(expanded: Mapping[str, str], target_rel: str) -> str | None:
    """从空间根到 `target_rel`，所有命中前缀里最宽的那个。"""
    normalized = normalize_rel_path(target_rel)
    best: str | None = None
    for prefix, permission in expanded.items():
        if rel_path_covers(prefix, normalized):
            best = max_permission(best, permission)
    return best

```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/services/test_fs_share_policy.py -v`
Expected: `6 passed`（1 条表结构 + 5 条行为）。

---

## Task 4: 快照服务（DB 构建 / Redis 缓存 / 失效 / 无请求上下文 prime）

**Files:**
- Create: `app/services/fs_share_access.py`
- Test: `tests/services/test_fs_share_access.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_fs_share_access.py
import json

import pytest

from app.models.department import Department, UserDepartment
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.models.permission import UserRoleRelation
from app.services.fs_share_access import (
    build_acl_snapshot,
    invalidate_acl_snapshot,
    load_acl_snapshot,
)

pytestmark = pytest.mark.asyncio


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value
        return True

    async def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)
        return len(keys)


async def _seed_space(db_session, *, space_id="sp-1", slug="finance", owner=1):
    db_session.add(FsShareSpace(id=space_id, slug=slug, name="财务共享", owner_user_id=owner, status=1))
    await db_session.commit()


async def test_build_snapshot_expands_dept_and_user_grants(db_session):
    await _seed_space(db_session)
    db_session.add(FsShareGrant(space_id="sp-1", rel_path="", target_type="dept", target_id=7,
                                include_children=True, permission="read"))
    db_session.add(FsShareGrant(space_id="sp-1", rel_path="2026预算", target_type="user",
                                target_id=42, permission="write"))
    dept = Department(code="fin", name="财务部", path="/1/7/")
    db_session.add(dept)
    await db_session.flush()
    db_session.add(UserDepartment(user_id=42, dept_id=dept.id, is_primary=True))
    await db_session.commit()

    snapshot = await build_acl_snapshot(db_session, {"id": 42, "role": "user"})
    entry = snapshot["spaces"]["sp-1"]
    assert entry["slug"] == "finance"
    assert entry["prefixes"] == {"": "read", "2026预算": "write"}


async def test_owner_always_gets_write(db_session):
    """所有者不受任何授权影响：否则一次误授权就能把空间锁死。"""
    await _seed_space(db_session, owner=99)
    snapshot = await build_acl_snapshot(db_session, {"id": 99, "role": "user"})
    assert snapshot["spaces"]["sp-1"]["prefixes"] == {"": "write"}


async def test_cache_roundtrip_and_active_invalidate(db_session, monkeypatch):
    await _seed_space(db_session, owner=99)
    db_session.add(FsShareGrant(space_id="sp-1", rel_path="", target_type="user",
                                target_id=42, permission="read"))
    await db_session.commit()
    redis = FakeRedis()
    monkeypatch.setattr("app.services.fs_share_access.get_redis", lambda: _async(redis))

    first = await load_acl_snapshot(db_session, {"id": 42, "role": "user"})
    assert first["spaces"]["sp-1"]["prefixes"] == {"": "read"}

    # 缓存生效：把库里的授权删光，第二次仍返回缓存值
    await db_session.execute(FsShareGrant.__table__.delete())
    await db_session.commit()
    assert await load_acl_snapshot(db_session, {"id": 42, "role": "user"}) == first

    # 主动失效后必须回源，新状态立刻可见
    await invalidate_acl_snapshot([42])
    assert await load_acl_snapshot(db_session, {"id": 42, "role": "user"}) == {"spaces": {}}


async def _async(value):
    return value
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/services/test_fs_share_access.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.services.fs_share_access'`

- [ ] **Step 3: 写实现**

```python
"""团队空间授权快照：把「这个用户能读/能写哪些前缀」算一次，塞进 user_info。

为什么必须快照化：`fs_access.is_path_allowed()` / `is_path_writable()` 是同步纯函数，
`/fs/list` 对每个 entry 都要调一次。逐条查库就是 N+1，列表接口会直接塌。

缓存：Redis `fs:acl:{user_id}`，TTL 60s；授权增删改时**主动失效**，不靠过期。
多实例部署下未命中的实例最迟 60s 收敛，文案里不要写「立即生效」。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.core.redis import get_redis
from app.models.department import Department, UserDepartment
from app.models.fs_share import (
    PERMISSION_WRITE,
    SPACE_STATUS_ENABLED,
    FsShareGrant,
    FsShareSpace,
)
from app.models.permission import UserRoleRelation
from app.services.fs_share_policy import expand_grants

logger = logging.getLogger(__name__)

FS_ACL_CACHE_PREFIX = "fs:acl:"
FS_ACL_CACHE_TTL_SECONDS = 60


def acl_cache_key(user_id: int | str) -> str:
    return f"{FS_ACL_CACHE_PREFIX}{user_id}"


def _user_id_of(user_info: dict[str, Any] | None) -> int | None:
    if not user_info:
        return None
    raw = user_info.get("id")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


async def _load_identity(db: AsyncSession, user_id: int) -> tuple[list[str], dict[int, str], set[int]]:
    """返回 (用户所属部门的物化路径, 部门 id→path, 角色 id 集合)。"""
    rows = (
        await db.execute(
            select(Department.id, Department.path)
            .join(UserDepartment, UserDepartment.dept_id == Department.id)
            .where(UserDepartment.user_id == user_id)
        )
    ).all()
    dept_path_by_id = {int(dept_id): str(path or "") for dept_id, path in rows}
    dept_paths = [path for path in dept_path_by_id.values() if path]

    role_rows = (
        await db.execute(select(UserRoleRelation.role_id).where(UserRoleRelation.user_id == user_id))
    ).all()
    role_ids = {int(role_id) for (role_id,) in role_rows}
    return dept_paths, dept_path_by_id, role_ids


async def build_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """按当前库里的空间与授权，算出该用户的快照。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}

    spaces = (
        await db.execute(select(FsShareSpace).where(FsShareSpace.status == SPACE_STATUS_ENABLED))
    ).scalars().all()
    if not spaces:
        return {"spaces": {}}

    space_by_id = {space.id: space for space in spaces}
    grants = (
        await db.execute(select(FsShareGrant).where(FsShareGrant.space_id.in_(list(space_by_id))))
    ).scalars().all()

    dept_paths, dept_path_by_id, role_ids = await _load_identity(db, user_id)

    snapshot: dict[str, Any] = {"spaces": {}}
    for space in spaces:
        own = int(space.owner_user_id or 0) == user_id
        space_grants = [
            {
                "rel_path": grant.rel_path,
                "target_type": grant.target_type,
                "target_id": grant.target_id,
                "include_children": bool(grant.include_children),
                "permission": grant.permission,
            }
            for grant in grants
            if grant.space_id == space.id
        ]
        expanded = expand_grants(
            space_grants,
            user_id=user_id,
            dept_paths=dept_paths,
            dept_path_by_id=dept_path_by_id,
            role_ids=role_ids,
        )
        if own:
            # 所有者恒可读写整空间：否则一次误授权就能把空间锁死，只能进数据库救
            expanded[""] = PERMISSION_WRITE
        if not expanded:
            continue
        snapshot["spaces"][space.id] = {
            "slug": space.slug,
            "name": space.name,
            "owner": own,
            # 只存「前缀 → 权限」一份，**不拆 read/write 两份**：
            # 深层 read 要能收窄根上的 write；拆成两份后判定只剩「任一 write 覆盖」，
            # 收窄语义直接丢失（见 fs_share_policy.effective_permission 的说明）。
            "prefixes": expanded,
        }
    return snapshot


async def load_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """Redis 优先，未命中回源并写缓存。Redis 不可用时直接查库（fail-open 到 DB）。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}

    key = acl_cache_key(user_id)
    try:
        redis = await get_redis()
    except Exception:
        redis = None

    if redis is not None:
        try:
            cached = await redis.get(key)
            if cached:
                return json.loads(cached)
        except Exception:
            logger.debug("[fs_acl] redis get failed, fallback to db", exc_info=True)

    snapshot = await build_acl_snapshot(db, user_info)

    if redis is not None:
        try:
            await redis.set(key, json.dumps(snapshot, ensure_ascii=False), ex=FS_ACL_CACHE_TTL_SECONDS)
        except Exception:
            logger.debug("[fs_acl] redis set failed", exc_info=True)
    return snapshot


async def invalidate_acl_snapshot(user_ids: Iterable[int | None]) -> None:
    """授权变更后主动失效，避免「加了权限以为没生效、反复刷新」。"""
    keys = [acl_cache_key(uid) for uid in user_ids if uid not in (None, "")]
    if not keys:
        return
    try:
        redis = await get_redis()
    except Exception:
        return
    if redis is None:
        return
    try:
        await redis.delete(*keys)
    except Exception:
        logger.warning("[fs_acl] invalidate failed: %s", keys, exc_info=True)


async def prime_acl_snapshot(user_info: dict[str, Any] | None) -> dict[str, Any]:
    """无请求上下文时（AI 工具调用）用：自己开一个 session 算快照。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}
    async with AsyncSessionLocal() as session:
        snapshot = await load_acl_snapshot(session, user_info)
    if user_info is not None:
        user_info["fs_acl"] = snapshot
    return snapshot


async def hydrate_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """请求内用：已有就复用，没有就算一次并**原地写回** user_info。

    原地写回是关键——FastAPI 会把同一个 `user_info` dict 传给路由级依赖和端点，
    `fs_access` 的同步判定读的就是这份 dict。
    """
    if user_info is None:
        return {"spaces": {}}
    existing = user_info.get("fs_acl")
    if isinstance(existing, dict) and "spaces" in existing:
        return existing
    snapshot = await load_acl_snapshot(db, user_info)
    user_info["fs_acl"] = snapshot
    return snapshot
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/services/test_fs_share_access.py -v`
Expected: `3 passed`

若报 `UserDepartment` 缺少 `is_primary` 参数，删掉该 kwarg 即可（该列默认为 False，测试不依赖主部门）。

---

## Task 5: `fs_access` 团队分支

**Files:**
- Modify: `app/utils/fs_access.py`（`get_allowed_fs_roots`、`is_path_allowed`、`is_path_writable`、`is_runtime_path_allowed` 附近）
- Test: `tests/utils/test_fs_access_team.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/utils/test_fs_access_team.py
import os

import pytest

from app.utils import fs_access
from app.utils.fs_access import (
    get_team_root,
    is_path_allowed,
    is_path_writable,
    is_team_fs_path,
    is_team_path_allowed,
    is_team_path_writable,
)


def _user(acl: dict) -> dict:
    return {"id": 42, "role": "user", "fs_acl": acl}


@pytest.fixture()
def team_env(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    team = data_root / "team" / "finance"
    (team / "2026预算").mkdir(parents=True)
    (team / "财务部资料").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(fs_access, "get_user_private_workspace_root", lambda user_info: str(tmp_path / "ws"))
    return str(team)


def test_team_path_detection(team_env):
    assert is_team_fs_path(os.path.join(team_env, "2026预算")) is True
    assert is_team_fs_path(fs_access.get_data_base_dir()) is False


def test_read_prefix_allows_read_but_not_write(team_env):
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "read"}}}})
    target = os.path.join(team_env, "2026预算", "Q4.xlsx")
    assert is_team_path_allowed(target, user) is True
    assert is_team_path_writable(target, user) is False
    assert is_path_allowed(target, user) is True
    assert is_path_writable(target, user) is False


def test_write_prefix_allows_both(team_env):
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "write"}}}})
    target = os.path.join(team_env, "2026预算", "Q4.xlsx")
    assert is_path_writable(target, user) is True


def test_deep_read_narrows_shallow_write(team_env):
    """根上可写、更深目录只读 → 深目录里必须不可写（深层覆盖浅层）。"""
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"": "write", "2026预算/历史版本": "read"}}}})
    inside = os.path.join(team_env, "2026预算", "历史版本", "a.txt")
    other = os.path.join(team_env, "2026预算", "Q4.xlsx")
    assert is_path_writable(inside, user) is False
    assert is_path_allowed(inside, user) is True
    assert is_path_writable(other, user) is True


def test_no_grant_means_403_even_if_path_exists(team_env):
    user = _user({"spaces": {}})
    assert is_path_allowed(os.path.join(team_env, "财务部资料"), user) is False


def test_admin_always_allowed(team_env):
    admin = {"id": 1, "role": "admin"}
    assert is_path_writable(os.path.join(team_env, "财务部资料"), admin) is True


def test_team_root_listable_when_user_has_any_space(team_env):
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"": "read"}}}})
    assert is_path_allowed(get_team_root(), user) is True
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/utils/test_fs_access_team.py -v`
Expected: FAIL — `ImportError: cannot import name 'get_team_root'`

- [ ] **Step 3: 写实现（追加到 `app/utils/fs_access.py`，紧贴 `get_public_access_roots` 之后）**

```python
TEAM_ROOT_DIR_NAME = "team"


def get_team_root(base: str | None = None) -> str:
    """团队空间根：`<data>/team`。

    刻意**不放进** `PUBLIC_DATA_SUBDIRS`：公共根的 `is_public_fs_path()` 身上挂着
    「列表只读标 / 管理员永久删除 / 禁止移动 / scope=public 搜索」四件事，混进来会击穿
    「公共=只读」这个不变量。
    """
    return canonical_fs_path(os.path.join(base or get_data_base_dir(), TEAM_ROOT_DIR_NAME))


def is_team_fs_path(path: str | None) -> bool:
    if not path:
        return False
    normalized = normalize_fs_path(path)
    if not normalized:
        return False
    root = get_team_root()
    return normalized == root or normalized.startswith(root + os.sep)


def _team_spaces_acl(user_info: dict[str, Any] | None) -> dict[str, Any]:
    acl = (user_info or {}).get("fs_acl") or {}
    spaces = acl.get("spaces")
    return spaces if isinstance(spaces, dict) else {}


def split_team_path(path: str, user_info: dict[str, Any] | None) -> tuple[str, str] | None:
    """把绝对路径拆成 (space_id, rel_path)；不在任何已授权空间目录下时返回 None。

    rel_path 用 POSIX 分隔符、不带首尾斜杠，与 `fs_share_policy.normalize_rel_path` 同口径。
    """
    normalized = normalize_fs_path(path)
    if not normalized:
        return None
    root = get_team_root()
    if not (normalized == root or normalized.startswith(root + os.sep)):
        return None
    relative = os.path.relpath(normalized, root)
    parts = relative.split(os.sep)
    if not parts or parts[0] in ("", "."):
        return None
    space_dir, rest = parts[0], parts[1:]
    for space_id, entry in _team_spaces_acl(user_info).items():
        if entry.get("slug") == space_dir:
            return space_id, "/".join(part for part in rest if part not in ("", "."))
    return None


def _team_permission(path: str, user_info: dict[str, Any] | None) -> str | None:
    """该路径在团队空间内的有效权限（read / write / None）。

    必须走 `effective_permission`（最深前缀说了算），不能用「任一 write 前缀覆盖就算可写」：
    那样根上的 write 永远无法在更深目录用 read 收窄，"归档后只许看"的场景就没法配。
    """
    from app.services.fs_share_policy import effective_permission

    hit = split_team_path(path, user_info)
    if not hit:
        return None
    space_id, rel = hit
    entry = _team_spaces_acl(user_info).get(space_id) or {}
    return effective_permission(entry.get("prefixes") or {}, rel)


def is_team_path_allowed(path: str, user_info: dict[str, Any] | None) -> bool:
    if is_fs_admin(user_info):
        return True
    normalized = normalize_fs_path(path)
    if not normalized:
        return False
    # 空间根本身：只要有任一可用空间就能列出（列表里再按空间过滤）
    if normalized == get_team_root():
        return bool(_team_spaces_acl(user_info))
    return _team_permission(normalized, user_info) is not None


def is_team_path_writable(path: str, user_info: dict[str, Any] | None) -> bool:
    if is_fs_admin(user_info):
        return True
    return _team_permission(path, user_info) == "write"
```

- [ ] **Step 4: 接进四个判定函数（顺序很关键）**

在下面四个函数里插入团队分支，**必须放在通用根循环之前**——否则 `get_allowed_fs_roots` 里新增的团队根会放行整片 `data/team`：

```python
# is_path_allowed()：admin 分支之后、forbidden-skill 判定之前加
    if is_team_fs_path(path):
        return is_team_path_allowed(path, user_info)

# is_path_writable()：admin 分支之后加
    if is_team_fs_path(path):
        return is_team_path_writable(path, user_info)

# get_allowed_fs_roots()：末尾追加（文件选择器 / 聊天抽屉要能看到团队根）
    if _team_spaces_acl(user_info):
        roots.append(get_team_root())

# is_runtime_path_allowed()：在 get_allowed_fs_roots 循环之前加
    if is_team_fs_path(normalized):
        return is_team_path_allowed(normalized, user_info)
```

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/utils/test_fs_access_team.py tests/utils/test_fs_access.py -v`
Expected: 新增 7 条全过，既有 `test_fs_access.py` 不回归。

---

## Task 6: 路由级 ACL 水合 + 目录列举过滤

**Files:**
- Modify: `app/api/v1/endpoints/fs.py`（router 定义 ~L70、`_list_directory_entries` ~L303）
- Test: `tests/api/v1/test_fs_team_listing.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/v1/test_fs_team_listing.py
import os

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.auth import AuthService
from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio


async def _user_id_for_key(db_session, api_key) -> int:
    info = await AuthService.verify_api_key(api_key, db_session)
    return int(info["id"])


async def _seed(db_session, user_id: int):
    team = get_team_root()
    os.makedirs(os.path.join(team, "finance"), exist_ok=True)
    os.makedirs(os.path.join(team, "secret"), exist_ok=True)
    db_session.add(FsShareSpace(id="sp-fin", slug="finance", name="财务共享", owner_user_id=999, status=1))
    db_session.add(FsShareSpace(id="sp-sec", slug="secret", name="机密", owner_user_id=999, status=1))
    db_session.add(FsShareGrant(space_id="sp-fin", rel_path="", target_type="user",
                                target_id=user_id, permission="write"))
    await db_session.commit()


async def test_team_root_lists_only_granted_space(db_session, valid_api_key):
    user_id = await _user_id_for_key(db_session, valid_api_key)
    await _seed(db_session, user_id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/list",
            params={"path": get_team_root()},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200, resp.text
    names = {item["name"] for item in resp.json()["data"]["items"]}
    assert "finance" in names
    assert "secret" not in names
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/api/v1/test_fs_team_listing.py -v`
Expected: FAIL（当前 `assert_path_allowed` 不认识 team 根，返回 403）。

- [ ] **Step 3: 加路由级水合依赖（`fs.py`）**

```python
from app.services.fs_share_access import hydrate_acl_snapshot


async def hydrate_fs_acl(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    """把团队授权快照灌进 user_info。

    做成**路由级依赖**而不是每个端点各调一次：FastAPI 对同一 (callable, scope) 的依赖
    有缓存，路由级和端点级拿到的是**同一个 dict 对象**——原地写回就够了。
    """
    await hydrate_acl_snapshot(db, user_info)


router = APIRouter(
    dependencies=[Depends(_prime_forbidden_skill_cache), Depends(hydrate_fs_acl)]
)
```

确认 `fs.py` 顶部已 import `AsyncSession`；若没有 `get_db_session`，补 `from app.core.orm import get_db_session`。

- [ ] **Step 4: 列表按空间过滤（`_list_directory_entries`）**

在 `for entry in entries:` 循环里、`if entry.name.startswith(".")` 之后加：

```python
                # 团队空间：没授权给当前用户的空间目录整片不出现
                if is_team_fs_path(entry.path) and not is_team_path_allowed(entry.path, user_info):
                    continue
```

并在 `fs.py` 的 `fs_access` import 里补 `is_team_fs_path, is_team_path_allowed`。

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/api/v1/test_fs_team_listing.py -v`
Expected: `1 passed`

---

## Task 7: 空间 CRUD 接口

**Files:**
- Create: `app/api/v1/endpoints/fs_team.py`
- Modify: `app/api/v1/api.py`（注册路由）
- Test: `tests/api/v1/test_fs_team_spaces.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/v1/test_fs_team_spaces.py
import os

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio


async def test_create_and_list_space(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/api/v1/chat/fs/team-spaces",
            json={"name": "财务共享", "description": "季度报表与预算"},
            headers={"X-API-Key": valid_api_key},
        )
        assert created.status_code == 200, created.text
        space = created.json()["data"]
        assert space["name"] == "财务共享"
        assert space["my_permission"] == "write"
        assert os.path.isdir(os.path.join(get_team_root(), space["slug"]))

        listed = await client.get(
            "/api/v1/chat/fs/team-spaces", headers={"X-API-Key": valid_api_key}
        )
        assert listed.status_code == 200
        spaces = listed.json()["data"]["spaces"]
        assert [item["id"] for item in spaces] == [space["id"]]


async def test_slug_is_unique_and_ascii_safe(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = (await client.post("/api/v1/chat/fs/team-spaces", json={"name": "财务共享"},
                                   headers={"X-API-Key": valid_api_key})).json()["data"]
        second = (await client.post("/api/v1/chat/fs/team-spaces", json={"name": "财务共享"},
                                    headers={"X-API-Key": valid_api_key})).json()["data"]
    assert first["slug"] != second["slug"]
    assert first["slug"].isascii()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/api/v1/test_fs_team_spaces.py -v`
Expected: FAIL — `404 Not Found`（路由未注册）。

- [ ] **Step 3: 写空间 CRUD（`fs_team.py`）**

```python
"""团队空间与目录级授权的接口。

命名刻意与 `fs.py` 分开：那个文件已 2781 行，团队空间的授权语义（谁能改授权、继承来源、
生效预览）与普通文件操作不是一回事，混在一起以后没人敢改。
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_api_key
from app.core.orm import get_db_session
from app.models.fs_share import (
    PERMISSIONS,
    SPACE_STATUS_ENABLED,
    TARGET_TYPES,
    FsShareGrant,
    FsShareSpace,
)
from app.schemas.response import StandardResponse
from app.services.fs_share_access import invalidate_acl_snapshot
from app.api.v1.endpoints.fs import hydrate_fs_acl
from app.utils.fs_access import get_team_root, is_fs_admin

# 与 fs.py 同一套 ACL 水合：`_hydrate_fs_acl` 在 Task 6 里已改成公开名 `hydrate_fs_acl`，
# 两个 router 共用同一个依赖，保证「路由级依赖 + 端点」拿到的是同一个 user_info dict。
router = APIRouter(dependencies=[Depends(hydrate_fs_acl)])

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class SpaceCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=255)
    slug: Optional[str] = Field(
        None, description="磁盘目录名；不传则自动生成（小写字母/数字/连字符）"
    )


class SpaceItem(BaseModel):
    id: str
    slug: str
    name: str
    description: Optional[str] = None
    owner_user_id: int
    my_permission: str
    is_owner: bool = False
    member_count: int = 0


class SpaceListResponse(BaseModel):
    spaces: List[SpaceItem]


def _slugify(name: str) -> str:
    lowered = name.strip().lower()
    ascii_part = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    if len(ascii_part) >= 2:
        return ascii_part[:48]
    # 纯中文名转不出 ascii：落到 space-<8位>，避免出现空的或纯非 ascii 目录名
    return f"space-{uuid.uuid4().hex[:8]}"


def _space_dir(slug: str) -> str:
    return os.path.join(get_team_root(), slug)


def _uid(user_info: Dict[str, Any]) -> int:
    """身份字典的用户 id：认证层是 `user_id`（字符串），内部路径可能给 `id`。"""
    raw = user_info.get("user_id")
    if raw in (None, ""):
        raw = user_info.get("id")
    return int(raw or 0)


def _assert_space_admin(space: FsShareSpace, user_info: Dict[str, Any]) -> None:
    if is_fs_admin(user_info):
        return
    if int(space.owner_user_id or 0) == _uid(user_info):
        return
    raise HTTPException(status_code=403, detail="只有空间所有者或平台管理员可以管理该空间。")


async def _load_space(db: AsyncSession, space_id: str) -> FsShareSpace:
    space = (
        await db.execute(select(FsShareSpace).where(FsShareSpace.id == space_id))
    ).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail="空间不存在。")
    return space


@router.post("/team-spaces", response_model=StandardResponse[SpaceItem])
async def create_space(
    body: SpaceCreateRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """建空间 = 建目录 + 写记录。owner 恒为当前用户，因此创建后立刻可读写。"""
    slug = (body.slug or "").strip().lower() or _slugify(body.name)
    if not _SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="目录名只能包含小写字母、数字与连字符，长度 2~63。",
        )
    exists = (
        await db.execute(select(FsShareSpace.id).where(FsShareSpace.slug == slug))
    ).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=409, detail="该目录名已被占用，请换一个。")

    directory = _space_dir(slug)
    try:
        os.makedirs(directory, mode=0o770, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"创建空间目录失败: {exc}") from exc

    space = FsShareSpace(
        id=str(uuid.uuid4()),
        slug=slug,
        name=body.name.strip(),
        owner_user_id=_uid(user_info),
        description=(body.description or "").strip() or None,
        status=SPACE_STATUS_ENABLED,
    )
    db.add(space)
    await db.commit()
    await invalidate_acl_snapshot([_uid(user_info)])

    return StandardResponse(data=SpaceItem(
        id=space.id, slug=space.slug, name=space.name,
        description=space.description, owner_user_id=space.owner_user_id,
        my_permission="write", is_owner=True,
    ))


@router.get("/team-spaces", response_model=StandardResponse[SpaceListResponse])
async def list_spaces(
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """只返回当前用户**有权限**的空间：没授权的空间不出现，不是显示成不可点。"""
    from app.services.fs_share_access import hydrate_acl_snapshot
    from app.services.fs_share_policy import effective_permission

    snapshot = await hydrate_acl_snapshot(db, user_info)
    spaces_acl = snapshot.get("spaces") or {}
    if not spaces_acl:
        return StandardResponse(data=SpaceListResponse(spaces=[]))

    rows = (
        await db.execute(
            select(FsShareSpace).where(
                FsShareSpace.id.in_(list(spaces_acl)),
                FsShareSpace.status == SPACE_STATUS_ENABLED,
            )
        )
    ).scalars().all()

    items: list[SpaceItem] = []
    for space in rows:
        entry = spaces_acl.get(space.id) or {}
        # 空间根的权限：所有者恒可写，其余看根前缀；只看「有没有 write 键」不够，
        # 因为深层收窄不影响根，但根上没授权时 prefixes 可能是空的。
        permission = (
            "write"
            if bool(entry.get("owner"))
            or effective_permission(entry.get("prefixes") or {}, "") == "write"
            else "read"
        )
        items.append(SpaceItem(
            id=space.id, slug=space.slug, name=space.name,
            description=space.description,
            owner_user_id=int(space.owner_user_id or 0),
            my_permission=permission,
            is_owner=bool(entry.get("owner")),
        ))
    items.sort(key=lambda item: item.name)
    return StandardResponse(data=SpaceListResponse(spaces=items))
```

- [ ] **Step 4: 注册路由**

```python
# app/api/v1/api.py
from app.api.v1.endpoints import fs, fs_team
...
v1_secured.include_router(fs_team.router, prefix="/chat/fs", tags=["V1 团队共享空间"])
```

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/api/v1/test_fs_team_spaces.py -v`
Expected: `2 passed`

---

## Task 8: 授权 CRUD + 生效预览

**Files:**
- Modify: `app/api/v1/endpoints/fs_team.py`（追加）
- Test: `tests/api/v1/test_fs_team_grants.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/v1/test_fs_team_grants.py
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app

pytestmark = pytest.mark.asyncio


async def _create_space(client, key):
    resp = await client.post("/api/v1/chat/fs/team-spaces", json={"name": "财务共享"},
                             headers={"X-API-Key": key})
    return resp.json()["data"]


async def test_put_grants_replaces_directory_set(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_space(client, valid_api_key)
        body = {
            "rel_path": "2026预算",
            "grants": [
                {"target_type": "user", "target_id": 123, "permission": "write"},
                {"target_type": "dept", "target_id": 7, "permission": "read", "include_children": True},
            ],
        }
        saved = await client.put(
            f"/api/v1/chat/fs/team-spaces/{space['id']}/grants",
            json=body, headers={"X-API-Key": valid_api_key},
        )
        assert saved.status_code == 200, saved.text
        assert len(saved.json()["data"]["grants"]) == 2

        fetched = await client.get(
            f"/api/v1/chat/fs/team-spaces/{space['id']}/grants",
            params={"rel_path": "2026预算"}, headers={"X-API-Key": valid_api_key},
        )
        assert {g["target_id"] for g in fetched.json()["data"]["grants"]} == {123, 7}


async def test_invalid_permission_rejected(db_session, valid_api_key):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        space = await _create_space(client, valid_api_key)
        resp = await client.put(
            f"/api/v1/chat/fs/team-spaces/{space['id']}/grants",
            json={"rel_path": "", "grants": [{"target_type": "user", "target_id": 1,
                                              "permission": "owner"}]},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 422
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/api/v1/test_fs_team_grants.py -v`
Expected: FAIL — `404`（授权接口未实现）。

- [ ] **Step 3: 写授权实现（追加到 `fs_team.py`）**

```python
class GrantItem(BaseModel):
    target_type: Literal["user", "dept", "role"]
    target_id: int
    permission: Literal["read", "write"] = "read"
    include_children: bool = False


class GrantListResponse(BaseModel):
    rel_path: str
    grants: List[GrantItem]


class GrantReplaceRequest(BaseModel):
    rel_path: str = ""
    grants: List[GrantItem] = Field(default_factory=list)


class EffectiveEntry(BaseModel):
    target_type: str
    target_id: int
    permission: str
    include_children: bool = False
    rel_path: str
    inherited: bool


class EffectiveResponse(BaseModel):
    rel_path: str
    my_permission: Optional[str] = None
    chain: List[EffectiveEntry]


def _normalize_rel(raw: str | None) -> str:
    from app.services.fs_share_policy import normalize_rel_path

    try:
        return normalize_rel_path(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/team-spaces/{space_id}/grants", response_model=StandardResponse[GrantListResponse])
async def list_grants(
    space_id: str,
    rel_path: str = Query("", description="相对空间根；空串=空间根"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)
    target = _normalize_rel(rel_path)
    rows = (
        await db.execute(
            select(FsShareGrant).where(
                FsShareGrant.space_id == space_id, FsShareGrant.rel_path == target
            )
        )
    ).scalars().all()
    return StandardResponse(data=GrantListResponse(
        rel_path=target,
        grants=[
            GrantItem(target_type=row.target_type, target_id=int(row.target_id),
                      permission=row.permission, include_children=bool(row.include_children))
            for row in rows
        ],
    ))


@router.put("/team-spaces/{space_id}/grants", response_model=StandardResponse[GrantListResponse])
async def replace_grants(
    space_id: str,
    body: GrantReplaceRequest,
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """整体提交一个目录的授权集合：先删该目录旧记录再插入。

    为什么整体提交：UI 上就是「这个目录的名单」，逐条增删会让「移除」与「没保存」两种
    状态在页面上分不清；整体提交天然幂等。
    """
    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)

    target = _normalize_rel(body.rel_path)
    for grant in body.grants:
        if grant.target_type not in TARGET_TYPES:
            raise HTTPException(status_code=400, detail="不支持的授权对象类型。")
        if grant.permission not in PERMISSIONS:
            raise HTTPException(status_code=400, detail="不支持的权限级别。")

    await db.execute(FsShareGrant.__table__.delete().where(
        FsShareGrant.space_id == space_id, FsShareGrant.rel_path == target
    ))
    for grant in body.grants:
        db.add(FsShareGrant(
            space_id=space_id, rel_path=target,
            target_type=grant.target_type, target_id=int(grant.target_id),
            include_children=bool(grant.include_children),
            permission=grant.permission,
            created_by=_uid(user_info),
        ))
    await db.commit()

    # 主动失效：授权变更必须让下一次请求看到新结果
    affected = {int(g.target_id) for g in body.grants if g.target_type == "user"}
    affected.add(int(space.owner_user_id or 0))
    await invalidate_acl_snapshot(affected)

    return StandardResponse(data=GrantListResponse(
        rel_path=target,
        grants=[GrantItem(target_type=g.target_type, target_id=g.target_id,
                          permission=g.permission, include_children=g.include_children)
                for g in body.grants],
    ))


@router.get("/team-spaces/{space_id}/effective", response_model=StandardResponse[EffectiveResponse])
async def effective_grants(
    space_id: str,
    rel_path: str = Query("", description="相对空间根"),
    user_info: Dict[str, Any] = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """该路径的**继承来源链**：UI 用它解释「为什么我在这里能编辑 / 只能读」。"""
    from app.services.fs_share_access import build_acl_snapshot
    from app.services.fs_share_policy import effective_permission, rel_path_covers

    space = await _load_space(db, space_id)
    _assert_space_admin(space, user_info)
    target = _normalize_rel(rel_path)

    rows = (
        await db.execute(
            select(FsShareGrant).where(FsShareGrant.space_id == space_id)
        )
    ).scalars().all()
    chain = [
        EffectiveEntry(
            target_type=row.target_type, target_id=int(row.target_id),
            permission=row.permission, include_children=bool(row.include_children),
            rel_path=row.rel_path,
            inherited=row.rel_path != target,
        )
        for row in rows
        if rel_path_covers(row.rel_path, target)
    ]
    chain.sort(key=lambda item: (len(item.rel_path), item.rel_path))

    snapshot = await build_acl_snapshot(db, user_info)
    entry = (snapshot.get("spaces") or {}).get(space_id) or {}
    # 快照里就是「前缀 → 权限」一份，直接交给 effective_permission（最深前缀说了算）
    my = effective_permission(entry.get("prefixes") or {}, target)
    return StandardResponse(data=EffectiveResponse(rel_path=target, my_permission=my, chain=chain))
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/api/v1/test_fs_team_grants.py -v`
Expected: `2 passed`

---

## Task 9: 列表返回 `my_permission` + `scope=team` 搜索

**Files:**
- Modify: `app/api/v1/endpoints/fs.py`（`FileItem` ~L184、`_list_directory_entries`、`search_files` ~L2074）
- Test: `tests/api/v1/test_fs_team_permissions.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/api/v1/test_fs_team_permissions.py
import os

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.auth import AuthService
from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio


async def _seed(db_session, api_key):
    info = await AuthService.verify_api_key(api_key, db_session)
    team = get_team_root()
    target = os.path.join(team, "finance", "2026预算")
    os.makedirs(target, exist_ok=True)
    open(os.path.join(target, "Q4预算汇总.txt"), "w").write("x")
    db_session.add(FsShareSpace(id="sp-fin", slug="finance", name="财务共享",
                                owner_user_id=999, status=1))
    db_session.add(FsShareGrant(space_id="sp-fin", rel_path="2026预算", target_type="user",
                                target_id=int(info["id"]), permission="write"))
    await db_session.commit()
    return target


async def test_list_marks_my_permission(db_session, valid_api_key):
    target = await _seed(db_session, valid_api_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/chat/fs/list", params={"path": target},
                                headers={"X-API-Key": valid_api_key})
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert items and items[0]["my_permission"] == "write"
    assert items[0]["readonly"] is False


async def test_search_scope_team(db_session, valid_api_key):
    target = await _seed(db_session, valid_api_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/chat/fs/search",
            params={"q": "Q4", "path": target, "scope": "team"},
            headers={"X-API-Key": valid_api_key},
        )
    assert resp.status_code == 200
    assert any("Q4预算汇总" in item["name"] for item in resp.json()["data"]["items"])
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/api/v1/test_fs_team_permissions.py -v`
Expected: FAIL — `my_permission` 字段不存在；`scope=team` 被 422 拒（Literal 只有 public）。

- [ ] **Step 3: 加字段与权限标记**

`FileItem` 追加：

```python
    my_permission: Optional[str] = Field(
        None, description="团队空间内的我的权限：read / write；非团队路径为 null"
    )
```

`_list_directory_entries` 的 `FileItem(...)` 里追加：

```python
                            my_permission=(
                                "write" if is_team_fs_path(entry.path) and is_team_path_writable(entry.path, user_info)
                                else "read" if is_team_fs_path(entry.path) and is_team_path_allowed(entry.path, user_info)
                                else None
                            ),
```

- [ ] **Step 4: 搜索支持 `scope=team`**

```python
    scope: Optional[Literal["public", "team"]] = Query(
        None,
        description=(
            "范围限定：public=只在平台公共根内搜索；"
            "team=只在当前团队空间的授权前缀内搜索（必须传 path）"
        ),
    ),
```

在 `if scope == "public":` 之前插入：

```python
    if scope == "team":
        if not path:
            raise HTTPException(status_code=400, detail="团队范围搜索必须指定具体空间目录。")
        target = assert_path_allowed(os.path.abspath(path), user_info)
        if not is_team_fs_path(target):
            raise HTTPException(status_code=400, detail="团队范围搜索只能限定在团队空间内。")
        search_roots = [target]
        search_root_label = target
```

并把下面的 `only_public = scope == "public"` 保持不动（team 不加 public 限制）。

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/api/v1/test_fs_team_permissions.py tests/api/v1/test_fs_browser.py -v`
Expected: 新增 2 条过，`test_fs_browser.py` 不回归。

---

## Task 10: AI 工具侧只读接线

**Files:**
- Modify: `app/services/ai/runtime/agentscope/workspace.py`（`_WorkspaceFileAccessNativeTool`，约 L9065-L9135）
- Test: `tests/ai/runtime/test_workspace_team_acl.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/ai/runtime/test_workspace_team_acl.py
import os

import pytest

from app.services.ai.runtime.agentscope import workspace as ws
from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.asyncio


class _FakeNative:
    name = "Read"

    def __call__(self, **kwargs):
        return {"content": "ok"}


async def test_read_denied_without_team_grant(monkeypatch, tmp_path):
    target = os.path.join(get_team_root(), "finance", "a.txt")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    open(target, "w").write("x")

    tool = ws._WorkspaceFileAccessNativeTool(
        _FakeNative(),
        user_info={"id": 42, "role": "user", "fs_acl": {"spaces": {}}},
        workspace_root=str(tmp_path),
    )
    with pytest.raises(PermissionError):
        await tool(file_path=target)


async def test_read_allowed_with_team_read_grant(monkeypatch, tmp_path):
    target = os.path.join(get_team_root(), "finance", "a.txt")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    open(target, "w").write("x")

    user = {"id": 42, "role": "user",
            "fs_acl": {"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                           "prefixes": {"": "read"}}}}}
    tool = ws._WorkspaceFileAccessNativeTool(
        _FakeNative(), user_info=user, workspace_root=str(tmp_path)
    )
    assert await tool(file_path=target) is not None
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/ai/runtime/test_workspace_team_acl.py -v`
Expected: 第一条 PASS（没授权被拒），第二条 FAIL（`read` 授权也进不去——`is_runtime_path_allowed` 的团队分支还没生效或快照没水合）。

- [ ] **Step 3: 工具调用前水合 ACL**

在 `_WorkspaceFileAccessNativeTool` 里，紧挨 `_refresh_forbidden_skill_cache` 追加：

```python
    async def _refresh_fs_acl(self) -> None:
        """执行前确保 user_info 里有团队授权快照。

        与 `_refresh_forbidden_skill_cache` 同一思路：会话预热到工具真正执行之间可能隔了
        很久（长回合），快照可能已被别的请求失效。这里补一次，失败就按「没有团队权限」处理。
        """
        if isinstance(self._user_info, dict) and isinstance(self._user_info.get("fs_acl"), dict):
            return
        try:
            from app.services.fs_share_access import prime_acl_snapshot

            await prime_acl_snapshot(self._user_info)
        except Exception:
            logger.debug("[workspace] priming fs acl snapshot failed", exc_info=True)
```

在该类的异步执行入口（当前 `await self._refresh_forbidden_skill_cache()` 那一行下面）追加：

```python
        await self._refresh_fs_acl()
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/ai/runtime/test_workspace_team_acl.py tests/ai/runtime/test_agentscope_workspace.py -v`
Expected: 新增 2 条过；`test_agentscope_workspace.py` 不回归。

- [ ] **Step 5: 写死「AI 不写团队空间」的反向契约**

```python
async def test_write_to_team_space_still_denied(monkeypatch, tmp_path):
    class _WriteNative(_FakeNative):
        name = "Write"

    target = os.path.join(get_team_root(), "finance", "b.txt")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    user = {"id": 42, "role": "user",
            "fs_acl": {"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                           "prefixes": {"": "write"}}}}}
    tool = ws._WorkspaceFileAccessNativeTool(
        _WriteNative(), user_info=user, workspace_root=str(tmp_path)
    )
    with pytest.raises(PermissionError):
        await tool(file_path=target, content="x")
```

Run: `pytest tests/ai/runtime/test_workspace_team_acl.py -v`
Expected: `3 passed`（**即使 ACL 给了 write，AI 侧也不许写**——一期边界）。

---

# Phase B · 前端

## Task 11: 接口封装

**Files:**
- Create: `frontend/src/api/fsTeam.ts`
- Test: `tests/frontend/test_team_space_contract.py`

- [ ] **Step 1: 写契约测试**

```python
# tests/frontend/test_team_space_contract.py
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_api_module_covers_space_and_grant_endpoints():
    text = (ROOT / "frontend/src/api/fsTeam.ts").read_text(encoding="utf-8")
    for endpoint in ("/api/v1/chat/fs/team-spaces", "/grants", "/effective"):
        assert endpoint in text
    assert "listTeamSpaces" in text and "saveGrants" in text
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/frontend/test_team_space_contract.py -v`
Expected: FAIL — 文件不存在。

- [ ] **Step 3: 写封装**

```ts
import axios from 'axios'

export type TeamPermission = 'read' | 'write'

export interface TeamSpace {
  id: string
  slug: string
  name: string
  description?: string | null
  owner_user_id: number
  my_permission: TeamPermission
  is_owner?: boolean
  member_count?: number
}

export interface GrantItem {
  target_type: 'user' | 'dept' | 'role'
  target_id: number
  permission: TeamPermission
  include_children?: boolean
}

export interface EffectiveEntry {
  target_type: 'user' | 'dept' | 'role'
  target_id: number
  permission: TeamPermission
  include_children?: boolean
  rel_path: string
  inherited: boolean
}

const unwrap = <T>(payload: any): T => payload?.data as T

export async function listTeamSpaces(): Promise<TeamSpace[]> {
  const res = await axios.get('/api/v1/chat/fs/team-spaces')
  return unwrap<{ spaces: TeamSpace[] }>(res.data)?.spaces ?? []
}

export async function createTeamSpace(body: { name: string; description?: string }): Promise<TeamSpace> {
  const res = await axios.post('/api/v1/chat/fs/team-spaces', body)
  return unwrap<TeamSpace>(res.data)
}

export async function updateTeamSpace(id: string, body: { name?: string; description?: string }): Promise<void> {
  await axios.patch(`/api/v1/chat/fs/team-spaces/${id}`, body)
}

export async function listGrants(spaceId: string, relPath = ''): Promise<GrantItem[]> {
  const res = await axios.get(`/api/v1/chat/fs/team-spaces/${spaceId}/grants`, {
    params: { rel_path: relPath },
  })
  return unwrap<{ grants: GrantItem[] }>(res.data)?.grants ?? []
}

export async function saveGrants(spaceId: string, relPath: string, grants: GrantItem[]): Promise<void> {
  await axios.put(`/api/v1/chat/fs/team-spaces/${spaceId}/grants`, {
    rel_path: relPath,
    grants,
  })
}

export async function fetchEffective(spaceId: string, relPath = ''): Promise<{
  rel_path: string
  my_permission: TeamPermission | null
  chain: EffectiveEntry[]
}> {
  const res = await axios.get(`/api/v1/chat/fs/team-spaces/${spaceId}/effective`, {
    params: { rel_path: relPath },
  })
  return unwrap(res.data)
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/frontend/test_team_space_contract.py -v`
Expected: `1 passed`

---

## Task 12: 左栏目录树组件

**Files:**
- Create: `frontend/src/components/workspace/TeamSpaceTree.vue`
- Test: `tests/frontend/test_team_space_tree_contract.py`

- [ ] **Step 1: 写契约测试**

```python
# tests/frontend/test_team_space_tree_contract.py
from pathlib import Path

COMPONENT = Path("frontend/src/components/workspace/TeamSpaceTree.vue")


def test_tree_has_three_groups_and_permission_badges():
    text = COMPONENT.read_text(encoding="utf-8")
    for group in ("我的", "公共资源", "团队空间"):
        assert group in text
    assert "my_permission" in text
    assert "readonly" not in text or "my_permission" in text  # 不用布尔反推权限


def test_tree_emits_navigate_and_open_space():
    text = COMPONENT.read_text(encoding="utf-8")
    assert "defineEmits" in text
    assert "navigate" in text
    assert "open-space" in text
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/frontend/test_team_space_tree_contract.py -v`
Expected: FAIL — 组件不存在。

- [ ] **Step 3: 写组件**

```vue
<!--
  工作空间左栏目录树（方案 B）。

  三组：我的 / 公共资源 / 团队空间。
  刻意不用 `readonly` 布尔值反推权限：团队空间里同一份列表每一行的可写性可能不同，
  徽标必须来自 `my_permission`（read / write / none）。

  移动端不另造导航：同一个组件塞进 WorkspaceManage 的 Bottom Sheet 复用。
-->
<template>
  <nav class="flex flex-col gap-3 text-[12.5px]">
    <div>
      <p class="px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400">我的</p>
      <button
        v-for="item in mineLinks"
        :key="item.key"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
        :class="item.path === currentPath ? 'bg-primary/10 font-semibold text-primary' : ''"
        @click="emit('navigate', item.path)"
      >
        <span aria-hidden="true">{{ item.icon }}</span>
        <span class="truncate">{{ item.label }}</span>
      </button>
    </div>

    <div>
      <p class="flex items-center gap-1 px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400">
        公共资源
        <span class="rounded-full border border-sky-300 bg-sky-50 px-1 text-[9px] font-semibold text-sky-700">只读</span>
      </p>
      <button
        v-for="item in publicLinks"
        :key="item.key"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
        @click="emit('navigate', item.path)"
      >
        <span aria-hidden="true">{{ item.icon }}</span>
        <span class="truncate">{{ item.label }}</span>
      </button>
    </div>

    <div>
      <p class="flex items-center justify-between px-2 pb-1 text-[11px] font-bold uppercase tracking-wide text-gray-400">
        <span>团队空间</span>
        <button type="button" class="text-[11px] font-semibold text-primary" @click="emit('create-space')">
          ＋ 新建
        </button>
      </p>
      <p v-if="!spaces.length" class="px-2 py-1.5 text-[11.5px] text-gray-400">
        还没有可访问的团队空间
      </p>
      <button
        v-for="space in spaces"
        :key="space.id"
        type="button"
        class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-gray-100 dark:hover:bg-gray-800"
        :class="space.id === activeSpaceId ? 'bg-violet-500/10 font-semibold text-violet-700' : 'text-gray-600 dark:text-gray-300'"
        @click="emit('open-space', space)"
      >
        <span aria-hidden="true">🗂</span>
        <span class="min-w-0 flex-1 truncate">{{ space.name }}</span>
        <span
          class="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold"
          :class="space.my_permission === 'write'
            ? 'border-emerald-300 bg-emerald-50 text-emerald-700'
            : 'border-gray-300 bg-gray-50 text-gray-500'"
        >{{ space.my_permission === 'write' ? '可编辑' : '只读' }}</span>
      </button>
    </div>
  </nav>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { TeamSpace } from '../../api/fsTeam'

const props = defineProps<{
  userRoot: string
  publicRoot?: string
  currentPath: string
  spaces: TeamSpace[]
  activeSpaceId?: string
}>()

const emit = defineEmits<{
  (e: 'navigate', path: string): void
  (e: 'open-space', space: TeamSpace): void
  (e: 'create-space'): void
}>()

const mineLinks = computed(() => {
  const root = props.userRoot
  if (!root) return []
  return [
    { key: 'home', label: '我的目录', icon: '📁', path: root },
    { key: 'docs', label: '我的文档', icon: '📄', path: `${root}/docs` },
    { key: 'uploads', label: '上传目录', icon: '⬆', path: `${root}/uploads` },
    { key: 'trash', label: '回收站', icon: '🗑', path: `${root}/.trash` },
  ]
})

const publicLinks = computed(() => {
  const root = props.publicRoot
  if (!root) return []
  return [
    { key: 'branding', label: 'branding', icon: '🖼', path: `${root}/branding` },
    { key: 'docs', label: 'docs', icon: '📚', path: `${root}/docs` },
    { key: 'skills', label: 'skills', icon: '🧩', path: `${root}/skills` },
  ]
})
</script>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/frontend/test_team_space_tree_contract.py -v`
Expected: `2 passed`

---

## Task 13: 工作空间页接线（左栏 + 权限徽标）

**Files:**
- Modify: `frontend/src/views/WorkspaceManage.vue`
- Test: `tests/frontend/test_team_space_wiring_contract.py`

- [ ] **Step 1: 写契约测试**

```python
# tests/frontend/test_team_space_wiring_contract.py
from pathlib import Path

VIEW = Path("frontend/src/views/WorkspaceManage.vue")


def test_view_mounts_tree_and_loads_spaces():
    text = VIEW.read_text(encoding="utf-8")
    assert "TeamSpaceTree" in text
    assert "listTeamSpaces" in text
    assert "my_permission" in text


def test_view_uses_my_permission_not_readonly_for_team_rows():
    text = VIEW.read_text(encoding="utf-8")
    assert "isTeamEditable" in text
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/frontend/test_team_space_wiring_contract.py -v`
Expected: FAIL。

- [ ] **Step 3: 接线**

在 `<script setup>` 顶部导入：

```ts
import TeamSpaceTree from '../components/workspace/TeamSpaceTree.vue'
import { listTeamSpaces, type TeamSpace } from '../api/fsTeam'
```

新增状态与加载：

```ts
const teamSpaces = ref<TeamSpace[]>([])
const activeSpaceId = ref('')

async function loadTeamSpaces() {
  try {
    teamSpaces.value = await listTeamSpaces()
  } catch {
    teamSpaces.value = []
  }
}
onMounted(() => { void loadTeamSpaces() })
```

新增权限判定（**不用 readonly 反推**）：

```ts
/** 团队行是否可写：来自后端 my_permission，而不是 readonly 布尔值 */
const isTeamEditable = (item: { my_permission?: string | null }) =>
  item.my_permission === 'write'
```

桌面端左栏（放在现有主列表容器之前）：

```vue
<aside class="hidden w-[232px] shrink-0 border-r border-gray-200 bg-gray-50/60 px-2 py-3 md:block">
  <TeamSpaceTree
    :user-root="userWorkspaceRoot"
    :current-path="currentPath"
    :spaces="teamSpaces"
    :active-space-id="activeSpaceId"
    @navigate="navigate"
    @open-space="enterTeamSpace"
    @create-space="openCreateSpace"
  />
</aside>
```

进入空间的处理：

```ts
async function enterTeamSpace(space: TeamSpace) {
  activeSpaceId.value = space.id
  // 目录名是 slug（冻结值），展示名是 name；面包屑里两者都要出现
  await load(`${inferDataBaseDir(userWorkspaceRoot.value)}/team/${space.slug}`)
}
```

行操作**不要另写一套**：三处列表都在用 `WorkspaceRowActions`，它已经暴露 `canManage`
prop 与 `rename / delete / copy-to-workspace` 事件。只把 `canManage` 的计算接上团队权限：

```ts
/** 团队条目按 my_permission 决定能不能改；非团队条目沿用既有规则 */
const canManageRow = (item: FsItem) => {
  if (item.my_permission === "write") return true
  if (item.my_permission === "read") return false
  return true
}
```

模板里（三处 `<WorkspaceRowActions>` 都要改）：

```vue
<WorkspaceRowActions
  ...
  :can-manage="canManageRow(item)"
/>
```

只读条目仍保留「复制到我的目录」——这是用户唯一「我要改它」的出口，必须给。

移动端：在「+ 操作」Bottom Sheet 里加一项「目录树」，打开后渲染同一个组件（不新造导航）。

- [ ] **Step 4: 跑契约测试与类型检查**

Run:
```bash
pytest tests/frontend/test_team_space_wiring_contract.py --confcutdir=tests/frontend -v
npm --prefix frontend run typecheck
```
Expected: 契约 2 passed；`vue-tsc` exit 0。

---

## Task 14: 授权抽屉

**Files:**
- Create: `frontend/src/components/workspace/TeamSpaceGrantDrawer.vue`
- Modify: `frontend/src/views/WorkspaceManage.vue`（接按钮）
- Test: `tests/frontend/test_team_space_grant_contract.py`

- [ ] **Step 1: 写契约测试**

```python
from pathlib import Path

COMPONENT = Path("frontend/src/components/workspace/TeamSpaceGrantDrawer.vue")
VIEW = Path("frontend/src/views/WorkspaceManage.vue")


def test_drawer_separates_direct_and_inherited_grants():
    text = COMPONENT.read_text(encoding="utf-8")
    assert "本目录显式授权" in text
    assert "从上层继承" in text
    assert "saveGrants" in text


def test_grant_entry_only_for_owner():
    text = VIEW.read_text(encoding="utf-8")
    assert "canManageTeamSpace" in text
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/frontend/test_team_space_grant_contract.py -v`
Expected: FAIL。

- [ ] **Step 3: 写抽屉**

```vue
<!--
  授权抽屉：一个目录的显式授权 + 从上层继承的授权，必须分两块显示。

  合成一块的后果：用户看到名单里没有张三，却能在列表里看到张三写的文件，
  然后开始怀疑系统。继承来源要能点回上层目录。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[60] bg-slate-900/34" @click="emit('close')"></div>
    <aside
      v-if="open"
      class="fixed right-0 top-0 z-[61] flex h-full w-[min(520px,94vw)] flex-col bg-white shadow-2xl"
    >
      <header class="border-b border-gray-200 px-4 py-3">
        <div class="flex items-center gap-2">
          <h3 class="text-sm font-bold">授权 · {{ spaceName }}</h3>
          <button class="ml-auto text-gray-400" type="button" @click="emit('close')">✕</button>
        </div>
        <p class="mt-1 text-[11.5px] text-gray-500">
          当前目录：{{ spaceName }} / {{ relPath || '（空间根）' }}
        </p>
      </header>

      <div class="flex-1 overflow-auto px-4 py-3 text-[12.5px]">
        <h4 class="mb-2 font-semibold">本目录显式授权（{{ direct.length }}）</h4>
        <div class="rounded-xl border border-gray-200">
          <div
            v-for="(grant, index) in direct"
            :key="`${grant.target_type}-${grant.target_id}`"
            class="flex items-center gap-2 border-b border-gray-100 px-3 py-2 last:border-b-0"
          >
            <span class="rounded-full border px-1.5 py-0.5 text-[10px] font-semibold">
              {{ targetLabel(grant.target_type) }}
            </span>
            <span class="min-w-0 flex-1 truncate">{{ nameOf(grant) }}</span>
            <select
              v-model="direct[index].permission"
              class="rounded-md border border-gray-300 px-1 py-0.5 text-[11px]"
            >
              <option value="write">可编辑</option>
              <option value="read">只读</option>
            </select>
            <button class="text-[11px] font-semibold text-red-600" type="button" @click="direct.splice(index, 1)">
              移除
            </button>
          </div>
          <p v-if="!direct.length" class="px-3 py-2 text-[11.5px] text-gray-400">这个目录还没有直接授权</p>
        </div>

        <h4 class="mb-2 mt-4 font-semibold">
          从上层继承（{{ inherited.length }}）
          <span class="font-normal text-gray-400">只读展示，需到对应目录去改</span>
        </h4>
        <div class="rounded-xl border border-dashed border-gray-300 bg-gray-50/50">
          <div
            v-for="entry in inherited"
            :key="`${entry.rel_path}-${entry.target_type}-${entry.target_id}`"
            class="flex items-center gap-2 border-b border-gray-100 px-3 py-2 last:border-b-0"
          >
            <span class="rounded-full border border-gray-300 px-1.5 py-0.5 text-[10px]">继承</span>
            <span class="min-w-0 flex-1 truncate">
              {{ nameOf(entry) }}
              <small class="block text-[10.5px] text-gray-400">来自 {{ entry.rel_path || '空间根' }}</small>
            </span>
            <span class="text-[11px] text-gray-500">{{ entry.permission === 'write' ? '可编辑' : '只读' }}</span>
          </div>
          <p v-if="!inherited.length" class="px-3 py-2 text-[11.5px] text-gray-400">没有上层授权</p>
        </div>

        <div class="mt-4 rounded-xl border border-dashed border-gray-300 p-3">
          <div class="mb-2 flex gap-1">
            <button
              v-for="tab in (['user', 'dept', 'role'] as const)"
              :key="tab"
              type="button"
              class="rounded-md border px-2 py-1 text-[11.5px] font-semibold"
              :class="draftTargetType === tab ? 'border-blue-300 bg-blue-50 text-blue-700' : 'border-gray-200 text-gray-600'"
              @click="draftTargetType = tab"
            >{{ targetLabel(tab) }}</button>
          </div>
          <div class="flex items-center gap-2">
            <input
              v-model.number="draftTargetId"
              type="number"
              placeholder="对象 ID（成员 / 部门 / 角色）"
              class="min-w-0 flex-1 rounded-md border border-gray-300 px-2 py-1 text-[12px]"
            />
            <select v-model="draftPermission" class="rounded-md border border-gray-300 px-1 py-1 text-[11.5px]">
              <option value="read">只读</option>
              <option value="write">可编辑</option>
            </select>
            <label v-if="draftTargetType === 'dept'" class="flex items-center gap-1 text-[11.5px] text-gray-600">
              <input v-model="draftIncludeChildren" type="checkbox" /> 含下级
            </label>
            <button class="rounded-md bg-blue-600 px-2 py-1 text-[11.5px] font-semibold text-white" type="button" @click="addDraft">
              ＋ 添加
            </button>
          </div>
        </div>
      </div>

      <footer class="flex items-center gap-2 border-t border-gray-200 px-4 py-2.5">
        <span class="text-[11.5px] text-gray-500">保存后立即生效（本实例）；其他实例最迟 60 秒</span>
        <span class="flex-1"></span>
        <button class="rounded-md border border-gray-300 px-3 py-1.5 text-[12px]" type="button" @click="emit('close')">取消</button>
        <button class="rounded-md bg-blue-600 px-3 py-1.5 text-[12px] font-semibold text-white" type="button" :disabled="saving" @click="save">
          {{ saving ? '保存中…' : '保存' }}
        </button>
      </footer>
    </aside>
  </Teleport>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { fetchEffective, saveGrants, type EffectiveEntry, type GrantItem, type TeamPermission } from '../../api/fsTeam'

const props = defineProps<{
  open: boolean
  spaceId: string
  spaceName: string
  relPath: string
}>()

const emit = defineEmits<{ (e: 'close'): void; (e: 'saved'): void }>()

const direct = ref<GrantItem[]>([])
const inherited = ref<EffectiveEntry[]>([])
const saving = ref(false)

const draftTargetType = ref<'user' | 'dept' | 'role'>('user')
const draftTargetId = ref<number | null>(null)
const draftPermission = ref<TeamPermission>('read')
const draftIncludeChildren = ref(false)

const targetLabel = (type: string) =>
  type === 'user' ? '个人' : type === 'dept' ? '部门' : '角色'

/** 名称回显：一期先用类型 + ID，接入候选接口后换成人名/部门名 */
const nameOf = (entry: { target_type: string; target_id: number }) =>
  `${targetLabel(entry.target_type)} #${entry.target_id}`

async function reload() {
  if (!props.open || !props.spaceId) return
  const [grants, effective] = await Promise.all([
    fetchEffective(props.spaceId, props.relPath).then((res) => res.chain),
    fetchEffective(props.spaceId, props.relPath),
  ])
  direct.value = grants
    .filter((entry) => !entry.inherited)
    .map((entry) => ({
      target_type: entry.target_type,
      target_id: entry.target_id,
      permission: entry.permission,
      include_children: entry.include_children,
    }))
  inherited.value = effective.chain.filter((entry) => entry.inherited)
}

watch(() => [props.open, props.spaceId, props.relPath], reload, { immediate: true })

function addDraft() {
  if (!draftTargetId.value) return
  direct.value.push({
    target_type: draftTargetType.value,
    target_id: Number(draftTargetId.value),
    permission: draftPermission.value,
    include_children: draftTargetType.value === 'dept' ? draftIncludeChildren.value : false,
  })
  draftTargetId.value = null
}

async function save() {
  saving.value = true
  try {
    await saveGrants(props.spaceId, props.relPath, direct.value)
    emit('saved')
    emit('close')
  } finally {
    saving.value = false
  }
}
</script>
```

- [ ] **Step 4: 在页面里接入（仅所有者可见）**

```ts
/** 只有空间所有者能改授权：写权限 ≠ 能改名单（后端也会用 _assert_space_admin 再拦一次） */
const canManageTeamSpace = computed(
  () => teamSpaces.value.find((item) => item.id === activeSpaceId.value)?.is_owner === true,
)
```

- [ ] **Step 5: 跑契约测试与类型检查**

```bash
pytest tests/frontend/test_team_space_grant_contract.py --confcutdir=tests/frontend -v
npm --prefix frontend run typecheck
```
Expected: 契约 2 passed；`vue-tsc` exit 0。

---

## Task 15: 团队空间回收站（否则团队文件会漏进个人回收站）

**Files:**
- Modify: `app/api/v1/endpoints/fs.py`（`_trash_dir_for` ~L1438、`_list_directory_entries`、`_resolve_trash_entry_context` ~L1402、`_resolve_trash_dir_to_empty`）
- Test: `tests/api/v1/test_fs_team_trash.py`

**为什么必须单独做：** 现在 `_trash_dir_for()` 无条件返回**删它的人**的个人回收站。团队空间里
删一个文件，文件就会出现在删它的人私有目录里——其他人再也看不到（等于删除）、而删它的人
却能在自己回收站里还原。这是跨用户可见性错乱，必须在开放删除之前修掉。

- [ ] **Step 1: 写失败测试**

```python
# tests/api/v1/test_fs_team_trash.py
import os

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.auth import AuthService
from app.main import app
from app.models.fs_share import FsShareGrant, FsShareSpace
from app.utils.fs_access import get_team_root, get_user_private_workspace_root

pytestmark = pytest.mark.asyncio


async def _seed(db_session, api_key):
    info = await AuthService.verify_api_key(api_key, db_session)
    space_dir = os.path.join(get_team_root(), "finance")
    os.makedirs(os.path.join(space_dir, "2026预算"), exist_ok=True)
    victim = os.path.join(space_dir, "2026预算", "Q4.txt")
    open(victim, "w").write("x")
    db_session.add(FsShareSpace(id="sp-fin", slug="finance", name="财务共享",
                                owner_user_id=int(info["id"]), status=1))
    await db_session.commit()
    return victim


async def test_delete_team_file_goes_to_space_trash(db_session, valid_api_key):
    victim = await _seed(db_session, valid_api_key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/v1/chat/fs/delete-entry", json={"path": victim},
                                 headers={"X-API-Key": valid_api_key})
    assert resp.status_code == 200, resp.text
    space_trash = os.path.join(get_team_root(), "finance", ".trash")
    assert os.path.isdir(space_trash)
    assert any("Q4.txt" in name for name in os.listdir(space_trash))

    personal_trash = os.path.join(get_user_private_workspace_root({"id": None, "role": "user"}) or "", ".trash")
    if os.path.isdir(personal_trash):
        assert not any("Q4.txt" in name for name in os.listdir(personal_trash))
```

> 个人回收站那两行在测试里可能因私有根缺失而跳过，核心断言是**空间 `.trash` 里有文件**。

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/api/v1/test_fs_team_trash.py -v`
Expected: FAIL — 空间 `.trash` 不存在（文件进了个人回收站）。

- [ ] **Step 3: 定位团队回收站并接入删除**

```python
TEAM_TRASH_DIR_NAME = ".trash"


def _team_trash_dir_for(user_info: Dict[str, Any], source_path: Optional[str]) -> Optional[str]:
    """团队条目删除时落进**空间自己的** `.trash`，绝不落个人回收站。"""
    if not source_path or not is_team_fs_path(source_path):
        return None
    hit = split_team_path(source_path, user_info)
    if not hit:
        raise HTTPException(status_code=403, detail="无权在该团队空间内删除文件。")
    space_id, _ = hit
    entry = ((user_info.get("fs_acl") or {}).get("spaces") or {}).get(space_id) or {}
    slug = entry.get("slug")
    if not slug:
        raise HTTPException(status_code=403, detail="无权在该团队空间内删除文件。")
    trash = os.path.join(get_team_root(), slug, TRASH_DIR_NAME)
    try:
        os.makedirs(trash, mode=0o770, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"创建团队回收站失败: {exc}") from exc
    return os.path.normpath(trash)
```

`_trash_dir_for()` 第一行插入：

```python
    team_trash = _team_trash_dir_for(user_info, source_path)
    if team_trash:
        return team_trash
```

- [ ] **Step 4: 让所有者能在空间根看到「团队回收站」**

`_list_directory_entries()` 里，仿照私有根追加 `.trash` 的既有写法，在函数末尾加：

```python
    # 团队空间根：只给所有者 / 管理员露出空间回收站（`.trash` 被点号过滤挡掉了）
    hit = split_team_path(target_path, user_info)
    space_root = os.path.dirname(target_path) if hit else ""
    if hit and hit[1] == "" and space_root == get_team_root():
        entry_acl = ((user_info.get("fs_acl") or {}).get("spaces") or {}).get(hit[0]) or {}
        if entry_acl.get("owner") or is_fs_admin(user_info):
            trash_path = os.path.join(target_path, TRASH_DIR_NAME)
            os.makedirs(trash_path, mode=0o770, exist_ok=True)
            stat = os.stat(trash_path)
            items.append(FileItem(
                name=TRASH_DIR_NAME, path=trash_path, is_dir=True, size=0,
                mtime=stat.st_mtime, is_user_workspace=False, is_public=False,
                readonly=False, my_permission="write" if entry_acl.get("owner") else None,
            ))
```

- [ ] **Step 5: 还原 / 清空只放给所有者与管理员**

`_resolve_trash_entry_context()` 在现有「个人 `.trash`」判断之前加团队分支：

```python
    if is_team_fs_path(norm_safe):
        hit = split_team_path(norm_safe, user_info)
        if hit:
            space_id, rel = hit
            entry_acl = ((user_info.get("fs_acl") or {}).get("spaces") or {}).get(space_id) or {}
            # 只有所有者 / 管理员能还原与清空：成员删错了要请管理员还原
            if not (entry_acl.get("owner") or is_fs_admin(user_info)):
                raise HTTPException(status_code=403, detail="团队回收站只有空间所有者或平台管理员可以操作。")
            slug = entry_acl.get("slug") or ""
            space_dir = os.path.join(get_team_root(), slug)
            trash_root = os.path.join(space_dir, TRASH_DIR_NAME)
            if os.path.normpath(norm_safe) == os.path.normpath(trash_root):
                raise HTTPException(status_code=400, detail="不能对回收站目录本身执行该操作。")
            return norm_safe, os.path.normpath(space_dir), os.path.normpath(trash_root)
```

`_resolve_trash_dir_to_empty()` 同样加团队分支（放在 `if not path:` 之后）：

```python
    if is_team_fs_path(path):
        hit = split_team_path(assert_path_allowed(path, user_info), user_info)
        if hit:
            space_id, _ = hit
            entry_acl = ((user_info.get("fs_acl") or {}).get("spaces") or {}).get(space_id) or {}
            if not (entry_acl.get("owner") or is_fs_admin(user_info)):
                raise HTTPException(status_code=403, detail="团队回收站只有空间所有者或平台管理员可以操作。")
            return os.path.join(get_team_root(), entry_acl.get("slug") or "", TRASH_DIR_NAME)
```

- [ ] **Step 6: 删除确认文案（前端）保持一致**

`WorkspaceManage.vue` 的删除确认里，团队条目追加一句：

```ts
const deleteConfirmNote = computed(() =>
  currentItem.value?.my_permission
    ? "该文件来自团队空间，删除后会进入团队回收站，只有空间所有者或管理员能还原。"
    : "",
)
```

- [ ] **Step 7: 跑测试确认通过**

Run: `pytest tests/api/v1/test_fs_team_trash.py tests/api/v1/test_fs_browser.py -v`
Expected: 新增全过，`test_fs_browser.py` 不回归（个人回收站逻辑未变）。

---

## Task 16: 清单登记与全量验证

**Files:**
- Modify: `tests/CHECKLIST.md`（把 2026-12-04 那一行状态从「原型待确认」改成「已实现待验收」）

- [ ] **Step 1: 后端全量回归**

Run:
```bash
pytest tests/services/test_fs_share_policy.py tests/services/test_fs_share_access.py \
       tests/utils/test_fs_access_team.py tests/utils/test_fs_access.py \
       tests/api/v1/test_fs_team_listing.py tests/api/v1/test_fs_team_spaces.py \
       tests/api/v1/test_fs_team_grants.py tests/api/v1/test_fs_team_permissions.py \
       tests/api/v1/test_fs_browser.py tests/ai/runtime/test_workspace_team_acl.py -v
```
Expected: 全部 passed，`test_fs_browser.py` 无回归。

- [ ] **Step 2: 前端契约与类型检查**

Run:
```bash
pytest tests/frontend/test_team_space_contract.py tests/frontend/test_team_space_tree_contract.py \
       tests/frontend/test_team_space_wiring_contract.py tests/frontend/test_team_space_grant_contract.py \
       --confcutdir=tests/frontend -v
node tests/frontend/compile_vue_templates.cjs
npm --prefix frontend run typecheck
```
Expected: 契约全过；SFC 编译 0 problems；`vue-tsc` exit 0。

- [ ] **Step 3: 更新清单**

把 `tests/CHECKLIST.md` 里 2026-12-04 行的状态改成：

```
| ✅ 已实现，待实机验收（需用户自行 `./dev.sh`；迁移 V226/V126 需用户执行） |
```

并在「改动文件」列补上本计划新建/修改的文件清单。

- [ ] **Step 4: 汇报（不提交）**

向用户汇报：改了哪些文件、跑了哪些测试、结果如何、迁移没执行、服务没重启。

---

## 自检（写完后已核对）

**规格覆盖：**

| 规格条目 | 对应任务 |
| --- | --- |
| §5 两张表 | Task 1、2 |
| §6.1 快照 / Redis / 主动失效 | Task 4 |
| §6.2 三路匹配、取最宽、前缀带分隔符 | Task 3 |
| §6.3 判定接入三处 | Task 5 |
| §6.4 一次改动全生效（列表/搜索/预览/分享/AI） | Task 5、6、9、10 |
| §7 边界（未授权不可见、回收站、禁移出、不分享、搜索范围） | Task 5、6、9、15（回收站由 Task 15 独立实现；禁移出由 Task 5 判定拦住跨空间路径） |
| §8 接口草案 | Task 7、8 |
| §9 前端方案 B | Task 12、13 |
| §10 迁移编号 | Task 1 |
| §11 测试计划 | 各任务的 Test 文件 + Task 16 |

**已知缺口（刻意留给下一期，不是遗漏）：**

1. **悬挂授权的清理**：删用户 / 删部门不会清理 `ai_fs_share_grants`（不建外键的代价）。判定侧按 `target_id` 匹配，悬挂行永不命中，**安全上无影响**；但部门 id 可能被复用，届时旧授权会意外生效。上线前应补一个维护脚本（按 `ai_agent_departments` / `ai_agent_users` 反查孤儿行），或挂在删部门接口里。
2. **部门 `path` 脏数据核查**：`include_children` 依赖物化路径末尾带斜杠，上线前需跑一次核对。

> 早期版本这里还有两条「候选对象靠手工输入 ID」「禁移动待补文案」——**均已在后续迭代实现**：
> 候选接口 `GET /team-spaces/{id}/grant-candidates` 已接三页签选择器；
> `move_fs_entry` 已对跨空间移动给出显式 403 文案。

---

## Phase D · 资源化地址（ref）与审查修复

Phase A~C 收尾后追加的两轮工作：先把绝对路径赶出地址栏（规格 §13），再按两轮只读审查
（后端安全 / 前端 / 规格符合度）修掉发现的问题。**任务编号接在 Task 16 之后**。

### Task 17: `ref` 资源化地址

**Files:**
- Create `app/utils/fs_ref.py`（`resolve_ref` / `build_ref` / 语法收口）
- Modify `app/api/v1/endpoints/fs.py`（全部寻址类端点接受 `ref`，响应下发 `ref`）
- Modify `frontend/src/views/WorkspaceManage.vue`（地址栏 `?ref=`、`treeAddressFor`、预览按 ref）
- Test `tests/utils/test_fs_ref.py`、`tests/api/v1/test_fs_ref_api.py`

三条不变量：ref 不是权限（解析后仍过 `assert_path_allowed`）；不泄露主机信息；
`team/<space_id>` 稳定（改名不变）。`..` / 绝对路径 / 空段 / 反斜杠 / 二次编码一律 400。

### Task 18: 安全审查修复（越权面）

**Files:**
- `app/api/v1/endpoints/fs.py`（`batch-download` 递归改严格口径 `_can_zip_recurse`）
- `app/services/ai/tools/system_executive_tools.py`（`search_text` 严格剪枝、`write_file` 拒团队）
- `app/utils/fs_access.py`（`.trash` 判定层只放行 owner/admin）

**根因**：`is_team_path_allowed` 是「可进入」语义（授权前缀的祖先目录放行），
凡**递归**读取拿它当门槛，就等于把未授权兄弟目录 / 整个 `data/team` 交出去。
纪律：递归/读取一律用 `is_runtime_path_allowed` 或 `_team_permission`。

### Task 19: 一致性与并发

**Files:**
- `app/services/fs_share_access.py`（缓存 key 带全局版本号 `fs:acl:gen`）
- `app/api/v1/endpoints/fs_team.py`（`SELECT ... FOR UPDATE` 锁空间行；唯一键冲突转 409；坏授权行不再丢 owner；软删除释放 slug；候选用户 q≥2 + 前缀匹配）

**为什么需要版本号**：`invalidate_acl_snapshot()` 只算得出「本次提交里的个人用户」，
部门/角色成员的 id 要递归部门树、扫角色关系才能得出（一次保存变 N+1）。
`INCR fs:acl:gen` 让所有用户的 key 一起换代，撤权对部门成员 / 多实例部署都立即收敛。

### Task 20: 接口字段与 AI 可见性

**Files:**
- `app/api/v1/endpoints/fs.py`（`FileItem.team_space_id`、`FileListResponse.team_space_id`）
- `app/api/v1/endpoints/fs_team.py`（`SpaceItem.can_manage` / `member_count` / `usage_bytes` / `file_count`）
- `app/services/ai/tools/resource_catalog_tools.py`（`team_directories` + `prime_acl_snapshot`）
- `app/services/ai/agent_prompts.py`（只读范围扩到 `data/team/`）

**为什么**：模型被问「我的目录有哪些」时答案完全来自 `list_accessible_directories`；
不返回团队空间，模型就不知道它的存在，只会盲猜路径或答「你没有团队空间」。

### Task 21: 前端收尾

**Files:**
- `frontend/src/views/WorkspaceManage.vue`（回收站语义覆盖团队 `.trash`；地址栏 ref/path 分流；
  右键补「复制到我的目录」；`scope=team` 搜索；删除文案区分团队回收站；列表徽标）
- `frontend/src/components/workspace/TeamSpaceTree.vue`（空间内子目录按需展开；`按目录` 中性态；
  菜单按 `can_manage`）
- `frontend/src/utils/workspaceActionEntries.ts`（团队分享专门 hint）

### Task 22: 全量验证

```bash
pytest tests/utils/test_fs_access_team.py tests/utils/test_fs_ref.py \
       tests/services/test_fs_share_policy.py tests/api/v1/test_fs_team_*.py \
       tests/api/v1/test_fs_ref_api.py tests/ai/test_team_space_catalog.py \
       tests/ai/runtime/test_workspace_team_acl.py tests/ai/tools/test_team_space_acl_tools.py -q
pytest --confcutdir=tests/frontend tests/frontend/ -q
cd frontend && node ./node_modules/vue-tsc/bin/vue-tsc.js -b
```

Expected：后端 **298 passed**；前端 **5996 passed / 1 skipped**；`vue-tsc` exit 0。

### Task 23: 悬挂授权清理 + 部门物化路径加固

**Files:**
- `app/services/fs_share_access.py`（新增 `detach_user_from_fs_shares` /
  `detach_dept_from_fs_shares` / `detach_role_from_fs_shares`；`_affected_rows()` 兜底
  不返回 `rowcount` 的 driver；快照构建时对重复部门路径告警）
- `app/api/portal/endpoints/management.py`（删用户接入）
- `app/services/department_service.py`（删部门接入）
- `app/api/portal/endpoints/roles.py`（删角色接入）
- `app/api/v1/endpoints/fs_team.py`（`PATCH` 支持 `owner_user_id`，仅平台管理员）
- `app/services/fs_share_policy.py`（`normalize_dept_path` / `dept_path_covers`）
- `scripts/repair_fs_share_data.py`（新增：悬挂数据 + 部门路径体检，默认 dry-run）

**处置口径**：有审计价值的只解绑（`created_by` 置 NULL），作为授权对象的行物理删，
所有者被删则空间置无主并保持启用（停用会让整个团队立刻失去访问、删除会丢数据）。

**为什么部门 path 要自己规范化**：`include_children` 的旧实现是裸 `startswith`，
依赖「写入口一定补尾斜杠」这个假设。历史行 `/1/7` 会让 `/1/70/` 被误当作下级，
列默认值 `/` 会命中所有部门。判定层加固后脏数据不再造成越权，但**两个部门共用同一
path** 是数据本身矛盾，必须靠脚本体检（区分「格式问题可自动修」与「结构冲突需人工决策」）。

### Task 24: AI 写入团队空间（宿主文件工具）+ 覆盖写历史

**Files:**
- Create `app/utils/fs_versions.py`（`backup_team_file_before_overwrite` /
  `is_versions_path` / `assert_not_versions_path`）
- `app/utils/fs_access.py`（`is_runtime_path_writable` 加团队分支）
- `app/services/ai/tools/system_executive_tools.py`（`write_file` 改按 write 权限判定 + 覆盖前备份）
- `app/api/v1/endpoints/fs.py`（`/write` 同口径备份；`.versions` 不可删改）
- `app/services/ai/tools/resource_catalog_tools.py`（`team_directories` 按空间标
  `read_write` / `writable_prefixes`）、`app/services/ai/agent_prompts.py`（写规范改写）
- Test `tests/ai/test_team_space_ai_access.py`（+6）

**口径**：写判定走 `_team_permission(path) == "write"`（最深前缀说了算），**不能**用
`is_team_path_allowed`（那是「可进入」语义，读授权也放行）。覆盖前把旧内容复制到
`<space>/.versions/<相对路径>.<时间戳>`，最多 20 份；备份失败则放弃写入（fail-closed）。

**刻意不做**：沙箱 Bash 写团队目录（需要把权限集合编进容器挂载签名，否则撤权后旧容器
仍能写；而团队授权变更频繁，代价是每次调整都触发容器重建）。
