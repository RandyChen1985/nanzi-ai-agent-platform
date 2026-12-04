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
- ~~AI 写入团队空间~~（**已开放**，见 §14：AI 可在自己**有写权限**的前缀内 Write/Edit；
  不开放的是沙箱 Bash 写团队目录——`data/team` 未挂载进容器，这是刻意的隔离）。

- **知识库导入团队文件**：`knowledge_admin_tools` 走同一个 `resolve_document_input_path`，
  但未传 `allow_team`，因此团队文件仍不能直接导入知识库（另一个产品决策）。
- 空间配额、审计报表、跨空间移动、审批流。
- 用户自建目录即自动成为子空间（空间只有一层，子目录没有独立身份）。

**草案之外、本期一并做了的两项**（属于把流程补完整，不是范围蔓延，此处登记以免「非目标」清单失真）：

- `DELETE /fs/team-spaces/{id}` 软删除（`status=0` + 目录移入 `data/team/.deleted/` + 释放 slug）；
- `GET /fs/team-spaces/{id}/grant-candidates`（授权对象候选：用户搜索 / 部门树 / 角色）。
  用户候选**要求 q ≥ 2 字符且只做前缀匹配**——任何登录用户都能建空间并调它，
  不做下限就等于开放全公司通讯录枚举。

## 4. 已确认的关键决策

| 决策 | 结论 | 理由 |
| --- | --- | --- |
| 授权粒度 | **目录级 + 向下继承** | 一次授权覆盖整棵子树；深层可覆盖，兼顾省事与精确 |
| 治理模型 | **空间所有者建空间并授权，平台管理员兜底** | 与知识库「`element:knowledge:edit` + 管理员或归属人」一致，部门不必逐次提工单 |
| AI 范围 | **宿主文件工具按目录授权读写**（沙箱 Bash 不挂载团队目录） | AI 写文件走 `Write`/`Edit`/`write_file`，不依赖沙箱挂载，回归面小；Bash 挂载需要把权限集合编进容器签名，撤权后旧容器仍能写，收益不足（见 §14.4） |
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
| `rel_path` | VARCHAR(512) | 相对空间根，`''` = 整个空间（**512 而非 1024**：唯一键把整列编进索引，utf8mb4 下 1024×4=4096 字节会撞 InnoDB 3072 上限，建表直接 Error 1071） |
| `target_type` | VARCHAR(16) | `user` / `dept` / `role` |
| `target_id` | BIGINT | 用户 id / 部门 id / 角色 id |
| `include_children` | TINYINT(1) | 仅 `dept`：是否含下级部门（按 `ai_agent_departments.path` 前缀匹配） |
| `permission` | VARCHAR(16) | `read` / `write` |
| `created_by` | BIGINT | 授权人，审计用 |
| `created_at` / `updated_at` | DATETIME | |

唯一键：`(space_id, rel_path, target_type, target_id)` —— 同一目录同一对象只有一条，改权限走 UPDATE。
索引：`idx_fs_share_grants_space(space_id)`、`idx_fs_share_grants_target(target_type, target_id)`（与表名同前缀，避免与 `ai_agent_*` 系索引混淆）。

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

缓存：Redis `fs:acl:{version}:{user_id}`，TTL 60s；**授权增删改时主动 `DEL` + `INCR` 全局版本号**，不靠过期。

