# 工作区目录接入金山云 KS3 运维指南（JuiceFS 方案）

> **适用范围**：NanZi AI Agent Platform 生产/测试环境（Kubernetes 与 Docker Compose 两种部署形态）。  
> **核心价值**：**业务代码 0 改动**，通过基础设施层（JuiceFS + 金山云 KS3）将平台数据根目录 `/app/data` 从单机本地磁盘/RWO PVC 平滑演进为**无限容量、完整 POSIX 兼容、支持跨节点共享（RWX）**的分布式文件系统。

---

## 一、方案背景与选型结论

### 1.1 为什么不能直接用 `s3fs-fuse` / `mountpoint-s3` 挂载 KS3？

平台工作区（`/app/data`）不仅用于简单文件上传下载，还承载了 AgentScope 工具链（`Read/Write/Edit/Glob/Grep`）、Docker/K8s 沙箱（`Bash` / `git` / `python`）、回收站（`.trash`）、团队空间历史版本（`.versions`）和文件在线分享，对底层文件系统有以下 **POSIX 强依赖**：

| 平台能力 | 依赖的 POSIX 语义 | 裸 `s3fs-fuse` / `mountpoint-s3` | JuiceFS + KS3 |
| :--- | :--- | :--- | :--- |
| 团队空间历史版本快照 & 上传防覆盖 | 硬链接 `os.link`、`O_CREAT\|O_EXCL` | **不支持 / 竞态报错** | **原生完整支持** |
| 目录重命名、移入回收站、团队空间软删 | `O(1)` 原子 `os.rename` | 退化为逐对象 Copy+Delete，大目录超时且非原子 | **元数据层 `O(1)` 毫秒级原子完成** |
| Docker/K8s 公共技能挂载变更感知、分享指纹 | 稳定 `st_ino`（inode）与目录 `mtime` | inode 易漂移，频繁触发误重建 | **元数据引擎全局统一分配 `inode`，跨节点一致且稳定** |
| 沙箱内 `git` / `pip` / `zipfile` 随机读写 | 随机 `seek`、本地缓存、文件锁 `flock` | 触发整文件反复下载重传，极易卡死 | **分块随机读写 + 节点本地 NVMe 缓存** |
| K8s 沙箱共享工作区与团队只读视图 | 同命名空间共享 PVC + `subPath` | 生态支持差、性能低 | **官方 CSI Driver 原生支持 RWX + `subPath`** |

### 1.2 整体架构

```text
┌───────────────────────────┐      ┌────────────────────────────┐
│  NanZi 平台 API Pod (×N)   │      │  Docker / K8s 沙箱 Pod      │
│  /app/data (工作区/团队/技能)│      │  /workspace (subPath 共享)  │
└─────────────┬─────────────┘      └─────────────┬──────────────┘
              │         标准 POSIX I/O            │
              └────────────────┬─────────────────┘
                               ▼
              ┌──────────────────────────────────┐
              │    JuiceFS 挂载层（CSI / FUSE）    │
              │  · 节点本地 SSD/NVMe 热点读缓存    │
              │  · 完整 POSIX（rename/link/flock）│
              └────────┬────────────────┬────────┘
                       │                │
            元数据读写  │                │  数据分块读写（压缩/加密）
                       ▼                ▼
         ┌──────────────────────┐ ┌─────────────────────────┐
         │ 元数据引擎（独立库）   │ │ 金山云 KS3 对象存储桶    │
         │ MySQL / PG / Redis   │ │ 内网 Endpoint（免流量费）│
         └──────────────────────┘ └─────────────────────────┘
```

- **对应用透明**：K8s 下平台会自动探测 `/app/data` 挂载的 PVC 名并共享给沙箱 Pod（`sandbox_k8s_existing_pvc` 留空即可自动识别），替换 PVC 后**无需修改任何应用代码或后台沙箱配置**。

---

## 二、前置准备

### 2.1 金山云 KS3 准备

1. **创建专用 Bucket**（例如 `nanzi-workspace-prod`），建议与 K8s / 宿主机处于**同一地域（Region）**，权限设为**私有读写**。
2. **确认内网 Endpoint**（生产务必走内网域名，免外网流量费且延迟在毫秒级）：
   - 北京内网示例：`https://ks3-cn-beijing-internal.ksyuncs.com`
   - 上海内网示例：`https://ks3-cn-shanghai-internal.ksyuncs.com`
   - （请以金山云控制台实际地域的内网域名为准）
