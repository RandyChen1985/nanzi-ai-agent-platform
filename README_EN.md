> **Project Notice**  
> This is a **personal open-source** project for learning and exchange, licensed under [MIT](LICENSE) and free to redistribute.  
> The original name “Yunshu (云枢)” conflicted with other enterprise projects; it has been renamed to “NanZi” to avoid confusion.  
> “NanZi” comes from my long-used online handle, from the Chinese idiom “孜孜不倦” (diligent and tireless), reflecting continuous learning and evolution in AI.

# NanZi AI Agent Platform (智能体平台)

[简体中文](README.md) | **English**

> **Enterprise-grade AI Agent Orchestration and Execution Platform**  
> *Connect Data. Orchestrate Intelligence.*

[![Python](https://img.shields.io/badge/Python-3.11-blue.svg?logo=python&logoColor=white)](https://www.python.org/) [![AgentScope](https://img.shields.io/badge/AgentScope-2.x-7C3AED.svg)](https://github.com/agentscope-ai/agentscope) [![FastAPI](https://img.shields.io/badge/FastAPI-0.109%2B-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/) [![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.x-D71F00.svg?logo=sqlalchemy&logoColor=white)](https://www.sqlalchemy.org/) [![MySQL](https://img.shields.io/badge/MySQL-Supported-4479A1.svg?logo=mysql&logoColor=white)](https://www.mysql.com/) [![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supported-4169E1.svg?logo=postgresql&logoColor=white)](https://www.postgresql.org/) [![Apache Doris](https://img.shields.io/badge/Apache%20Doris-Ready-FF6A00.svg?logo=apachedoris&logoColor=white)](https://doris.apache.org/) [![ClickHouse](https://img.shields.io/badge/ClickHouse-Ready-FFCC00.svg?logo=clickhouse&logoColor=black)](https://clickhouse.com/) [![Redis](https://img.shields.io/badge/Redis-Active-DC382D.svg?logo=redis&logoColor=white)](https://redis.io/) <br/>
[![Vue](https://img.shields.io/badge/Vue-3.x-4FC08D.svg?logo=vue.js&logoColor=white)](https://vuejs.org/) [![TailwindCSS](https://img.shields.io/badge/Tailwind-3.x-38B2AC.svg?logo=tailwind-css&logoColor=white)](https://tailwindcss.com/) [![Docker](https://img.shields.io/badge/Docker-Ready-2496ED.svg?logo=docker&logoColor=white)](https://www.docker.com/) [![Kubernetes](https://img.shields.io/badge/Kubernetes-Native-326CE5.svg?logo=kubernetes&logoColor=white)](https://kubernetes.io/) [![MCP](https://img.shields.io/badge/MCP-Supported-orange.svg?logo=anthropic)](https://modelcontextprotocol.org/) [![License](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)

> 📖 **Hands-on series** (Chinese): [NanZi Open-Source Agent Platform Series](https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzU3NzAwOTA0NA==&action=getalbum&album_id=4613921118301732865#wechat_redirect) — architecture · install · agent setup · ChatBI · toolbox · MCP
>
> 🌐 **Live demo**: follow our WeChat Official Account and send a direct message for a free trial account and URL. See [Contact & Community](#-contact--community) below

![Promo](docs/images/nanzi-platform-promo-16x9.png)
![Overview](docs/images/nanzi-platform-overview-16x9.png)

https://github.com/user-attachments/assets/f9635413-3102-4388-869d-53e1b3fefd0b

**NanZi AI Agent Platform** is an AI intelligence center purpose-built for complex enterprise scenarios.

> In one line: **conversation orchestration → data & knowledge retrieval → secure execution → open integration → governance & audit**, all on one platform. Details in [Core Capabilities](#-core-capabilities) below.

*   💬 **Dialogue & Orchestration**: Defaults to `Main` with intelligent delegation; expert mode / `@mention` / multi-agent synthesis; tool preflight, `ask_user_question` cards, Todo lists, and skill auto-scan with permission suspend/resume.
*   🌐 **Execution & Observability**: Five sandbox policies (`Local` / `Docker` / `K8s` / `E2B` / `SSH`) with same-path/subPath workspace mounting and idle reaping; persistent browser sessions with a live takeover drawer; streaming code canvas and artifact publishing; four-dimension context breakdown with two-stage compaction.
*   🧠 **Data & Knowledge**: ChatBI metadata inspection, SQL self-healing with `sql_plan`, golden report subscriptions; RAG knowledge hub with recall testing and citation injection; LTM preferences and 30-day memory TTL.
*   🔌 **Integration & Openness**: Outbound MCP forwards user identity; inbound Platform MCP (OAuth2 service desk); Embed Chat SDK with tenant isolation and watermarking; standard V1 APIs.
*   ⏰ **Automation & Governance**: Cron / scheduled / interval tasks with multi-channel delivery (WeCom, DingTalk, Feishu, Email, Webhook, Inbox); end-to-end Trace with CSV/Excel export; prompt factory versioning and draft audit.

---

## 🏛️ Architecture

![Architecture](docs/images/nanzi-platform-architecture-16x9.png)

---

## 🖼️ Interface Snapshots

> Real product screenshots. The left column is for everyday use, the right column is for building and governing agents on the platform.

| 🧭 Everyday | 🛠️ Build & Govern |
| :---: | :---: |
| **💬 AI Chat**<br/>Go straight to an expert: `@` to pick an agent, `/` to invoke a skill, with smart delegation and auto-approval<br/><img src="docs/snapshot/chat.png" width="100%" alt="AI Chat" /> | **🤖 Agent Hub**<br/>Card-based expert management with tool/skill quotas and publish state at a glance<br/><img src="docs/snapshot/agent-management.png" width="100%" alt="Agent Hub" /> |
| **🏠 My Workbench**<br/>Today's to-dos, recent activity, my resources and favourite assistants in one place<br/><img src="docs/snapshot/workbench.png" width="100%" alt="My Workbench" /> | **⚡ Skill Studio**<br/>Platform / mine / pending-review / published skills flowing through four states, toggled in one click<br/><img src="docs/snapshot/skills-management.png" width="100%" alt="Skill Studio" /> |
| **🗂️ Workspace**<br/>Uploads, generated reports and session artifacts managed together, ready to open<br/><img src="docs/snapshot/workspace.png" width="100%" alt="Workspace" /> | **🔌 MCP Toolset**<br/>External services over SSE / Streamable HTTP, with tools auto-discovered and bound to agents<br/><img src="docs/snapshot/mcp.png" width="100%" alt="MCP Toolset" /> |
| **⏰ Scheduled Tasks**<br/>Task list and run history, with periodic inspection and report subscriptions<br/><img src="docs/snapshot/task.png" width="100%" alt="Scheduled Tasks" /> | **📚 Knowledge Base**<br/>Knowledge overview, recent updates, health checks and RAGFlow engine quota<br/><img src="docs/snapshot/knowledge-manage.png" width="100%" alt="Knowledge Base" /> |
| **👤 Profile Center**<br/>Account details, API keys, password rotation reminders and permission self-check<br/><img src="docs/snapshot/personal.png" width="100%" alt="Profile Center" /> | **📊 System Overview**<br/>API success rate, token consumption, tool-call distribution and latency trends<br/><img src="docs/snapshot/dashboard.png" width="100%" alt="System Overview" /> |
| **🎛️ Dual-Mode UI**<br/>User mode keeps only tasks and knowledge; professional mode unlocks the full workbench<br/><img src="docs/snapshot/user_model.png" width="100%" alt="Dual-Mode UI" /> | **⚙️ System Settings & Diagnostics**<br/>Model management, parameter config, branding, diagnostics and trace timeline<br/><img src="docs/snapshot/system.png" width="100%" alt="System Settings" /> |

---

## 🔥 Latest Updates

> Weekly release cadence; current version **v1.0.26** (2026-12-06). Full history: [release notes](docs/release/) (v1.0.0 – v1.0.26) · [monthly changelog](docs/changelog/)

| Version | Date | Highlights |
| :--- | :--- | :--- |
| **v1.0.26** | 2026-12-06 | **Team Spaces**: directory-level ACL with inheritance, AI read/write into team directories, history rollback; **sandbox & skill pipeline consolidation**: zero-copy read-only skill mounts and sandbox identity reduced to "user + user permissions"; mobile responsive rework across 13 pages plus PWA |
| **v1.0.25** | 2026-11-29 | Under-the-hood work: rebuilt HITL confirmation persistence/recovery, closed five privilege-escalation and escape paths, turned tests and type checks into real gates; added MCP tool-definition change tracking, sandbox ops drawer, and upgrade detection |
| **v1.0.24** | 2026-11-22 | Structured credentials, text-to-image / image-to-image, platform-wide announcements, shareable workspace file links, conversational task-scheduling form; frontend type errors and backend known-failure baseline both cleared |

---

## 🌟 Core Capabilities

![NanZi Core Capabilities Matrix](docs/images/core.png)

> Organized along six lines: orchestration → data → knowledge → execution → integration → governance. Setup and troubleshooting details live in [HOW_TO_INSTALL.md](HOW_TO_INSTALL.md) and [FAQ.md](FAQ.md).

### 1. 🧠 Multi-Engine & Intelligent Orchestration
*   **Intelligent delegation**: Requests without an agent go to the default `Main`, which answers directly or delegates to authorized experts via `sub_agent_call` / `sub_agent_batch_call` — no outer semantic-routing LLM.
*   **Direct expert selection**: Expert mode, `agent_id`, or `@mention` loads the chosen agent directly; that expert can still delegate sub-agents.
*   **AgentScope ReAct**: Assistant / ChatBI / Knowledge run on AgentScope Agent + Toolkit with permission suspend/resume.
*   **Main assistant extras**: Tool preflight, skill auto-scan, and an anti–business-data hallucination guard with one-click ChatBI switch; supports DeepSeek-R1 / Kimi thinking models with 6-tier `reasoning_effort`.
*   **Managed engines**: Connect RAGFlow-hosted agents for retrieval and streaming dialogue; OpenClaw🦞 passes `AUTH_CONTEXT` (identity, channel, accessible datasets) for tenant isolation.

### 2. 📊 Enterprise ChatBI & Self-Healing Analytics
*   **Text-to-SQL loop**: Metadata injection, schema gates, and layered SQL guards over natural language.
*   **Self-healing & sql_plan**: Automatic SQL repair rounds; high-risk queries emit structured `<sql_plan>` cards first.
*   **Metadata governance**: Zero-Token periodic warehouse health checks plus runtime error feedback; detects dropped tables/columns and type drift with human-in-the-loop calibration, diff audit, and alerts. Glossary answers are grounded in authorized schemas, never invented fields.
*   **Case library & Data Portal**: Audited experience base with dynamic Few-Shot injection; `/dataset_portal` builds permission-aware dataset navigation and follow-ups.
*   **Continuous analysis to delivery**: Result stacks support references, conditional drill-down, and mixed-task sequences; one-click business briefs or conversion into Golden Report subscriptions with threshold, deviation, consecutive-hit, and no-data alerts.
*   **Data sources**: Visual Oracle / ClickHouse / MySQL management, DDL capture, connection-alias validation, golden report stash, and direct physical SQL execution.

### 3. 📚 Knowledge Enhancement & Long-Term Memory (RAG & Memory)
*   **Knowledge workbench**: Tree document management, slice preview, recall testing, semantic merge, lifecycle audit.
*   **Knowledge executor**: Auto `search_knowledge_base` prefetch, citation cards injected during ReAct, and interception of uncited answers on empty recall.
*   **Long-term memory**: LTM preference injection plus `memory_search` over session/daily summaries; the Memory Console handles vector ops and governance; Redis session memory and compaction logs retain for 30 days.

### 4. 🛡️ Secure Execution & Runtime Observability
*   **Five sandbox policies**: `Local` / `Docker` / `K8s` / `E2B` / `SSH`. K8s launches isolated Pods through the K8s API, so production clusters need no Docker Socket mount (dependencies and error mapping: [FAQ 7.3.7](FAQ.md#737-ssh-沙箱运行前提条件与连接排查)).
*   **Workspace & code canvas**: Same-path / `subPath` mounting into containers and Pods with logical-to-physical path mapping; run, preview, and save files straight from the canvas.
*   **Lifecycle & status console**: 30-minute idle reaper and graceful shutdown cleanup; the input popover aggregates sandbox state, Pod/container ID, live second-by-second uptime, and start/stop controls.
*   **Browser automation & takeover**: Server-side persistent sessions with a full toolkit (navigation, click, input, human-like dragging, upload, screenshots, multi-tabs); the right-side drawer streams snapshots and accepts manual takeover.
*   **Context budget & compaction**: Four-tier Token breakdown (System Prompt / Tools Schema / Memory / Current Turn) with two-stage structured compaction at the watermark and multimodal tag preservation.

### 5. 🔌 Bi-Directional Open Integration
*   **MCP outbound**: Calling external MCP tools automatically forwards authenticated user context (identity, role, tenant, data scope) for downstream isolation and audit.
*   **MCP inbound**: The platform is a native MCP resource server with OAuth2 auth and a Service Desk, letting Cursor, Claude Desktop, and third-party agents discover and invoke governed agents, conversations, and metadata.
*   **Embedded (Embed)**: The Chat SDK embeds into enterprise systems with existing auth, tenant isolation, granular RBAC, and window watermarking.
*   **Open APIs**: A standard V1 API suite lets external systems trigger agent orchestration and execution.

### 6. ⚙️ Platform Governance & Security Audit
*   **Task Center & delivery**: APScheduler with Redis execution locks for Cron / scheduled / interval jobs, plus multi-channel push (WeCom, DingTalk, Feishu, Email, Webhook, In-App Inbox) with thinking-stream stripping and overflow protection.
*   **Permissions & sign-in**: User / role / menu / element-level RBAC; LDAP, AD, local passwords, API keys, and SSO coexist, with scheduled directory-user sync.
*   **Security audit**: Sign-in and 2FA attempts are fully logged (filterable, statisticable, CSV-exportable); audit logs mask passwords and API keys; Embed windows support screenshot-proof watermarking.
*   **Models & prompts**: Built-in presets for OpenAI, Azure, DeepSeek, Kimi, Zhipu GLM, SiliconFlow, DashScope, Volcengine Ark, Ollama; the Prompt Factory (`architech/prompts/`) versions system prompts and drafts.
*   **Trace & export**: Trace timelines cover decision chains, tool calls, and SQL plans; query results export to CSV/Excel (utf-8-sig).

---

## 🔄 Execution Flow

The system is powered by a **6-stage asynchronous pipeline (PipelineRunner)**, following the **Entry Resolution → Delegation/Dispatch → Execution → Delivery/Synthesis** flow:

1.  **Entry Resolution (Route)**:
    *   **Explicit Selection**: When `agent_id`, `agent_name`, `version_id`, `@mention`, or Expert Mode is specified, it directly loads the targeted expert;
    *   **Quick Follow-up**: Clicking quick-action capsules on ChatBI result cards automatically routes to the DataQuery expert;
    *   **Default Fallback**: Without explicit targets, it directly loads the default `Main` assistant (eliminating outer semantic router overhead).
2.  **Intelligent Delegation**:
    *   Only **enabled system agents (`is_system=True`)** are eligible for the delegation candidate pool (custom agents do not participate in automated delegation);
    *   Main evaluates the request to answer directly or delegate subtasks via `sub_agent_call` (serial) / `sub_agent_batch_call` (parallel), guarded by self-delegation, recursion depth, and permission policies.
3.  **Dispatcher**:
    *   Accurately routes to **Knowledge** / **ChatBI (DataQuery)** / **Assistant** / **RAGFlow** / **OpenClaw** executors based on engine type and capabilities;
    *   ChatBI handles new data query, result reuse, contextual actions, metadata inspection, and clarification triage internally.
4.  **ReAct Execution**:
    *   AgentScope "Think-Act-Observe" reasoning loop natively integrated with SQL syntax safety guards, HITL human-in-the-loop approvals, user question card interruptions, and browser session panel live events.
5.  **Delivery & Synthesis**:
    *   Dynamic delegation is consolidated and output by the parent assistant; multi-agent parallel collaboration is aggregated via a dedicated Synthesizer model; full SSE streaming delivers content, reasoning traces, logs, and citations.

See [CHAT_FLOW.md](architech/design/chat/CHAT_FLOW.md) · [Intelligent delegation and expert selection](architech/design/AGENT_ROUTING_DESIGN.md)

---

## 📚 Documentation

| Doc | Description |
|-----|-------------|
| [WeChat series (CN)](https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzU3NzAwOTA0NA==&action=getalbum&album_id=4613921118301732865#wechat_redirect) | Architecture, install, agent setup, ChatBI, toolbox, MCP |
| [HOW_TO_INSTALL.md](HOW_TO_INSTALL.md) | Installation & FAQ |
| [architech/README.md](architech/README.md) | Architecture index |
| [CHAT_FLOW.md](architech/design/chat/CHAT_FLOW.md) | End-to-end chat flow |
| [PROMPT_LAYERS.md](architech/design/chat/PROMPT_LAYERS.md) | Prompt layering |
| [AGENT_ROUTING_DESIGN.md](architech/design/AGENT_ROUTING_DESIGN.md) | Intelligent delegation and expert selection |
| [api_integration_guide.md](docs/md/api_integration_guide.md) | Server-side V1 API integration (Chat Completions) |
| [embed_integration_guide.md](docs/md/embed_integration_guide.md) | Embeddable widget (iframe/SDK): ticket auth, PostMessage protocol, Java/Python/Go/Vue/React examples |
| [code_canvas_and_workspace_guide.md](docs/md/code_canvas_and_workspace_guide.md) | Code Canvas, workspace files, and execution API |
| [sandbox/docker/README.md](sandbox/docker/README.md) | Docker sandbox prebuild & ops guide (troubleshooting toolchain, `--dry-run`, `--list`) |
| [sandbox/k8s/README.md](sandbox/k8s/README.md) | K8s sandbox prebuilt image guide (cold-start speedup, `k8s_deploy` ops & monitoring) |
| [ai_agent_gating_contract.md](docs/md/ai_agent_gating_contract.md) | Agent gating contract |
| [tests/CHECKLIST.md](tests/CHECKLIST.md) | Test checklist |
| [docs/release/](docs/release/) | Release notes for v1.0.0 – v1.0.26 (incl. WeChat release copy) |
| [docs/changelog/](docs/changelog/) | Monthly changelog (2026-09 / 2026-10) |

---

## 📂 Project Structure

```text
.
├── app/                  # Backend core code (FastAPI async architecture)
│   ├── api/              # API router layer (Portal admin & Client V1 REST/SSE APIs)
│   ├── core/             # Core infrastructure (Config, DB engine, security, lifecycle)
│   ├── models/           # SQLAlchemy 2.x ORM data models
│   ├── schemas/          # Pydantic schemas & DTO validation models
│   ├── services/         # Business services (Auth, Models, ChatBI, RAG, MCP dispatch)
│   │   └── ai/           # 🤖 AI Orchestration (AgentScope Runners, OpenClaw executor & dispatch)
│   └── utils/            # General utilities (Crypto, vector operators, helpers)
├── frontend/             # Frontend project (Vue 3 + Vite + TypeScript + Tailwind CSS)
│   └── src/
│       ├── api/          # Frontend API requests & backend contract mappings
│       ├── views/        # Page views (Dashboard, Agent Studio, ChatBI, KB, Skill Center)
│       ├── components/   # Shared UI components & streaming chat cards
│       ├── composables/  # Vue composable hooks (SSE stream sessions, auth)
│       └── router/       # Dynamic routing & permission control
├── .agent/               # Agent-specific dev skills & workflow configs (opsx, dev-skills)
├── architech/            # High-level architecture specs, schemas & System Prompts
├── data/                 # Platform persistent data (Workspaces, sandbox, skills, uploads)
├── db-prod/              # MySQL migrations & SQL upgrade scripts (V0-VNN)
├── db-prod-pg/           # PostgreSQL baseline & idempotent migrations (V0-VNN)
├── docker/               # Containerization & one-click Docker-compose deployment
├── docs/                 # Project documentation, Release Notes & brand design guidelines
├── html/                 # Standalone product landing page
├── k8s_deploy/           # Cloud-native Kubernetes manifests & sandbox cluster ops suite
├── sandbox/              # 📦 Runtime code sandbox ops directory (docker/k8s)
├── scripts/              # Devops auxiliary scripts (one-click run, data sync, redeploy)
├── tests/                # Automated test suites (Pytest) & checklists (CHECKLIST.md)
├── dev.sh                # 🛠️ Local one-click dev bootstrap, live reload & service manager
├── env.example           # ⚙️ Baseline global environment & sensitive configuration template
├── requirements.txt      # 📦 Backend Python runtime dependency list (Python 3.11)
└── pytest.ini            # 🧪 Automated test suite runner & assertion configuration
```

#### 📌 Root Scripts & Core Configuration Files

| File | Type | Description |
| :--- | :--- | :--- |
| [`dev.sh`](dev.sh) | Shell Script | **Local Dev & Ops Manager**: Supports concurrent backend/frontend startup, hot reload, foreground/daemon modes, environment detection, and graceful process management. |
| [`sandbox/docker/build-docker-sandbox-image.sh`](sandbox/docker/build-docker-sandbox-image.sh) | Shell Script | **Docker Sandbox Prebuild**: Pulls and builds the isolated Python 3.11 security code-execution sandbox image in advance to accelerate Agent tool executions. |
| [`env.example`](env.example) | Config Template | **Global Environment Template**: Covers MySQL/PostgreSQL, Redis Stack, JWT/encryption keys, LLM API keys, and platform ports. |
| [`requirements.txt`](requirements.txt) | Dependencies | **Backend Python Dependencies**: Core runtime packages for Python 3.11 (FastAPI, AgentScope, SQLAlchemy, Redis, etc.). |
| [`pytest.ini`](pytest.ini) | Test Config | **Pytest Test Configuration**: Rules for test discovery, async test markers, logging, and test execution behavior. |

---

## 🚀 Quick Start

### 🐳 Docker Deployment (Recommended)

**1. Configure environment**
```bash
cd docker
cp ../env.example .env   # DB, Redis, ENCRYPTION_KEY, etc.
```

**2. Build image and export tar**

| Script | Target |
| :--- | :--- |
| `./build_linux_x86.sh` | x86_64 Linux servers (most common) |
| `./build_linux_arm.sh` | ARM64 Linux (Kunpeng / Ampere, etc.) |
| `./build_native.sh` | Host native arch — local testing only |

```bash
# Production (x86) — also use this on Mac when deploying to x86 servers
./build_linux_x86.sh
```

Artifacts are written to **`docker/release/`**, e.g. `nanzi-ai-agent_linux-amd64_20250527.tar`. On the target host: `docker load -i docker/release/xxx.tar`.

> On Apple Silicon Macs deploying to x86 servers, use `build_linux_x86.sh`, not `build_native.sh`. The first cross-platform build may take a long time with little console output while base images are pulled.

**If `docker buildx` is unavailable** (common with Homebrew `docker` + Colima when `~/.docker/cli-plugins/docker-buildx` still points at uninstalled Docker Desktop):

```bash
cd docker
./install-buildx.sh
./build_linux_x86.sh
```

More details: [docker/README.md](docker/README.md) (Chinese) · [docker/README_EN.md](docker/README_EN.md) (English).

**3. Start services**
```bash
./start-nanzi-ai-agent.sh
```

### 🛠️ Development & Deployment Tools

#### 1. One-Click Local Development (Highly Recommended)
For daily local development, it is highly recommended to use the integration script at the repository root:
```bash
./dev.sh
```
On the first run, this script automatically detects and installs `uv`, prepares Python 3.11, creates `.venv`, and installs backend dependencies. Later runs only refresh dependencies when `requirements.txt` changes. It then terminates stale processes on the `.env`-configured `API_SERVICE_PORT` (default `8001`), compiles frontend assets (skipping type-checks for speed), and launches the FastAPI backend service in `reload` mode. You can monitor live logs directly in your active terminal.

For background development, use the lifecycle commands below:

```bash
# Start in the background; the PID is saved to .dev-server.pid
./dev.sh -d

# Check the PID, listening port, and /health status
./dev.sh status

# Gracefully stop the background service, then force-stop after the timeout
./dev.sh stop
```

`status` and `stop` never reinstall dependencies or rebuild the frontend. Port probing prefers `lsof` and falls back to `ss`/`fuser` when `lsof` is absent. The script recognizes this project's Uvicorn started via an absolute or relative `.venv` path, or as `python3 -m uvicorn`; if ownership still cannot be confirmed (or the port is genuinely held by another process), it lists the listening PID and command line and refuses to kill it so the situation can be inspected manually.

The startup banner also prints uv, Python target version, virtual environment, PyPI mirror, `DATABASE_TYPE`, database address, and Redis address information. Database and Redis passwords are not printed as separate fields. These values only describe the active configuration; they do not verify database or Redis connectivity.

The one-click script still requires Node.js/npm, and `.env`, database, and Redis must be prepared separately. The first uv, Python, and Python dependency downloads require network access. Set `PYPI_INDEX_URL` to override the default Tsinghua PyPI mirror when needed.

---

## 🤝 Contributing

1.  **Branching Policy**: Develop based on `main`. Feature branches should be named `feature/your-feature-name`.
2.  **Commit Message**: Commit messages must be written in **Chinese**, clearly describing your changes.
3.  **Verification**: Update `tests/CHECKLIST.md` when introducing new features.

---

## 💬 Contact & Community

If you have any questions, feature suggestions, or need further technical updates, please scan the QR code below to follow our WeChat Official Account and send us a direct message. You can also read the [NanZi Open-Source Agent Platform Series](https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzU3NzAwOTA0NA==&action=getalbum&album_id=4613921118301732865#wechat_redirect) (Chinese):

<table>
  <tr>
    <td align="center">
      <img src="docs/images/weixin.png" alt="WeChat Official Account" width="200" /><br/>
      <sub>WeChat Official Account</sub>
    </td>
  </tr>
</table>

Our WeChat community group has more than 200 members and can no longer be joined by scanning a QR code. Please follow the Official Account and send us a direct message — we will invite you into the group. You can also request a free platform trial account and access URL by direct message.

---

## 💖 Sponsor & Support

NanZi AI Agent Platform is fully open-source and continuously evolving. If this project helps you in your learning, work, or production deployment, feel free to buy the author a cup of coffee ☕!

Your generous support is the greatest encouragement to keep improving architecture, releasing new capabilities, and maintaining the open-source community. Thank you for supporting open source!

<div align="center">
  <img src="docs/images/donate.png" alt="Sponsor QR Code" width="220" /><br/>
  <sub>WeChat Sponsor (Randy Chen)</sub>
</div>

---

## ⭐ Star History

<a href="https://star-history.com/#RandyChen1985/nanzi-ai-agent-platform&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=RandyChen1985/nanzi-ai-agent-platform&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=RandyChen1985/nanzi-ai-agent-platform&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=RandyChen1985/nanzi-ai-agent-platform&type=Date" />
  </picture>
</a>

---

## 📄 License

This project is licensed under the MIT License - see the LICENSE file for details.

---
Copyright © 2025-2026 Randy Chen <cexlong@gmail.com>. All Rights Reserved.
