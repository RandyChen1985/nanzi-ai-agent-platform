# 团队空间「草稿 + apply_team_patch」定向编辑设计（方案 A）

- 状态：已实施（2026-12-26）
- 日期：2026-12-26
- 关联：[团队空间只读挂载设计](./2026-12-10-team-space-readonly-sandbox-mount-design.md)、
  [团队空间设计 §14 AI 写入](./2026-12-04-team-shared-workspace-design.md)
- 关联代码（拟新增/修改）：`app/utils/team_patch.py`（新增）、
  `app/services/ai/tools/team_patch_tools.py`（新增）、
  `app/services/ai/tools/workspace_transfer_tools.py`（复用/抽出路径解析）、
  `app/services/ai/tools/registry.py`、`app/services/ai/tools/forbidden_catalog.py`、
  `app/services/ai/tool_policy.py`、`app/services/ai/runtime/tool_loop_detector.py`、
  `app/services/ai/agent_prompts.py`、`app/services/ai/tools/resource_catalog_tools.py`、
  `frontend/src/utils/toolGrouping.ts`、`frontend/src/views/AgentManagement.vue`

## 1. 背景与目标

沙箱里的团队空间目前是**只读视图**（`/workspace/.team/<space_id>/…`，Docker bind `ro`、
K8s `readOnly` 挂载），写团队文件只能走宿主侧的 `Write` / `Edit` / Office / 复制工具。
这保住了权限边界：沙箱里有什么工具都写不进团队空间。但代价是「片段性修改」不灵活——
模型要把改动写回时，得在上下文里完整搬运 `old_string` / 新内容，没法像在沙箱里那样用
`sed` / `python` 对大文件做局部、批量的文本修改，再把结果回写。

方案 A 把「编辑」和「提交」拆成两段：

- **编辑**发生在用户自己的可写草稿区，沙箱里用什么工具都可以；
- **提交**由宿主完成：只接受一个针对团队文件的 unified diff，重新判权后落盘。

目标：

1. 沙箱内可以拿只读视图的文件做草稿，用任意文本工具**片段级**修改，最后只把 diff
   交回宿主，不再整文件进出模型上下文。
2. 沙箱团队目录保持只读；所有对团队空间的落地写入仍只发生在宿主。
3. 保留现有写语义：按最深前缀判写权限、覆盖前备份到 `.versions`（fail-closed）、
   隐藏点目录 / `.trash` / `.versions` 禁写、体积与文件类型限制、元数据不变。
4. 提交前做并发基线校验：`base_sha256` 不匹配则拒绝，不自动合并、不自动重试。

非目标（v1 明确不做）：

- 不做可写挂载、FUSE、overlay；不改沙箱的团队挂载计划与容器身份令牌。
- 不支持新建 / 删除 / 重命名 / 移动 / 改权限 / 改 mode：这些仍走现有工具与 API。
- 不支持二进制文件和需要结构解析的 Word / Excel（Office 读写工具已有）。
- 不做一次多文件的 patch、目录同步、自动合并 / 冲突解决。

## 2. 工作流

```bash
# 1) 从只读团队视图复制原件到自己的会话草稿区（个人工作区，本来可写）
mkdir -p /workspace/sessions/<conversation_id>/team-drafts/<space_id>/docs
cp /workspace/.team/<space_id>/docs/plan.md \
   /workspace/sessions/<conversation_id>/team-drafts/<space_id>/docs/plan.md

# 2) 记住原件的 sha256，作为本次提交的基线
sha256sum /workspace/.team/<space_id>/docs/plan.md

# 3) 在草稿上随便用 sed / python / vi 改（只动草稿，不碰团队只读视图）

# 4) 对原件生成 unified diff
diff -u /workspace/.team/<space_id>/docs/plan.md \
        /workspace/sessions/<conversation_id>/team-drafts/<space_id>/docs/plan.md

# 5) 调宿主工具：patch 传上一步的输出，base_sha256 传第 2 步的值
apply_team_patch(
    file_path="/workspace/.team/<space_id>/docs/plan.md",
    patch="...diff 文本...",
    base_sha256="<sha256>",
)
```

说明：

- 草稿只放用户自己的会话目录（`sessions/<conversation_id>/team-drafts/`），不进
  团队空间；也不会因为「复制到自己的目录」获得任何新权限（读它本来就被允许）。
- diff 的 `---` / `+++` 文件头里的路径**不参与定位**，**目标路径只认 `file_path` 参数**；
  hunk 必须严格匹配原文件上下文，不做 fuzz。
- 成功提交只改团队目标文件（覆盖时按现有规则多一份 `.versions` 备份）；草稿留在
  会话临时区即可。

## 3. 工具契约

新增宿主工具 **`apply_team_patch`**（平台内置工具，宿主侧执行）：