版本号（`fs:acl:gen`）是必需的：一次授权可能命中整个部门 / 角色，那些人的 user_id
要在保存时递归部门树、扫角色关系才能算出来（一次保存变 N+1）。`INCR` 让**所有**用户的
key 一起换代，撤权/停用对部门成员、角色成员、以及多实例部署下的其他实例都做到
「下一次请求即收敛」，而不是等 60s。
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
| 分享 | 拒绝创建链接，提示「团队空间暂不支持链接分享，可先复制到我的目录」——后端 `create_share` 专门判团队路径给出该文案，前端分享菜单置灰并给同义 hint |
| AI 写入 | **按目录写权限放行**（§14）：`is_runtime_path_writable` 走 `_team_permission == 'write'`（含「深层 read 收窄根 write」），`write_file` 同口径；只读 / 未授权目录一律拒。沙箱 Bash 仍未挂载 `data/team`，容器内写不了团队文件 |
| 递归读取 | 一切**递归**入口（`batch-download`、AI `search_text`、原生 Glob/Grep 回退）必须用严格口径 `is_runtime_path_allowed`（只认「该路径本身被授权」），**不得**复用 `is_team_path_allowed` 的「可进入」语义——后者会为授权前缀的祖先目录放行，等于把未授权兄弟目录/整个 `data/team` 交出去 |
| 团队回收站 | `<space>/.trash` 在**判定层**就只放行 owner/admin（`_team_permission` 对它返回 `None`、`is_team_path_allowed` 直接拒），不能只靠「列表里不追加」。成员手拼路径必须 403 |
| 空间根父级 | `<data>/team/<slug>` 视为一级根：`resolve_parent_path` 返回 `None`，避免「上一级」落到表达不成 ref 的 `<data>/team` 而把绝对路径写回地址栏 |
| 软删除释放 slug | 删除时 slug 改写为 `<slug>~d<epoch>`（对外响应仍报原始 slug），否则同名空间永远建不回来 |
| 移动 | 空间内移动走 `write`；跨空间 / 移出空间一律 403（与公共目录"禁止移动"同口径，避免绕过授权） |
| AI | `is_runtime_path_allowed` 放行有授权的团队路径（读/进入）；`is_runtime_path_writable` 按 `_team_permission == 'write'` 放行。提示词与 `team_directories` 按空间标 `read_write` / `writable_prefixes`（见 §14） |
| 管理员视图 | `scope=admin_all` 下可浏览全部空间，与浏览全部 `data` 一致 |
| 权限变更延迟 | 主动失效快照，实时生效；多实例部署下其余实例最迟 60s |

## 8. 接口草案

| 方法 | 路径 | 说明 | 权限 |
| --- | --- | --- | --- |
| GET | `/fs/team-spaces` | 我能看到的空间（含我的 read/write 标记、成员数、用量） | 登录用户 |
| POST | `/fs/team-spaces` | 建空间（建目录 + 写记录），owner = 当前用户 | 登录用户 |
| PATCH | `/fs/team-spaces/{id}` | 改名 / 停用 / **指派所有者**（`owner_user_id`，仅平台管理员；0=置无主） | owner / admin |
| GET | `/fs/team-spaces/{id}/grants?rel_path=` | 某目录上的直接授权 | owner / admin |
| PUT | `/fs/team-spaces/{id}/grants` | 增删改授权（整体提交该目录的授权集合） | owner / admin |
| GET | `/fs/team-spaces/{id}/effective?rel_path=` | 某路径的有效权限及**继承来源链**（UI 用来解释"为什么我能编辑"） | owner / admin |
| GET | `/fs/list?path=/…/data/team/<slug>/…` | 复用现有列表接口 | 走 `fs_access` |

`/fs/list` 增加返回字段 `team_space_id` / `my_permission`（`read`/`write`/`none`），
前端据此渲染行徽标与可用菜单，不再靠 `readonly` 布尔值反推。

**实际落地口径**（与上文草案的差异都已固化在实现里）：

| 字段 | 实际取值 | 说明 |
| --- | --- | --- |
| `FileItem.my_permission` | `read` / `write` / `null` | 只用 `team_path_permission()`（该路径本身被授权覆盖）；**祖先目录（可进入但读不到内容）一律 `null`**，不标成 `read` |
| `FileItem.team_space_id` | space_id / `null` | 非团队路径为 `null`；前端据此渲染空间徽标与「团队不支持链接分享」的专门文案 |
| `FileListResponse.team_space_id` | space_id / `null` | 当前目录所属空间 |
| `SpaceItem.can_manage` | bool | `is_owner or is_fs_admin`，前端据此渲染授权/改名/删除入口 |
| `SpaceItem.member_count` | int | owner + 被 user/dept/role 授权命中的去重用户数（批量算，不做 N+1） |
| `SpaceItem.usage_bytes` / `file_count` | int | 空间磁盘用量（跳过点开头目录，不含回收站） |

前端**不再自己判角色**：管理入口看 `can_manage`，内容权限看 `my_permission`，两者不互相推导。

