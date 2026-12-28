# 「无人值守」审批模式设计

**需求（用户原话）：**「我们加一个 “无人值守” 模式，比自动批准更松，完全忽略所有审核，然后 定时任务默认是“无人值守”，因为现在的“自动批准” 还是会等待批准导致定时任务失败」→ 先出原型确认 →「落地开发」。
**原型：** [`prototypes/2026-12-28-unattended-approval-mode.html`](../../../prototypes/2026-12-28-unattended-approval-mode.html)

---

## 1. 问题

现有 `approval_mode=allow` 只能放行普通 `ask` 档工具。以下两处判定在 `if approval_mode == "allow"` 之前返回 `ASK`，而定时任务没有人能点确认，于是停在待确认状态、最终失败：

- 删除保护的 `ASK`（`bypass_immune`，例如 `rm -rf ./tmp`）；
- 浏览器 `BrowserSession` 的 `guarded` 提交确认；

**更正：** `allow` 分支在 `native_check` 之前已经返回 `ALLOW`，因此原生 `Bash` / `Write` 的 safety `ASK` 在 `allow` 档本来就不会出现（只在 `ask` 档可见），不是 allow 的残留确认来源。

## 2. 方案：新增第 4 档 `unattended`（显示名「无人值守」）

| 模式 | 普通 ask 工具 | 删除保护 / 浏览器 guarded | 硬性拒绝 | 只读工具 |
|---|---|---|---|---|
| `ask` | 弹确认 | 弹确认 | 拒绝 | 执行 |
| `allow` | 直接执行 | **弹确认** | 拒绝 | 执行 |
| `unattended` | 直接执行 | **直接执行** | 拒绝 | 执行 |
| `deny` | 拒绝 | 删除保护仍弹确认 / 浏览器直接拒绝（既有行为） | 拒绝 | 执行 |

### 2.1 审批判定

`app/services/ai/runtime/agentscope/tools.py` 的 `AgentScopeRuntimeTool.check_permissions` 与 `AgentScopeNativeApprovalTool.check_permissions`：

1. 先跑原有硬性检查：命令黑名单、工具禁用、`dangerous` 权限档、原生 `check_path_access`；这些 `DENY` 原样返回。RuntimeTool 的 `dangerous` 判定本轮提到浏览器判定之前，防止浏览器 autopilot 的 `ALLOW` 抢先放行。
2. `approval_mode == "unattended"` 时跳过删除保护 `ASK` 与浏览器 guarded 判定（`native_check` 也不会被调用；不过 `allow` 分支同样在它之前返回）。
   - 浏览器判定仍会执行；只把其中的 `ASK` 视为放行，快照过期、无权 session 等 `DENY` 继续原样返回（不整段跳过该判定函数）。
3. 在 `dangerous` 判定之后、`allow` 之前新增 `unattended → ALLOW` 分支。
4. `_normalize_runtime_approval_mode` 接受 `unattended` 值，未知值仍回退 `ask`。

**边界（用户已确认的推荐口径 A）：** 无人值守跳过的是“人工确认”，保留硬性拒绝——已禁用工具、命令黑名单、越权 / 越界访问、`dangerous` 档都不会被放行。

### 2.2 默认值

- 对话仍默认 `ask`（`ChatInput` / `EmbedChat` / `AgentDebug` 的初始值不变）。
- **定时任务**：`app/services/task_execution_options.py` 的 `VALID_APPROVAL_MODES` 增加 `unattended`，`DEFAULT_APPROVAL_MODE` 由 `allow` 改为 `unattended`。
- `TaskCenter.vue` 的 `taskApprovalMode` 初值与 `hydrateExecutionOptions` 缺省回退改为 `unattended`；`TaskPromptComposer` 的 `approvalMode` 缺省值改为 `unattended`。
- **空值与非法值分开**：未填（空 / null）才走新默认 `unattended`；有值但不属于四个合法值（旧数据 / 拼写错误）前后端统一回退 `ask`，不能因新默认把损坏值升级成最松权限。
- 已存了 `approval_mode` 的旧任务保持原值（`hydrateExecutionOptions` 只对缺省值回退，不迁移、不改库）。
- 未存 `approval_mode` 的历史任务（例如此前由 AI 创建任务工具未写该字段）按新缺省值 `unattended` 解释；这是缺省值语义，不是对已存配置的迁移。

### 2.3 前端交互

- 聊天输入框审批菜单：在第 2 项后插入「无人值守」（带「新」标记，移动端短文案「无人」）。手动从其他模式切过来时先弹 `ConfirmModal` 二次确认；确认后才 emit `update:approvalMode`。
- 任务表单审批菜单：插入「无人值守」并加上「默认」描述；选中后按钮变红色盾牌，菜单下方提示“删除、提交、支付等操作也会放行；平台硬性禁止仍然拦截”。
- 任务表单右侧摘要新增「审批模式」行 + 动态风险提示；原静态「自动批准」提示替换为按当前模式变化的文案。
- 已禁用工具、命令黑名单、越权访问的边界在确认弹窗与提示里明示。

### 2.4 测试

- `tests/ai/runtime/test_unattended_approval_mode.py`：归一化、ask 档放行、删除保护的 allow→ASK vs unattended→ALLOW、浏览器 guarded 跳过、原生 check_permissions 不阻断、危险档仍拒绝、命令黑名单 / 路径越权仍拒绝。
- `tests/services/test_task_execution_options.py` / `test_scheduler_service.py`：新默认值 `unattended`，非法值回退 `ask`。
- `tests/frontend/test_unattended_approval_mode_contract.py`：四档入口、默认值、二次确认、持久化值接受。
- 更新既有 `test_task_prompt_composer_contract.py` 对 `DEFAULT_APPROVAL_MODE` 的断言。

### 2.5 已知未改

- 不改浏览器面板独立的 `guarded` / `autopilot` 开关语义；聊天选 `unattended` 时浏览器 guarded 的 ASK 会被上述跳过逻辑放行。
- 不改 `deny` 模式下删除保护仍可能返回 ASK 的既有分支（原型里已标注）。
- 不改 `request_user_confirmation` 的业务数据确认语义；本模式只作用于工具审批。
