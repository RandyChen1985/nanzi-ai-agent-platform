# AI 工具 `copy_to_team_space`：把工作区目录整体推进团队空间

- 状态：已实现（后端 + 前端管理页清单 + 提示词），待 `./dev.sh` 后实机验收
- 关联规格：
  [`2026-12-04-team-shared-workspace-design.md`](./2026-12-04-team-shared-workspace-design.md) §14、
  [`2026-12-10-team-space-readonly-sandbox-mount-design.md`](./2026-12-10-team-space-readonly-sandbox-mount-design.md)
- 关联代码：`app/services/fs_team_copy_service.py`（新增）、`app/services/ai/tools/workspace_transfer_tools.py`（新增）、
  `app/utils/fs_trash.py`（新增）、`app/core/upload_limits.py`、`app/utils/fs_access.py`

## 1. 问题

「把生成好的交付物目录搬进团队空间」此前只有**人能点**的入口：工作空间页的
「复制到团队空间」菜单项 → `POST /fs/copy-to-team-space`。模型只能逐个文件
`Write`/`write_file`，几百个文件的工程目录不现实。

而模型最自然的替代做法「在沙箱里 `git clone` 到 `/workspace/.team/...`」是**错的**，
有三层失败：

1. 团队目录在容器里是**只读 bind**（P1 只读挂载规格），写一定 `EROFS`；
2. 往未挂载的新目录名写（如 `/workspace/.team/<sid>/repo`）会落进容器私有的 4MB tmpfs：
   小仓库看起来「clone 成功」，但平台 UI 看不到、容器一销毁就没了（**幽灵写入**）；
   稍大就 `No space left on device`——报错还指向磁盘，不指向权限。
3. 即使能写，bash 直写会绕过宿主写路径的副作用链（`.versions` 覆盖备份 fail-closed、
   `.trash` / `.versions` 禁写、团队保留名），那是语义错误，不只是权限问题。

## 2. 目标与非目标

目标：一个 AI 可调用、与网页入口**完全同口径**的整目录复制能力。

非目标（本期不做）：

- 团队 → 团队复制（会绕开「内容进团队」的人工确认；要搬请先下载再上传）；
- 「移动」语义（复制后删源）——删除交给既有删除工具，那一步自己会单独判权与审计；
- 在团队空间里维护活 git 仓库（见 §7 已知限制）；
- K8s 侧差异（本工具与运行时无关，两端一样可用）。

## 3. 分层：一份判权，三个入口

```
HTTP 端点  /fs/copy-to-team-space   ─┐  ref/path 解析 + 响应包装
AI 工具    copy_to_team_space       ─┤→ fs_team_copy_service.copy_entry_to_team_space()
（未来）   其它入口                  ─┘   判权 + 复制（唯一实现）
```

**为什么必须抽 service**：工具层不允许 import endpoint 模块（反向依赖 + FastAPI 依赖），
不抽就是两份判权代码，而判权一旦分裂，最典型的表现是「网页上点不动的东西，模型反而能推上去」。

涉及的下沉（都在这一轮完成，端点侧只留薄壳）：

| 下沉内容 | 新位置 | 原位置 |
| --- | --- | --- |
| 复制主体（判权 + 复制 + 上限 + 黑名单） | `app/services/fs_team_copy_service.py` | `fs.py` 端点闭包 `_copy_entry_sync` |
| 回收站判定（本人 / 他人 / 团队三类 `.trash`） | `app/utils/fs_trash.py` | `fs.py` 的 `_is_any_trash_path` 等 7 个私有函数 |
| 保留名断言（`.versions` / `.trash`） | `app/utils/fs_access.py::assert_not_reserved_team_entry_name` | `fs.py` |
| 上传上限 / 目录文件数预算 | `app/core/upload_limits.py` | `fs.py`（`DEFAULT_UPLOAD_MAX_BYTES`、`_workspace_upload_max_bytes`、`_count_files_for_limit`） |

`fs.py` 里保留了同名别名（`_is_any_trash_path` 等），把 121 处调用点的 diff 压到最小；
**新代码请直接用新模块的公共名**。

## 4. 判权口径（与下沉前逐字一致）

| 位置 | 判什么 | 说明 |
| --- | --- | --- |
| 源 | `assert_path_allowed` 放行 + 在**本人私有工作区根**内 | 允许从公共目录/他人目录灌文件 = 绕开「公共=只读」 |
| 源 | 不在回收站 | 回收站里的东西不该被一步「共享」出去 |
| 目标 | 在团队空间内 + `team_path_permission == "write"` | **不是** `is_team_path_allowed`（那是「可进入」语义） |
| 目标子落点 | 再判一次 | 防「空间根 write + 深层 read 收窄」被一次 copytree 绕过 |
| 复制过程中 | **每个子目录、每个文件**再判一次 | 同上，沿途收窄 |
| 目标 | 不是 `.versions` / `.trash`；源名不是团队保留名 | |