## 9. 前端入口（已定：方案 B · 左栏目录树）

- **结论**：胶囊行保留 `我的目录 / 公共资源 / 团队空间` 三个一级入口，左栏加一棵可折叠目录树：
  `我的（我的目录 / 我的文档 / 上传目录 / 回收站）` → `公共资源（branding / docs / skills，只读）`
  → `团队空间（每个空间一层，空间内子目录按需展开，行末带我的权限徽标）`。
- **理由**：团队空间是「多个空间 × 每个空间多层目录」的两层结构，扁平胶囊放不下第 4 个空间以后，
  也表达不出"哪一层目录被授权"。左栏树与知识库页的组织方式一致，权限徽标能贴着目录常驻。
- **被否的方案 A**（胶囊加长到 6 个）：改动最小，但 1366 笔记本 + 浏览器缩放就换行，移动端要横向
  滚动才点得到最后一个；且胶囊无法承载空间内层级。
- **实现约束**：树抽成独立组件 `frontend/src/components/workspace/TeamSpaceTree.vue`，不往
  `WorkspaceManage.vue` 里堆；`<768px` 复用一个 Bottom Sheet 承载同一棵树（不新造第三套导航）。
- **落地口径**：
  - 树的「空间内子目录按需展开」由页面注入 `loadSpaceChildren`（走 `ref=team/<id>`），
    首次展开才请求；子目录行带 `my_permission` 徽标，祖先目录不显示徽标；
  - 主列表同样渲染 `my_permission` 徽标（`team_space_id` 非空才算团队行），
    否则只读成员只能靠「菜单里没有重命名」反推被降权；
  - `my_permission` 为 `null` 的中性态文案是「按目录」而不是「未知」——`null` 是
    「空间根未直接授权、只有子目录被授权」的**刻意取值**，说成「未知」会让人以为权限系统坏了；
  - 聊天抽屉**会**看到团队根（`get_allowed_fs_roots` 追加），这是 §7「虚拟根追加团队可读根」
    的必然结果；抽屉一期只做只读浏览，不做授权管理。

## 10. 迁移

- `db-prod/V226-create-fs-share-spaces.sql`（MySQL）
- `db-prod-pg/V126-create-fs-share-spaces.sql`（PostgreSQL）

两套列名 / 索引名保持一致；不建外键（与 `ai_agent_departments`、`ai_agent_user_role_relations` 一致），
删用户 / 删部门时在应用层显式清理 `ai_fs_share_grants`。

## 11. 测试计划

| 层 | 文件（实际落地） | 用例 |
| --- | --- | --- |
| 单元 | `tests/utils/test_fs_access_team.py` | 快照为空时团队路径 403；`read` 前缀放行读、拒绝写；`write` 前缀读写皆通；`财务` 不命中 `财务部`；管理员恒通；祖先目录可进入但无内容权限 |
| 解析 | `tests/services/test_fs_share_policy.py`、`tests/services/test_fs_share_access.py` | 部门含下级 / 不含下级；人+部门+角色三路命中取最宽；深层覆盖浅层；空 `rel_path` 覆盖全空间 |
| 接口 | `tests/api/v1/test_fs_team_{spaces,grants,listing,permissions,trash,candidates}.py`、`tests/api/v1/test_fs_ref_api.py` | 建空间 → 授权 → 列表可见性；未授权用户 403；越权改他人空间授权 403；回收站仅 owner 可见（含成员直连 `.trash` 403）；`scope=public` 仍不含 team；`scope=team` 搜索；空间根打包不含未授权兄弟；祖先目录徽标为 null；软删除释放 slug；成员数/用量；本地 ref 语法与越权 |
| AI | `tests/ai/runtime/test_workspace_team_acl.py`、`tests/ai/tools/test_team_space_acl_tools.py`、`tests/ai/test_team_space_catalog.py` | Glob/Grep 团队根拒绝；严格读口径；`write_file` 拒团队；`list_accessible_directories` 返回被授权空间、隐藏未授权空间 |
| 契约 | `tests/frontend/test_team_space_{contract,grant,tree,menu,wiring}_contract.py` | 视图读 `my_permission`；管理入口按 `can_manage`；只读成员不渲染上传/新建/删除；团队回收站被回收站语义识别；地址栏只写合法 ref |

