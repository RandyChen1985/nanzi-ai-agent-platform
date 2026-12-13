# --- 阶段 1: 前端构建 ---
# PREBUILD_FRONTEND=1：宿主机已执行 vite build，仅 COPY dist（Mac 跨平台打 x86 包时推荐，避免容器 OOM）
#
# 容器内堆上限说明（3048 -> 4096）：
#   接入 @file-viewer 后，@file-viewer/vite-plugin 会自动把 preset-standard 注入 bundle，
#   它静态引入 word/pdf/spreadsheet/pptx/ofd/archive 等渲染器，产出约 4.4MB 的 chunk
#   （含 pdf.worker 1.0MB、pptx.worker 0.6MB），构建峰值内存随之超过原先的 3048MB，
#   在容器内表现为：
#     FATAL ERROR: Ineffective mark-compacts near heap limit
#     Allocation failed - JavaScript heap out of memory  (exit 134)
#   4096 与 docker/_build_common.sh 中宿主机预构建所用的 --max-old-space-size 保持一致，
#   避免「宿主机能过、容器内 OOM」这类两条路径行为不一致的问题。
#   若构建机内存紧张，优先改用 PREBUILD_FRONTEND=1 在宿主机完成前端构建。
#
# 基础镜像默认 DaoCloud（国内可拉）；失败可改回官方：
#   --build-arg NODE_IMAGE=node:20-slim --build-arg PYTHON_IMAGE=python:3.11-slim
# 勿用 registry.aliyuncs.com/library/...（ACR 路径，会 insufficient_scope）。
# pip / apt 默认走华为云：
#   PIP_INDEX / APT_MIRROR 可用 build-arg 覆盖。
ARG NODE_IMAGE=docker.m.daocloud.io/library/node:20-slim
ARG PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.11-slim
ARG PIP_INDEX=https://repo.huaweicloud.com/repository/pypi/simple/
ARG PIP_HOST=repo.huaweicloud.com
ARG APT_MIRROR=http://repo.huaweicloud.com
ARG PREBUILD_FRONTEND=0
ARG APP_VERSION=dev
FROM ${NODE_IMAGE} AS frontend-builder
ARG PREBUILD_FRONTEND
ARG APP_VERSION
WORKDIR /app/frontend

COPY frontend/package*.json ./
RUN if [ "$PREBUILD_FRONTEND" != "1" ]; then npm ci || npm install; fi

COPY frontend/ .
RUN if [ "$PREBUILD_FRONTEND" = "1" ]; then \
      test -f dist/index.html || (echo "ERROR: PREBUILD_FRONTEND=1 但未找到 frontend/dist/index.html，请先在宿主机执行前端构建" && exit 1); \
      echo "使用宿主机预构建的前端产物"; \
    else \
      NODE_OPTIONS="--max-old-space-size=6096" VITE_APP_VERSION="$APP_VERSION" npx vite build; \
    fi

# --- 阶段 2: Python 环境构建 ---
ARG PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.11-slim
FROM ${PYTHON_IMAGE}
ARG PIP_INDEX
ARG PIP_HOST
ARG APT_MIRROR

WORKDIR /app

# 设置环境变量
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Shanghai
ENV PLATFORM_TIMEZONE=Asia/Shanghai
ENV PIP_INDEX_URL=${PIP_INDEX}
ENV PIP_TRUSTED_HOST=${PIP_HOST}
# 构建版本带进运行时：「系统诊断 → 实例」用它显示节点版本并与前端 __APP_VERSION__ 对齐。
# 之前 ARG APP_VERSION 只用于前端构建，后端进程读不到，实例页就会一律显示 dev。
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

# 将 Debian apt 源切到华为云（bookworm 用 debian.sources；旧镜像回退 sources.list）
RUN if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i \
        -e "s@https\\?://deb.debian.org/debian@${APT_MIRROR}/debian@g" \
        -e "s@https\\?://security.debian.org/debian-security@${APT_MIRROR}/debian-security@g" \
        /etc/apt/sources.list.d/debian.sources; \
    elif [ -f /etc/apt/sources.list ]; then \
      sed -i \
        -e "s@https\\?://deb.debian.org/debian@${APT_MIRROR}/debian@g" \
        -e "s@https\\?://security.debian.org/debian-security@${APT_MIRROR}/debian-security@g" \
        /etc/apt/sources.list; \
    fi