复制口径：只复制不移动；点开头目录/文件与软链一律跳过；同名目录 409 不合并；
同名文件追加短后缀不覆盖；中途超限/报错要删掉已建的半个目录。
默认口径不覆盖已有内容，所以**不需要**触发 `.versions` 备份。
（后续新增了显式 `overwrite=true` 开关：同名文件覆盖前会备份到 `.versions`，见
[`2026-12-26-copy-to-team-space-overwrite-design.md`](./2026-12-26-copy-to-team-space-overwrite-design.md)。）

## 5. `ask` 确认与判权的先后

工具注册为 `permission_scope="ask"`（`TOOL_PERMISSION_SCOPE_OVERRIDES`）：
模型不能悄悄把文件推进全团队可见的空间。框架天然是 **ask 先、执行时判权**，所以本期选：

- **A（已实现）**：ask 正常弹（工具粒度）→ 用户同意 → 执行时判权失败则以工具错误返回
  （`ValueError("复制到团队空间失败：<detail>")`），由模型向用户解释。

未选 **B**（在 `check_permission` 里先判权、没权限直接 DENY 不弹框）：需要在确认钩子里
取到 `current_user_info` + ACL 快照，收益只是「少点一次确认」，却把鉴权搬到了一个
尚未验证上下文的阶段。留作后续优化，前置条件是先证明确认钩子里 ContextVar 可用。

## 6. 路径翻译

模型的输入多半是沙箱逻辑路径，落盘用宿主路径。团队侧容器用 `space_id`、磁盘用 `slug`，
一条通用映射翻译不了（`/workspace/.team` 在文件工具映射里是 `container-only`）。

| 入参 | 解析 |
| --- | --- |
| `/workspace/projects/x`、`projects/x`、绝对路径 | 本人工作区根（`default_workspace_root()/user_key`） |
| `/workspace/.team/<space_id>/<rel>` | `<data>/team/<slug>/<rel>`（`space_id` 经 ACL 快照翻 `slug`） |
| `team/<space_id|slug>/<rel>` | 同上 |
| `<空间名>/<rel>` | `resolve_team_shorthand`（只在授权快照里找） |
| `/app/data/team/<slug>/<rel>` | 原样交给 service 判「是否在团队空间内」 |
| 源写团队路径 / 目标是逻辑工作区（非 `.team`） | 明确报错（不当成相对路径去猜） |
| `/workspace/skills/...` | 报错：容器私有合并视图，宿主无对应路径 |
| `/workspace/personal-skills/...` | `<工作区>/skills/...`（同一目录的 ro 挂载） |
| `/workspace/public/docs/...` | `<data>/docs/...` |
| 任意含 `..` 段 | 在翻译层直接拒绝（不把格式错误留给下游报成权限错误） |

## 7. 已知限制

1. **`.git` 会被跳过**：递归复制时点开头目录一律跳过。所以 `git clone` 出来的仓库复制进
   团队空间得到的是**工作树快照**，不是可 clone 的仓库，也无法在团队里 `git pull`。
   要维护团队仓库，得另做「平台侧团队仓库同步」（服务端 clone + 定时 pull），不在本期。
2. **默认不覆盖、不合并**：同名目录直接 409；要更新一版交付物请先改名或删旧目录。
   后续已加显式 `overwrite=true` 开关（同名文件覆盖、同名目录合并），见
   [`2026-12-26-copy-to-team-space-overwrite-design.md`](./2026-12-26-copy-to-team-space-overwrite-design.md)。
3. **上限**：单次 200MB（`WORKSPACE_UPLOAD_MAX_MB` 可调）、目录 200k 文件；
   `.exe/.bat/.cmd/.com/.msi/.php/.jsp/.asp` 会被拒（`.py/.sh` **允许**，否则技能模板搬不进去）。
4. **管理员例外**：`is_fs_admin` 不受前缀判权限制（与端点一致）。
4.1 **点开头条目一刀切**：顶层条目名以 `.` 开头一律拒绝（400）。所以 `.gitignore`、
   `.env.example`、`.github/` 这类文件无法**单独**复制进团队空间——这与递归复制的口径一致
   （整目录复制时它们本就会被跳过）。刻意不做「只拦凭据类点文件」的黑名单：那份清单永远会漏。