> 早期草案写的 `tests/utils/test_fs_access.py` 与 `tests/services/test_fs_acl_resolver.py` 并不存在：
> 单元用例落在 `test_fs_access_team.py`（不往既有纯函数测试里塞团队分支），解析用例落在
> `test_fs_share_policy.py`（纯函数）+ `test_fs_share_access.py`（快照）。覆盖没有丢，只是文件名不同。

## 12. 风险

1. **`fs_access` 侵入性**：三个分支叠加后函数变长，须保持"快照只读、无 DB"这条线，否则测试与性能一起坏。
2. **快照与真实授权短时不一致**：多实例部署下最迟 60s；授权变更是极低频操作，可接受。
3. **`WorkspaceManage.vue` 已 3806 行且已定用方案 B（左栏树）**：树本体、空间卡片、权限徽标全部放
   `components/workspace/TeamSpaceTree.vue`，页面只保留状态与数据接线；否则这个文件会突破 4500 行。
4. **回收站可见性收窄**可能让 `write` 成员「删了拿不回来」：删除确认文案已改为「会被移到团队回收站，只有空间所有者或管理员能还原」，不再对团队条目承诺「可以再还原回来」。
5. **悬挂授权（已处置）**：删用户 / 删部门 / 删角色都会调 `fs_share_access.detach_*_from_fs_shares()`
   显式清理，处置口径与技能发布谱系一致——**有审计价值的只解绑**（`created_by` 置 NULL，
   授权本身保留），**作为授权对象的行物理删**（id 复用会让旧授权复活）。
   所有者被删时空间置为无主（`owner_user_id=0`）并**保持启用**，管理员用
   `PATCH /fs/team-spaces/{id}` 的 `owner_user_id` 指派新负责人。
   存量数据用 `scripts/repair_fs_share_data.py`（默认 dry-run）体检与修复。
6. **部门 `path` 脏数据（已加固 + 可体检）**：判定层不再依赖「路径一定带尾斜杠」——
   `fs_share_policy.dept_path_covers()` 两侧都走 `normalize_dept_path()`，因此
   `/1/7` 与 `/1/7/` 等价、`/1/7` **不会**命中 `/1/70/`、列默认值 `/` 一律不匹配
   （脏数据不会造成越权，宁可少授权也不误授权）。
   但**两个部门共用同一 path** 属于数据本身矛盾，判定层无法区分谁是谁（只看 path），
   只能靠数据修复：快照构建时会对重复路径打 WARNING（每条路径每次进程只报一次），
   `scripts/repair_fs_share_data.py` 会把「格式问题（可自动修）」与
   「结构冲突（需人工决策）」分开报告。开发库已发现一例真实冲突（部门 6184 财务部
   是根部门却写成 `/1/7/`，与人事部相同），修复方案需业务确认。

## 13. 资源化地址（`ref`）：把服务器绝对路径赶出 URL

### 13.1 问题

工作空间页把当前目录写进地址栏（`/dashboard/workspace?path=/Users/xxx/workspace/.../data/agent_workspaces/admin__1/uploads`）。
`path` 本身**不构成越权**（服务端逐请求按 `fs_acl` 重算，手改参数只会 403，已有
`test_hand_edited_path_to_ungranted_space_is_403` 钉住），但它把两类内部信息暴露到了
浏览器历史、截图、日志、分享截图里：

1. 部署目录结构与主机用户名（`/Users/chenxiaolong/...`）；
2. 团队空间的磁盘目录名（slug），有业务含义时等于泄露空间存在性。

### 13.2 方案：引入 `ref`，与 `path` 并存但前端不再用 `path` 寻址

`ref` 是**服务端资源标识**，语法（URL 编码后放进 query/body）：