```
apply_team_patch(file_path: str, patch: str, base_sha256: str) -> dict
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file_path` | 是 | 团队空间内**已存在的文件**。接受 `list_accessible_directories` 的 `backend_service_path`、沙箱只读视图 `/workspace/.team/<space_id>/…`、平台简写 `team/<space_id|slug>/…` 或 `<空间名>/…`（与 `copy_to_team_space` 的路径口径一致）。 |
| `patch` | 是 | 针对这一个文件的 unified diff 文本（`diff -u` 的输出）。单一文件、纯文本、带上下文行。 |
| `base_sha256` | 是 | 开始改草稿前原件原始字节的 SHA-256（沙箱里 `sha256sum` 可得）。64 位 hex，比较时忽略大小写。 |

成功返回：

```json
{
  "status": "ok",
  "file_path": "<团队空间显示路径>",
  "hunks": 2,
  "added_lines": 4,
  "removed_lines": 2,
  "old_sha256": "…",
  "new_sha256": "…",
  "backup_created": true,
  "message": "已应用 2 个 hunk。"
}
```

- `status="noop"`：补丁应用后内容不变 —— 不写盘、**不产生 `.versions` 备份**。
- `status="conflict"`：`base_sha256` 与当前文件不符 —— 不写盘，同时给出
  `current_sha256`，提示模型重新读取文件、重新做草稿和 diff。
- 其余失败（无权限、补丁上下文不匹配、超限、二进制等）沿用平台工具口径
  `raise ValueError`，错误信息要能让模型看懂原因与下一步（例如「请重新生成补丁」）。

复用/拆出：`workspace_transfer_tools.resolve_team_target` 的路径解析被抽成通用的
「团队路径 → 宿主绝对路径」函数（仍只接受上述写法）；新工具与 `copy_to_team_space`
共用它，不各写一套。

## 4. 校验与落盘流程（顺序固定）

1. **身份**：`current_user_info()` 必须存在，否则 fail-closed。调用与
   `copy_to_team_space` 相同的 `_refresh_team_acl()` 刷新 ACL 快照；非管理员刷新失败
   就中止（沿用它的 fail-closed 口径）。
2. **路径**：解析成宿主绝对路径 → `is_team_fs_path` 必须为真 → `realpath` 必须仍在
   团队根内 → 必须是**已存在的普通文件**（不是目录）。含 `..` 的路径、无法按上述
   四种写法解析的裸相对路径、跨出团队根、指向 `.versions` 等一律拒绝。
3. **写权限与禁写区**：复用 `Write` 分支的同一套校验——`is_runtime_path_writable`
   （最深前缀说了算）、`assert_not_reserved_team_entry_name`、禁止隐藏点目录/点文件、
   `.trash`、`.versions`、高危扩展名、单文件体积上限。把这些校验从
   `_assert_workspace_file_access` 抽成共享 helper，两处共用，避免口径漂移。
4. **文本与大小**：只接受 UTF-8 文本（非法 UTF-8 = 二进制，拒绝）。v1 上限：
   原文件 ≤ 4 MiB、patch ≤ 1 MiB；超限报错并提示改用 `Write` / `Edit` 或专用工具。
5. **基线**：当前文件 SHA-256 必须等于 `base_sha256`，否则返回 `conflict`（不写）。
6. **解析与应用补丁**（纯内存）：只接受单个文件的 hunk；忽略 `---` / `+++` 头里的
   路径；拒绝多文件头、`GIT binary patch`、重命名/改 mode 等元数据；hunk 声明的
   增减行数必须与内容一致；按原文件行号**自下而上**应用（前面的 hunk 行号因此不受
   影响）；上下文必须精确匹配、不做 fuzz；支持 `\ No newline at end of file` 与
   CRLF（按原字节）。
   任何一处不匹配 → 不写盘，返回「补丁无法应用（上下文不匹配），请重新生成」。
7. **新内容**：算出 `new_sha256`；与 `old_sha256` 相同 → `noop`（不备份、不写）；
   新内容的字节数仍须 ≤ 第 4 步上限。
8. **备份**：调 `backup_team_file_before_overwrite(target)`；失败就中止（fail-closed），
   与现有 `Write` / `Edit` / HTTP 写同一口径。
9. **原子写**：同目录写临时文件 → `os.replace` 覆盖原文件；保留原文件的 mode；
   异常时清理临时文件，原文件不动。一次成功提交对应一份备份。

## 5. 并发与冲突

- `base_sha256` 是乐观并发基线：通常在草稿创建后立即取得，提交时校验；全流程
  不需要分布式锁。校验与 `os.replace` 之间仍有一个很小的窗口（同一文件的另一个写者），
  与现有 `Write` / `Edit` 的并发现状同级；`os.replace` 保证不会出现撕裂文件。
- **不自动合并、不自动重试**：返回 `conflict` 后由模型重新读取当前文件、重做草稿与
  diff，再提交一次。
- ACL 在提交时**重新判定**：草稿创建后撤权，提交会被拒绝；草稿只是一份没有权限的
  文件副本。ACL 变化仍走现有「摘缓存 + 换容器」路径，本方案不改它。

## 6. 不变的安全边界

- 沙箱挂载仍是 `ro`（`TEAM_MOUNT_MODE = "ro"`），容器身份令牌、重建规则、挂载集合
  都不改；沙箱内 `vi` / `sed` / `python` 仍写不进 `/workspace/.team/...`。
