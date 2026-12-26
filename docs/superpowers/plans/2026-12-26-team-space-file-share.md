# 团队空间文件 / 目录链接分享 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 团队空间的文件、目录（以及个人工作区的目录）可以生成对外分享链接；创建与访客访问都按分享人当前的团队读权限判定，撤权即失效；目录分享是整站式（index.html 优先，否则文件清单）。

**Architecture:** `ai_file_shares` 增加 `source_scope` / `team_space_id` / `share_kind` 三列；`file_share_service` 的「行 → 绝对路径」解析扩成 personal/team 双口径，并在统一访客闸门 `_require_reachable` 里按分享人重算团队 ACL 权限；目录分享复用 `/site/` 的站点服务设施，新增目录列表接口与访客页目录视图。

**Tech Stack:** FastAPI + SQLAlchemy 2.x + Pydantic；Vue 3 + TypeScript；pytest；node 契约脚本。

---

### Task 1: 数据模型与迁移

**Files:**
- Modify: `app/models/file_share.py`
- Create: `db-prod/V244-add-file-share-scope-and-directory.sql`
- Create: `db-prod-pg/V142-add-file-share-scope-and-directory.sql`
- Test: `tests/ai/services/test_file_share_scope_migration.py`（新增）

- [ ] **Step 1: 先写迁移契约测试**

```python
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_mysql_migration_adds_scope_kind_columns():
    sql = (ROOT / "db-prod/V244-add-file-share-scope-and-directory.sql").read_text("utf-8")
    assert "`source_scope`" in sql and "DEFAULT 'personal'" in sql
    assert "`team_space_id`" in sql
    assert "`share_kind`" in sql and "DEFAULT 'file'" in sql
    assert "idx_ai_file_shares_team_space" in sql


def test_pg_migration_matches_mysql():
    sql = (ROOT / "db-prod-pg/V142-add-file-share-scope-and-directory.sql").read_text("utf-8")
    assert '"source_scope"' in sql and '"share_kind"' in sql and '"team_space_id"' in sql
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/ai/services/test_file_share_scope_migration.py -q`

- [ ] **Step 3: 在 `FileShare` 上加三列并加索引定义**

```python
    source_scope = Column(String(16), nullable=False, default="personal",
                          comment="personal / team")
    team_space_id = Column(String(36), nullable=True, comment="团队空间 id；source_scope=team 时有值")
    share_kind = Column(String(16), nullable=False, default="file", comment="file / directory")
    # __table_args__ 追加：
    Index("idx_ai_file_shares_team_space", "team_space_id"),
```

- [ ] **Step 4: 写两份迁移 SQL**

MySQL：三条 `ALTER TABLE ... ADD COLUMN ... AFTER`（`source_scope`、`team_space_id`、`share_kind`，默认值如上）
加一条 `ALTER TABLE ... ADD INDEX idx_ai_file_shares_team_space (team_space_id);`
PG：`ADD COLUMN IF NOT EXISTS` 三条 + `CREATE INDEX IF NOT EXISTS ...` + `COMMENT ON COLUMN`。
列顺序不影响语义；用 `AFTER content_mode` 与模型声明顺序对齐即可。

- [ ] **Step 5: 跑测试通过并 `git diff --check`**

---

### Task 2: `share_kind` 归一与目录 meta

**Files:**
- Modify: `app/services/file_share_service.py`
- Test: `tests/ai/services/test_file_share_service.py`

- [ ] **Step 1: 写失败测试**

```python
def test_normalize_share_kind_and_scope():
    assert svc.normalize_share_kind(None) == "file"
    assert svc.normalize_share_kind("directory") == "directory"
    assert svc.normalize_source_scope(None) == "personal"
    assert svc.normalize_source_scope("team") == "team"


def test_directory_meta_preview_kind():
    row = _make_row(share_kind="directory", file_name="站点", file_ext="", mime_type="")
    meta = svc.build_download_meta(row)
    assert meta["preview_kind"] == "directory"
    assert meta["share_kind"] == "directory"
```

- [ ] **Step 2: 实现常量与 meta 分支**

```python
SHARE_KINDS: Tuple[str, ...] = ("file", "directory")
SHARE_SCOPES: Tuple[str, ...] = ("personal", "team")

def normalize_share_kind(raw: Any) -> str: ...
def normalize_source_scope(raw: Any) -> str: ...
```

`build_download_meta` 里：