| ref | 解析成 |
| --- | --- |
| `mine` | 本人私有工作区根 |
| `mine/<a>/<b>` | 本人私有工作区下的相对路径 |
| `pub` | 公共根汇总（品牌 / 文档 / 技能） |
| `pub/<root>/<a>` | 某个公共根下的相对路径（`root` 取根的 basename） |
| `team/<space_id>` | 团队空间根（**用 space_id，不用 slug**） |
| `team/<space_id>/<rel>` | 空间内相对路径 |
| `root` | `data` 根（仅管理员） |
| `user/<user_key>` | 他人工作区根（仅管理员）；`user/<user_key>/<a>` |

解析规则：

1. `resolve_ref()` 把 ref 还原成绝对路径，**再走既有的 `assert_path_allowed`**——
   ref 只是寻址方式，不是授权凭据；两层都不通过就 403。
2. `team/<x>` 的 `x` 允许是 `space_id` 或 slug：先用用户快照里的 id 匹配，未命中再按
   slug 查 `ai_fs_share_spaces`（只认启用中的空间），两者都拿不到 → 404。
3. `pub/<root>` 的 `root` 必须命中 `get_public_access_roots()` 的 basename；技能根可能
   在 `SKILLS_DIR`（data 之外），因此不能靠拼 `<data>/<root>`，必须查表。
4. `ref` 里出现 `..`、绝对路径、未知前缀 → 400，不做任何"猜测式"归一化。

### 13.3 返回侧：让前端能"只拿 ref 就能继续走"

- `FileItem` 增加 `ref`（该条目的资源标识；无法表达时为空，前端回退 `path`）。
- `FileListResponse` 增加 `current_ref` / `parent_ref`。
- `build_ref(path, user_info)` 用**快照**反推：私有根 → `mine/...`；团队路径 →
  `team/<space_id>/...`；公共根 → `pub/<root>/...`。管理员浏览他人工作区时用
  `user/<user_key>/...`；拿不到映射时返回空，前端按 `path` 处理（仅管理员场景）。

### 13.4 兼容与迁移

- 后端**同时接受** `path` 与 `ref`（`ref` 优先）。`path` 保留给聊天抽屉、文件选择器、
  保存对话框等内部调用，它们不在地址栏里，不存在泄露。
- 工作空间页（地址栏持有者）全部改走 `ref`：地址栏写 `?ref=team%2F<space_id>%2F...`。
  只有"无法表达成 ref"的位置（管理员浏览任意 `data` 子目录）才回退 `?path=`。
- 迁移完成后的弃用路径：等聊天抽屉也切完，再删 `path` 入参（单独一次提交，不在本期）。

### 13.5 不变量

1. **ref 不是权限**：解析出来的绝对路径必须再过一次 `assert_path_allowed`，
   任何 ref 组合都不能绕过 `fs_acl`。
2. **ref 不泄露主机信息**：正常路径下地址栏不含 `/Users/...`、`/app/...`、slug。
3. **ref 稳定**：`space_id` 不随改名变化；私有工作区 ref 以 `mine` 表达，用户改名也不受影响。

## 14. AI 写入团队空间（宿主文件工具）+ 覆盖写历史

### 14.1 为什么开放

一期把「AI 写团队空间」列为非目标，是为了避开挂载与鉴权的回归面。但实际使用里
「让 Agent 把结果写回团队共享目录」是高频诉求，而 AI 写文件走的是**宿主文件工具**
（`Write` / `Edit` / `write_file`），不依赖沙箱挂载——所以这一层的风险面比想象中小。

### 14.2 判定口径

| 入口 | 判定 |
| --- | --- |
| 原生 `Write` / `Edit` | `is_runtime_path_writable()` → 团队路径走 `_team_permission(path) == "write"` |
| 平台 `write_file` 工具 | 同口径（`validate_safe_path` 只判可见性，写入口必须自己再判 write） |

两条不变量：

1. **可见 ≠ 可写**：`is_team_path_allowed()` 是「可进入」语义，读授权也会放行，因此**绝不**
   能拿它当写门槛。
2. **写权限按前缀**：根上 write + 深层 read 是合法配置（「归档后只许看」），所以判定必须走
   `_team_permission`（最深前缀说了算），不能只看「有没有任何 write 前缀」。

### 14.3 覆盖写历史（`.versions`）

团队回收站只兜住**删除**——删除的条目能还原。但**覆盖写没有历史**：整篇覆盖后旧内容
永久消失，回收站里也没有。团队资料影响的是整个团队（别人可能已引用），所以补这一层：

