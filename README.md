> **项目声明**
> 本项目为**个人开源**，供自由学习交流，遵循 [MIT](LICENSE) 开源协议，可自由分发。
> 原项目名称「云枢」与其他企业项目重名，为避免混淆，现更名为「NanZi」。
> 「NanZi」来自我一直使用的网名（南孜），取「孜孜不倦」之意，寓意 AI 持续学习与进化。

# NanZi · 智能体平台 (NanZi AI Agent Platform)

**简体中文** | [English](README_EN.md)

> **企业级 AI 智能体编排与执行平台**
> *Connect Data. Orchestrate Intelligence.*

[![Python](https://img.shields.io/badge/Python-3.11-blue.svg?logo=python&logoColor=white)](https://www.python.org/) [![AgentScope](https://img.shields.io/badge/AgentScope-2.x-7C3AED.svg)](https://github.com/agentscope-ai/agentscope) [![FastAPI](https://img.shields.io/badge/FastAPI-0.109%2B-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/) [![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.x-D71F00.svg?logo=sqlalchemy&logoColor=white)](https://www.sqlalchemy.org/) [![MySQL](https://img.shields.io/badge/MySQL-Supported-4479A1.svg?logo=mysql&logoColor=white)](https://www.mysql.com/) [![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supported-4169E1.svg?logo=postgresql&logoColor=white)](https://www.postgresql.org/) [![Apache Doris](https://img.shields.io/badge/Apache%20Doris-Ready-FF6A00.svg?logo=apachedoris&logoColor=white)](https://doris.apache.org/) [![ClickHouse](https://img.shields.io/badge/ClickHouse-Ready-FFCC00.svg?logo=clickhouse&logoColor=black)](https://clickhouse.com/) [![Redis](https://img.shields.io/badge/Redis-Active-DC382D.svg?logo=redis&logoColor=white)](https://redis.io/) <br/>
[![Vue](https://img.shields.io/badge/Vue-3.x-4FC08D.svg?logo=vue.js&logoColor=white)](https://vuejs.org/) [![TailwindCSS](https://img.shields.io/badge/Tailwind-3.x-38B2AC.svg?logo=tailwind-css&logoColor=white)](https://tailwindcss.com/) [![Docker](https://img.shields.io/badge/Docker-Ready-2496ED.svg?logo=docker&logoColor=white)](https://www.docker.com/) [![Kubernetes](https://img.shields.io/badge/Kubernetes-Native-326CE5.svg?logo=kubernetes&logoColor=white)](https://kubernetes.io/) [![MCP](https://img.shields.io/badge/MCP-Supported-orange.svg?logo=anthropic)](https://modelcontextprotocol.org/) [![License](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)

> 📖 **实战连载**：[NanZi 开源智能体平台实战连载](https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzU3NzAwOTA0NA==&action=getalbum&album_id=4613921118301732865#wechat_redirect)（架构 · 安装 · 智能体配置 · ChatBI · 工具箱 · MCP）
>
> ❓ **疑难解答**：[疑难解答与常见问题手册 (FAQ)](https://randychen1985.github.io/nanzi-agic/products/faq.html)
>
> 🌐 **在线体验**：关注公众号并私信获取免费体验账号与体验地址，[见下方「联系与交流」](#-联系与交流)

![Promo](docs/images/nanzi-platform-promo-16x9.png)
![Overview](docs/images/nanzi-platform-overview-16x9.png)

https://github.com/user-attachments/assets/f9635413-3102-4388-869d-53e1b3fefd0b

**NanZi 智能体平台** 是专为企业级复杂场景打造的 AI 智能中枢。

> 一句话概括：把 **对话编排 → 数据与知识检索 → 安全执行 → 开放集成 → 治理审计** 串成一条链路，细节见下方 [核心能力](#-核心能力-core-capabilities)。

* 💬 **对话与编排**：默认进入 `Main` 智能委派，支持专家直选 / `@` 提及 / 多专家协同；内置工具预检、`ask_user_question` 提问卡、Todo 任务清单、技能目录常驻与权限挂起恢复。
* 🌐 **执行与观测**：五策略安全沙箱（`Local` / `Docker` / `K8s` / `E2B` / `SSH`）+ 工作区同径挂载与空闲回收；持久化浏览器会话与实时接管面板；代码画布流式运行与工件发布；上下文四维拆解与自动压缩。
* 🧠 **数据与知识**：ChatBI 元数据巡检、SQL 自愈与 `sql_plan` 计划推演、黄金报表订阅；RAG 知识库树形管理与召回注入；LTM 长期记忆与 30 天会话缓存。
* 🔌 **集成与开放**：出站 MCP 自动透传用户身份，入站提供 Platform MCP（OAuth2 服务台）；Embed Chat SDK 快速嵌入，支持租户隔离与水印合规；标准化 V1 API。
* ⏰ **自动化与治理**：任务中心（Cron / 定时 / 间隔）多通道触达（企微、钉钉、飞书、邮件、Webhook、站内信）；全链路 Trace 与 CSV/Excel 导出；提示词工厂版本管理与草稿审计。

---

## 🏛️ 系统架构 (Architecture)

![Architecture](docs/images/nanzi-platform-architecture-16x9.png)

![End-to-End Flow](docs/images/e2e.png)

---

## 🖼️ 界面预览 (Interface Snapshots)

> 真实运行界面截图。左列是日常使用入口，右列是智能体与平台的搭建治理界面。

| 🧭 日常使用 (Everyday) | 🛠️ 建设与治理 (Build & Govern) |
| :---: | :---: |
| **💬 智能助手对话**<br/>一句话直达专家：`@` 选专家、`/` 调技能，智能委派 + 自动批准<br/><img src="docs/snapshot/chat.png" width="100%" alt="智能助手对话" /> | **🤖 智能体中心**<br/>专家卡片式管理，工具/技能配额与配置发布状态一屏可见<br/><img src="docs/snapshot/agent-management.png" width="100%" alt="智能体中心" /> |
| **🏠 我的工作台**<br/>今日待办、最近活动、我的资源与常用助手集中收敛<br/><img src="docs/snapshot/workbench.png" width="100%" alt="我的工作台" /> | **⚡ 技能工作台**<br/>平台技能 / 我的技能 / 待审核 / 已发布四态流转，一键启停<br/><img src="docs/snapshot/skills-management.png" width="100%" alt="技能工作台" /> |
| **🗂️ 工作空间**<br/>AI 上传的资料、生成的报告与会话中间产物集中管理，随开随用<br/><img src="docs/snapshot/workspace.png" width="100%" alt="工作空间" /> | **🔌 MCP 工具集**<br/>SSE / Streamable HTTP 接入外部服务，工具自动识别并绑定智能体<br/><img src="docs/snapshot/mcp.png" width="100%" alt="MCP 工具集" /> |
| **⏰ 定时任务**<br/>任务列表与执行记录，按周期自动巡检、报表订阅<br/><img src="docs/snapshot/task.png" width="100%" alt="定时任务" /> | **📚 知识库管理**<br/>知识库概览、最近更新、健康诊断与 RAGFlow 引擎配额<br/><img src="docs/snapshot/knowledge-manage.png" width="100%" alt="知识库管理" /> |
| **👤 个人中心**<br/>账号资料、API Key、密码安全周期与权限自查<br/><img src="docs/snapshot/personal.png" width="100%" alt="个人中心" /> | **📊 系统概览**<br/>接口成功率、Token 消耗、工具调用分布与执行耗时趋势<br/><img src="docs/snapshot/dashboard.png" width="100%" alt="系统概览" /> |
| **🎛️ 双模式界面**<br/>用户模式只留任务与知识库，专业模式放开完整工作台<br/><img src="docs/snapshot/user_model.png" width="100%" alt="双模式界面" /> | **⚙️ 系统配置与诊断**<br/>模型管理、参数配置、品牌个性化、系统诊断与链路追踪<br/><img src="docs/snapshot/system.png" width="100%" alt="系统配置与诊断" /> |

---

## 🔥 最新进展 (Latest Updates)

> 项目保持**每周发版**节奏，当前版本 **v1.0.26**（2026-12-06）。完整历史：[版本更新记录](docs/release/)（v1.0.0 ~ v1.0.26）· [月度 Changelog](docs/changelog/)

| 版本 | 日期 | 主要内容 |
| :--- | :--- | :--- |
| **v1.0.26** | 2026-12-06 | **团队共享空间**：目录级授权与向下继承、AI 读写团队目录、历史版本回滚；**沙箱与技能链路收敛**：公共技能零复制只读直挂、沙箱身份收敛为「用户 + 用户权限」；13 个页面移动端响应式重做与 PWA |
| **v1.0.25** | 2026-11-29 | 底层优化与技术债清理：人机确认落库与恢复链路重做、关闭五处越权与逃逸入口、测试与类型检查转为真实门禁；新增 MCP 工具定义变更追踪、沙箱运维弹层、版本升级检测 |
| **v1.0.24** | 2026-11-22 | 结构化凭据、文生图 / 图生图、全员公告、工作区文件分享链接、自然语言式定时任务表单；前端类型错误与后端已知失败基线双双清零 |

---

## 🌟 核心能力 (Core Capabilities)

![NanZi 核心能力矩阵](docs/images/core.png)

> 按「编排 → 数据 → 知识 → 执行 → 集成 → 治理」六条主线展开。安装、部署与排错细节见 [HOW_TO_INSTALL.md](HOW_TO_INSTALL.md) 与 [FAQ.md](FAQ.md)。

### 1. 🧠 多引擎与智能编排 (Orchestration)

* **智能委派**：未指定智能体时进入 `Main` 自主判断，需要时经 `sub_agent_call` / `sub_agent_batch_call` 委派授权专家，不设外层语义路由 LLM。
* **专家直选**：专家模式、`agent_id` 或 `@` 提及直达目标智能体，命中后仍可继续向下委派。
* **AgentScope ReAct**：Assistant / ChatBI / Knowledge 基于 Agent + Toolkit 闭环调度本地工具，支持权限挂起与恢复。
* **主助手增强**：工具预检、技能目录常驻、业务数据幻觉 Guard（可一键转 ChatBI）；兼容 DeepSeek-R1 / Kimi 等思考模型与 6 级 `reasoning_effort`。
* **托管引擎**：RAGFlow 在线托管智能体复用其检索与流式底座；OpenClaw🦞 经 `AUTH_CONTEXT` 透传身份、频道与可访问数据集。

### 2. 📊 企业级 ChatBI 与自愈分析 (ChatBI & Self-Healing)

* **Text-to-SQL 闭环**：元数据注入 + Schema 门禁 + 多层 SQL 护栏，自然语言直查业务库。
* **自愈与计划推演**：SQL 报错自动修复；高风险查询先输出结构化 `<sql_plan>` 计划卡片。
* **元数据治理**：直连数仓定期体检（零 Token 消耗）+ 运行时报错反馈，识别表/字段缺失与类型漂移，支持协同校准、Diff 审计与告警；口径问答基于授权 Schema 生成，不臆造字段。
* **案例集与数据门户**：经验库审核入库、Few-Shot 动态注入；`/dataset_portal` 按权限生成数据集导航与追问。
* **连续分析到交付**：结果栈支持引用、条件继承下钻与混合任务串行；可一键产出业务简报或转为黄金报表订阅（阈值、变化率、连续命中、无数据告警）。
* **数据源管理**：可视化维护 Oracle / ClickHouse / MySQL 等连接，支持 DDL 抓取、连接别名校验与直连物理 SQL。

### 3. 📚 知识增强与长期记忆 (RAG & Memory)

* **知识库管理**：树形文档、切片预览、召回测试、语义合并与生命周期审计。
* **Knowledge 执行器**：对话前自动 `search_knowledge_base` 预检索，ReAct 阶段注入引用卡片，空召回可拦截无依据回答。
* **长期记忆**：LTM 偏好注入 + `memory_search` 按需检索会话与每日摘要；记忆管理中心负责向量运维；Redis 会话记忆与压缩日志 TTL 30 天。

### 4. 🛡️ 安全执行与运行时可观测 (Sandbox & Observability)

* **五策略沙箱**：`Local` / `Docker` / `K8s` / `E2B` / `SSH` 自由切换；K8s 经 API 拉起隔离 Pod，生产集群免挂载 Docker Socket（依赖与排错见 [FAQ 7.3.7](FAQ.md#737-ssh-沙箱运行前提条件与连接排查)）。
* **工作区与代码画布**：工作区同路径 / `subPath` 挂载进容器或 Pod，逻辑路径自动映射物理文件，画布内运行、预览并保存回磁盘。
* **生命周期与状态面板**：空闲 30 分钟自动回收、优雅停机清理；输入框浮标聚合沙箱状态、容器/Pod ID、秒级运行时长与启停控制。
* **浏览器自动化与接管**：服务端持久化会话 + 完整工具链（导航、点击、输入、拟人拖拽、上传、截图、多标签）；右侧面板快照串流，可随时人工接管。
* **上下文预算与压缩**：四维拆解 System Prompt / Tools Schema / Memory / Current Turn 的 Token 占比，达阈值后两阶段结构化压缩并保留多模态标记。

### 5. 🔌 双向开放集成 (Integration)

* **MCP 出站**：调用外部 MCP 工具时协议层自动透传当前用户身份（用户、角色、租户、数据范围），保障下游多租户隔离与操作审计。
* **MCP 入站**：平台原生作为 MCP 资源服务端，OAuth2 鉴权 + 服务台管理，Cursor、Claude Desktop 等客户端可直接调用纳管的智能体、会话与元数据。
* **嵌入式 (Embed)**：Chat SDK 嵌入企业业务系统，复用现有鉴权，支持租户隔离、RBAC 与窗口水印。
* **开放 API**：标准化 V1 接口，外部系统可直接触发智能体编排与执行。

### 6. ⚙️ 平台治理与安全审计 (Governance & Security)

* **任务中心与触达**：APScheduler + Redis 执行期锁，支持 Cron / 定时 / 间隔任务与企微、钉钉、飞书、邮件、Webhook、站内信多通道推送，自带思考过程清洗与超长截断保护。
* **权限与登录**：用户 / 角色 / 菜单 / 元素级 RBAC；LDAP、AD、本地密码、API Key 与 SSO 多通道并存，目录用户可定时同步。
* **安全审计**：登录与两步验证全留痕（筛选、统计、CSV 导出），审计日志自动脱敏密码与 API Key，Embed 窗口支持防截屏水印。
* **模型与提示词治理**：内置 OpenAI / Azure / DeepSeek / Kimi / 智谱 / 硅基流动 / 百炼 / 火山 / Ollama 等预设；提示词工厂（`architech/prompts/`）管理版本与草稿。
* **链路与导出**：Trace 时间线呈现决策链、工具调用与 SQL 计划；查数结果支持 CSV / Excel 导出。

---

## 🔄 智能体工作流 (Execution Flow)

系统底层基于 **6 阶段异步流水线 (PipelineRunner)** 驱动，遵循 **「确定入口 → 委派/分发 → 执行 → 交付」** 链路：

1. **入口解析 (Route)**：
   - 显式指定：传入 `agent_id` / `agent_name` / `version_id`，或正文含 `@` 提及、进入专家模式时，直达目标专家；
   - 快捷下钻：点击查数结果操作胶囊时，自动直通 ChatBI 数据查询专家；
   - 默认兜底：未指定时直接加载默认主助手 `Main`（免去外层重度语义路由开销）。
2. **智能委派 (Delegation)**：
   - 仅限**已启用的平台系统智能体 (`is_system=True`)** 进入委派候选池（普通自定义智能体不参与自动委派）；
   - 主助手结合任务诉求，可直接作答，或调用 `sub_agent_call`（串行）/ `sub_agent_batch_call`（并行）委派子专家；内置防自委派、递归深度与权限安全门禁。
3. **执行分发 (Dispatcher)**：
   - 按引擎与能力精准路由至 **Knowledge** / **ChatBI (DataQuery)** / **Assistant** / **RAGFlow** / **OpenClaw** 执行器；
   - ChatBI 内部自主完成新查数、结果复用、上下文动作、元数据与澄清分诊。
4. **动态执行 (ReAct)**：
   - 基于 AgentScope「思考-行动-观察」循环，原生集成 SQL 语法护栏、HITL 人机协同审批确认、问答卡中断及浏览器会话面板联动。
5. **结果交付与合成 (Synthesis)**：
   - 动态委派由父级助手统一汇总输出；并行协同场景由独立的 Synthesizer 模型完成多专家答案聚合；全链路 SSE 流式下发正文、思考日志与引用溯源。

详见 [architech/design/chat/CHAT_FLOW.md](architech/design/chat/CHAT_FLOW.md) · [智能委派与专家直选设计](architech/design/AGENT_ROUTING_DESIGN.md)

---

## 📚 文档与架构 (Documentation)

| 文档                                                                                                                                       | 说明                                                           |
| ------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| [微信实战连载](https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzU3NzAwOTA0NA==&action=getalbum&album_id=4613921118301732865#wechat_redirect) | 架构分层、安装部署、智能体配置、ChatBI、工具箱、MCP            |
| [HOW_TO_INSTALL.md](HOW_TO_INSTALL.md)                                                                                                      | 安装部署与 FAQ                                                 |
| [architech/README.md](architech/README.md)                                                                                                  | 架构文档索引                                                   |
| [CHAT_FLOW.md](architech/design/chat/CHAT_FLOW.md)                                                                                          | 聊天端到端流程                                                 |
| [PROMPT_LAYERS.md](architech/design/chat/PROMPT_LAYERS.md)                                                                                  | 提示词分层与注入                                               |
| [AGENT_ROUTING_DESIGN.md](architech/design/AGENT_ROUTING_DESIGN.md)                                                                         | 智能委派与专家直选设计                                         |
| [EMBEDCHAT_ARCHITECTURE.md](architech/design/EMBEDCHAT_ARCHITECTURE.md)                                                                     | EmbedChat 前端架构、组件与 composable 索引                     |
| [mcp-business-integration-authentication-design.md](architech/design/mcp-business-integration-authentication-design.md)                     | MCP 业务集成认证总体架构、安全策略与调用流程                   |
| [mcp-platform-inbound-service-design.md](architech/design/mcp-platform-inbound-service-design.md)                                           | NanZi 平台级 MCP 对外服务、OAuth2 授权、管理页与元数据方法方案 |
| [api_integration_guide.md](docs/md/api_integration_guide.md)                                                                                | 服务端 V1 API 集成（Chat Completions、智能体直连）             |
| [embed_integration_guide.md](docs/md/embed_integration_guide.md)                                                                            | 嵌入式组件集成：Ticket 鉴权、PostMessage 协议与多语言示例      |
| [mcp_user_context_integration_guide.md](docs/md/mcp_user_context_integration_guide.md)                                                      | 自有 MCP UserContext 接入、JWKS 验签及 Python / Java 示例      |
| [mcp_echo_test_server.md](docs/md/mcp_echo_test_server.md)                                                                                  | 平台级 MCP Echo 测试服务创建、智能体挂载与认证诊断             |
| [code_canvas_and_workspace_guide.md](docs/md/code_canvas_and_workspace_guide.md)                                                            | 代码画布、工作区文件与执行 API                                 |
| [sandbox/docker/README.md](sandbox/docker/README.md)                                                                                        | Docker 安全沙箱预构建与运维指南（含排障工具链、`--dry-run` 与 `--list`） |
| [sandbox/k8s/README.md](sandbox/k8s/README.md)                                                                                              | K8s 沙箱预置镜像构建与运维指南（冷启动加速、`k8s_deploy` 运维与监控） |
| [FAQ 7.3.7 SSH 沙箱运行前提条件与连接排查](FAQ.md#737-ssh-沙箱运行前提条件与连接排查)                                                        | SSH 沙箱（`ssh` 策略）sshpass / openssh-client / known_hosts 前置依赖与报错对照 |
| [ai_agent_gating_contract.md](docs/md/ai_agent_gating_contract.md)                                                                          | Agent 门控契约                                                 |
| [tests/CHECKLIST.md](tests/CHECKLIST.md)                                                                                                    | 自动化测试验收清单                                             |
| [docs/release/](docs/release/) | 版本更新记录：v1.0.0 ~ v1.0.26 的 Release Notes 与微信版发布文案 |
| [docs/changelog/](docs/changelog/) | 月度变更日志（2026-09 / 2026-10） |

---

## 📂 项目结构 (Structure)

```text
.
├── app/                  # 后端核心代码 (FastAPI 异步架构)
│   ├── api/              # API 路由层 (Portal 运营端与 V1 客户端 REST/SSE 接口)
│   ├── core/             # 系统核心基础设施 (全局配置、数据库引擎、安全加密、生命周期)
│   ├── models/           # SQLAlchemy 2.x 数据库 ORM 实体模型
│   ├── schemas/          # Pydantic 契约与 DTO 数据校验模型
│   ├── services/         # 核心业务服务层 (鉴权、模型管理、ChatBI、RAG、MCP 调度)
│   │   └── ai/           # 🤖 AI 编排中心 (AgentScope 运行器、OpenClaw 执行器、意图分发器)
│   └── utils/            # 通用工具库 (加解密、向量算子、数据转换与辅助工具)
├── frontend/             # 前端工程 (Vue 3 + Vite + TypeScript + Tailwind CSS)
│   └── src/
│       ├── api/          # 前端接口请求层与后端契约映射
│       ├── views/        # 业务页面 (控制台、智能体编排、ChatBI、知识库、技能中心等)
│       ├── components/   # 通用 UI 组件与聊天流式卡片
│       ├── composables/  # Vue 组合式状态逻辑 (SSE 流式会话、权限管理)
│       └── router/       # 动态路由与菜单权限控制
├── .agent/               # Agent 自动化开发技能与工作流体系 (opsx、dev-skills 等)
├── architech/            # 顶层架构设计、契约规范与系统提示词 (Prompts) 管理中心
├── data/                 # 平台持久化运行数据 (工作区、沙箱运行时、技能资产、文件上传)
├── db-prod/              # MySQL 历史版本迁移与 SQL 升级脚本 (V0-VNN)
├── db-prod-pg/           # PostgreSQL 基线与幂等版本迁移体系 (V0-VNN)
├── docker/               # 容器化镜像构建方案与 docker-compose 一键启动编排
├── docs/                 # 项目架构文档、发布记录 (Release Notes) 与品牌设计规范
├── html/                 # 平台单页产品落地宣传页 (Landing Page)
├── k8s_deploy/           # 云原生生产级 Kubernetes 编排清单与沙箱隔离集群运维套件
├── sandbox/              # 📦 运行时代码沙箱运维目录 (docker/k8s)
├── scripts/              # 运维/开发辅助脚本 (一键开发启动、数据同步、重部署工具)
├── tests/                # 自动化测试套件 (Pytest) 与测试验收清单 (CHECKLIST.md)
├── dev.sh                # 🛠️ 本地一键开发启动、热编译与前后端进程启停运维脚本
├── env.example           # ⚙️ 全局环境变量与系统核心敏感配置示例模板
├── requirements.txt      # 📦 后端 Python 核心运行时依赖清单 (Python 3.11)
└── pytest.ini            # 🧪 自动化测试套件运行与断言配置
```

#### 📌 根目录关键脚本与配置文件说明

| 文件                                          | 类型       | 核心职责说明                                                                                                                    |
| :-------------------------------------------- | :--------- | :------------------------------------------------------------------------------------------------------------------------------ |
| [`dev.sh`](dev.sh)                           | Shell 脚本 | **本地一键开发运维总控**：支持前后端并行启动、热编译重载、前台/后台运行模式切换、环境探测与进程优雅启停。                 |
| [`sandbox/docker/build-docker-sandbox-image.sh`](sandbox/docker/build-docker-sandbox-image.sh) | Shell 脚本 | **Docker 代码安全沙箱预构建**：提前拉取并构建带安全隔离的 Python 3.11 沙箱镜像，大幅加速 Agent 动态执行代码时的启动速度。 |
| [`env.example`](env.example)                 | 配置模板   | **全局环境变量基准模板**：包含 MySQL/PostgreSQL、Redis Stack、JWT/加密私钥、模型 API 端点等核心运行参数。                 |
| [`requirements.txt`](requirements.txt)       | 依赖配置   | **后端运行时依赖包清单**：基于 Python 3.11 的核心第三方库依赖定义（FastAPI、AgentScope、SQLAlchemy、Redis 等）。          |
| [`pytest.ini`](pytest.ini)                   | 测试配置   | **自动化测试套件配置**：定义 Pytest 用例过滤规则、异步标记、控制台日志输出与测试运行行为。                                |

---

## 🚀 快速开始

### 🐳 Docker 部署 (推荐)

**1. 配置环境**

```bash
cd docker
cp ../env.example .env   # 配置数据库、Redis、ENCRYPTION_KEY 等
```

平台主库默认使用 MySQL；如需使用 PostgreSQL，编辑 `docker/.env`：

```dotenv
DATABASE_TYPE=postgresql
POSTGRES_HOST=host.docker.internal
POSTGRES_PORT=5432
POSTGRES_DB=nanzi_ai_agent_platform
POSTGRES_USER=postgres
POSTGRES_PASSWORD=<password>
```

容器中的主库 Host 不能填写 `localhost` 或 `127.0.0.1`，应使用宿主机地址、
`host.docker.internal` 或 Docker 网络中的服务名。详细初始化步骤见
[HOW_TO_INSTALL.md](HOW_TO_INSTALL.md) 和 [db-prod-pg/README.md](db-prod-pg/README.md)。

**主库初始化**

MySQL 使用 `db-prod/apply-sql.sh`；PostgreSQL 使用独立的幂等迁移入口：

```bash
# 返回项目根目录执行
cd ..
./db-prod-pg/apply-sql.sh
```

该脚本会按 `db-prod-pg/` 中当前存在的 `V0`～`V14` 版本顺序执行 PostgreSQL 迁移，并在首次初始化后询问是否创建管理员。以后新增迁移时，以该目录实际文件为准，不要把 PostgreSQL 迁移和 `db-prod/` 的 MySQL 迁移混用。
PostgreSQL 不使用 MySQL 的 `INIT-USER-ADMIN.sql` 固定凭证；如需手动维护管理员，可执行：

```bash
./db-prod-pg/create-admin-user.sh
./db-prod-pg/create-admin-key.sh
./db-prod-pg/reset-admin-password.sh
```

**2. 构建镜像并导出 tar**

| 脚本                     | 目标环境                        |
| :----------------------- | :------------------------------ |
| `./build_linux_x86.sh` | x86_64 Linux 服务器（最常见）   |
| `./build_linux_arm.sh` | ARM64 Linux（鲲鹏 / Ampere 等） |
| `./build_native.sh`    | 本机原生架构，仅用于本地试跑    |

```bash
# 若上一步返回了项目根目录，先进入 docker 目录
cd docker
# 生产环境（x86 服务器）— Mac 上打 x86 包也用此脚本
./build_linux_x86.sh
```

产物输出至 **`docker/release/`**，例如 `nanzi-ai-agent_linux-amd64_20250527.tar`。离线部署可在目标机执行 `docker load -i docker/release/xxx.tar`。

> Mac（Apple Silicon）部署到 x86 服务器时，务必使用 `build_linux_x86.sh`，不要用 `build_native.sh`。首次跨平台构建拉取基础镜像时可能较长时间无新日志，属正常现象。

**若提示 `docker buildx` 不可用**（Homebrew docker + Colima 常见，`cli-plugins` 仍指向已卸载的 Docker Desktop）：

```bash
cd docker
./install-buildx.sh
./build_linux_x86.sh
```

详见 [docker/README.md](docker/README.md) · [docker/README_EN.md](docker/README_EN.md)

**3. 启动服务**

```bash
./start-nanzi-ai-agent.sh
```

### 🛠️ 开发与部署工具

#### 1. 本地一键开发联调 (强烈推荐)

对于日常本地开发，推荐使用项目根目录下的一键集成脚本：

```bash
./dev.sh
```

该脚本首次运行会自动检测并安装 `uv`，准备 Python 3.11、创建 `.venv` 并安装后端依赖；后续仅在 `requirements.txt` 变化时更新依赖。随后脚本会停止旧的 `API_SERVICE_PORT` 进程（默认端口 `8001`）、编译前端（跳过类型检查以提速）并以前台 `reload` 模式拉起后端 FastAPI 服务，您可以在当前终端中实时查看联调日志与输出。

如需后台运行，可使用以下生命周期命令：

```bash
# 后台启动，PID 保存到 .dev-server.pid
./dev.sh -d

# 查看 PID、端口监听和 /health 健康状态
./dev.sh status

# 优雅停止后台服务，超时后自动强制停止
./dev.sh stop
```

`status` 和 `stop` 不会重新安装依赖或编译前端；端口监听探测优先使用 `lsof`，缺失时自动回退到 `ss`/`fuser`。脚本可识别以绝对/相对 `.venv` 路径或 `python3 -m uvicorn` 等形态启动的本项目 Uvicorn；若仍无法确认归属（或确实被其他进程占用），会列出监听 PID 及命令行并拒绝误杀，便于人工核对。

启动顶部还会打印 uv、Python 目标版本、虚拟环境、PyPI 镜像、`DATABASE_TYPE`、数据库地址和 Redis 地址等配置摘要；数据库和 Redis 密码不会单独打印。这些信息仅用于确认当前配置，不代表数据库或 Redis 连通性测试已经通过。

> **运行前的环境准备（`.env`）**：脚本首次运行前必须先编辑 `.env` 配置文件。项目根目录提供了模板 `env.example`，请先基于它创建 `.env` 并填写为你的实际环境：
>
> ```bash
> cp env.example .env
> ```
>
> 然后按需修改 `.env` 中的关键项：
>
> - **数据库**：`DATABASE_TYPE`（`mysql` 默认 / `postgresql`），以及对应的 `MYSQL_*` 或 `POSTGRES_*` 主机、端口、库名、账号与密码；
> - **Redis**：`REDIS_HOST`、`REDIS_PORT`、`REDIS_DB`、`REDIS_PASSWORD`（无密码时留空）；
> - **任务调度**：`TASK_SCHEDULER_ENABLED`（默认 `true`）；多节点部署时只在一个节点开启，其他 API 节点设为 `false`；
> - **加密密钥**：`ENCRYPTION_KEY`（API Key 的对称加密密钥，可保留模板默认值，生产环境务必更换为独立的 Fernet Key）；
> - **可选集成**：SSO、RAGFlow、Jira 等信息按需填写。

一键脚本仍需要本机具备 Node.js/npm，并且需要提前准备 `.env`、数据库和 Redis；uv、Python 与 Python 依赖的首次下载需要网络。若 PyPI 镜像需要调整，可通过 `PYPI_INDEX_URL` 覆盖默认的清华镜像地址。

---

## 🤝 贡献指南

1. **分支规范**: 基于 `main` 分支开发，功能分支命名格式 `feature/your-feature-name`。
2. **提交信息**: 必须使用 **中文** 编写 Commit Message，清晰描述变更内容。
3. **测试验收**: 新增功能时，请更新 `tests/CHECKLIST.md`。

---

## 💬 联系与交流

如果您在使用过程中有任何疑问、功能建议，或者想要获取更多技术资讯，欢迎扫码关注我们的微信公众号并私信我们；亦可阅读 [NanZi 开源智能体平台实战连载](https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzU3NzAwOTA0NA==&action=getalbum&album_id=4613921118301732865#wechat_redirect)：

<table>
  <tr>
    <td align="center">
      <img src="docs/images/weixin.png" alt="微信公众号" width="200" /><br/>
      <sub>微信公众号</sub>
    </td>
  </tr>
</table>

微信群人数已超过 200 人，无法扫码直接加入；请关注公众号并私信我们，我们会邀请您入群。私信也可获取平台免费体验账号和地址。

---

## 💖 支持与赞赏

NanZi AI 智能体平台是一个完全开源且持续迭代演进的项目。如果本项目在学习、工作或业务落地中对您有所帮助，欢迎请作者喝杯咖啡 ☕！

您的每一份支持，都是激励项目持续打磨架构、扩展核心功能与维护高质量文档的巨大动力。衷心感谢所有支持开源的小伙伴！

<div align="center">
  <img src="docs/images/donate.png" alt="微信赞赏支持" width="220" /><br/>
  <sub>微信赞赏支持（作者 NanZi）</sub>
</div>

---

## ⭐ Star 趋势 (Star History)

<a href="https://star-history.com/#RandyChen1985/nanzi-ai-agent-platform&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=RandyChen1985/nanzi-ai-agent-platform&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=RandyChen1985/nanzi-ai-agent-platform&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=RandyChen1985/nanzi-ai-agent-platform&type=Date" />
  </picture>
</a>

---

## 📄 许可证

本项目采用 MIT 开源许可证，允许自由使用、复制、修改、合并、发布、分发、再许可及销售本软件副本。

---

Copyright © 2025-2026 Randy Chen <cexlong@gmail.com>. All Rights Reserved.