5. **用量缓存不需要失效**：`/fs/usage` 的缓存键是**本人私有工作区根**，而复制到团队
   改变的是团队目录占用——`_invalidate_usage_cache(团队路径)` 必然 miss，是 no-op。
   端点里保留那一行只为与下沉前逐行一致（标注了「防御性」），**不要**为它再引入反向依赖
   （早期实现曾加过一套「service 回调端点注册的失效器」，经核查纯属 no-op，已删除）。
   真要统计团队空间占用，应另做一条按空间聚合的用量口径。

## 8. 测试

| 文件 | 覆盖 |
| --- | --- |
| `tests/ai/tools/test_copy_to_team_space_tool.py`（新增 14 条） | 注册为 `ask`；路径翻译（`.team` / `team/<space_id|slug>` / 宿主绝对路径 / 相对）；`/workspace` 不能当目标；旧写法 `/workspace/team` 必须报错；整目录复制（内容齐全 / 跳过 `.git` / 源保留）；只读目标拒绝；同名目录拒绝；无身份 fail-closed；**行为级**：深层 `read` 收窄在**子路径**处 403 且清理半成品、顶层 `.git`/`.env` 拒绝、`.trash` 源与 `.versions` 目标拒绝、容器挂载点（`.team`/`skills`/`public`/`personal-skills` 根）拒绝且相对写法同口径、`personal-skills` 子路径与 `public/docs` 正确翻译、`..` 拒绝 |
| `tests/api/v1/test_copy_to_team_space_endpoint.py`（新增 2 条） | 端点级链路：`run_in_threadpool(service, **kwargs)` 传参、整目录落地、源保留、目标不在团队空间时 400 |
| `tests/api/v1/test_copy_to_team_space.py`（改 8 处断言指向 service） | 原有源码级不变量（严格写口径、不移动源、409、回收站/`.versions` 两侧排除、软链跳过、半成品清理） |
| `tests/api/v1/test_fs_browser.py`、`test_fs_team_reserved_names.py`、`test_fs_security_unit.py` | 补丁点跟随下沉（`upload_limits._count_files_cache`、`fs_access.is_team_fs_path`、`fs_trash.get_data_base_dir`） |
| `tests/frontend/test_workspace_upload_folder_contract.py`、`test_workspace_upload_contract.py` | 源码级契约跟随下沉（计数实现、`WORKSPACE_UPLOAD_MAX_MB` 读取位置） |

## 9. 实施记录（踩过的坑）

1. **下沉后测试的补丁点全失效**：多处测试 monkeypatch 的是 `fs.py` 命名空间里的
   `is_team_fs_path` / `get_data_base_dir` / `count_files_under`，函数搬走以后补丁打不着，
   表现为「功能正常但测试变红」或更糟的「测试绿但实际在操作真实 `data/` 目录」。
   修法：补丁跟着搬到新模块（`fs_access` / `fs_trash` / `upload_limits`），并在测试里
   写清为什么指向那里。
2. **`get_user_private_workspace_root` 不读 `user_info["workspace_root"]`**：它按
   `default_workspace_root()/user_key` 现算，`user_key` 规则是 `<user_name>__<user_id>`。
   测试里必须把 `default_workspace_root` 指到 `<tmp>/data/agent_workspaces`，且私有根
   要放在 `<tmp>/data` 之下——否则 `normalize_fs_path()` 判「data 之外」整片 403。
3. **别把「团队写入」和「工作区用量缓存」混在一起**：两者的键根本不同源，任何
   invalidation 都是 no-op（详见 §7.5）。
4. **`run_in_threadpool` 支持 kwargs**，端点薄壳可以直接
   `run_in_threadpool(copy_entry_to_team_space, source=..., target_dir=..., user_info=...)`。

## 10. 独立审查后的修复（第二轮）

另起一个全新上下文的 reviewer 做对抗式审查，结论「无 Critical、判权语义干净、重构逐字等价」，
但抓到 2 个 Important 属于「文档承诺与实现相反」，上线即暴露，已全部修掉：

1. **容器团队根写错了（最严重）**：工具与提示词都写成 `/workspace/team`，而真实挂载是
   `team_mounts.TEAM_MOUNT_CONTAINER_ROOT = "/workspace/.team"`（点开头、tmpfs 遮罩）。
   后果是模型照目录清单（`paths.bash` 给的是 `.team`）传目标 → 落进「宿主绝对路径」分支被
   403，而照工具描述传 `team` → 真机 404。更糟的是**测试把这个错路径当期望值固化了**。
   修法：常量改为 import `TEAM_MOUNT_CONTAINER_ROOT`；逻辑根改用
   `resolve_sandbox_logical_root(policy)`（e2b 是 `/home/user/workspace`、ssh 由管理员配），
   不再硬编码 `/workspace`；旧写法 `/workspace/team` 现在显式报错并有测试锁住。
