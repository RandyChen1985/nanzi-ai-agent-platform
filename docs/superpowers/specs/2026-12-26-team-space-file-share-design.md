# 团队空间文件 / 目录链接分享（撤权即失效）

- 状态：已实施（2026-12-26）
- 日期：2026-12-26
- 关联代码：`app/models/file_share.py`、`app/services/file_share_service.py`、
  `app/api/portal/endpoints/file_shares.py`、`app/api/v1/endpoints/file_share.py`、
  `app/utils/fs_access.py`、`app/services/fs_share_access.py`、
  `frontend/src/utils/workspaceActionEntries.ts`、`frontend/src/components/ShareFileDialog.vue`、
  `frontend/src/views/WorkspaceManage.vue`、`frontend/src/views/SharedFile.vue`、
  `frontend/src/components/workspace/FileShareListDrawer.vue`、
  `frontend/src/components/embed/WorkspaceBrowserDrawer.vue`、
  `frontend/src/components/embed/ChatCanvas.vue`、`frontend/src/api/fileShare.ts`

## 1. 背景与目标

现状（已核实）：

- 团队空间的文件**不能**创建链接分享：前端把「分享文件」置灰并给专门的提示
  （`workspaceActionEntries.ts` 的 `teamSpaceId` 分支），后端 `create_share` 也在
  `is_team_fs_path(real_target)` 时直接抛
  `团队空间暂不支持链接分享，可先复制到我的目录`（`file_share_service.py`）。
- 原因写在团队空间设计里：团队空间是**目录级授权、向下继承、可随时撤销**的；而分享链接是
  **匿名可读的凭证**（持链 + 可选密码即可看）。链接一旦发出去，就绕过了目录授权——
  所以一期直接把这条入口关了。
- 个人工作区只能分享**单个文件**，不能用链接分享一个目录（HTML 只能靠「单文件分享」的
  `/site/` 同目录静态资源通道顺带加载 css/js，且只限白名单扩展名）。

本期目标（用户已确认）：

1. 团队空间的文件**可以**生成对外分享链接；**只要有该文件的内容级读权限**（`read` 或
   `write`，含继承、owner、admin）就能分享，只读成员也可以。
2. 团队空间的**目录**也可以分享；个人工作区的目录也一起支持。
3. **撤权即失效**：分享人的团队读权限被收回后，已发出去的链接立刻失效。
4. **目录分享是「整站式」**：访客打开后优先渲染目录里的 `index.html`（含子目录里的
   `index.html`），没有入口页就显示可浏览 / 下载的文件清单；HTML 里的
   `./js/app.js`、`./css/style.css`、图片、字体等相对引用都能正常加载。

非目标（本期明确不做）：

- 空间 owner / 管理员「查看并作废**别人**创建的链接」的管理界面。
  （撤权即可让链接失效；分享人本人仍可作废自己的链接。）
- 目录分享的「快照」模式（见 §4.4）。
- 整目录打包 zip 下载。
- 访客登录 / 按访客身份做访问控制（仍沿用「持链可读」的既有语义）。
- 会话分享、技能分享等其他分享形态。

## 2. 已确认的决策与不变量

1. **创建时的门槛是「内容级读权限」**，不是「可进入目录」的语义。
   团队路径必须用 `team_path_permission(path, user_info) in {read, write}` 判定
   （`is_team_path_allowed` 对祖先目录也放行，不能用来判分享）；个人路径沿用现有的
   「只能分享本人工作区」归属校验（`canShareOwnedItem` / `assert_share_path_belongs_to_owner`）。
2. **撤权即失效**：每次访客访问（meta / 解锁 / 预览 / 文本 / 下载 / 站点资源 /
   目录列表）都要复核**分享人此刻**仍对该分享目标有内容级读权限。
   任一不满足按「分享不存在 / 已失效」返回（404，不泄露存在性）。
   复用现有 ACL 快照缓存与版本失效机制（`invalidate_acl_snapshot`）；跨实例最迟 60 秒
   （与团队空间现有权限判定同口径）。
3. **分享目标之外一律不可达**：目录分享只开放该目录的子树；realpath 必须仍在该目录内，
   `..`、点段（`.env`、`.git` 等）、`.trash` / `.versions` 等保留项、软链逃逸全部拒绝。
4. **目录分享固定实时**（`content_mode='live'`），不做快照。站点目录的内容随时会变，
   而快照需要对整棵目录树逐文件算指纹，成本远大于单文件。单文件分享的 snapshot / live
   语义完全不变。
