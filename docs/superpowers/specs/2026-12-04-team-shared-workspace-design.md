# 团队共享空间（目录级授权 + 向下继承）设计

日期：2026-12-04
状态：设计已确认（入口形态选方案 B：左栏目录树），待写实施计划。原型见 `prototypes/2026-12-04-team-shared-workspace.html`

## 1. 背景

工作空间的权限模型目前只有三档，且全部由**路径前缀**推导，没有 ACL 表：

| 根 | 可读 | 可写 |
| --- | --- | --- |
| 本人私有工作区 `data/agent_workspaces/<user_key>` | ✅ | ✅ |
| 公共根 `data/{branding,skills,docs}` + `SKILLS_DIR` | ✅ | 仅管理员 |
| 其余 `data/**`（他人工作区等） | 仅管理员 | 仅管理员 |

判定集中在 `app/utils/fs_access.py`：`is_path_allowed()` / `is_path_writable()` 是**同步纯函数**，
只读 `user_info.role` 与路径前缀。`/fs/list` 对每个 entry 都要调用它们（`fs.py` 的
`_list_directory_entries`），因此任何"逐条查库"的授权方案都会拖垮列表接口。

`PUBLIC_DATA_SUBDIRS` 是硬编码三元组（`fs_access.py:13`），`is_public_fs_path()` 身上还挂着
四件事：列表只读标、管理员删除=永久删除、禁止移动、`scope=public` 搜索。把可写的共享目录混进
公共根会击穿"公共=只读"这个不变量。

缺的能力：**部门/团队协作时，需要一个"指定的人能读写、其他人看不见"的目录**。当前只能靠
"发给个人工作区"或"进公共资源（全员可读）"，两者都不合适。

## 2. 目标

1. 新建"团队空间"根：`data/team/<slug>/`，与公共根、私有根并列，语义独立。
2. 空间内任意目录可授权给人 / 部门 / 角色，权限二档：只读、可编辑。
3. 授权**向下继承**：授权挂在目录上，其下所有内容默认继承；更深的目录可覆盖。
4. 空间所有者（创建者）可在自己空间内管理授权；平台管理员对所有空间兜底。
5. 工作空间页新增"团队空间"入口，未授权的空间对用户完全不可见（列不出、搜不到、直接拼路径 403）。

## 3. 非目标（一期不做）

- 链接分享（团队空间内文件不支持生成分享链接，与公共目录同口径，只能"复制到我的目录"）。
- 显式 deny（同时被"部门只读"和"个人可编辑"命中时取最宽）。
- AI 写入团队空间（一期 Agent 只能读：Read / Glob / Grep；Write / Edit 仍只写私有工作区）。
- 空间配额、审计报表、跨空间移动、审批流。
- 用户自建目录即自动成为子空间（空间只有一层，子目录没有独立身份）。

## 4. 已确认的关键决策

| 决策 | 结论 | 理由 |
| --- | --- | --- |
| 授权粒度 | **目录级 + 向下继承** | 一次授权覆盖整棵子树；深层可覆盖，兼顾省事与精确 |
| 治理模型 | **空间所有者建空间并授权，平台管理员兜底** | 与知识库「`element:knowledge:edit` + 管理员或归属人」一致，部门不必逐次提工单 |
| AI 范围 | **一期只读** | 避开 `workspace.py` 鉴权链与 sandbox 挂载的回归面，二期再开写 |
| 是否复用公共根 | **不复用，新开 `data/team/`** | 保护"公共=只读"不变量；公共根的永久删除 / 禁移动 / 搜索范围四处判定不用改 |
| 授权存储 | **新表 `ai_fs_share_grants`**，不用 `ai_agent_resource_permissions` | 后者是"谁被禁用某资源"的开关表，无路径维度、无读写级别，语义不同 |
| 回收站 | **空间级独立回收站** `data/team/<slug>/.trash` | 不能落回个人回收站（`_trash_dir_for()` 现有逻辑），否则共享文件会出现在删它的人的私有区 |

## 5. 数据模型

### 5.1 `ai_fs_share_spaces`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | VARCHAR(36) PK | 空间标识 |
| `slug` | VARCHAR(64) UNIQUE | 磁盘目录名，创建时冻结，不随改名变化 |
| `name` | VARCHAR(120) | 展示名，可改 |
| `owner_user_id` | BIGINT | 所有者；无外键，与 `ai_agent_departments` 风格一致 |
| `description` | VARCHAR(255) | |
| `status` | TINYINT | 0=停用 1=启用 |
| `created_at` / `updated_at` | DATETIME | |

### 5.2 `ai_fs_share_grants`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT PK AUTO | |
| `space_id` | VARCHAR(36) | 归属空间，索引 |
| `rel_path` | VARCHAR(1024) | 相对空间根，`''` = 整个空间 |
| `target_type` | VARCHAR(16) | `user` / `dept` / `role` |
| `target_id` | BIGINT | 用户 id / 部门 id / 角色 id |
| `include_children` | TINYINT(1) | 仅 `dept`：是否含下级部门（按 `ai_agent_departments.path` 前缀匹配） |
| `permission` | VARCHAR(16) | `read` / `write` |
| `created_by` | BIGINT | 授权人，审计用 |
| `created_at` / `updated_at` | DATETIME | |