3. **创建专用子账号 AccessKey / SecretKey**，仅授予该 Bucket 的读写删权限（`ks3:GetObject`、`ks3:PutObject`、`ks3:DeleteObject`、`ks3:ListBucket`、`ks3:AbortMultipartUpload`、`ks3:ListMultipartUploadParts`）。
4. **生命周期建议**：不要直接给该 Bucket 配置按天自动删除规则（数据块生命周期由 JuiceFS 垃圾回收机制统一管理，避免外部误删数据块导致文件系统损坏）。

### 2.2 元数据引擎选型与准备

JuiceFS 支持 MySQL、PostgreSQL、Redis 等作为元数据引擎，**可直接复用现有数据库实例（建独立库）**：

| 元数据引擎 | 推荐程度 | 说明与注意事项 |
| :--- | :--- | :--- |
| **MySQL 8.0+ / PostgreSQL 13+** | **生产首选** | 事务强一致、内存占用低、与现有数据库运维备份体系天然打通；新建独立库 `juicefs_meta` 与专用账号即可 |
| **Redis（独立持久化实例）** | 性能极致 | 延迟最低，但全部元数据常驻内存；**严禁与平台业务缓存/队列共用同一个 Redis 实例**，且必须开启 `AOF` + `maxmemory-policy noeviction` |

以 MySQL 为例，提前建库并授权：

```sql
CREATE DATABASE IF NOT EXISTS juicefs_meta
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE USER 'juicefs'@'%' IDENTIFIED BY '<STRONG_PASSWORD>';
GRANT ALL PRIVILEGES ON juicefs_meta.* TO 'juicefs'@'%';
FLUSH PRIVILEGES;
```

> **重要提醒**：`juicefs_meta` 保存着整个工作区的目录树与块索引。**元数据丢了，KS3 里的裸数据块无法还原出文件名和目录结构**，因此必须纳入常规数据库每日自动备份（见第六节）。

---

## 三、方式一：Kubernetes 部署（JuiceFS CSI Driver + RWX PVC）

适用于使用 `k8s_deploy/` 清单部署的集群（支持 `sandbox_policy=k8s` 共享挂载，也支持未来平滑扩多副本）。

### 3.1 安装 JuiceFS CSI Driver

```bash
helm repo add juicefs https://juicedata.github.io/charts/
helm repo update

helm upgrade --install juicefs-csi-driver juicefs/juicefs-csi-driver \
  -n kube-system \
  --set kubeletDir=/var/lib/kubelet
```

验证组件就绪：

```bash
kubectl -n kube-system get pods -l app.kubernetes.io/name=juicefs-csi-driver
```

### 3.2 创建 JuiceFS Secret 与 StorageClass

在平台所在命名空间 `nanzi-ai-agent` 下创建配置文件（例如 `k8s_deploy/juicefs-ks3-storage.yaml`，**切勿将明文密钥提交到 Git 仓库**）：

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: nanzi-juicefs-ks3-secret
  namespace: nanzi-ai-agent
type: Opaque
stringData:
  name: nanzi-data
  # 元数据连接串示例（MySQL）：
  # 格式：mysql://user:password@(host:3306)/juicefs_meta
  # 若用 PostgreSQL：postgres://user:password@host:5432/juicefs_meta?sslmode=disable
  metaurl: "mysql://juicefs:<STRONG_PASSWORD>@(mysql.infra.svc.cluster.local:3306)/juicefs_meta"
  storage: "ks3"
  # 注意：JuiceFS 对 KS3 的 bucket 格式为 https://<bucket>.<endpoint>
  bucket: "https://nanzi-workspace-prod.ks3-cn-beijing-internal.ksyuncs.com"
  access-key: "<KS3_ACCESS_KEY>"
  secret-key: "<KS3_SECRET_KEY>"
  # 首次格式化选项（可选）：保留回收站 1 天防误删
  format-options: "trash-days=1"
---
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: juicefs-ks3-sc
provisioner: csi.juicefs.com
reclaimPolicy: Retain
parameters:
  csi.storage.k8s.io/provisioner-secret-name: nanzi-juicefs-ks3-secret
  csi.storage.k8s.io/provisioner-secret-namespace: nanzi-ai-agent
  csi.storage.k8s.io/node-publish-secret-name: nanzi-juicefs-ks3-secret
  csi.storage.k8s.io/node-publish-secret-namespace: nanzi-ai-agent
mountOptions:
  # 节点本地缓存目录与容量上限（MB），建议给足 20~50GB 加速沙箱与技能读取
  - cache-dir=/var/jfsCache
  - cache-size=30720
  # 开启回写可降低小文件写入延迟（单节点高吞吐）；多节点强一致优先场景保持默认关闭即可
  # - writeback
  # 允许非 root 容器用户（如有）正常访问
  - allow_other