- 位置：`<data>/team/<slug>/.versions/<相对路径>.<YYYYmmdd-HHMMSS>`
- 触发：覆盖**已存在**的团队文件前自动复制一份；新建文件不产生历史
- 保留：同一文件最多 20 份，超出删最旧（按时间戳字典序）
- 同秒重复写：自动加 `-1`/`-2` 序号，绝不覆盖已有历史
- 权限：跟随空间权限（能写这个文件的人就能看它的历史，不用另造一套模型）
- 不可见：点开头目录，`/fs/list`、搜索、批量下载、用量统计都天然跳过
- **不可写、不可删**：`is_runtime_path_writable` 与 `_is_protected_root_entry` 双重拦，
  避免模型「清理目录」时把回滚能力一起删掉
- **fail-closed**：备份失败就**放弃本次写入**。宁可让一次写入失败，也不要留下无法回滚的覆盖。

### 14.4 刻意不做

- **沙箱 Bash 写团队目录**：要把 `data/team` 挂进容器，就必须把「有权限空间集合 + 各自
  读写档位」编进容器挂载签名，否则**撤权后容器还活着就还能写**（新的撤权漏洞）。而团队
  授权变更远比技能变更频繁，代价是每次授权调整都触发相关用户容器重建。收益（在团队目录
  里跑脚本）不足以抵消，留作后续按需评估。
- **历史查看/回滚 UI**：副本已落盘，但界面上没有历史列表与「回滚到某版」。

## 15. Office 工具（Word / Excel）读写团队空间

### 15.1 之前为什么不能

`word_document_*` / `excel_document_*` 共用一个路径校验层 `document_paths.py`，两处把死：

| 方向 | 原来的行为 |
| --- | --- |
| 读 | `resolve_document_input_path()` 的白名单只认「会话附件 / `uploads/` / 本人工作区 / 本人 `docs/` / 会话目录」，`data/team/<slug>/` 不在其中 → `文件不在当前会话允许访问的目录中` |
| 写 | `resolve_document_output_path(filename)` 把输出目录硬编码成 `resolve_user_docs_dir()`，且 `sanitize_output_filename()` 用 `os.path.basename`，参数层面只接受文件名——连「指定团队目录」都表达不出来 |

实测（`tests/ai/tools/test_office_team_access.py` 的注释保留了这段历史）：读团队目录的
`.xlsx` / `.docx` 一律被拒，写 `reports/预算.xlsx` 实际落到 `docs/预算.xlsx`。

### 15.2 现在的口径

| 入口 | 团队空间 |
| --- | --- |
| `word_document_read` / `excel_document_read` | ✅ 按目录授权（`read` 或 `write` 都能读） |
| `word_document_write` / `excel_document_write`（新增 `output_dir`） | ✅ 需要该目录 **`write`**；覆盖前自动备份到 `.versions` |
| 邮件附件（`resolve_email_attachments`） | ❌ **刻意保持拒绝** |
| 知识库导入（`knowledge_admin_tools`） | ❌ 未开放 |

关键实现点：

1. **`allow_team` 默认 False**，只有 word/excel 的读入口显式打开。共用层保持最小权限——
   避免「顺手放开团队空间」把 `send_email` 也变成团队文件外发通道。
2. **判定用 `team_path_permission()`（严格口径）**，不用 `is_team_path_allowed()`
   （后者是「可进入」语义，祖先目录放行，拿它判等于把整个空间开给只被授权某个子目录的人）。
3. **`target_dir` 只接受团队空间内的目录**，其它位置一律拒绝：个人文件的出口只有 `docs/`，
   否则「AI 能写哪里」这个边界就交给了模型。
4. **写团队目录不登记 artifact**：artifact 的语义是「本会话产物 + 下载链接」，团队文件是
   持久共享资产（同事也要能访问）。`register_artifact` 本身也有「必须在用户工作区内」的校验，
   语义与实现都指向「不该登记」。返回值改为 `saved_to_team_space.path` + 说明。