唯一键：`(space_id, rel_path, target_type, target_id)` —— 同一目录同一对象只有一条，改权限走 UPDATE。
索引：`idx_fs_grants_space(space_id)`、`idx_fs_grants_target(target_type, target_id)`。

### 5.3 位次约定

`rel_path` 一律存**规范化的 POSIX 相对路径**，不带首尾斜杠（`''`、`财务`、`财务/2026预算`），
与 `FileShare.rel_path` 同口径。授权判定用前缀匹配，必须带分隔符比较，避免 `财务` 命中 `财务部`。

## 6. 权限解析

### 6.1 快照

请求进来后（`require_api_key` 之后）算一次：`FsAclSnapshot`，写入 `user_info["fs_acl"]`：

```python
{
  "team_read":  ["财务", "财务/2026预算"],      # 可读前缀（规范化 rel 路径，'' 表示整个空间）
  "team_write": ["财务/2026预算"],
  "spaces":     {"<space_id>": {"read": [...], "write": [...]}},
}
```

缓存：Redis `fs:acl:{user_id}`，TTL 60s；**授权增删改时主动 `DEL`**，不靠过期。
失效降级：Redis 不可用时直接查库（与 `AuthService` 现有降级策略一致）。

### 6.2 匹配规则

对一个用户，取 `user_id`、所属部门集合（`ai_agent_user_departments` 全部部门，含兼任）、
`role_ids`（`ai_agent_user_role_relations`）：

- `target_type=user`：`user_id == target_id`
- `target_type=role`：`target_id ∈ role_ids`
- `target_type=dept`：`include_children=1` 时按 `path LIKE '<target_path>%'`，否则部门 id 相等

命中的 `(rel_path, permission)` 聚合成"前缀 → 权限"。两条不同层面的规则不要混：

1. **同一前缀**被多条授权命中（人 + 部门 + 角色）→ 取最宽（`write` 覆盖 `read`）。
   例：部门给只读、个人给可编辑 → 这个人可编辑。
2. **跨层级**时以**最深的命中前缀**为准，深层可以**收窄**浅层。
   例：根上给部门可编辑、`/2026预算/历史版本` 单独给只读 → 历史版本里就是只读。

第 2 条是「目录级 + 向下继承 + 深层覆盖」这个选择的必然结果：只能放大不能收窄的授权，
等于没法给"这个子目录归档后只许看"的场景用。原型第 ②③ 页的「深层授权覆盖浅层」就是这条。

注意 `''` 表示空间根，它作为前缀天然命中所有路径。

### 6.3 判定接入点

`fs_access.py` 新增两条：

- `is_team_path_allowed(path, user_info)`：路径在团队根下且在 `team_read ∪ team_write` 前缀内
- `is_team_path_writable(path, user_info)`：在 `team_write` 前缀内

`is_path_allowed()` / `is_path_writable()` 各加第三分支。三个分支的优先级：
私有根 → 公共根 → 团队空间；管理员分支维持在最前（`is_fs_admin` 恒真）。

**关键约束**：快照必须在请求内一次算完，`fs_access` 不得引入 DB 依赖，否则
`tests/utils/test_fs_access.py` 的纯函数测试全部要改，且列表接口会 N+1。

### 6.4 生效范围（一次改动全生效）

`/fs/list`、`/fs/search`、`/fs/preview`、`/fs/download`、`copy-to-workspace`、
聊天抽屉的文件选择器、AI 工具链的 `is_runtime_path_allowed` —— 全部经由 `fs_access`，
改判定层即可，不需要逐接口打补丁。

## 7. 边界

| 场景 | 结论 |
| --- | --- |
| 未授权用户 | 空间不出现在任何列表；直接拼绝对路径 → 403「无权访问其他用户的私有目录或非授权路径」 |
| 空间根默认权限 | 无（仅 owner/admin）。**不默认全员只读**，与公共资源相反 |
| 回收站 | `data/team/<slug>/.trash`；`write` 成员删除即移入，**仅 owner/admin 可见可还原**（删除后提示"已移入团队回收站，可由空间管理员还原"） |
| 虚拟根（授权根汇总） | `get_allowed_fs_roots()` 追加团队可读根，否则文件选择器 / 聊天抽屉选不到团队文件 |
| 公共资源视图 | `_list_public_root_entries()` 不动，`team` 不得出现在「公共资源」 |
| 搜索 | 新增 `scope=team`，只在当前空间的可读前缀内搜；`scope=public` 的硬校验不变 |
| 分享 | 拒绝创建链接，提示"团队空间暂不支持链接分享，可先复制到我的目录" |
| 移动 | 空间内移动走 `write`；跨空间 / 移出空间一律 403（与公共目录"禁止移动"同口径，避免绕过授权） |
| AI | `is_runtime_path_allowed` 放行有授权的团队路径；`is_runtime_path_writable` 不放行（一期）。提示词同步告知"团队空间只读" |
| 管理员视图 | `scope=admin_all` 下可浏览全部空间，与浏览全部 `data` 一致 |
| 权限变更延迟 | 主动失效快照，实时生效；多实例部署下其余实例最迟 60s |