```python
share_kind = normalize_share_kind(getattr(row, "share_kind", None))
preview_kind = "directory" if share_kind == "directory" else classify_preview_kind(file_ext, mime_type)
...
"share_kind": share_kind,
"source_scope": normalize_source_scope(getattr(row, "source_scope", None)),
"team_space_id": getattr(row, "team_space_id", None),
```

目录的 `site_preview_enabled` 为 False。

- [ ] **Step 3: 跑测试通过**

---

### Task 3: 统一目标解析 + 团队 / 目录创建

**Files:**
- Modify: `app/services/file_share_service.py`
- Test: `tests/ai/services/test_file_share_service.py`

- [ ] **Step 1: 写失败测试（团队只读成员可分享 / 无权拒绝 / 目录分享 / content_mode 强制 live）**

用 `user_info={"user_id":"1","username":"admin","fs_acl":{"spaces":{"sp1":{"slug":"team-a","owner":True,"prefixes":{}}}}}`，
monkeypatch `app.utils.fs_access.get_team_root` 指向 `tmp_path/team`，并在其中造 `team-a/docs/report.md`。
`create_share` 的结果断言 `source_scope=="team"`、`team_space_id=="sp1"`、`share_kind=="file"` / `"directory"`。
把 `owner` 改 False、`prefixes={}` 则 `pytest.raises(svc.FileShareTargetError)`。

- [ ] **Step 2: 新增解析 / 创建准备函数**

```python
async def _resolve_team_share_abs_path(db, row) -> Optional[str]:
    # 查 FsShareSpace（id 必须匹配）；status 必须 enabled；slug 不能带墓碑 "~d"；
    # space_dir = realpath(get_team_root()/slug)；candidate = realpath(space_dir/rel_path)；
    # candidate 必须严格在 space_dir 下；返回 candidate


async def _resolve_share_target_abs(db, row) -> Optional[str]:
    if normalize_source_scope(getattr(row, "source_scope", None)) == "team":
        return await _resolve_team_share_abs_path(db, row)
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root
    workspace_root = await resolve_workspace_root(ensure_exists=False)
    return resolve_share_abs_path(
        workspace_root=workspace_root,
        workspace_key=row.workspace_key,
        rel_path=row.rel_path,
    )
```

- [ ] **Step 3: `create_share` 改团队分支**

`is_team_fs_path(real_target)` 时不再报错：先 `hydrate_acl_snapshot(db, user_info)`，
`team_path_permission(real_target, user_info)` 必须是 `read` / `write`；
`split_team_path` 拿 `(space_id, rel_path)`（管理员无快照时按 slug 反查 `FsShareSpace` 兜底），
落 `source_scope="team"`、`team_space_id=space_id`；`workspace_key` 仍存分享人的 owner_key。
`os.path.isdir(abs_path)` 时 `share_kind="directory"`、`content_mode="live"`、跳过文件大小与 sha256 校验；
否则沿用文件校验（`os.path.isfile`、非空、`MAX_SHARE_FILE_BYTES`）。

- [ ] **Step 4: 把所有 `resolve_share_abs_path(...)` 的调用点改成 `_resolve_share_target_abs(db, row)`**

（`_resolve_shared_file_path`、`_probe_live_size`（加 db 参数）、`mark_source_state`）。
保留纯函数 `resolve_share_abs_path` 不动（个人路径的单元测试还在用）。

- [ ] **Step 5: 跑测试通过**

---

### Task 4: 访客侧撤权复核（核心）

**Files:**
- Modify: `app/services/file_share_service.py`
- Test: `tests/ai/services/test_file_share_service.py`

- [ ] **Step 1: 写失败测试**

`_require_reachable`（monkeypatch `get_share` 返回 team 行 + `is_owner_active` True）。
patch `_load_team_share_space` 返回 `SimpleNamespace(slug="team-a", status=1)`；
patch `load_acl_snapshot` 为 `{"spaces": {"sp1": {"slug":"team-a","owner":False,"prefixes":{"docs":"read"}}}}`；
应能通过。再把 prefixes 清空 → `pytest.raises(svc.FileShareNotFoundError)`。
另测 `share_kind="directory"` 用目录路径判定。

- [ ] **Step 2: 实现 `_assert_team_share_accessible(db, row)` 并挂进 `_require_reachable`**