5. **文件分享的既有语义不变**：密码（public/secret）、有效期、水印、访客页 7 项开关、
   快照/实时、下载开关、作废，照常生效。目录分享同样适用这些设置（按条目能表达的范围）。
6. **个人 / 团队、文件 / 目录是正交的两维**：
   `source_scope ∈ {personal, team}`，`share_kind ∈ {file, directory}`。
   现有记录（未迁移）默认 `personal` + `file`。
7. **链接仍是「持链可读」**：访客不需要登录，也不按访客身份判权限；唯一的团队授权复核对象是
   **分享人**。密码仍可给链接加一道门槛。
8. 分享记录 `owner_user_id` 仍是「创建这条链接的人」（不是空间 owner）。「我分享的链接」列表
   按它过滤；同一团队的另一个成员创建的链接不会出现在你的「已分享」索引里。

## 3. 数据模型与迁移

`ai_file_shares` 新增三列（MySQL `db-prod/V244-*`、PG `db-prod-pg/V142-*`，两套各写一份）：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `source_scope` | `VARCHAR(16) NOT NULL DEFAULT 'personal'` | `personal` / `team`；历史行默认 personal |
| `team_space_id` | `VARCHAR(36) NULL` | 团队空间 `ai_fs_share_spaces.id`；仅 team 行有值 |
| `share_kind` | `VARCHAR(16) NOT NULL DEFAULT 'file'` | `file` / `directory`；历史行默认 file |

迁移只加列、不回填、不建物理外键（与既有 `ai_file_shares` 的取舍一致：由应用层清理）。
另加一个 `team_space_id` 的非唯一索引（`idx_ai_file_shares_team_space`，为后续
「按空间查链接」留口）。`app/models/file_share.py` 同步三列，并更新表头说明。

**团队分享的字段约定**

| 字段 | 值 |
| --- | --- |
| `source_scope` | `team` |
| `team_space_id` | 空间 id（字符串，36 位） |
| `workspace_key` | 仍必填：存分享人的用户工作区目录名（审计线索；团队解析不使用它） |
| `rel_path` | **相对空间根**的规范化 POSIX 路径（文件：`docs/report.xlsx`；目录：`docs`） |
| `owner_user_id` / `owner_username` | 分享人（创建者） |
| `share_kind` | `file` / `directory` |

**目录分享的字段约定**

- `file_name` = 目录名（展示用）；`file_ext=''`、`mime_type=''`。
- `content_mode='live'` 必须强制写入；`content_sha256=NULL`；`file_size` 可存 0
  （不做全量统计，避免分享大目录时卡住）。
- `preview_kind` 由 `build_download_meta` 在 `share_kind=='directory'` 时直接返回
  `'directory'`（不再按扩展名推导）。

**团队空间的解析不冻结 slug**：每次访问按 `team_space_id` 查 `ai_fs_share_spaces` 拿当前
slug，再拼 `get_team_root()/slug/rel_path`。空间改名（slug 冻结，改的是 name）不影响；
空间被软删除后 slug 变墓碑、`status=0` → 链接判不可达（**不能**用「旧 slug 后来被新空间
复用」的路径继续可读）。**绝不能只按 slug 反查空间。**

## 4. 后端语义

### 4.1 统一的解析器

现在所有访客通路都经 `resolve_share_abs_path(workspace_root, workspace_key, rel_path)` 还原
个人路径。本期把「当行记录 → 绝对路径」收敛成一个统一入口（例如
`_resolve_share_target_abs(row, db)`），内部按 `source_scope` 分两条：

- `personal`：现状（`workspace_root + workspace_key + rel_path`，realpath 复核）；
- `team`：`load space by team_space_id` → 必须存在、`status==1`、slug 非墓碑 →
  `get_team_root()/slug/rel_path` → realpath 必须仍在空间目录内。

失败一律抛 `FileShareNotFoundError`（对外 404），并 fail-closed（任何 DB / 解析异常都算不可达）。
`_resolve_shared_file_path`、`_probe_live_size`、`mark_source_state`、`_has_conflicting_share`、
站点资源等所有调用点统一走这个入口；不允许只有某个端点认 team 路径。

### 4.2 创建：`create_share`

1. 入口端点先 `hydrate_acl_snapshot(db, user_info)`（现在 portal 的 `file_shares.py`
   只做 `require_api_key`，没有团队 ACL 快照；不 hydrate 会让非管理员的
   `team_path_permission` 全为 None）。
