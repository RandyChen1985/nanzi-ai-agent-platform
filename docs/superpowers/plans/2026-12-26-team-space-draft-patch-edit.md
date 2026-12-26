# 团队空间草稿 + apply_team_patch 实施计划

> **For agentic workers:** 按任务逐项执行，先用失败测试锁定行为，再写最小实现。
> 规格：`docs/superpowers/specs/2026-12-26-team-space-draft-patch-edit-design.md`

**Goal:** 新增宿主工具 `apply_team_patch`，让模型在沙箱里改草稿、只把 unified diff
交回宿主落盘；沙箱团队挂载保持只读。

**Architecture:** 纯函数 `app/utils/team_patch.py` 负责严格解析并应用单文件 unified
diff；`app/services/ai/tools/team_patch_tools.py` 负责 ACL / 路径 / `.versions` 备份 /
原子写；其余是工具注册、提示词、分组与测试。权限判定复用 Write 分支的共享校验
helper，不另起一套。

**Tech Stack:** Python 3.11、pytest、FastAPI、Pydantic 2、Vue 3 / TypeScript。

## 文件清单

- 新增 `app/utils/team_patch.py`：unified diff 解析 + 应用（纯函数，无 IO）
- 新增 `app/utils/team_write_guard.py`：从 `workspace.py` 的 Write 分支抽出的团队
  条目校验（隐藏点、保留名、高危扩展名），供原生 Write/Edit 与新工具共用
- 新增 `app/services/ai/tools/team_patch_tools.py`：`apply_team_patch` 工具
- 新增 `tests/utils/test_team_patch.py`、`tests/ai/tools/test_team_patch_tool.py`
- 修改 `app/services/ai/runtime/agentscope/workspace.py`（改为调用共享 helper）
- 修改 `app/services/ai/tools/workspace_transfer_tools.py`（抽出可复用的团队路径解析）
- 修改 `app/services/ai/tools/registry.py`（注册工具 + `ask` 档位）
- 修改 `app/services/ai/tool_policy.py`（写类 metadata）
- 修改 `app/services/ai/tools/forbidden_catalog.py`（候选 + 描述）
- 修改 `app/services/ai/agent_prompts.py`（工具绑定时注入工作流提示）
- 修改 `app/services/ai/tools/resource_catalog_tools.py`（团队目录说明）
- 修改 `app/services/ai/runtime/tool_loop_detector.py`（写后重置重复计数）
- 修改 `frontend/src/utils/toolGrouping.ts`、`frontend/src/views/AgentManagement.vue`
  （「团队空间工具」独立分组 + 管理台内置工具清单）
- 增补 prompt / registry / tool grouping 相关契约测试

## Task 1：unified diff 纯函数

- [x] 先写 `tests/utils/test_team_patch.py`：
  - 单 hunk 替换：`apply_unified_diff("one\ntwo\nthree\n", patch)` → `one\nTWO\nthree\n`，
    `hunks=1 added_lines=1 removed_lines=1`；
  - 两个 hunk（第一个 +1 行，第二个 `+` 行号相应偏移）仍按原行号应用；
  - 0 行旧 hunk 的插入（`@@ -1,0 +2,1 @@`）与空文件插入（`@@ -0,0 +1,2 @@`）；
  - 上下文不匹配 → `TeamPatchError`；多文件头 → `TeamPatchError`；
  - `\ No newline at end of file`、CRLF、非法 UTF-8（由调用层）/ NUL；
  - `GIT binary patch` / `old mode` / `new mode` 被拒；hunk 行数对不上被拒。
- [x] 运行 `pytest tests/utils/test_team_patch.py -q`，确认因模块不存在失败（RED）。
- [x] 新增 `app/utils/team_patch.py`：
  - `class TeamPatchError(ValueError)`；
  - `@dataclass(frozen=True) TeamPatchApplyResult(text, hunks, added_lines, removed_lines)`；
  - `def apply_unified_diff(original: str, patch_text: str) -> TeamPatchApplyResult`。
  - 解析 `diff -u` 的单文件头 + hunk；忽略文件头路径；严格校验 hunk 计数与
    `old_start` / `new_start`；逐步重建文本；任何不匹配抛 `TeamPatchError`。
- [x] 再跑测试 → 全绿。

## Task 2：共享写目标校验

- [x] 在 `app/utils/team_write_guard.py` 新增
  `def assert_team_write_target_allowed(normalized_target: str) -> None`，逐字搬移
  `workspace._assert_workspace_file_access` Write 分支里的团队条目校验：
  hidden 点文件/点目录、`assert_not_reserved_team_entry_name`、`FORBIDDEN_COPY_EXTENSIONS`。
  抛出的 `PermissionError` 文案必须与改造前一致。
