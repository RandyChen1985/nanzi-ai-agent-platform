# 集群验收 Gate 0 / Gate 1

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-16 |
| 状态 | 进行中；**优先 Docker / 本机双进程验收**（团队无 K8s 运维能力时不必上集群） |
| 范围 | 多副本**前置基础设施** + **调度器 Leader**；不含 SSE/文件压测/事件洪峰/沙箱全量（Gate 2+） |

---

## 1. 目标场景

`replicas ≥ 2` 之前必须先证明：

1. 存储与滚动策略允许两 Pod 共存（Gate 0）；
2. 定时任务只会有一个 Leader 在跑，Leader 挂了 Standby 能接管（Gate 1）。

默认 `k8s_deploy/deployment.yaml` **保持** `replicas: 1` + `Recreate`。多副本示例见：

- `k8s_deploy/pvc-rwx.example.yaml`
- `k8s_deploy/deployment-multireplica.example.yaml`
- `k8s_deploy/ingress.example.yaml`（已含 SSE 超时与会话粘性）

---

## 2. Gate 0 — 基础设施（未过不许扩副本）

| # | 场景 | 通过标准 | 证据 |
| --- | --- | --- | --- |
| 0.1 | 所有 API Pod 同一主库 | 读写一致；迁移只跑一套 | 连接串 / `DATABASE_TYPE` |
| 0.2 | 所有 Pod 同一 Redis Stack，`REDIS_DB=0` | 锁与心跳跨 Pod 可见 | `lock:scheduler_leader`、实例诊断 |
| 0.3 | 数据目录挂在外部 KS3 上的文件系统 | 两 Pod 同时挂载可写。平台与沙箱挂同一块。不要用 s3fs 把桶直接挂成磁盘 | JuiceFS CSI，PVC `ReadWriteMany` |
| 0.4 | Deployment `RollingUpdate`，`replicas≥2` | 滚动时新旧可并存 | 使用 multireplica 示例 |
| 0.5 | Ingress SSE 超时 + 粘性 | 长连接注解已配 | `ingress.example.yaml` |

**操作顺序建议**：先 0.1/0.2 → 备份并切 RWX（0.3）→ 再改 RollingUpdate 与副本（0.4）→ 核对 Ingress（0.5）。

---

## 3. Gate 1 — 调度器 Leader

### 3.1 产品口径

- 多副本下 **每台都可以** `TASK_SCHEDULER_ENABLED=true`。
- 只有持有 Redis 租约 `lock:scheduler_leader` 的进程拉起 APScheduler；其余 Standby 每 15s 重试接管。
- 诊断页「主节点」= **持有 Leader 租约且调度器在跑**，不是「env 打开了调度开关」。

### 3.2 验收用例

| # | 场景 | 通过标准 |
| --- | --- | --- |
| 1.1 | 两副本同时启动 | 日志仅一台「Event/APScheduler 启动成功」；另一台 Standby 提示 |
| 1.2 | 诊断页 | 恰有 **1** 个 primary；不出现 multi_primary（脑裂） |
| 1.3 | 删除 / 停掉 Leader Pod | 租约过期后 Standby 接管；定时任务不双跑 |
| 1.4 | 滚动升级窗口 | 同一 cron 在窗口内执行次数符合预期（不因双 Leader 翻倍） |

### 3.3 Docker / 本机验收（推荐，无 K8s 时主路径）

| 方式 | 命令 | 说明 |
| --- | --- | --- |
| **process（默认）** | `docker/verify-ha-gate01.sh process` | 本机双 uvicorn（8012/8013），`REDIS_DB=15` 与日常 `./dev.sh` 隔离；含杀主接管 |
| **docker** | 先 `docker compose -f docker-compose.ha.example.yml --env-file .env up -d`，再 `./verify-ha-gate01.sh docker` | 需已有 `nanzi-ai-agent` 镜像；自动验双 health + B Standby；杀主接管见脚本提示 |

文件：

- `docker/docker-compose.ha.example.yml`
- `docker/verify-ha-gate01.sh`

K8s 多副本示例仍保留在 `k8s_deploy/*multireplica*`，仅当团队具备集群运维时再启用。

---

## 4. 明确不在本期

- Gate 2：SSE / 取消跨 Pod  
- Gate 3：文件并发读写压测  
- Gate 4+：事件洪峰、PICC、沙箱多副本  

## 5. 事件中心多实例前提（与 Gate 1 并行可验）

事件派发**不是** Leader 独占：每台可开 `EVENT_DISPATCH_WORKER=1`，靠：

1. Redis 队列 `nanzi:events:dispatch`（多消费者 BRPOP）；
2. DB CAS claim（`queued`→`dispatching`）；
3. Redis 跨节点 inflight 租约 `nanzi:events:inflight:{event_id}`（防长任务被他节点 stale 回收误双跑）。

本机无 K8s 时：`./docker/verify-ha-events.sh`（三进程 + `REDIS_DB=15` 隔离开发队列）。 

任一门红 → 副本缩回 1，集群验收记失败。

---

## 5. 代码落点

| 文件 | 作用 |
| --- | --- |
| `app/services/ai/scheduler_service.py` | `holds_leader_lock()` |
| `app/services/instance_registry.py` | primary 对齐 Leader；告警文案 |
| `k8s_deploy/*multireplica*|pvc-rwx*.example.yaml` | 多副本示例（默认 kustomization 不引用） |
| `tests/core/test_instance_registry.py` | 告警契约 |
| `tests/test_k8s_deploy_docs_contract.py` | 示例与文档锚点 |