2. `raw_text` 的绝对路径若 `is_team_fs_path(real_target)` 走团队分支：
   - 形状与安全校验同个人：必须 `realpath` 在团队空间内、非软链逃逸、非保留项；
   - **权限门槛**：`team_path_permission(real_target, user_info)` 必须是 `read` 或 `write`
     （`is_fs_admin` 走其既有 admin 分支，等同放行；owner 的 `owner=true` 也天然可读）；
   - 无权限 → 沿用 `FileShareTargetError`（端点现有 400 映射），文案要能指导：
     「需要该文件（目录）的读权限」；
   - 从 `split_team_path`（admin 无快照时按 slug 反查兜底，可复用 `fs.py` 的
     `_resolve_team_grant_scope` 思路）拿到 `space_id` 与 `rel_path`，落库 `source_scope='team'`、
     `team_space_id=space_id`。
3. 个人分支保持现状（只能本人工作区；`assert_share_path_belongs_to_owner` 不动）。
4. **文件 / 目录分流**：目标 `os.path.isdir` → `share_kind='directory'`，强制
   `content_mode='live'`，跳过 `content_sha256` / `file_size` 的逐文件计算与大小限制；
   `os.path.isfile` → 现状文件校验（非空、≤ `MAX_SHARE_FILE_BYTES`、逐文件哈希）。
   - 目录分享不做全树大小/哈希；允许空目录（访客看到空清单）。
   - 目录分享的 `content_mode` 入参忽略（落 live），响应里如实回 `live`。
5. 目录分享同样受 `source_scope` 权限门槛约束。

### 4.3 访客侧的可达性复核（核心）

在现有**统一闸门** `_require_reachable(db, share_id)` 里追加（它是 `_authorize`、
`publish_public_meta`、`unlock_share` 的共同前置）：

```
存在 + 未作废/未过期（现 exists）
+ 分享人账号仍启用（现有 is_owner_active）
+ 【新】source_scope == 'team' 时：
    读 ai_fs_share_spaces：存在、status==1、slug 非墓碑
    → 还原到当前磁盘绝对路径（team 解析）
    → 重新算分享人的团队内容权限：team_path_permission(当前路径, 分享人的 user_info)
       必须 in {read, write}
    → 否则 FileShareNotFoundError
```

要点：

- **必须按分享人**（`owner_user_id`）重新构造 `user_info` 来判定，而不是按访客（访客可能匿名）。
  具体做法：查分享人 `role`（`is_fs_admin` 分支需要）+ `load_acl_snapshot(db, {"user_id": owner_id})`
  得到 `fs_acl`，再交给 `team_path_permission`。**用带缓存的 `load_acl_snapshot`**，不要每次
  都 `build_acl_snapshot` 打库；授权变更时既有的 `invalidate_acl_snapshot` 会把版本推上去。
- 文件分享复核的是该文件路径；**目录分享复核的是该目录路径**（团队授权是前缀向下继承的，
  目录可读即子树可读；不需要逐文件重算）。
- 400 / 404 的既有口径不动：不可达一律返回「分享不存在/已失效」。
- 失败要 fail-closed：ACL 查询异常 / 空间查询异常 → 视为不可达，不能放行。
- 所有访客通路都必须经过它：meta、unlock、raw/preview、text、download、site 资源、目录列表。
  **不允许**在任何单一端点上另开后门。

### 4.4 目录分享的访客界面与取文件

- `/meta` 的返回：`share_kind` 透传；目录分享的 `preview_kind='directory'`，
  并提供入口提示（例如根目录是否存在 `index.html` / `index.htm`）。
- **入口规则**：根目录有 `index.html`（其次 `index.htm`）→ 访客页直接以整站 iframe 打开；
  没有 → 展示文件清单。清单里点进子目录：该目录有 `index.html` 则整站打开，否则继续看清单。
- 新增「目录列表」接口（仅 `share_kind=='directory'` 有效，沿用 `_authorize` 的密码 / 令牌 /
  有效期校验）：入参是**相对分享根**的路径，返回 `name / is_dir / size / preview_kind /
  rel_path`（排序目录优先）。限制：必须 realpath 在分享根内；点段、`..`、保留项、软链
  不列出也不服务；可设单次返回上限（如 500 条）防止超大目录撑爆响应。
