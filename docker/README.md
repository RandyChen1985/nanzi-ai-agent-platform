# Docker 部署指南

本目录包含了南孜智能体平台 (NanZi AI Agent Platform) 的容器化部署配置文件。

## 文件说明

| 文件名 | 用途 |
| :--- | :--- |
| `Dockerfile` | API 服务的镜像构建定义 (基于 Python 3.11-slim)。包含前后端构建流程。 |
| `docker-compose.yml` | **全栈启动配置**。包含 API 服务及其依赖组件 (Redis) 的编排。 |
| `docker-compose.ai-agent.yml` | **独立启动配置**。仅包含 API 服务,需通过环境变量连接外部的数据库和缓存。 |
| `docker-compose.stage.yml` | **预发 / CentOS 单机**。API + MySQL 8 + Redis Stack 全容器化；端口仅绑本机；Linux `host.docker.internal`；不强制挂 Oracle。 |
| `docker-compose.ha.example.yml` | **多 API Gate0/1 验收**（A/B/C）。同开调度，靠 Redis Leader 租约；默认不挂 docker.sock。 |
| `verify-ha-gate01.sh` | Gate1：`process`/`process3`（本机 2/3 进程）或 `docker`/`docker3`。 |
| `verify-ha-events.sh` | 事件中心三机冒烟：worker 全开、`REDIS_DB=15` 隔离本机队列、同一事件入队多次恰一次终态。 |
| `verify-ha-events-pressure.sh` | 事件中心三机压测：`HA_EVENTS_N`/`DUP`/`CONCURRENCY_MAX` 可调；断言全量恰一次终态。 |
| `.env.stage` | 预发环境变量（命名对齐 Mozi；`MYSQL_HOST=mysql` / `REDIS_HOST=redis`）；与 `docker-compose.stage.yml` 配套。 |
| `start-stage.sh` / `stop-stage.sh` | 预发一键启停（`--env-file .env.stage`）。 |

> **安全默认**：`docker-compose.yml` 将 API `8082` 与 Redis `6379` 绑定到 **127.0.0.1**（仅本机访问）；容器间仍经服务名通信。生产请去掉公网 `ports`、配置 Redis `requirepass`，且**勿在公网可达的 API 上挂载** `docker.sock`（DooD 沙箱）。端口与《Mozi与智能审批中心部署说明》一致：Mozi=`8082`（审批前端 `8080` / 审批 API `8081`）。
>
> **镜像源**：Docker 基础镜像 / compose 依赖默认 **DaoCloud**（`docker.m.daocloud.io`）；勿用 `registry.aliyuncs.com/library/...`（会 `insufficient_scope`）。拉取失败可改回官方名，或 `--build-arg NODE_IMAGE=... PYTHON_IMAGE=...`。Dockerfile 内 **pip / apt** 默认华为云 `repo.huaweicloud.com`；**Playwright Chromium** 默认 `cdn.npmmirror.com/binaries/playwright`（可用 `PLAYWRIGHT_DOWNLOAD_HOST` 覆盖）。
| `build_linux_x86.sh` | 构建 **x86_64** 服务器镜像 (`linux/amd64`)，需传入版本号参数，Mac / Linux 均可执行。 |
| `build_linux_arm.sh` | 构建 **ARM64** 服务器镜像 (`linux/arm64`)，需传入版本号参数。 |
| `build_native.sh` | 按本机 CPU 架构构建，需传入版本号参数，适合本地 `docker run` 调试。 |
| `install-buildx.sh` | 修复 Homebrew docker + Colima 下 buildx 不可用的问题。 |
| `_build_common.sh` | 内部公共逻辑，请勿直接调用。 |
| `README_EN.md` | 英文部署说明。 |
| `start-nanzi-ai-agent.sh` | 一键启动脚本。自动检查配置并启动 API 容器。 |
| `stop-nanzi-ai-agent.sh` | 一键停止脚本。停止并移除 API 容器。 |
| `.env` | 环境变量配置文件（需从 `../env.example` 复制并修改）。 |

## 快速开始

### 1. 准备环境配置

首次部署需要配置环境变量文件：