```python
async def _load_share_owner_identity(db, owner_user_id):
    # select(User.role).where(User.id == int(owner_user_id)) → {"user_id": uid, "role": role} / None

async def _team_share_owner_can_read(db, row, abs_path) -> bool:
    from app.services.fs_share_access import load_acl_snapshot
    from app.utils.fs_access import team_path_permission
    ident = await _load_share_owner_identity(db, row.owner_user_id)
    if not ident:
        return False
    ident["fs_acl"] = await load_acl_snapshot(db, ident)
    try:
        return team_path_permission(abs_path, ident) in {"read", "write"}
    except Exception:
        logger.warning("[file-share] 团队分享权限复核失败", exc_info=True)
        return False

async def _assert_team_share_accessible(db, row) -> None:
    abs_path = await _resolve_team_share_abs_path(db, row)
    if not abs_path or not await _team_share_owner_can_read(db, row, abs_path):
        raise FileShareNotFoundError(row.share_id)
```

`_require_reachable` 在 `is_owner_active` 之后：

```python
if normalize_source_scope(getattr(row, "source_scope", None)) == "team":
    await _assert_team_share_accessible(db, row)
```

- [ ] **Step 3: 跑测试确认通过，并跑原有分享服务测试不回归**

---

### Task 5: 目录分享的列表 / `/site/` 取文件

**Files:**
- Modify: `app/services/file_share_service.py`
- Modify: `app/api/v1/endpoints/file_share.py`
- Modify: `frontend/src/api/fileShare.ts`
- Test: `tests/ai/services/test_file_share_service.py`

- [ ] **Step 1: 写失败测试**

对 `list_directory_share`：造一个目录（`index.html`、`css/a.css`、`.env`、子目录），
返回 entries 断言目录优先、`.env` 不出现、`index.html` 的 `preview_kind=="html"`。
对 `resolve_site_asset`：目录分享 `rel_path=""` → 返回 `index.html`；`rel_path="css/a.css"` 能拿到；
`rel_path="../x"` 抛 `FileShareSiteError`；无 index 的目录空路径抛错。

- [ ] **Step 2: 实现 `list_directory_share` 与 `_directory_index_file`**

```python
DIRECTORY_LIST_LIMIT = 500

def _directory_index_file(abs_dir: str) -> Optional[str]:
    for name in ("index.html", "index.htm"):
        p = os.path.join(abs_dir, name)
        if os.path.isfile(p) and not os.path.islink(p):
            return p
    return None

def _entry_preview_kind(name: str) -> str: ...
async def list_directory_share(db, *, share_id, rel_path, token, viewer_user_id) -> Dict[str, Any]:
    row = await _authorize(db, share_id=share_id, token=token, viewer_user_id=viewer_user_id)
    if normalize_share_kind(row.share_kind) != "directory":
        raise FileShareSiteError("该分享不是目录分享")
    root = await _resolve_share_target_abs(db, row)
    ...
```

返回 `{"path": rel, "entry_path": <相对分享根>, "entries": [...]}`。
目录排序在前、文件名排序；跳过点文件 / `.trash` / `.versions` / 软链；`entries` 限 500 条。

- [ ] **Step 3: `resolve_site_asset` 的目录分支**

`normalize_share_kind(row.share_kind) == "directory"` 时：按 `rel_path` 相对分享根解析
（空路径 → 根 index；末尾 `/` → 该目录 index）；点段 / `..` / 保留项 / 软链 / 越界一律拒；
目录分享放宽到目录内任意文件（不套单文件 `/site/` 的静态资源白名单）；
`meta` 用目标文件的 `file_name/file_ext/mime_type/preview_kind` 覆盖。
单文件分享原分支完全不动。

- [ ] **Step 4: 公开端点**

`GET /{share_id}/directory?path=&token=` → `list_directory_share`（按现有 401/404/410 映射）。
`publish_public_meta` 给目录分享补 `entry_path`（根 index 的相对路径或 null），
`meta["site_preview_enabled"] = bool(entry_path)`（目录分享用 `share_kind` 判断，不去套
单文件 HTML 的 `is_site_share_eligible`）。

- [ ] **Step 5: 单文件 site 权限与冲突（团队）**

- `_has_conflicting_share`：team 行按 `team_space_id` 维度比较（不再只按 owner + workspace_key）。
- 团队单文件 site：入口所在**目录**须可读（`_assert_serve_dir_readable` 的口径），
  且每个子资源请求都走 `_require_reachable`。
- 跑测试通过 + 原有分享测试不回归。

---

### Task 6: 所有者侧 API 序列化与过滤

**Files:**
- Modify: `app/api/portal/endpoints/file_shares.py`
- Modify: `app/services/file_share_service.py`

- [ ] **Step 1: `_serialize` 增加 `source_scope` / `team_space_id` / `share_kind`**
- [ ] **Step 2: `list_shares(..., source_scope=None, team_space_id=None)` 增加 where 条件；
      路由 `GET /file-shares` 增加两个 Query 参数并透传**