```

应用配置：

```bash
kubectl apply -f k8s_deploy/juicefs-ks3-storage.yaml
```

### 3.3 创建或替换平台共享 RWX PVC

参考现有的 [pvc.yaml](file:///Users/chenxiaolong/workspace/nanzi-ai-agent-platform/k8s_deploy/pvc.yaml)，将访问模式从 `ReadWriteOnce` 升级为 `ReadWriteMany`，并指向 `juicefs-ks3-sc`：

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: nanzi-ai-agent-data
  namespace: nanzi-ai-agent
  labels:
    app.kubernetes.io/name: nanzi-ai-agent
    app.kubernetes.io/component: storage
spec:
  accessModes:
    - ReadWriteMany
  storageClassName: juicefs-ks3-sc
  resources:
    requests:
      # JuiceFS 下为逻辑配额，实际按 KS3 真实写入量计费
      storage: 1Ti
```

> **提示**：
> - 如果是**全新部署**：直接用上述配置替换 `pvc.yaml` 并 `kubectl apply` 即可。
> - 如果是**已有存量数据的集群**：不要直接删旧 `nanzi-ai-agent-data`！先新建临时名（如 `nanzi-ai-agent-data-ks3`）完成第五节的数据迁移，再切 `deployment.yaml` 的 `claimName`（或在维护窗口做好数据备份后重建同名 PVC）。

### 3.4 与沙箱 Pod 及 Deployment 的配合要点