```bash
# 复制环境变量模板到 docker 目录
cp ../env.example .env

# 编辑 .env 文件，修改关键配置
vim .env
```

**重要配置项说明：**

```bash
# 服务配置
API_SERVICE_ENV=production              # 生产模式: 隐藏内部错误详情、不挂 /api/test/echo
API_SERVICE_LOG_LEVEL=INFO              # 日志级别

# 平台公网访问地址（生产部署建议填写，Echo MCP 会用它生成地址并校验 Host）
APP_PUBLIC_URL=https://your-domain.example.com

# 平台主数据库类型：mysql（默认），也可设置为 postgresql
DATABASE_TYPE=mysql

# MySQL 连接（DATABASE_TYPE=mysql 时使用）
MYSQL_HOST=192.168.x.x                  # 宿主机 IP 地址
MYSQL_PORT=3306
MYSQL_DB=nanzi_ai_agent_platform
MYSQL_USER=root
MYSQL_PASSWORD=your_password

# PostgreSQL 连接（DATABASE_TYPE=postgresql 时使用）
POSTGRES_HOST=192.168.x.x
POSTGRES_PORT=5432
POSTGRES_DB=nanzi_ai_agent_platform
POSTGRES_USER=postgres
POSTGRES_PASSWORD=your_password



# Redis 连接
REDIS_HOST=192.168.x.x                  # 宿主机 IP 地址
REDIS_PORT=6379
REDIS_PASSWORD=your_password
REDIS_ENABLE=true

# 安全配置 (必须配置)
API_SERVICE_API_KEY_HASH_ALGORITHM=sha256
ENCRYPTION_KEY=your-fernet-key-here  # 使用 Fernet.generate_key() 生成

# DooD Docker 沙箱（平台运行在容器内且启用 sandbox_policy=docker 时必填）
# 必须是 Docker daemon 所在宿主机上的绝对路径，不是平台容器内的 /app/data
HOST_DATA_DIR=/data/yunshu-aiagent/data
```

> **注意**: 
> - 容器内无法使用 `localhost` 访问宿主机服务
> - 使用 `ipconfig getifaddr en0` 获取 Mac 本机 IP
> - 或在配置文件中使用 `host.docker.internal`（Mac/Windows）

### 2. 构建镜像

首次运行或代码更新后,请先构建镜像：

```bash
cd docker

# 部署到常见 x86 Linux 服务器（推荐）
./build_linux_x86.sh 1.2.0

# 部署到 ARM64 Linux（鲲鹏 / Ampere 等）
./build_linux_arm.sh 1.2.0

# 仅在本机试跑（架构随 Mac/PC 而定）
./build_native.sh 1.0.0
```

产物固定输出到 **`docker/release/`** 目录，文件名带版本号与架构后缀，例如：

- `docker/release/nanzi-ai-agent_1.2.0_linux-amd64_20260529.tar`
- `docker/release/nanzi-ai-agent_1.2.0_linux-arm64_20260529.tar`

> **Mac 打 x86 包**：请用 `build_linux_x86.sh`（内部 `docker buildx --platform linux/amd64`），不要用 `build_native.sh`，否则 M 芯片会打出 arm64 镜像，无法在 x86 服务器运行。

**若提示 buildx 不可用**（Homebrew docker + Colima 常见）：`cli-plugins` 里可能仍指向已卸载的 Docker Desktop。执行：

```bash
./install-buildx.sh
```

然后重新 `./build_linux_x86.sh`。

**若 vite build 报 `Killed` / `cannot allocate memory`**（Mac 跨平台打 x86 包常见）：构建脚本会自动在**宿主机**预构建前端再打包；请确保本机已安装 Node.js。也可手动增大 Docker 内存（Docker Desktop → Settings → Resources，建议 ≥ 8GB）。

构建过程包括：
- 前端构建（Vue 3 + Vite）
- 后端打包（Python 依赖安装）
- 镜像导出（可用于离线部署）

### 3. 启动服务

#### Docker 沙箱 / DooD 工作区挂载配置

如果平台自身运行在 Docker 容器内，并且系统配置选择 `docker` 沙箱策略，Compose 必须同时挂载 Docker Socket，并向平台容器传入宿主机数据目录：