- **取文件**：目录分享的站点根就是**分享根**。
  - `/site/<rel_path>`（加密态 `/site-t/<token>/<rel_path>`）在 `share_kind=='directory'` 时
    按相对分享根解析；`rel_path` 为空 → 取根 `index.html`。
  - 目录分享可以服务目录内的非静态扩展名文件（因为这就是「分享整个目录」的承诺）：
    按扩展名给 MIME、HTML/SVG/XML 仍带 sandbox CSP；未知扩展名按附件下载。
    这套逻辑尽量复用当前 `/site/` 的 `resolve_site_asset_path` / `serve_mime_type` /
    `open_verified_file` 等安全设施；`open_verified_file` 的「单根」必须传**分享目录**真实路径。
  - 单文件分享的 `/site/` 语义**完全不变**（仅入口文件所在目录、仅静态资源白名单、
    同目录冲突检查）。
  - 仍需 `realpath` 归属复核、`is_blocked_asset_path`、软链拒绝、逐段路径校验、
    CSP / nosniff 等现有防线；缩略图/预览所需类型由同一处判定。
- **下载**：目录分享的清单里对文件提供下载（受 `viewer_options.allow_download` 约束）；
  可以复用同一套路径校验（`assert_download_allowed` 语义不变）。
- **已知限制**：相对引用（`./js/a.js`、`css/a.css`、`../x.png`）与带分享前缀的相对路径
  可用；以站点根开头的绝对路径（`/assets/a.js`）不在范围内（会 404），沿用单文件
  `/site/` 的既有口径。

### 4.5 站点资源与冲突检查（单文件分享）

- 团队单文件分享的 `/site/<子路径>` 现在只校验「入口那条分享」，本期继续这样，但：
  - 权限复核要查**分享人当前对入口文件的读权限**（§4.3 已由 `_require_reachable` 覆盖）；
  - 每个子资源也必须经过同样的分享人权限复核（`_require_reachable`），不能只在入口做一次；
  - `_has_conflicting_share` 目前按 `(owner_user_id, workspace_key)` 过滤——**团队场景下
    要改为按同一空间（同一 `team_space_id`）内的所有分享比较**：否则 A 的 site 通道会
    绕过 B 的加密/带密码团队分享。个人分享的冲突判定不变。
  - 若团队授权只到某个**文件**（`team_path_permission(入口)` 有、父目录没有），
    仍不得开整站同目录资源；沿用「整目录可读才可 site」的现有准入（`_assert_serve_dir_readable`
    口径）。即团队单文件 `/site/` 的 `site_preview_enabled` 需要额外的「目录可读」判定。
- 目录分享本身公开的是整个目录，**不受**「同目录冲突分享」限制（本来都公开），
  但仍需在 `_has_conflicting_share` 的查询里带上 scope，避免把个人分享的行算进来。

### 4.6 列表与序列化

- `_serialize` 增加 `source_scope`、`team_space_id`、`share_kind`（不改现有字段语义）。
- `GET /api/portal/file-shares`：新增可选过滤参数 `source_scope`、`team_space_id`；
  `rel_path` 过滤仍然只在 `owner_user_id == 当前用户` 范围内。
  - 分享弹窗（按文件查已有链接）要同时带 scope + 空间 id + rel_path，否则个人路径与
    团队路径同名会串（例如 `docs/index.html` 两边都有）。
  - 若不传这些参数：兼容旧调用方（只按 rel_path 的旧行为保留），新前端一律显式传。
- `mark_source_state`（source_changed / source_missing）对 team / 目录行也要按统一解析器
  算；目录分享可以标记 missing 但无指纹可对比（不标 changed）。
- 「已分享」索引在**前端**做（§5.3），后端不新增聚合接口。

## 5. 前端

### 5.1 分享入口开放

- `workspaceActionEntries.ts`：
  - 团队文件 / 目录：用 `my_permission`（`read` / `write`）判断可分享；为 null（只是可进入的
    祖先目录）则置灰，提示「需要该目录/文件的读权限」。删除现有的
    「团队空间暂不支持链接分享」专用文案。
  - 个人文件：保持原 `canShareOwnedItem`（本人工作区）；个人**目录**新增「分享目录」入口
    （同一套判定）。
  - 目录分享的菜单 label 用「分享目录」（文件仍「分享文件」），二者都走同一个
    `share` key，由调用方按 `item.is_dir` 决定文案。
  - `WorkspaceItemLike` 增加 `my_permission` 字段（现有 `team_space_id` 已透传）。
- `WorkspaceManage.openShare` 去掉团队空间的硬拦截（现有的主动 toast）；把
  `shareKind / sourceScope / teamSpaceId` 传给 `ShareFileDialog`。
