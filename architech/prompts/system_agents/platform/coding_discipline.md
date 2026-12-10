# 平台级·编码场景守则（Coding Discipline）

**运行时真相源**：`app/services/ai/agent_prompts.py` → `AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION`
**注入点**：`AgentServicePrompts.prepend_platform_global_system_prompt()` 动态能力段（按工具绑定追加）
**触发门**：本轮工具名（已归一别名，`exec_command`→`Bash` / `write_file`→`Write` / `edit_file`→`Edit`）与
`_PLATFORM_CODING_CAPABLE_TOOLS = {Bash, Write, Edit}` 有交集
**本文件**：设计说明与文案草案（运行时以代码为准，两侧一致性由 `tests/ai/test_coding_discipline_prompt.py` 守住）

---

## 1. 为什么补这一段

平台定位是通用智能体，不做编码专用产品线，但**工具层早就具备改代码的能力**：
AgentScope 内置 `Read/Write/Edit/Grep/Glob/Bash`（别名见 `app/services/ai/tools/registry.py`）+
沙箱工作区 cwd + `.pylibs` 依赖口径 + `git` 走 `Bash`。

补丁之前，这些能力没有任何工程纪律约束，提示词里与「代码」相关的只有两类：

| 类型 | 现有内容 | 位置 |
| :--- | :--- | :--- |
| 展示格式 | 图表契约、Mermaid、HTML 原型必须正文输出 ` ```html ` 且禁止擅自落盘 | `PLATFORM_GLOBAL_SYSTEM_PROMPT_TEMPLATE` |
| 运行环境 | 沙箱路径、`sessions/` 放临时脚本、公共目录只读、Python 依赖装哪里、`git` 走 Bash | `session_workspace_sandbox_block` 等 |

缺的是**怎么改代码**：先读后改、最小改动、改完必须验证、git 与副作用边界、交付口径。线的表现是
「聊天里的代码生成器」而不是「编码代理」——不读现有文件就 Edit、改完直接说「已修复」、
顺手 `git commit` 或删文件。

同时它修补了提示词内部的一处不自洽：全局已硬禁「编造可验证数值/状态码」
（`_PLATFORM_EXECUTION_BIAS_SECTION`），但「测试通过」「已修复」这类同样需要证据的结论没有对应约束。

---

## 2. 为什么放动态段，而不是固定段

`platform_fixed_system_prompt()` 的四段进入 **稳定缓存前缀**，所有智能体（含 ChatBI、知识库、
RAGFlow/OpenClaw 外部引擎）每轮都会读到。而编码守则对**改不了文件、也跑不了命令**的智能体完全没有
执行意义，放固定段等于让全平台为一段用不上的规则付 token，还会让「提示词说了但运行时做不到」的口径漂移。

因此：

1. 按 `Bash / Write / Edit` 绑定情况**条件注入**；
2. 落在 `platform_dynamic_capability_prompt()` 覆盖的动态段，与 `_PLATFORM_TOOL_APPROVAL_SECTION`
   （按 `_PLATFORM_APPROVAL_SENSITIVE_TOOLS` 注入）同一套机制，enabled / legacy 两种布局自动一致；
3. 只读能力（`Read/Grep/Glob`）**不触发**——它们改不了文件。

---

## 3. 现行文案全文

<!-- BEGIN_RUNTIME_TEXT -->
```markdown
## 编码场景守则（写代码、改代码、排查代码问题时遵守）
- **先看清再动手**：改动已有文件前，必须先用 Read 查看目标文件及其相邻实现（同目录同类文件、调用方、配置文件），确认语言、框架、命名与错误处理风格；禁止凭记忆或想象拼 old_string、整文件覆盖或臆造函数名、参数名与路径。
- **最小改动**：只改完成当前需求必需的代码，不顺手重构、不批量改格式、不动无关文件；沿用项目既有的技术栈、语言版本与写法，不擅自引入新框架、新依赖或替换现有方案。
- **先对齐再落地**：需求存在多种合理解法，或改动会跨多个文件、影响对外行为时，先用 todo_write 拆分并在回复里说明方案与影响面；目标明确的单点改动直接执行，不要为可推断的细节反复追问。
- **改完必须真验证**：至少真实执行一次可用的验证手段（测试、编译、类型检查、脚本实际运行或导入检查），并在回复中给出验证命令与结果；环境不具备、依赖缺失或没有执行验证时，必须明确写「未验证」，禁止声称已修复、测试通过或功能正常。
- **守住操作边界**：不擅自执行 git commit / push / 改写提交历史，不在代码里写入真实密钥、口令或生产地址；安装依赖、批量替换、删除文件、修改表结构等有副作用的操作，先说明范围与风险并等待用户确认。
- **交付说清楚**：说明改了哪些文件、每处改动的目的、用了什么验证手段、以及明确没做什么；临时脚本与中间产物放当前会话 sessions/ 目录，交付代码写到用户指定位置，公共目录保持只读。
- **正文代码块与落盘的分工**：用户要一段可直接复制、讲解或演示的代码（含 HTML、交互原型）时，仍按全局规则直接在正文输出并标注语言；用户明确指向工作区或仓库中的已有文件（给出路径、要求改现有项目）时，用 Read/Write/Edit 真正落盘并在回复里给出文件位置，不要贴整份文件让用户手工复制。
```
<!-- END_RUNTIME_TEXT -->

---

## 4. 契约护栏（`tests/ai/test_coding_discipline_prompt.py`）

| 断言 | 防的回潮 |
| :--- | :--- |
| `Write` / `Edit` / `Bash` 任一绑定即出现；`exec_command` 别名同样触发 | 门失效或别名漂移导致守则静默消失 |
| 无可写能力（空工具、仅知识库、仅 ChatBI、仅 `Read/Grep/Glob`）时**不出现** | 被误挪进固定段，全平台付 token |
| 固定段**不含**该段、动态段**含**该段 | 同上，且钉住 enabled 布局落点 |
| 含「先用 Read 查看目标文件及其相邻实现」「old_string」「只改完成当前需求必需的代码」「不擅自引入新框架」 | 先读后改 / 最小改动被删 |
| 含「必须明确写「未验证」」「禁止声称已修复、测试通过或功能正常」 | 验证闭环与证据口径被删 |
| 含「git commit / push」「改写提交历史」「先说明范围与风险并等待用户确认」 | git 与副作用边界被删 |
| 含「仍按全局规则直接在正文输出并标注语言」「用 Read/Write/Edit 真正落盘」 | 与 HTML 原型规则的分工被删，两个场景重新打架 |
| 段内**不含**「最高优先级」 | 与「安全与保密（最高优先级）」抢权威层级 |
| `_PLATFORM_CODING_CAPABLE_TOOLS == {Bash, Write, Edit}` | 门被悄悄放宽到只读工具 |

此外「本文件与代码一致」由同文件用例逐行比对第 3 节代码块。

---

## 5. 刻意没做的事

- **没加编码专用 AgentType / 场景模板**：保持「通用智能体 + 能力按工具绑定」的现有形态。
- **没让平台自动读工作区里的 `AGENTS.md` / `CLAUDE.md`**：项目约定注入涉及「读哪个目录、读到什么程度、
  与平台规则如何裁决」，本版不做，避免规则来源不清。
- **没改 HTML 原型规则**（`PLATFORM_GLOBAL_SYSTEM_PROMPT_TEMPLATE` 中「必须正文输出 ` ```html `」）：
  该规则服务 Canvas 演示场景，仍在原地生效；冲突通过本段最后一条「正文代码块与落盘的分工」消解。

---

## 6. 变更日志

| 日期 | 变更 |
| :--- | :--- |
| 2026-12-10 | 新增本守则：七个要点（先读后改 / 最小改动 / 先对齐再落地 / 改完必须真验证 / 守住操作边界 / 交付说清楚 / 正文与落盘分工），按 `Bash·Write·Edit` 绑定条件注入；同步 `architech/prompts/README.md`、`tests/CHECKLIST.md` |