```yaml
volumes:
  - /data/yunshu-aiagent/data:/app/data
  - /var/run/docker.sock:/var/run/docker.sock
environment:
  - HOST_DATA_DIR=/data/yunshu-aiagent/data
```

生产环境不要把唯一副本放在本机数据盘。先用 JuiceFS 把外部 KS3 挂到宿主机（例如 `/mnt/nanzi-data`），再把这个挂载点挂进容器的 `/app/data`，`HOST_DATA_DIR` 也写这个宿主机路径。不要用 s3fs 把桶直接挂成磁盘。节点本地盘只放临时文件。

三层路径关系如下：

| 层级 | 路径 | 说明 |
| :--- | :--- | :--- |
| Docker daemon 所在宿主机 | `/data/yunshu-aiagent/data/agent_workspaces/{user_key}` | 用户持久化工作区真实目录 |
| 平台 API 容器 | `/app/data/agent_workspaces/{user_key}` | 由 Compose 映射到同一宿主机目录 |
| 用户 Docker 沙箱容器 | `/workspace` | 由宿主 Docker daemon bind mount 到同一用户目录 |

其中 `{user_key}` 通常是 `用户名__用户ID`，例如 `admin__1`。用户目录下常见结构为 `docs/`、`uploads/`、`sessions/{conversation_id}/`、`sandbox/` 和 `skills/`。`/workspace/sessions` 应能看到平台容器已经创建的会话目录。

`HOST_DATA_DIR` 必须是 Docker daemon 所在机器可访问的宿主机绝对路径。只配置 `/data/...:/app/data` 而不配置 `HOST_DATA_DIR` 时，平台容器虽然能看到文件，但通过 Docker Socket 创建的沙箱可能会尝试挂载宿主机上的 `/app/data/...`，从而出现沙箱 `/workspace/sessions` 为空。

> **公共技能零复制只读挂载说明**：Docker 沙箱已改为容器私有 `tmpfs`（`/workspace/skills`）+ 按权限逐个只读挂载 `/workspace/skills/<skill_id>:ro`（不再往每个用户的 `sandbox/skills-*` 目录复制副本）。平台会通过 Docker Socket 自动探测容器自身 `/app/data/skills` 的宿主机真实挂载源（包括 Compose 中 `~/.agents/skills:/app/data/skills` 这类独立覆盖挂载），默认**无需任何额外配置**；仅在禁用自检或自定义非标准挂载路径时，可通过可选环境变量 `HOST_SKILLS_DIR` 显式指定宿主机技能目录（无法映射时会自动回退到 `.seed` 复制模式）。

启动或修改配置后，用以下命令核对：

```bash
# 平台容器必须拿到宿主机路径
docker exec nanzi-ai-agent sh -lc 'echo "HOST_DATA_DIR=$HOST_DATA_DIR"'

# 沙箱实际挂载源必须是宿主机真实路径
docker inspect as_ws_<用户名>__<用户ID> \
  --format '{{range .Mounts}}{{println .Source " -> " .Destination}}{{end}}'
```

期望看到类似：

```text
/data/yunshu-aiagent/data/agent_workspaces/admin__1 -> /workspace
```

修改 `HOST_DATA_DIR` 后必须重新创建平台容器；已有的 `as_ws_<user_key>` 沙箱也必须停止并重新创建，旧容器的挂载不会自动更新。

#### 方式一：使用一键启动脚本(推荐)

```bash
# 在 docker 目录下执行
./start-nanzi-ai-agent.sh
```

启动脚本会自动：
- ✅ 检查 .env 文件是否存在
- ✅ 检查镜像是否已构建
- ✅ 停止并删除旧容器
- ✅ 启动新容器
- ✅ 检查启动状态

#### 方式二：手动启动

**场景 A: 仅部署 API（推荐用于生产环境）**

适用于已有独立的 MySQL、ClickHouse、Redis 服务的场景：

```bash
# 使用独立配置 (docker-compose.ai-agent.yml)
docker-compose -f docker-compose.ai-agent.yml up -d
```

**场景 B: 全栈启动（适用于本地开发）**