- `WorkspaceBrowserDrawer.vue`、`ChatCanvas.vue` 等入口：
  - drawer 侧透传 `my_permission` 即可；
  - 画布当前只有 `sourcePath`、没有权限字段：给其文件数据补权限字段，或在画布里按路径查
    一次当前权限（轻量查询 / 复用 `effective` 接口），拿不到则不放宽。后端仍兜底拒绝。
  - 去掉 `isTeamWorkspacePath` 的「团队空间一律不可分享」硬判断。
- 工作区目录的「已分享」标识 / 筛选同样要能覆盖目录分享。

### 5.2 `ShareFileDialog.vue`

- 新增 `sourceScope` / `teamSpaceId` / `shareKind`（或由 `filePath` + `isDir` 推导，但必须
  让调用方传下来，不能只靠路径猜）：
  - 查已有链接的 `listFileShares` 调用带上 scope / 空间 id / rel_path；
  - 目录分享隐藏「内容模式」选择（固定实时），展示「目录分享」；
  - 「分享目录」的文字、文件名、大小占位等按目录适配（不给误导性的单文件大小）。
- 相对路径推导补团队场景：团队树根由 `workspaceTeamRoot` / item 路径推导，必须有明确的
  团队相对路径来源，不能沿用「/agent_workspaces/ 之后的一段」这套个人推导。

### 5.3 「已分享」索引与清单

- 现在 `WorkspaceManage.vue` 的 `shareIndex` 仅按 `rel_path` 建 key、`sharesFor(item)` 用
  `relPathOf(path)`（只认个人工作区根）。本期把 key 改成带 scope / 空间 / kind 的组合
  （如 `team:<space_id>:<kind>:<rel>` / `personal:<kind>:<rel>`），`sharesFor` 相应改。
- `FileShareListDrawer.vue` 的分组 / 计数 / 复制，以及 `SharedLinksPanel.vue` 的展示，要能
  区分团队与个人、文件与目录（至少不能把同名路径的两条分享合并成一组）。
- 目录分享的链接同样计入「已分享」。

## 6. 测试计划

后端（`tests/ai/services/test_file_share_service.py` 及新增用例）：

- 团队文件：有 read / write 权限 → 可创建；无权限 → 拒绝；admin / owner → 可创建；
  拒绝 `.trash` / `.versions` / 点段 / 软链逃逸。
- 撤权即失效：创建成功 → 移除分享人的授权（ACL 快照变化）→ 所有访客通路（meta / unlock /
  raw / text / download / site）都判不可达；重新授权后（按新的 ACL）可恢复。
- 空间停用 / 软删除 / 被新空间复用 slug → 旧链接不可达。
- 路径越界：团队路径的 `..`、被移出空间的路径、文件被换同名目录等。
- 目录分享：只读成员可分享目录；只授权单个文件时，目录不可分享；`team_path_permission`
  继承语义（父目录 read → 子目录可读可分享）。
- 目录分享访客：有 index.html → 入口；无 → 清单；子目录 index；`../` 越界 / 点文件 / .trash
  被拒；`allow_download=false` 时下载被拒。
- 单文件 `/site/`：团队授权只覆盖文件、不覆盖父目录 → 不开 site；跨成员的冲突分享
  （A 的 site 不能绕过 B 的加密分享）。
- `list_shares` 的 scope / space / rel_path 过滤不串记录；`_serialize` 新字段。
- 迁移契约：两份 SQL 列名 / 类型 / 默认值一致；模型与迁移一致。

前端（`tests/frontend/workspace_action_entries.mjs` 等）：

- 团队文件 / 目录 `my_permission=read|write` → share 可点；`my_permission=null` → 置灰。
- 个人目录出现「分享目录」；个人文件保持原行为；公共 / 回收站 / 系统目录不可分享。
- 「已分享」索引 key 带 scope：团队 `docs/a.html` 与个人 `docs/a.html` 不互相串。
- `ShareFileDialog` / `WorkspaceManage` / drawer / canvas 不再有团队空间一律禁分享的硬判断。

## 7. 兼容与上线

- 迁移：MySQL `V244`、PG `V142`（新增三列 + 索引），历史行自然落到
  `personal / file`，语义与改造前一致；**不回填**。
- 旧前端 + 新后端：`_serialize` 新增字段可忽略；列表过滤不带 scope 时按旧行为。
- 新前端 + 未迁移库：与现有做法一致（启动/查询会报缺列，按仓库已有缺列提示指向本次迁移）。
- 无需 `./dev.sh`、无需部署操作由 Agent 执行（按项目约定由用户在控制台执行）。
- 验收：只读成员可给团队文件 / 目录建链接；撤权后链接失效；团队 HTML 目录通过相对引用
  加载 js/css 正常；无 index.html 的目录显示文件清单。
