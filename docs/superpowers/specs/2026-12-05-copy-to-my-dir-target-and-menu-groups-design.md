# 复制到我的目录可选目标 + 行菜单分组

- 日期：2026-12-05
- 范围：前端（聊天抽屉「浏览工作空间」+ 工作空间页行菜单），无后端改动
- 状态：设计已确认（用户选 A：读写团队文件都给复制入口）

## 背景（用户截图反馈）

1. 聊天抽屉「浏览工作空间」→ 团队空间文件的 `⋯` 菜单点「复制到我的目录」后**没有目录选择**，副本直接落在「我的目录」根，且当前视图仍在团队空间，用户看不到副本去了哪。
2. 工作空间页里同一个团队文件的菜单**没有**「复制到我的目录」。原因：入口条件写成了 `isTeamReadonly(item)`（`item.my_permission === "read"`），可编辑空间里的文件因此被排除；而抽屉侧不分读写一律给 —— 同一文件两个入口行为不一致。
3. 两处行菜单都没有视觉分组，危险操作与日常操作混在一起一排。

## 现状事实（已核对代码）

- `copyFileToWorkspace(sourcePath, targetDir?)` 与后端 `POST /chat/fs/copy-to-workspace` 的 `target_dir` **早已支持**，只是抽屉没传。工作空间页已用 `WorkspaceDirectorySaveDialog` + `dirActionDialog(mode='copy')` 实现过「选目录再复制」。
- `WorkspaceDirectorySaveDialog`：props 含 `visible / defaultFilename / title / subtitle / submitLabel / defaultPath / submitting / hideNameInput / restrictRootPath`，自带 Teleport（`z-[360]`）。**不支持新建文件夹**（只有浏览 + 上一级 + 选目录）。
- `WorkspaceRowActions` 渲染层已支持 `entry.separatorBefore`（`role="separator"`），`workspaceActionEntries` 里少数项已用过（如 `rename`）。
- 团队条目判定：`my_permission` 非 null 即团队条目；`read` 为只读。

## 方案

### 1. 抽屉：复制到我的目录先选目标文件夹

- 行菜单点「复制到我的目录」不再直接复制，改为打开 `WorkspaceDirectorySaveDialog`：
  - `hide-name-input`（只选目录）
  - `title="复制到我的目录"`、`subtitle="选择目标文件夹（仅本人工作区）"`、`submit-label="复制到此目录"`
  - `:default-path` 用「我的目录」根（`userWorkspaceRoot`）打开
- 提交时调用 `copyFileToWorkspace(item.path, parentPath)`，成功 toast 写明落到哪个目录：
  `已复制到我的目录：<name> → <parentPath 相对显示>`
- 失败沿用现有错误 toast（后端 detail 优先）。
- 复制完成后不切换视图（用户仍在团队 tab）；toast 已说明落点。

### 2. 工作空间页：所有团队文件都给「复制到我的目录」

- 三处 `:allow-copy-to-workspace="isTeamReadonly(item)"` → `:allow-copy-to-workspace="isTeamItem(item)"`
- 新增 `isTeamItem(item) => item.my_permission != null`（团队条目才有该字段）
- 点击已绑定 `askCopyToWorkspace`（走 `dirActionDialog` 选择目录），无需新逻辑
- 保留 `isTeamReadonly`（`canManageItem` 等地方仍在用）

### 3. 菜单分组 + 分隔线

**工作空间页（`WorkspaceRowActions`）**：在 `result` 最终返回前按组号自动插分隔线，缺项不影响（相邻项组号变化才插）：

| 组 | 含义 | 关键项 |
| --- | --- | --- |
| 0 | 查看 | `open-dir`、`preview`、`download`、`download-zip`、`file-versions` |
| 1 | 取出与引用 | `copy-to-workspace`、`copy-and-share`、`copy-to-team-space`、`copy-path`、`ask-ai`、`share`、`extract`、`mount` |
| 2 | 管理 | `rename`、`move`、`grant-directory`、`restore`、`create-file`、`create-dir`、`upload` |
| 3 | 危险 | `delete`、`purge`、`empty-trash` |

- `header` 项不参与（它自带 `border-b`），其后的第一项也不再额外插线。
- 已有 `separatorBefore: true` 的项保留（取并集），避免重复。

**抽屉团队菜单（手写模板）**：给「复制到我的目录」按钮加 `border-t`（与「授权此目录」同款），形成 预览/下载 ｜ 复制到我的目录 ｜ 授权此目录 三组。

## 不做（本次刻意排除）

- 目录选择弹层不做「新建文件夹」（与工作空间页一致，避免两处交互分叉）
- 抽屉侧「复制并分享」（个人 → 分享流程）不动
- 不改后端接口与权限判定
- 不动移动端菜单的分组（移动端为卡片底部按钮栏，无 `⋯` 菜单列表）

## 验收

- 抽屉：团队文件 → 复制到我的目录 → 出现目录选择弹层 → 选子目录 → 副本落在该目录，toast 显示落点；取消不复制
- 工作空间页：可编辑团队文件的 `⋯` 菜单出现「复制到我的目录」，点击同样弹目录选择
- 分组：菜单出现 3~4 段分隔线（查看 ｜ 取出与引用 ｜ 管理 ｜ 危险），回收站/公共只读等分支下缺项时不会出现连续两条空线
- 契约测试：`tests/frontend/test_workspace_*` / `workspace_action_entries.mjs` 相应扩展；`vue-tsc -b` 通过