- [ ] **Step 3: 保持旧调用兼容（不传 = 不过滤）**
- [ ] **Step 4: 跑分享 API 定向测试**

---

### Task 7: 前端 API 层 + 分享入口放开

**Files:**
- Modify: `frontend/src/api/fileShare.ts`
- Modify: `frontend/src/utils/workspaceActionEntries.ts`
- Modify: `frontend/src/views/WorkspaceManage.vue`
- Modify: `frontend/src/components/embed/WorkspaceBrowserDrawer.vue`
- Modify: `frontend/src/components/embed/ChatCanvas.vue`
- Test: `tests/frontend/workspace_action_entries.mjs`, `tests/frontend/test_file_share_wiring_contract.py`

- [ ] **Step 1: 先改 node 契约测试**：`my_permission=read|write` 团队文件/目录 share 可点；
      `my_permission=null` 置灰；个人的目录也有「分享目录」；公共/回收站不可分享。
      删除旧的 `test_directory_has_no_share`（改成目录可分享）。
- [ ] **Step 2: `WorkspaceItemLike` / 上下文 加 `myPermission`；`buildWorkspaceItemMenuContext` 透传；
      团队不是 myPermission 时不走 `canShareOwnedItem` 的「本人工作区」判定。**
- [ ] **Step 3: `add ShareFileDialog` props `sourceScope`/`teamSpaceId`/`shareKind`，
      `listFileShares` 调用带 scope + team_space_id + rel_path；目录分享隐藏内容模式选择。**
- [ ] **Step 4: WorkspaceManage.sendShare 放开团队硬拦截，把 sourceScope/teamSpaceId/shareKind 传下去；
      drawer/canvas 的权限来源补齐（my_permission / 轻量权限查询）。**
- [ ] **Step 5: 跑 node 测试 + 前端契约**

---

### Task 8: 「已分享」索引 / 清单的 scope 区分

**Files:**
- Modify: `frontend/src/views/WorkspaceManage.vue`
- Modify: `frontend/src/components/workspace/FileShareListDrawer.vue`
- Test: `tests/frontend/test_file_share_wiring_contract.py`

- [ ] **Step 1: 写 key 的新形状 `personal:<kind>:<rel>` / `team:<space>:<kind>:<rel>` 的测试断言**
- [ ] **Step 2: `shareIndex` / `sharesFor` / `sharedFileCount` / `drawerShareRows` 全改走这个 key**
- [ ] **Step 3: `FileShareListDrawer` 分组 key 带 scope + 空间（不合并同名文件），
      团队行的「在目录中打开 / 再分享一条」需有正确路径或隐藏**
- [ ] **Step 4: 跑契约测试**

---

### Task 9: 访客页目录模式

**Files:**
- Modify: `frontend/src/views/SharedFile.vue`
- Modify: `frontend/src/api/fileShare.ts`
- Test: `tests/frontend/test_directory_share_contract.py`（新增）

- [ ] **Step 1: 写契约测试**：`preview_kind === 'directory'` 的独立分支存在；
      `fetchFileShareDirectory` 被调用；不使用 `startDownload`。
- [ ] **Step 2: 加 `fetchFileShareDirectory(shareId, path, token)` 与
      `sharedFileSiteAssetUrl(shareId, relPath, token)`（token 进路径段）**
- [ ] **Step 3: SharedFile：`isDirectoryShare` 分支**
  - 有 `entry_path` → iframe `/site/<entry>`；
  - 无 → 列表（目录可进入、文件可打开），有 entry 的目录自动/iFrame 打开；
  - `boot` / `onUnlock` / `enterReady` 补 directory 分支（不要走 `probeReadable` 的 `/raw`）。
- [ ] **Step 4: 跑契约测试 + `vue-tsc` 定向**

---

### Task 10: 收尾

- [ ] 跑后端定向：`tests/ai/services/test_file_share_service.py`、`tests/api/portal/test_file_shares_content_mode.py`、
      `tests/ai/services/test_file_share_scope_migration.py`
- [ ] 跑前端契约：`tests/frontend -k "file_share or workspace_action"`、`node tests/frontend/workspace_action_entries.mjs`
- [ ] `frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
- [ ] `git diff --check`；不执行 `./dev.sh`、不 git commit
- [ ] 回报改了什么 / 验证了什么 / 没跑什么，提醒用户自己跑迁移 V244/V142 和 `./dev.sh`
