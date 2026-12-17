# Docker Deployment Guide

Container deployment files for **NanZi AI Agent Platform**.

## Files

| File | Purpose |
| :--- | :--- |
| `Dockerfile` | API image (Python 3.11-slim), includes frontend + backend build |
| `docker-compose.yml` | Full stack (API + Redis) |
| `docker-compose.ai-agent.yml` | API only; connect to external DB/cache via env |
| `build_linux_x86.sh` | Build for **x86_64** Linux (`linux/amd64`), requires version parameter |
| `build_linux_arm.sh` | Build for **ARM64** Linux (`linux/arm64`), requires version parameter |
| `build_native.sh` | Build for host CPU arch, requires version parameter (local testing only) |
| `install-buildx.sh` | Fix missing/broken `docker buildx` on Homebrew docker + Colima |
| `_build_common.sh` | Internal shared build logic (do not run directly) |
| `start-nanzi-ai-agent.sh` | Check config and start the API container |
| `stop-nanzi-ai-agent.sh` | Stop and remove the API container |
| `.env` | Environment variables (copy from `../env.example`) |

## Quick start

### 1. Configure environment

```bash
cp ../env.example .env
vim .env
```

For a public deployment, set the platform origin in `.env`. Echo MCP uses it to build its public
endpoint and its Host/Origin allowlist:

```dotenv
APP_PUBLIC_URL=https://your-domain.example.com
```

Use host IP instead of `localhost` for MySQL/Redis from inside the container. On Mac/Windows you can use `host.docker.internal`.

If the platform container will use the `docker` sandbox policy, configure DooD before starting:

```dotenv
# Absolute path on the host where the Docker daemon runs.
# It must be the host-side source of the platform container's /app/data mount.
HOST_DATA_DIR=/data/yunshu-aiagent/data
```

The Compose file must also contain both mounts:

```yaml
volumes:
  - /data/yunshu-aiagent/data:/app/data
  - /var/run/docker.sock:/var/run/docker.sock
environment:
  - HOST_DATA_DIR=/data/yunshu-aiagent/data
```

In production, do not keep the only copy on a node-local disk. Mount external KS3 through a filesystem such as JuiceFS (for example `/mnt/nanzi-data`), bind that mount to `/app/data`, and set `HOST_DATA_DIR` to the same host path. Do not mount the bucket directly with s3fs.

The mapping is: host `/data/yunshu-aiagent/data/agent_workspaces/{user_key}` -> platform `/app/data/agent_workspaces/{user_key}` -> sandbox `/workspace`. `{user_key}` is normally `<user_name>__<user_id>`, such as `admin__1`. Without `HOST_DATA_DIR`, the platform container may see the files while the Docker daemon mounts the wrong host path, leaving `/workspace/sessions` empty.

> **Zero-copy read-only public skills mount**: Docker sandboxes mount a private `tmpfs` at `/workspace/skills` and read-only bind-mount each allowed public skill at `/workspace/skills/<skill_id>:ro` (no per-user copies under `sandbox/skills-*`). The platform automatically inspects its own `/app/data/skills` mount source via Docker Socket (supporting separate overrides such as `~/.agents/skills:/app/data/skills`), so no extra configuration is required. Optionally set `HOST_SKILLS_DIR` only if self-inspection is disabled or a custom host path is needed (falls back automatically to `.seed` copy mode if unmappable).

### 2. Build image and export tar

```bash
cd docker

# x86 Linux servers (most common; use on Mac when deploying to x86)
./build_linux_x86.sh 1.2.0

# ARM64 Linux (Kunpeng / Ampere, etc.)
./build_linux_arm.sh 1.2.0

# Local native arch only
./build_native.sh 1.0.0
```

Artifacts are written to **`docker/release/`**, e.g.:

- `docker/release/nanzi-ai-agent_1.2.0_linux-amd64_20260529.tar`
- `docker/release/nanzi-ai-agent_1.2.0_linux-arm64_20260529.tar`

> On **Apple Silicon Macs** targeting **x86 servers**, use `build_linux_x86.sh`, not `build_native.sh`. The first cross-platform build may run for a long time with little console output while pulling amd64 base images.

**If build fails with “docker buildx not available”** (common when `~/.docker/cli-plugins/docker-buildx` points at uninstalled Docker Desktop):

```bash
./install-buildx.sh
./build_linux_x86.sh
```

**If `vite build` fails with `Killed` / `cannot allocate memory`** (common when cross-building x86 on Apple Silicon): the build script pre-builds the frontend on the **host** automatically. Ensure Node.js is installed locally. Alternatively, increase Docker memory (Docker Desktop → Settings → Resources, ≥ 8GB recommended).

Offline deploy on the target host:

```bash
docker load -i docker/release/nanzi-ai-agent_1.2.0_linux-amd64_YYYYMMDD.tar
```

### 3. Start services

```bash
./start-nanzi-ai-agent.sh
./stop-nanzi-ai-agent.sh
```

Or manually:

```bash
docker-compose -f docker-compose.ai-agent.yml up -d
```

### 4. Verify

```bash
docker ps | grep nanzi-ai-agent
docker logs -f nanzi-ai-agent
```

- Admin UI: http://localhost:8082/
- API docs: http://localhost:8082/docs
- Health: http://localhost:8082/health

## Troubleshooting

| Issue | What to try |
| :--- | :--- |
| `docker buildx` missing | Run `./install-buildx.sh` |
| Build seems stuck | Often pulling images / first cross-build; check `docker stats` |
| Container exits immediately | Check `.env` DB/Redis host (not `localhost`) |
| API Key auth fails | Set `ENCRYPTION_KEY` in `.env` |
| Echo MCP returns `421 Invalid Host header` | Set `APP_PUBLIC_URL` to the public origin, recreate the API container, then click **Create Echo Test MCP** once to refresh its stored endpoint. |

Chinese version: [README.md](README.md)