一键启动 API 及所有依赖服务（Redis）：

```bash
# 使用全栈配置 (docker-compose.yml)
docker-compose up -d
```

> **注意**: 全栈模式不包含 MySQL，需要单独准备 MySQL 服务。

**场景 C: 预发 / CentOS 单机（推荐联调机）**

API + MySQL 8 + Redis Stack 全部容器化；Linux 补 `host.docker.internal`；不默认挂 Oracle Instant Client。首次启动后仍需对 MySQL 执行 `db-prod` 迁移与管理员初始化。

默认项目根：`/data/opt/nanzi-ai-agent`。`HOST_DATA_DIR`（DooD）须绝对路径：`/data/opt/nanzi-ai-agent/docker/data`；MySQL / Redis 用相对 `docker/` 的 `./mysql-data`、`./redis-data` 即可。局域网直开时设 `API_HOST_BIND=0.0.0.0` 与 `APP_PUBLIC_URL=http://服务器IP:8082`（勿对公网裸露）。

```bash
# 编辑 .env.stage：APP_PUBLIC_URL、ENCRYPTION_KEY、MYSQL_PASSWORD、REDIS_PASSWORD、HOST_DATA_DIR
mkdir -p data mysql-data redis-data
docker compose --env-file .env.stage -f docker-compose.stage.yml up -d
# 或：./start-stage.sh
```

### 4. 验证服务

启动后，检查服务状态：

```bash
# 查看容器状态
docker ps | grep nanzi-ai-agent

# 查看启动日志
docker logs nanzi-ai-agent

# 实时查看日志
docker logs -f nanzi-ai-agent
```

正常启动后，日志应显示：
```
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8082 (Press CTRL+C to quit)
```

## 访问服务

服务启动成功后，可以通过以下地址访问：

| 服务 | 地址 | 说明 |
| :--- | :--- | :--- |
| **管理后台** | http://localhost:8082/ | 前端管理界面（用户管理、API Key 管理、审计日志等） |
| **API 文档** | http://localhost:8082/docs | Swagger UI 交互式 API 文档 |
| **API 接口** | http://localhost:8082/api/v1/* | 数据查询接口（需要 API Key 认证） |
| **健康检查** | http://localhost:8082/health | 服务健康状态检查 |

### 登录管理后台

**认证方式：仅使用 API Key**