2. **顶层点开头条目没人判**：点开头过滤只在 `os.walk` 的递归内层，`source=<工作区>/proj/.git`
   或 `.env` 能整块推进团队空间，而三处文案都说「含 .git 已被跳过」。修法：service 在
   `source_name` 处拒绝点开头（fail-closed，与 `.versions`/`.trash` 同类）。
3. **容器私有子挂载被当成工作区子目录硬拼**：`/workspace/.team` 会翻译出宿主空壳目录并
   "成功"复制空目录，`/workspace/skills` 会读到另一份播种内容。修法：`.team` 与 `skills`
   直接报错，`personal-skills` → `<工作区>/skills`、`public/docs` → `<data>/docs` 正确翻译。
4. **头号安全承诺没有行为测试**（源码级断言是假绿：把逻辑挪进走不到的分支也照样通过）。
   补了 5 条行为用例：深层 `read` 收窄 403 + 半成品清理、顶层 `.git`/`.env` 拒绝、
   回收站源与 `.versions` 目标拒绝、容器私有前缀翻译、`..` 拒绝。
5. **超时语义**：复制在线程池里跑，工具超时只取消「等待」，线程会把剩下的文件写完 →
   模型收到「失败」但文件已落地，重试会撞同名或产生带后缀的第二份。至少把这条写进工具
   docstring（「收到超时不要直接重试，先看目标目录」）。

同时修掉的 Minor：`_refresh_team_acl` 注释把「旧快照仍可能带 write」说成 fail-closed
（反了）、`FORBIDDEN_COPY_EXTENSIONS` 与工作区侧共用同一对象（两个方向的策略会被悄悄联动）、
admin 短路的由来没写清（`.versions` 判定必须留在短路之前）、软链用例漏打 `fs_trash` 的补丁、
`fs_trash` 里未被引用的 `TRASH_META_FILENAME` 死代码。

## 11. 第三轮（复审修复后的代码）

复审针对「修复本身有没有引入新问题」，抓到的都是同类残留或过度实现：

1. **容器空挂载点仍被当成工作区子目录**（上一轮 #3 的同类）：`/workspace/public`、以及
   相对写法 `personal-skills`，会翻译到宿主上**真实存在的空挂载点**目录并「复制成功」，
   团队空间里多一个空壳。根因是判定顺序——必须**先**翻译 `personal-skills/<子路径>` /
   `public/docs/...`，**再**拒绝纯挂载点；且相对路径分支要和容器路径分支同口径
   （此前相对写法是裸 `join`，同一语义两种写法落到两个位置）。
   现 `_CONTAINER_ONLY_PREFIXES = (skills, public, personal-skills)`，两条分支共用 remap 逻辑。
2. **`/workspace/personal-skills` 挂载根不报错**：整根复制等于一次共享全部个人技能。
   现与团队视图根 `/workspace/.team` 同口径拒绝，要求指明具体技能目录。
3. **`space_id` 兜底拼路径**（`_slug_for_space_id(...) or space_id`）：`space_id` 与 `slug`
   设计上不相等，拼出来必然是不存在的目录，最后报成「无权访问他人私有目录」。
   现 `_space_dir_name()` 先按 space_id 查、再按 slug 查，都不中直接报「不在授权快照里」。
4. **用量缓存回调是 no-op**（详见 §7.5）：整套注册机制删除，改为一条审计日志。
5. **点开头一刀切的取舍写进 §7.4.1**（维持一刀切，但把「如 .git / .env」这类暗示
   「所有点文件都是凭据」的文案改准）。
6. **`_sandbox_roots()` 每次调用都查一次库**：加 60 秒进程内缓存，`except` 分支从静默
   `pass` 改为 `logger.debug(exc_info=True)`（ImportError 这类编程错误不该被降级成「按 /workspace 猜」）。
7. **提示词注入的位置**：`if "copy_to_team_space" in tool_names` 原先嵌在「敏感工具」外层
   条件里，今天恒真只是因为平台隐式工具总带 `list_accessible_directories`。已移出该块。
8. **测试加强**：深层收窄那条断言从 `"无写权限"` 收紧到 `"目标子路径"`（顶层拒用的是另一个
   文案，混在一起会让「逐子路径复验被挪走」也照样绿）；补 `/workspace/public`、相对写法、
   挂载根 5 个输入；`public/docs` 的断言改为精确等于被 patch 的数据根（原 `endswith` 会假绿）。
9. **`fs_trash` / `_remap_container_child` 取 data 根走 `fs_access` 的再导出**，不再直连
   `fs_paths`：平台口径统一从 `fs_access` 取，测试与部署替换也都打在这一层。