## 8. 接口草案

| 方法 | 路径 | 说明 | 权限 |
| --- | --- | --- | --- |
| GET | `/fs/team-spaces` | 我能看到的空间（含我的 read/write 标记、成员数、用量） | 登录用户 |
| POST | `/fs/team-spaces` | 建空间（建目录 + 写记录），owner = 当前用户 | 登录用户 |
| PATCH | `/fs/team-spaces/{id}` | 改名 / 停用 | owner / admin |
| GET | `/fs/team-spaces/{id}/grants?rel_path=` | 某目录上的直接授权 | owner / admin |
| PUT | `/fs/team-spaces/{id}/grants` | 增删改授权（整体提交该目录的授权集合） | owner / admin |
| GET | `/fs/team-spaces/{id}/effective?rel_path=` | 某路径的有效权限及**继承来源链**（UI 用来解释"为什么我能编辑"） | owner / admin |
| GET | `/fs/list?path=/…/data/team/<slug>/…` | 复用现有列表接口 | 走 `fs_access` |

`/fs/list` 增加返回字段 `team_space_id` / `my_permission`（`read`/`write`/`none`），
前端据此渲染行徽标与可用菜单，不再靠 `readonly` 布尔值反推。

## 9. 前端入口（已定：方案 B · 左栏目录树）

- **结论**：胶囊行保留 `我的目录 / 公共资源 / 团队空间` 三个一级入口，左栏加一棵可折叠目录树：
  `我的（我的目录 / 我的文档 / 上传目录 / 回收站）` → `公共资源（branding / docs / skills，只读）`
  → `团队空间（每个空间一层，空间内子目录按需展开，行末带我的权限徽标）`。
- **理由**：团队空间是「多个空间 × 每个空间多层目录」的两层结构，扁平胶囊放不下第 4 个空间以后，
  也表达不出"哪一层目录被授权"。左栏树与知识库页的组织方式一致，权限徽标能贴着目录常驻。
- **被否的方案 A**（胶囊加长到 6 个）：改动最小，但 1366 笔记本 + 浏览器缩放就换行，移动端要横向
  滚动才点得到最后一个；且胶囊无法承载空间内层级。
- **实现约束**：树抽成独立组件 `frontend/src/components/workspace/TeamSpaceTree.vue`，不往
  `WorkspaceManage.vue`（3806 行）里堆；`<768px` 复用一个 Bottom Sheet 承载同一棵树（不新造第三套导航），
  聊天抽屉一期不动（继续只有私有 + 公共根）。

## 10. 迁移

- `db-prod/V226-create-fs-share-spaces.sql`（MySQL）
- `db-prod-pg/V126-create-fs-share-spaces.sql`（PostgreSQL）

两套列名 / 索引名保持一致；不建外键（与 `ai_agent_departments`、`ai_agent_user_role_relations` 一致），
删用户 / 删部门时在应用层显式清理 `ai_fs_share_grants`。

## 11. 测试计划

| 层 | 用例 |
| --- | --- |
| 单元 `tests/utils/test_fs_access.py` | 快照为空时团队路径 403；`read` 前缀放行读、拒绝写；`write` 前缀读写皆通；`财务` 不命中 `财务部`；管理员恒通 |
| 解析 `tests/services/test_fs_acl_resolver.py` | 部门含下级 / 不含下级；人+部门+角色三路命中取最宽；深层覆盖浅层；空 `rel_path` 覆盖全空间 |
| 接口 `tests/api/v1/test_fs_team_spaces.py` | 建空间 → 授权 → 列表可见性；未授权用户 403；越权改他人空间授权 403；回收站仅 owner 可见；`scope=public` 仍不含 team |
| 契约 `tests/frontend/*` | 团队空间视图读 `my_permission`；`write` 成员不渲染"授权管理"入口；只读成员不渲染上传/新建/删除 |

## 12. 风险

1. **`fs_access` 侵入性**：三个分支叠加后函数变长，须保持"快照只读、无 DB"这条线，否则测试与性能一起坏。
2. **快照与真实授权短时不一致**：多实例部署下最迟 60s；授权变更是极低频操作，可接受。
3. **`WorkspaceManage.vue` 已 3806 行且已定用方案 B（左栏树）**：树本体、空间卡片、权限徽标全部放
   `components/workspace/TeamSpaceTree.vue`，页面只保留状态与数据接线；否则这个文件会突破 4500 行。
4. **回收站可见性收窄**可能让 `write` 成员"删了拿不回来"，需在删除确认文案里写清。