1. 首次使用需要创建管理员 API Key：
   平台推荐通过运行 `db-prod/INIT-USER-ADMIN.sql` 来初始化默认管理员账号。您可以参考 [db-prod/README.md](file:///Users/chenxiaolong/资料/有孚网络/1南孜中台/yovole-nanzi-ai-agent-platform/db-prod/README.md) 的说明，在项目根目录下通过运行以下部署脚本来完成导入：
   ```bash
   ./db-prod/apply-sql.sh db-prod/INIT-USER-ADMIN.sql
   ```
   *注：默认管理员用户名为 `admin`，默认 API Key 为 `5BYfsKWhU_Cfx83cuo8E0kd4AtEhlUHDVlKwwR2kN-c`。首次使用此 API Key 登录后，请立即进入【用户管理】为其设置密码以保证安全。*

2. 在管理后台登录页面输入上述 API Key 即可登录。
3. 登录后可以：
   - 查看系统概览和统计数据
   - 管理用户和 API Key
   - 查看审计日志
   - 测试 API 接口

### 调用 API 接口

API 接口需要在请求头中携带 API Key：

```bash
curl -X GET "http://localhost:8082/api/v1/query/real-metrics" \
  -H "X-API-Key: your_api_key_here" \
  -H "Content-Type: application/json"
```

或访问 Swagger 文档进行交互式测试：http://localhost:8082/docs

## 常用命令

### 容器管理

```bash
# 启动服务
./start-nanzi-ai-agent.sh

# 停止服务
./stop-nanzi-ai-agent.sh

# 重启服务
docker restart nanzi-ai-agent

# 删除容器
docker rm -f nanzi-ai-agent

# 查看容器状态
docker ps -a | grep nanzi
```

### 日志查看

```bash
# 查看最近 100 行日志
docker logs nanzi-ai-agent --tail 100

# 实时查看日志
docker logs -f nanzi-ai-agent

# 查看错误日志
docker logs nanzi-ai-agent 2>&1 | grep -i error
```

### 进入容器调试

```bash
# 进入容器 Shell
docker exec -it nanzi-ai-agent bash

# 查看环境变量
docker exec nanzi-ai-agent env | grep MYSQL

# 测试数据库连接
docker exec nanzi-ai-agent python -c "from app.core.database import engine; print(engine)"
```

## 故障排查

### 问题 1: 容器启动后立即退出

**原因**: 数据库连接失败

**解决方法**:
1. 检查 `.env` 配置是否正确
2. 确认数据库 Host 使用的是宿主机 IP 而非 localhost
3. 检查数据库服务是否启动
4. 查看详细日志：`docker logs nanzi-ai-agent`

### 问题 2: 无法访问管理后台

**原因**: 端口被占用或容器未正常启动

**解决方法**:
1. 检查 8082 端口是否被占用：`lsof -ti:8082`
2. 检查容器状态：`docker ps | grep nanzi-ai-agent`
3. 查看容器日志确认启动状态

### 问题 3: API Key 认证失败

**原因**: API Key 加密密钥未配置或不匹配

**解决方法**:
1. 确认 `.env` 中配置了 `ENCRYPTION_KEY`
2. 确认 docker-compose 文件中传递了该环境变量
3. 重新生成 API Key：`python scripts/create_admin_key.py`

### 问题 4: Echo MCP 返回 `421 Invalid Host header`

**原因**: Echo MCP 启用了 MCP SDK 的 DNS rebinding 防护，但容器没有收到正确的
`APP_PUBLIC_URL`，因此公网请求的 Host 不在允许列表中。常见表现是本地
`localhost` 测试成功，生产公网 IP 或域名测试失败。

**解决方法**（按优先级二选一，推荐第一种）:
1. 登录平台【系统配置】填写「对外访问地址」（配置键 `app_public_url`），保存后立即生效，无需重启容器；
   也可在 Docker 目录的 `.env` 中填写同名环境变量 `APP_PUBLIC_URL` 作为回退值，
   不要填写 API 路径：
   `APP_PUBLIC_URL=http://103.79.25.80:8082` 或 `APP_PUBLIC_URL=https://your-domain.example.com`
2. 确认使用的 Compose 文件包含 `APP_PUBLIC_URL=${APP_PUBLIC_URL:-}`，并重新创建 API 容器：
   `docker-compose -f docker-compose.ai-agent.yml up -d --force-recreate`
3. 检查变量确实进入容器：`docker exec nanzi-ai-agent env | grep APP_PUBLIC_URL`
4. 回到【MCP 管理】点击一次【创建 Echo 测试 MCP】，让数据库中的 Echo 地址同步为公网地址。

不要在测试页面填写 `request.base_url` 或 `allowed_hosts`；前者由后端自动回退生成，后者由
服务端根据「系统配置 `app_public_url` → 环境变量 `APP_PUBLIC_URL`」自动配置。

## 生产环境部署建议

1. **安全配置**
   - 修改所有默认密码
   - 使用强密码和安全的加密密钥
   - 限制数据库访问 IP 白名单

2. **性能优化**
   - 启用 Redis 缓存（`REDIS_ENABLE=true`）
   - 配置数据库连接池大小
   - **保持后端单进程**（不要给 uvicorn 加 `--workers`/多副本）：沙箱注册表、
     空闲回收与孤儿对账都是**进程内**状态，多进程会互相把对方正在用的容器/Pod
     当孤儿删掉，Docker 侧还会因为同名 `create_or_replace` 互相顶掉容器，
     表现为「每轮对话都在重建沙箱」。确实需要多进程时，必须先把
     系统配置 `sandbox_orphan_reconcile` 设为 false，并接受 Docker 策略下无法多进程部署。

3. **监控告警**
   - 定期检查容器状态和日志
   - 配置健康检查端点监控
   - 设置磁盘空间告警

4. **数据备份**
   - 定期备份 MySQL 数据库

   - 保存环境配置文件