5. **`current_user_info` 是 ContextVar，取值必须 `.get()`**。写成 `current_user_info()` 会抛
   `TypeError`，被 `except` 吞掉后永远返回 `None`——表现为「团队目录明明授权了却一直报没有
   权限」，而且不报错。这一条踩过，注释里留了记录。

## 16. 历史版本的查看与回滚

### 16.1 为什么必须有

§14.3 让覆盖写前自动把旧内容留在 `<space>/.versions/`。但**没有读取入口等于没做**——
用户看不见历史、也没法退回去，出事时仍然只能让运维进机器捞文件。所以这一节把
「改过几次 / 每次长什么样 / 能不能退回去」暴露到界面上。

### 16.2 接口

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/fs/versions?path=` | 读 | 列出该文件的历史（新 → 旧），最多 20 份 |
| GET | `/fs/versions/preview?path=&version_id=` | 读 | 某版本内容；文本返回 `kind=text`，二进制返回 base64 `kind=binary` |
| POST | `/fs/versions/restore` | **写** | 回滚到某版本 |

三条口径：

1. **`version_id` 只能取列举结果里出现过的名字**。版本文件名带时间戳，若允许用户输入拼路径，
   `../` 就能读到空间内任意文件。`_resolve_version_file()` 先做字符合法性检查，再与
   列举结果逐项比对。
2. **回滚前把当前内容再备份一份**。回滚本身是一次覆盖写；不备份的话，用户点错一次就再也
   回不到回滚前的状态——那等于用「回滚」制造出新的不可回滚损失。返回体里的
   `backup_of_previous` 就是这份新历史，界面据此承诺「还能退回来」。
3. **非团队路径一律 400**（「只有团队空间内的文件才有历史版本」）。私有工作区没有版本机制，
   返回空列表会让前端以为「没历史」是 bug。

### 16.3 界面

- 入口：团队空间文件的 ⋯ 菜单 / 右键 →「历史版本」（**只在团队文件出现**：目录没有版本，
  私有工作区没有这套机制，不该给一个点了必失败的入口）；
- 抽屉：按新 → 旧列出时间戳与大小，最近一次覆盖前的那份带标记；
- 预览：点开才请求（一个文件最多 20 个版本，全部预拉既慢又浪费），二进制版本不塞进
  `<pre>`（乱码没有意义），直接说明「回滚后再打开查看」；
- 回滚：走页面内确认框（不用原生 `confirm`，内嵌 WebView 里可能被拦截），文案明确
  「当前内容会自动备份一份，所以还能再退回来」；
- 只读成员能看历史但看不到回滚按钮（后端仍会再拦一次，前端隐藏只是不让用户点了才被拒）。

### 16.4 已知边界

- **没有「删除某个历史版本」**：清理靠保留上限（同文件 20 份）自动回收；
- **没有 diff**：只给内容预览与回滚，不做逐行对比（团队文件的常见诉求是「退回去」而非「比差异」）。

## 17. 工作空间移动端导航（方案 A）

### 17.1 改造前的问题

移动端（<768px）顶栏是**六颗横排胶囊**：我的目录 / 我的文档 / 上传目录 / 回收站 /
公共资源 / 团队空间。四个实际后果：

| # | 问题 | 根因 |
| --- | --- | --- |
| 1 | 六颗必然横向滚动，且滚动条被 `no-scrollbar` 隐藏 | 375px 装不下，用户不知道后面还有「回收站 / 公共资源」 |
| 2 | **多空间时第 2、3 个进不去** | 胶囊只有一颗：`find(active) ?? teamSpaces[0]` |
| 3 | 切空间要 4 步 | 只能走「+操作 → 目录树 → 展开团队组 → 选空间」；而且「目录树」是**导航**，却排在「新建文件夹 / 刷新」后面 |
| 4 | 权限徽标在触屏上不存在 | 桌面靠 `title` 悬停，移动端没有悬停 |
| 5 | 提示文案与事实不符 | 角标 title 写「可在左栏切换」，而移动端**没有左栏** |

### 17.2 现在的形态

- **顶栏两个下拉入口**：「我的 ▾」「团队 ▾（N）」，替代六颗胶囊，不再横向滚动；
- **「我的」面板**：我的目录 / 我的文档 / 上传目录 / 公共资源 / 回收站，末尾保留
  **完整目录树**（一次跳任意层级的能力不能因为胶囊改面板就丢掉）；
- **「团队」面板**：列出**全部**空间，每行带**权限徽标 + 成员数 + 用量**，当前空间高亮；
- **面包屑首段 = 空间名，可点**：直接弹空间面板，省掉「回根目录再进另一个空间」；
- **「目录树」移出「+操作」面板**：导航归导航面板，动作归动作面板；
- 移动端不再出现「可在左栏切换」（桌面端保留，因为桌面**确实有左栏**）。

切空间：4 步 → **2 步**（点「团队 ▾」→ 点空间）。

### 17.3 两处刻意的判断

1. **权限徽标分三档而不是两档**：`owner` / `my_permission=write` → 可编辑；
   `read` → 只读；**空间根没有直接授权但子目录有** → 「按目录」。第三档不能省：
   把它标成「只读」会让用户以为整个空间都不能写，而实际上他在某个子目录里是可以的。
2. **`mobileNavGroup` 先看 `currentRef` 再回退路径**：管理员从 `admin_all` 视角直接
   导航到团队目录时没有 ref，只看 ref 会让顶栏高亮成「我的」，与实际位置矛盾。

## 18. 个人工作区 → 团队空间（复制）

### 18.1 为什么单独开一条通道

团队 ↔ 个人的另外两个方向早就有了：`copy-to-workspace`（团队/公共 → 本人工作区）、
`copy-and-share`（公共 → 个人后分享）。**唯独「个人 → 团队」缺失**，用户只能
「下载再上传」。

不能直接改 `copy-to-workspace` 来兼顾：它只处理单文件、目标硬编码为私有根，
把它改成双向会让「目标到底能不能写」的判定变得含糊。所以新增
`POST /fs/copy-to-team-space`。

### 18.2 三条刻意的不变

1. **只复制不移动**。跨权限边界的移动会让源文件从用户个人目录消失，而个人目录是
   他自己的"保险箱"，不该被一次「共享出去」的动作清空。
2. **源只接受本人工作区**。允许从公共目录或别人的目录往团队空间灌文件，等于绕开
   「公共 = 只读」这个不变量。
3. **目标必须有写权限**，判定走 `team_path_permission`（严格口径）。用
   `is_team_path_allowed`（「可进入」语义、祖先放行）当写门槛，会让只被授权了
   某个子目录的成员把文件灌到空间根。

### 18.3 冲突与限额

| 情形 | 行为 |
| --- | --- |
| 文件重名 | 按上传规则追加短后缀（`周报 (1).md`），**不静默覆盖** |
| 目录重名 | **409 拒绝**（静默合并会让「复制」变成不可预期的覆盖） |
| 单文件 / 整目录超上限 | 413；目录中断时**清掉半个目标目录**（否则用户以为成功了） |
| 源在回收站 / 目标是 `.trash` 或 `.versions` | 403 |
| 递归遇到点开头目录 | 跳过（`.trash`、会话内部目录不该被带进团队空间） |

### 18.4 `can_write` 与 `my_permission` 是两个口径

新增 `SpaceItem.can_write` = 「空间内**存在任意**可写位置」（owner / 管理员 / 任一
write 前缀）。这与 `my_permission`（**空间根**的权限）不是一回事：

- 根只读、某个子目录可写是常见配置；
- 用 `my_permission` 过滤「能往哪个空间写文件」，会把这类空间误判成不可写，
  用户就永远无法把文件复制进去。

界面上的空间徽标仍按**根权限**分三档（可编辑 / 只读 / 按目录）——那是"进这个空间
能干什么"的诚实话术；而复制目标的过滤用 `can_write`。

### 18.5 界面

- 入口：个人工作区的文件与目录的 ⋯ 菜单「复制到团队空间」（团队条目上没有，
  它的反方向是「复制到我的目录」）；
- **只有一个可写空间时跳过选择**，直接进目录选择器——多一次无意义的选择只拖慢动作；
- 目录选择器用 `restrictRootPath` 锁在所选空间内（跨空间复制不在本能力范围，
  与其选完被拒不如先收窄）。