- `apply_team_patch` 是宿主的写入口：与 `Write` / `Edit` 同一套写前检查；写权限仍按
  最深前缀、只读前缀拒绝、隐藏目录与 `.trash` / `.versions` 拒绝。
- 沿用现有工具权限档位：`TOOL_PERMISSION_SCOPE_OVERRIDES["apply_team_patch"]="ask"`，
  与 `write_file` 一样需要确认，不新增自动放行口。
- 草稿在个人工作区，读/写它本来就属用户可读写范围，不引入新数据暴露面。

## 7. 提示词与工具接入

- `agent_prompts.py`：只在 `apply_team_patch` 真正绑定时注入工作流提示（参照
  `copy_to_team_space` 的注入方式）：`cp` 到 `sessions/<conversation_id>/team-drafts/…`
  → 用 `sed` / `python` 改 → `diff -u` → 带 `base_sha256` 调 `apply_team_patch`；
  同时保留「沙箱团队目录只读」的说明。现有「写团队必须用宿主文件工具」的措辞同步
  加上这个入口。
- `resource_catalog_tools.py` 的团队目录说明 / `usage_guidelines`：改为
  「局部文本修改用草稿 + apply_team_patch；新建、删除、Office 等仍走现有工具」。
- `registry.py`：注册工具 + `TOOL_PERMISSION_SCOPE_OVERRIDES` 加 `ask`。
- `forbidden_catalog.py`：加「按补丁局部修改团队文本文件」候选（`file` 类）。
- `tool_policy.py`：`capability=local_file`、`side_effect=write`、
  `freshness=current_turn`、`confirmation=ask`、`idempotent=no`、`nudge_mode=explicit`。
- `tool_loop_detector.py` 的 `_WORKSPACE_ACTION_TOOLS` 加入该工具（写后应重置重复计数）。
- `frontend/src/utils/toolGrouping.ts`：新增「团队空间工具」能力组（放在「系统自治工具」
  之后），把 `copy_to_team_space` 与 `apply_team_patch` 单独归入该组；`AgentManagement.vue`
  的内置工具清单加中文描述。

## 8. 测试

- 新增 `tests/utils/test_team_patch.py`：补丁解析/应用纯函数——单 hunk、多 hunk、
  行偏移、上下文不匹配、无结尾换行、CRLF、非法 UTF-8、多文件头、二进制标记、
  改 mode 元数据、hunk 行数对不上、路径逃逸。
- 新增 `tests/ai/tools/test_team_patch_tool.py`：写权限（最深前缀）、只读前缀拒绝、
  `.versions`/`.trash`/点文件拒绝、四种 `file_path` 写法、`base_sha256` 冲突不写、
  noop 不备份、备份失败中止、临时文件清理、新体积超限拒绝。
- 契约：工具注册/权限档位、提示词仅在工具绑定时注入、`list_accessible_directories`
  文案、前端工具分组与 `AgentManagement` 清单。
- 手工验收（Docker / K8s 各一次）：按 §2 流程改一个团队文本文件，确认文件内容变化、
  `.versions` 有旧版本、沙箱里直接 `echo > /workspace/.team/...` 仍失败。

## 9. 后续可加（本期不做）

- `patch_path`：直接传沙箱里的 diff 文件路径，省去把 diff 文本塞进工具参数；
  或 `team_edit_begin` 帮手返回 `base_sha256`。
- 多文件 patch / 目录级草稿提交。
- `dry_run`（只校验不写）。
- 若将来必须支持「在 `/workspace/.team/...` 直接 vi 存盘」，再按评审过的写挂载 /
  FUSE / overlay 方案评估（本设计不做）。

## 10. 实施时采用的默认取舍

1. `base_sha256` 必填（不传不写）。
2. 文本上限 原文件 4 MiB、patch 1 MiB。
3. 工具权限沿用写类的 `ask`（每次提交需确认），与 `write_file` 一致。

## 11. 实施记录（2026-12-26）

- 新增 `app/utils/team_patch.py`（严格 unified diff 解析/应用，纯函数）与
  `app/utils/team_write_guard.py`（团队写入条目级共享校验；原生 Write/Edit 也改为调用）。
- 新增 `app/services/ai/tools/team_patch_tools.py` 的宿主工具 `apply_team_patch`，
  并接入 registry（`ask` 档位）、tool_policy、forbidden_catalog、prompt 注入、
  list_accessible_directories 文案、tool_loop_detector、前端工具分组与管理台清单。
- 沙箱团队挂载（`ro`）、容器身份签名、挂载计划未改。
- 测试：`tests/utils/test_team_patch.py`、`tests/ai/tools/test_team_patch_tool.py` 新增；
  prompt / 禁用目录 / 前端分组相关契约补断言。定向回归通过（含 `tests/ai/tools` 648
  passed、`tests/ai/test_prompt_assembler.py`、`tests/ai/runtime/test_workspace_team_acl.py`、
  禁用目录与相关前端契约）。
- 未跑：后端/前端全量、Docker/K8s 手工端到端验收、`./dev.sh`。