- [x] `workspace.py` 的 Write 分支改为调用这个 helper（内容大小 / 文件数上限仍留在
  `workspace.py`，因为原生 Write/Edit 的 `content` / `old_string` 计算在那）。
- [x] 跑现有 `tests/ai/runtime/test_workspace_team_acl.py` 与
  `tests/api/v1/test_fs_workspace_review_regressions.py` 相关用例，确认无回归。

## Task 3：`apply_team_patch` 宿主工具

- [x] 先写 `tests/ai/tools/test_team_patch_tool.py`（复用 copy 工具的临时 data 根夹具）：
  - 写前缀内文件：合法 patch 落盘，返回 `status=ok` 与计数；备份到 `.versions`。
  - 只读前缀 / 最深前缀 read 收窄 → 抛 `ValueError`，文件不变。
  - `.versions` / `.trash` / 点文件 → 拒绝。
  - 四种 `file_path` 写法（backend path、`/workspace/.team/<space_id>/…`、
    `team/<space_id>/…`、`<空间名>/…`）都能解析。
  - `base_sha256` 不匹配 → 返回 `status=conflict`，不写、不备份。
  - 内容不变 → `status=noop`，不写、不备份。
  - 备份失败 → 中止写入（fail-closed）；临时文件不残留。
  - 缺用户身份 → fail-closed。
  - 注册为 `ask`、`is_read_only=False`。
- [x] 跑新测试确认失败（模块/工具不存在）。
- [x] 新增 `app/services/ai/tools/team_patch_tools.py`：
  - `@tool async def apply_team_patch(file_path, patch, base_sha256)`；
  - 调 `_refresh_team_acl(user_info)`；用 `_sandbox_roots` + `resolve_team_target`
    （管理员走 `_resolve_admin_team_target_from_db`，与 copy 工具同口径）解析路径；
  - `is_team_fs_path` / `realpath` 在团队根内 / 已存在普通文件；
  - `is_runtime_path_writable` + 共享 helper；UTF-8 文本；old ≤ 4 MiB、patch ≤ 1 MiB；
  - `base_sha256`（64 hex）+ 当前文件 sha256 比较；strict apply；new 大小校验；
  - `backup_team_file_before_overwrite` 后再同目录临时文件 `os.replace`（保留 mode）。
  - 返回 `{status,hunks,added_lines,removed_lines,old_sha256,new_sha256,backup_created,file_path,message}`；
  - conflict/noop 是结构化字典，其余失败 `ValueError`。
- [x] 跑测试 → 全绿。

## Task 4：注册、提示词、分组

- [x] `registry.py`: import、`TOOL_PERMISSION_SCOPE_OVERRIDES["apply_team_patch"]="ask"`、
  `_BUILTIN_TOOLS["apply_team_patch"]=apply_team_patch`。
- [x] `tool_policy.py`: 写类 metadata（`side_effect=write`, `confirmation=ask`,
  `idempotent=no`, `capability=local_file`, `freshness=current_turn`）。
- [x] `forbidden_catalog.py`: 在 `_BUILTIN_FORBIDDEN_TOOL_SPECS` 加 `file` 类候选，
  `BUILTIN_TOOL_DESCRIPTIONS` 加描述。
- [x] `agent_prompts.py`: 新增只在 `apply_team_patch` 绑定时注入的工作流文案：
  `cp` → 改草稿 → `diff -u` → `apply_team_patch(..., base_sha256=...)`；
  保留“沙箱团队目录仍是只读视图”的告警；同步修改
  “写团队必须用宿主文件工具”的措辞。
- [x] `resource_catalog_tools.py`: 目录清单的 team 描述与 usage guideline 提这个入口。
- [x] `tool_loop_detector.py`: `_WORKSPACE_ACTION_TOOLS` 加 `apply_team_patch`。
- [x] `frontend/src/utils/toolGrouping.ts`: 新增「团队空间工具」能力组（系统自治工具之后），
  把 `copy_to_team_space` 与 `apply_team_patch` 单独归组（后续用户要求，覆盖最初的文件类归组）。
- [x] `AgentManagement.vue`: 内置工具清单加中文描述。
- [x] 跑 `tests/ai/test_prompt_assembler.py`、`tests/frontend/test_tool_grouping_behavior.py`
  与 `tests/ai/tools/test_copy_to_team_space_tool.py`（注册相邻）。

## Task 5：验证

- [x] `pytest tests/utils/test_team_patch.py tests/ai/tools/test_team_patch_tool.py -q`
- [x] `pytest tests/ai/runtime/test_workspace_team_acl.py tests/ai/test_prompt_assembler.py -q`
- [x] 前端分组行为测试
- [x] 设计文档状态改为“已实施”；不执行 git commit（用户全局指令：不自行提交）。