# 系统依赖：Oracle(libaio)、SQL Server(unixODBC + msodbcsql18)、时区数据
# openssh-client + sshpass：ssh 沙箱策略（sandbox_policy=ssh）依托平台主机的
# ssh CLI 连接远端沙箱主机；私钥认证只需 openssh-client，密码认证还需 sshpass。
# python:3.11-slim 基础镜像两者都不自带，缺失时会直接导致 ssh 策略连接测试失败。
#
# 容器内排障工具：curl / ping / telnet / netstat / dig / nc / ps / jq / wc 已在下面列表
# 或基础镜像的 coreutils 内，此处只补真正缺的三个（合计 < 3MB）：
#   - ldap-utils：ldapsearch / ldapwhoami。现场直接连目录验证 bind、过滤器和 OU，
#     比 curl 打平台接口更接近现场——「连不上 / 绑不上 / 过滤器写错」能一眼区分。
#   - less：翻日志不刷屏（slim 不自带）。
#   - lsof：查端口与文件被谁占用，排查「端口没起来」「文件被锁」时最省时间。
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    gnupg \
    nodejs \
    npm \
    telnet \
    net-tools \
    iputils-ping \
    dnsutils \
    procps \
    libatomic1 \
    git \
    jq \
    unzip \
    less \
    lsof \
    ldap-utils \
    tzdata \
    netcat-openbsd \
    openssh-client \
    sshpass \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && (apt-get install -y --no-install-recommends libaio1 \
        || apt-get install -y --no-install-recommends libaio1t64) \
    && ln -sf /usr/lib/x86_64-linux-gnu/libaio.so.1t64 /usr/lib/x86_64-linux-gnu/libaio.so.1 2>/dev/null || true \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends \
        unixodbc \
        unixodbc-dev \
        msodbcsql18 \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖文件
COPY requirements.txt .

# 安装 Python 依赖（使用 BuildKit 缓存挂载以加速重新构建时的依赖下载）
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --upgrade pip && \
    pip install -r requirements.txt

# 安装 Playwright 浏览器内核及系统依赖（Chromium headless，约 130~260 MiB）
# 使用 --with-deps 选项，Playwright 会自动补全当前版本 Chromium 运行所需的全部底层 Linux 系统库，确保绝对完整
# 注意：playwright 这个 CLI 本身就是用自带 driver node 跑的，它启动需要 libatomic.so.1；
#       python:3.11-slim 不带该库，而 --with-deps 补的是 Chromium 的库、也压根跑不到那一步
#       （报错 "libatomic.so.1: cannot open shared object file ... exit code: 127"），
#       所以 libatomic1 必须在上面的 apt 阶段手动装好。
# Chromium 默认走 npmmirror，避免国内直连 cdn.playwright.dev 极慢；失败可：
#   --build-arg PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.playwright.dev
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
ENV PLAYWRIGHT_DOWNLOAD_HOST=${PLAYWRIGHT_DOWNLOAD_HOST}
RUN playwright install --with-deps chromium

# 复制项目代码
COPY . .

# 从构建阶段复制前端产物
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

# 暴露端口（与部署说明 Mozi 端口 8082 对齐）
EXPOSE 8082

# 启动命令
# --forwarded-allow-ips：信任哪些来源的 X-Forwarded-For / X-Real-IP。
# 默认只信任本机回环（uvicorn 的默认值），所以 nginx 在**另一台机器或另一个容器**
# 时必须显式指定它的地址，否则 request.client.host 永远是代理 IP：
# 登录日志记不到真实来源、按 IP 限流也会因「对端是私网」被直接跳过。
# 部署时设 FORWARDED_ALLOW_IPS="10.4.192.70"（推荐，精确到反代）
# 或 "*"（平台不直接对外暴露、只经由反代时才可接受）。
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8082 --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-127.0.0.1}\" ${UVICORN_EXTRA_ARGS:-}"]