1. **沙箱自动共享**：保持平台后台「系统设置 → 沙箱配置」中的 `sandbox_k8s_existing_pvc` 为**留空**（或显式填新的 PVC 名称），且 `sandbox_k8s_namespace` 与平台命名空间一致（默认 `nanzi-ai-agent`）。平台会自动把这块 JuiceFS RWX PVC 按 `subPath` 挂给每个沙箱 Pod。
2. **部署策略**：使用 RWX PVC 后，[deployment.yaml](file:///Users/chenxiaolong/workspace/nanzi-ai-agent-platform/k8s_deploy/deployment.yaml) 中的升级策略可由 `Recreate` 改为 `RollingUpdate`，升级发版不再需要停服等旧 Pod 释放卷。
3. **关于 `browser-profiles` 与多副本的运维边界**：详见第七节「避坑清单」。

---

## 四、方式二：Docker Compose / 宿主机部署

适用于使用 [docker/docker-compose.yml](file:///Users/chenxiaolong/workspace/nanzi-ai-agent-platform/docker/docker-compose.yml)（含 DooD Docker 沙箱）部署的单机或多机宿主机环境。

### 4.1 宿主机安装 JuiceFS 客户端

```bash
curl -sSL https://d.juicefs.com/install | sh -
juicefs --version
```

### 4.2 格式化卷（仅首次执行一次）

```bash
export META_URL="mysql://juicefs:<STRONG_PASSWORD>@(127.0.0.1:3306)/juicefs_meta"
export KS3_ACCESS_KEY="<KS3_ACCESS_KEY>"
export KS3_SECRET_KEY="<KS3_SECRET_KEY>"

juicefs format \
  --storage ks3 \
  --bucket https://nanzi-workspace-prod.ks3-cn-beijing-internal.ksyuncs.com \
  --access-key "$KS3_ACCESS_KEY" \
  --secret-key "$KS3_SECRET_KEY" \
  --trash-days 1 \
  "$META_URL" nanzi-data
```

### 4.3 配置 systemd 常驻挂载

准备挂载点与本地缓存目录：

```bash
sudo mkdir -p /mnt/nanzi-data /var/jfsCache
```

> 注意：确认 `/etc/fuse.conf` 中已取消 `user_allow_other` 的注释，以便 Docker 容器以不同 UID 访问挂载目录。

创建 `/etc/systemd/system/juicefs-nanzi-data.service`（建议把连接串放进权限为 `600` 的环境文件 `/etc/juicefs/nanzi-data.env`）：

```ini
[Unit]
Description=JuiceFS Mount for NanZi Workspace (KS3)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=/etc/juicefs/nanzi-data.env
ExecStart=/usr/local/bin/juicefs mount \
  --cache-dir /var/jfsCache \
  --cache-size 30720 \
  -o allow_other \
  ${META_URL} /mnt/nanzi-data
ExecStop=/bin/fusermount -uz /mnt/nanzi-data
Restart=always
RestartSec=5
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
```

启动并设为开机自启：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now juicefs-nanzi-data
df -h /mnt/nanzi-data
```

### 4.4 对齐 Docker Compose 配置

编辑 `docker/.env`，将 `HOST_DATA_DIR` 指向 JuiceFS 挂载目录：

```dotenv
HOST_DATA_DIR=/mnt/nanzi-data
```

然后按常规方式重启容器：

```bash
cd docker && docker compose up -d
```

DooD 架构下，平台会自动把 `/mnt/nanzi-data/agent_workspaces/<user_key>` 等目录 bind mount 给各个 Docker 沙箱容器，无需其他配置修改。

---

## 五、存量本地数据迁移指南

如果现有环境已有业务数据（用户工作区、团队空间、技能、头像、上传附件等），请按以下流程迁移，**切勿在应用持续写入时热拷贝后直接切换**。

### 5.1 Docker 宿主机迁移

```bash
# 1. 在线预同步（业务不中断，先搬走 99% 冷数据）
rsync -aHAX --info=progress2 ./data/ /mnt/nanzi-data/

# 2. 停服进入短暂停写窗口
cd docker && docker compose stop ai-agent

# 3. 增量终同步（带 --delete 对齐最后几分钟的增删）
rsync -aHAX --delete ./data/ /mnt/nanzi-data/

# 4. 修改 docker/.env 中 HOST_DATA_DIR=/mnt/nanzi-data 并启动
docker compose up -d
```

### 5.2 Kubernetes 迁移（旧 RWO PVC → 新 JuiceFS RWX PVC）

1. 先把平台缩容到 `0`（确保旧 RWO PVC 释放且停止写入）：
   ```bash
   kubectl -n nanzi-ai-agent scale deployment nanzi-ai-agent --replicas=0
   ```
2. 运行一次性迁移 Job，同时挂载旧 PVC（`/old-data`）与新 JuiceFS PVC（`/new-data`）：
   ```yaml
   apiVersion: batch/v1
   kind: Job
   metadata:
     name: nanzi-data-migrate-to-ks3
     namespace: nanzi-ai-agent
   spec:
     backoffLimit: 1
     template:
       spec:
         restartPolicy: Never
         containers:
           - name: migrate
             image: alpine:3.20
             command:
               - sh
               - -c
               - |
                 apk add --no-cache rsync &&
                 rsync -aHAX --numeric-ids --info=progress2 /old-data/ /new-data/ &&
                 echo "Migration completed successfully."
             volumeMounts:
               - name: old-data
                 mountPath: /old-data
                 readOnly: true
               - name: new-data
                 mountPath: /new-data
         volumes:
           - name: old-data
             persistentVolumeClaim:
               claimName: nanzi-ai-agent-data
           - name: new-data
             persistentVolumeClaim:
               claimName: nanzi-ai-agent-data-ks3
   ```
3. 确认 Job 成功后，修改 `k8s_deploy/deployment.yaml` 将 `claimName` 指向 `nanzi-ai-agent-data-ks3`，恢复副本数启动：
   ```bash
   kubectl -n nanzi-ai-agent scale deployment nanzi-ai-agent --replicas=1
   ```
4. 观察业务稳定运行 3~7 天后，再归档或清理旧 PVC。

---

## 六、上线前验收自检脚本

切换挂载后、开放业务流量前，请在平台容器内（或宿主机挂载目录下）执行以下 POSIX 契约验证脚本，确保底层确实是完整 POSIX（防止误配到伪 POSIX 挂载）：

```bash
python3 - <<'EOF'
import os, shutil, tempfile, time

root = "/app/data" if os.path.isdir("/app/data") else "/mnt/nanzi-data"
probe = tempfile.mkdtemp(prefix=".ks3_posix_probe_", dir=root)
try:
    # 1. O_EXCL 排他创建（防覆盖上传）
    f1 = os.path.join(probe, "a.txt")
    with open(f1, "xb") as fh:
        fh.write(b"hello-ks3")
    try:
        open(f1, "xb")
        raise AssertionError("O_EXCL 未生效")
    except FileExistsError:
        print("[OK] O_EXCL 排他创建正常")

    # 2. 硬链接 os.link 与稳定 inode（团队历史版本快照 & 技能挂载校验）
    f2 = os.path.join(probe, "a.link")
    os.link(f1, f2)
    st1, st2 = os.stat(f1), os.stat(f2)
    assert st1.st_ino == st2.st_ino and st1.st_ino > 0, "硬链接 inode 不一致"
    print(f"[OK] 硬链接与 inode 稳定 (ino={st1.st_ino})")

    # 3. 目录原子 rename（回收站 & 团队空间删除）
    d1 = os.path.join(probe, "dir_src")
    d2 = os.path.join(probe, "dir_dst")
    os.makedirs(d1)
    for i in range(50):
        with open(os.path.join(d1, f"f_{i}.txt"), "w") as fh:
            fh.write("x")
    t0 = time.perf_counter()
    os.rename(d1, d2)
    dt_ms = (time.perf_counter() - t0) * 1000
    assert os.path.isdir(d2) and not os.path.exists(d1)
    print(f"[OK] 目录原子 rename 正常 ({dt_ms:.2f} ms)")

    # 4. stat 延迟摸底
    t0 = time.perf_counter()
    for i in range(50):
        os.stat(os.path.join(d2, f"f_{i}.txt"))
    avg_ms = (time.perf_counter() - t0) * 1000 / 50
    print(f"[OK] 平均 stat 延迟: {avg_ms:.2f} ms")
finally:
    shutil.rmtree(probe, ignore_errors=True)
EOF
```

**功能端到端人工验收清单**：
- [ ] 工作空间网页端：上传文件 → 在线预览 → 重命名 → 移入回收站 → 还原 → 永久删除；
- [ ] 团队空间：新建文件 → 二次覆盖写 → 查看历史版本并回滚；
- [ ] 智能体对话：让 AI 在沙箱执行 Bash 写文件，确认前端工作空间抽屉立即可见且能预览；
- [ ] 核对 KS3 控制台：确认目标 Bucket 中已出现 `chunks/` 对象块写入。

---

## 七、生产运维与避坑清单

1. **元数据库备份（最高优先级）**
   - JuiceFS 元数据（`juicefs_meta`）与 KS3 数据块**缺一不可**。
   - 务必对 `juicefs_meta` 开启每日定时逻辑备份（`juicefs dump` 或 `mysqldump` / `pg_dump`），并将元数据备份文件异地留存。
   - 若 KS3 桶开启了对象版本控制，请配合评估存储费用与 JuiceFS 回收站（`--trash-days`）策略，避免重复计费。

2. **节点本地缓存盘规划**
   - `cache-dir`（默认示例 `/var/jfsCache`）建议放在节点独立的 SSD/NVMe 盘，**不要放系统根盘把 `/` 写满**；容量建议预留 `30GB ~ 100GB`（通过 `cache-size` 精确封顶，JuiceFS 会自动 LRU 淘汰）。

3. **内置浏览器（Playwright）目录锁风险提醒**
   - 当前代码未改动时，内置浏览器 Profile 默认落在 `/app/data/browser-profiles`（进入 JuiceFS）。
   - 单副本轻度使用通常可用；若重度使用内置浏览器或开启多副本，建议在 K8s `deployment.yaml` 中单独给 `/app/data/browser-profiles` 挂一个 `emptyDir`（遮蔽到节点本地盘），避免 Chromium SQLite 在共享卷上发生文件锁冲突。

4. **多副本部署（`replicas >= 2`）前必须了解的现有代码边界**
   - JuiceFS RWX 已经解除了存储层的多副本阻塞，但**在当前代码零改动前提下**直接开 `replicas >= 2` 需注意 3 个应用层边界：
     1. **定时任务**：只在一个主副本设置 `TASK_SCHEDULER_ENABLED=true`，其余副本设为 `false`（并配置可读的 `NODE_ID` 便于日志与诊断区分）。
     2. **沙箱空闲回收**：当前 K8s 沙箱空闲计时在各进程内存中，多副本时建议把平台后台「沙箱空闲回收时长（`sandbox_idle_time`）」适当调大（如 `60` 分钟），或等后续把活跃心跳切到 Redis 后再开严格回收。
     3. **容量与技能缓存**：工作区 `/usage` 与技能发现缓存目前在各进程内存中（TTL 约 60s），多副本时可能存在最多 60s 的展示延迟，属于最终一致；大目录（如含数万文件 `node_modules`）首次点开容量统计在网络盘上会比本地盘慢，请知悉。

5. **日常巡检常用命令**
   ```bash
   # 查看文件系统用量、对象数与元数据状态
   juicefs status "$META_URL"

   # 检查并清理孤儿数据块（谨慎使用，先不加 --delete 做 dry-run）
   juicefs gc "$META_URL"

   # 实时观测 FUSE 读写吞吐、缓存命中率与延迟
   juicefs stats /mnt/nanzi-data
   ```
