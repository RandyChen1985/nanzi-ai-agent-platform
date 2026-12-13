# 团队空间只读挂载进沙箱（P1：Docker / P2：K8s）

- 状态：P1 已实现（Docker）；P2 已实现（K8s，subPath 形态），待集群实机验收
- 关联规格：[`2026-12-04-team-shared-workspace-design.md`](./2026-12-04-team-shared-workspace-design.md) §14
- 关联代码：`app/services/ai/runtime/agentscope/{workspace,team_mounts,k8s_workspace}.py`
- P2 实施计划：[`2026-12-11-team-mount-k8s-p2.md`](../plans/2026-12-11-team-mount-k8s-p2.md)

## 1. 背景与目标

§14.4 当初把「沙箱 Bash 访问团队目录」列为不做，理由是：一旦把 `data/team` 挂进容器，
就必须把「有权限的空间集合 + 各自读写档位」编进容器挂载签名，否则**撤权后容器还活着就
仍能写**；而团队授权变更远比技能变更频繁，代价是每次授权调整都触发容器重建。

实际使用中「在团队目录里跑 python / grep / 批量脚本」是高频诉求，而现状只能走宿主文件
工具（逐条 ACL 判定 + 路径翻译 + 工具往返），大目录处理明显更慢。

本期目标：**只读**挂载，解决「在容器里跑命令处理团队文件」的诉求，同时把上面那条撤销
漏洞仍然堵住（撤权 = 容器身份变化 → 换沙箱）。

非目标（P1 不做）：

- 写挂载（写团队仍走宿主 `Write`/`Edit`/`word_document_write`）；
- 撤权即时断连（沿用「摘缓存 + 有任务则延后关闭」语义，不打断进行中任务）；
- 管理员全量挂载（管理员看全部仍走宿主工具与工作空间页）；
- ~~`.versions` / `.trash` 的挂载级排除~~：**已改为结构性排除**（见 §2 不变量 2 与 §7），
  不再依赖提示词。残留项只剩「容器内看不到空间根下的散文件」这一形态取舍；
- K8s 运行时（P2，同一份挂载计划换 subPath 实现）。

## 2. 不变量

1. **挂载点用 `space_id`，不用 slug**：`ls /workspace/.team` 只出现自己有授权的空间，
   别人的空间连名字都不出现（与 §12 口径一致）。
2. **一个可读前缀一条 ro 挂载**：粒度等价于目录级 ACL，容器内不做逐条判权。
   「整空间授权」分两种形态：**owner** 直接挂空间根；**成员**用 tmpfs 遮罩空间根、
   再逐一级子目录挂载——`.trash`（别人删掉的文件）与 `.versions`（覆盖前历史副本）因此
   **结构性**不进容器。`_team_permission` 对成员的 `.trash` 是硬拒绝，只读挂整根会让
   Bash 里一条 `cat` 绕过它（等于「删除不再等于撤权」），所以不能靠提示词兜。
3. **`data/team` 总根永不挂**：能列出所有空间名，等于泄露存在性。
4. **身份令牌与挂载集合同源**：先算集合 → 由集合算签名 → 令牌带签名 → 用同一集合挂载。
   任何分支都不允许「令牌说新的、挂载还是旧的」。
5. **零授权等于历史行为**：没有可挂载内容时令牌不加后缀，容器名/缓存键与改造前完全一致，
   上线不会引发全平台沙箱重建。
6. **令牌只能由「实际挂得上的集合」派生**：先算集合（含「目录不存在就剔除」）→ 由集合算
   签名 → 同一份集合既进令牌也进挂载。任何分支若让令牌说的是 A 集合、挂载给的是 B 集合，
   就会出现「下次取用永远判失配」的重建循环。

## 3. 挂载计划（`team_mounts.py`）

输入是 ACL 快照 `fs_acl.spaces[<id>].{slug, prefixes}`（`build_acl_snapshot` 已过滤
`status != ENABLED` 与 `slug LIKE '%~d%'` 的回收空间，并把「深层 read 收窄根 write」算好）。

对每个空间：

- 遍历 `prefixes` 的声明前缀，取 `effective_permission(prefixes, prefix) in (read, write)`
  的前缀（整空间授权即 `""`）；
- **前缀合并**：若某可读前缀被另一个更短的可读前缀覆盖，丢弃它（少挂一条）；
- 校验 `slug`（非空、无 `/`、无 `..`、不以 `~` 开头），非法条目跳过并 WARN；
- 全局按 `(space_id, rel_prefix)` 排序，超出 `TEAM_MOUNT_MAX_ENTRIES`（默认 32）截断并 WARN。

产出的 `TeamMountPlan`：

```
entries:   [TeamMountEntry(space_id, slug, rel_prefix), ...]
signature: sha256("\n".join(sorted(f"{space_id}|{slug}|{rel_prefix}"))) [:12]
```

签名由**实际 entries** 派生（构造上保证一致），不读数据库、不依赖版本号。

> 为什么不用 `user_acl_version` 做身份：`invalidate_acl_snapshot(uids)` 只在能算出受影响
> 用户 id 时才 `INCR` 用户版本；**部门/角色成员批量变更算不出 id**，只 `INCR` 全局版本。
> 用用户版本会漏掉这类撤权；用全局版本会让一次授权变更吵醒全平台所有容器。集合哈希两头
> 都躲开了。

## 4. 容器身份令牌

```
identity_token = <skills_token>[-t<team_signature>]
workspace_id   = <user_key_prefix>-<identity_token>   → 容器名 as_ws_<workspace_id>
cache_key      = <root>::<user_key>::<identity_token>::<policy>
```

- `<skills_token>` 仍是 `_skill_paths_cache_token(skill_paths)`，**`layout`（技能目录分片名
  与指纹文件名）继续只用它**——团队授权变化不会复制技能目录。
- `team_signature` 只有非空时才拼后缀，保证零授权用户完全不变。
- `_extract_layout_token_from_workspace_id` / `_sandbox_workspace_id_pattern` 各改一处正则，
  容忍可选 `-t[0-9a-f]{12}` 后缀（反查路径不需要知道团队签名也能匹配到容器）。
- 容器/Pod 额外打标签 `nanzi.ai/team-mount-identity = <team_signature>`，供只读入口
  （终端/状态）比对，属于**防御层**，真正的换容器判据是令牌。
- 只读入口的「按精确容器名反查期望实例」（`_try_lookup_expected_docker_container`）只拼
  技能令牌，对带 `-t<hash>` 的容器命中不到 → 按「没有这台沙箱」处理（fail-closed）。
  主路径靠 `_workspace_sandbox_refs` 里的完整缓存键精确命中，不依赖这条兜底。

## 5. 判定矩阵（要不要换容器）

| 变化 | 令牌 | 行为 |
| --- | --- | --- |
| 团队文件内容增删改 | 不变 | **不换容器**，bind mount 实时可见 |
| 空间改名（name） | 不变 | 不换 |
| 授权新增/撤销/改档 | 变 | 换容器 |
| 部门/角色成员变更 | 变 | 换容器（集合变了） |
| 空间停用/删除 | 变 | 换容器（快照里没了） |
| 技能集合变化 | 变 | 换容器（现状） |
| 技能正文/inode 变化 | 不变 | 现有内容指纹重刷 `.seed`，不换（现状） |
| 快照读取失败 | 沿用进程内上次成功计划 | 不抖动；从未成功过则本次零挂载 |

生命周期语义与技能一致：**不 kill 进行中的任务**。判定过期时先摘缓存，再视
`_sandbox_active_exec_counts` 走 `deferred close`（有任务等结束，无任务立刻关）。

## 6. Docker 挂载实现

两种形态（`_resolve_team_readonly_specs`）：

```
# owner 的整空间授权：直接挂根
bind:   <data>/team/<slug> → /workspace/.team/<space_id>                                ro

# 成员的整空间授权：父层 tmpfs 遮罩 + 逐一级子目录（跳过点目录与根级散文件）
tmpfs:  /workspace/.team/<space_id>                                                     size=4m
bind:   <data>/team/<slug>/<child> → /workspace/.team/<space_id>/<child>                 ro

# 子前缀授权（成员或 owner 都一样）：直接挂该前缀目录
bind:   <data>/team/<slug>/<rel_prefix> → /workspace/.team/<space_id>/<rel_prefix>       ro
```

- 父目录用 tmpfs 遮罩，理由同技能直挂：既不让用户自建的 `team/` 目录被当作容器内团队
  路径，也不让用户往容器里写东西落到宿主工作区（`team` 已加入工作区保留目录名）。
  **注意**：受 Docker 建挂载点的方式影响，宿主工作区里会留下
  `agent_workspaces/<user>/team/<space_id>/` 这样的**空壳目录**（容器删除后仍在），
  「销毁即消失」的说法不成立，清理记入待办。
- 目标父链由 Docker 自动创建（都在 tmpfs 内，容器销毁即消失）；这套组合技能直挂已在用。
- 路径映射（`_build_sandbox_file_tool_mount_mappings`）必须**逐前缀一条**：
  `(/workspace/.team/<space_id>/<rel_prefix>, <data>/team/<slug>/<rel_prefix>, "ro")`，
  且排在 `/workspace` 之前。容器用 `space_id`、磁盘用 `slug`，一条通用映射翻译不了。
- 容器以 root 运行，宿主 `data/team/*`（750）可读；将来改 non-root 沙箱需同步 uid。

## 7. 提示词与安全边界

- `list_accessible_directories` 的 `paths.bash` 由空串改为 `/workspace/.team/<space_id>`，
  并说明：只读、`.versions`/`.trash` 不得读取、写回团队仍走宿主工具。
- 敏感目录（`.trash` / `.versions`）：**结构性排除**，不依赖提示词。实测「ro bind 内部再叠
  tmpfs 遮蔽」不可行（runc 建挂载点时报 `read-only file system`），所以对成员整根授权改成
  「父层 tmpfs + 逐一级子目录 ro bind」；owner 不遮罩（平台本就允许所有者看自己空间的
  回收站与历史副本，挂整根不增加越权面）。
- 遮罩形态的两个取舍：① 空间根下的**散文件**在 Bash 里看不到——实测（Docker 28.3.3，
  `-v` 与 `--mount type=bind` 两种写法都试过）在 tmpfs 父挂载下把文件挂到 tmpfs 内时，
  Docker/runc 会把目标建成**目录**（`cat` 报 `Is a directory`），不是路径写错；根级文件
  用宿主文件工具读。② 一级子目录的增删不改身份签名（签名只认 ACL 前缀），新增目录要等
  下次换台才在容器里可见；每个空间最多展开 64 个，超出 WARN。
- 已知边界：Bash 可以把团队文件 `cp` 到 `/workspace`（等于外带）。宿主 `Read` 本来也能读
  全文再写进个人目录，不算新增通道，但批量导出更顺手，需在提示词与数据规范里点明。
- 撤权后旧容器在「空闲」前仍能读已挂载目录；有活跃任务时等任务结束再关（与技能一致）。

## 8. 降级

| 失败点 | 行为 |
| --- | --- |
| 快照加载异常 | 用进程内上次成功计划；从未成功则零挂载（WARN） |
| 某前缀目录不存在/权限不足 | 跳过该条，签名按**实际挂上**的集合算（避免每次重试都换容器） |
| 条目超上限 | 截断 + WARN，提示词如实说明「部分目录未挂载」 |

## 9. 测试计划

单测（`tests/ai/runtime/test_team_mount_plan.py` 新建）：

1. 集合生成：整空间授权、深层前缀、收窄前缀合并、停用空间缺失、非法 slug 跳过、超上限截断；
2. 签名：同输入同签名、顺序无关、内容变化不变、集合变化必变、空集合为空串；
3. 令牌：零授权时 `identity_token == skills_token`（迁移兼容）、有授权时带后缀、
   缓存键与 workspace_id 同源；
4. 正则：`_extract_layout_token_from_workspace_id` 容忍带后缀、`_sandbox_workspace_id_pattern`
   能匹配带后缀的容器名；
5. 映射：逐前缀生成、`space_id` → `slug` 双向翻译、排在 `/workspace` 之前。

手工验收：`docker inspect` 看 mounts；容器内 `cat/ls` 通、`echo > f` 报 Read-only；
`ls /workspace/.team` 只出现自己的 space_id；撤权后终端被拒并提示；发新消息后新容器名带新令牌。

## 10. 分期

- **P1（本文）**：Docker 只读挂载 + 身份令牌 + 映射 + 提示词 + 单测。
- **P2**：K8s 同构（emptyDir 遮罩 + 逐前缀 `subPath` ro volumeMount + subPath 预创建）。
- **P3（可选）**：会话级 opt-in 降低挂载数、`.versions` 精细排除、撤权即时断连。

## 11. 实施记录（P1）

落地时踩到并已修掉的几个点，后续改这块先看这里：

1. **团队计划不能在单飞之外 `await`**。`get_local_workspace` 里「会话缓存命中 → 核对是否
   过期」发生在 `_await_workspace_build` 之前；在那里 await 一次快照加载会把并发请求的
   到达时序打散，`test_failed_build_is_shared_and_retried_next_time` 直接抓到「同一
   cache_key 被建了两遍」。改法：顶层用 `plan_from_user_snapshot()`（读请求入口已注入的
   `fs_acl`，同步、零 IO），真正的权威解析放在 `_build_pair`（单飞内部）里 `await`，
   并回写进程内计划缓存。
2. **身份令牌的后缀不能污染技能分片**。`layout`（`sandbox/skills-<layout>` 目录名、指纹
   文件名、孤儿目录回收判据）必须只用技能部分：新增 `_split_identity_token()`，凡是把
   缓存键里的令牌当 layout 用的地方（`_sandbox_skills_snapshot_is_current`、
   `collect_orphan_sandbox_skills_dir`、`_is_same_layout_token`、`_describe_stale_skill_change`、
   `_workspace_id_parts`）一律先剥后缀。
3. **孤儿目录回收的「在用」判据要按技能 layout 比对**，不能按完整令牌字符串比——否则同
   用户另一台带团队签名的容器不会被认成「还在用这个技能目录」，可能误删。
4. **两处源码级契约测试同步更新**：`test_both_sandbox_adapters_receive_skills_mount_identity`
   现在断言「技能标签 + 团队标签一起下发」；`test_sandbox_skill_seed_fingerprint` 的
   `fake_acquire` 替身补了 `team_mounts` 形参。
5. **K8s 侧暂不挂载**：`_acquire_k8s_workspace` 不接团队计划，因此 K8s 沙箱的身份令牌不带
   团队后缀、也不下发团队标签（P2 时两者一起加，否则光改一半只会白白重建 Pod）。

## 12. 代码评审后的修复（第二轮）

两名独立评审（并发/生命周期视角、安全/文件系统视角）提出的问题，逐条修复情况：

| 级别 | 问题 | 处理 |
| --- | --- | --- |
| Critical | ro bind 整根挂载把 `.trash` / `.versions` 带进容器，成员在 Bash 里能读「别人删掉的文件」 | **已修**：成员整根授权改「tmpfs 遮罩空间根 + 逐一级子目录 ro bind」（实测父 tmpfs + 子 bind 可用、ro 父内叠 tmpfs 不可用）；owner 不遮罩 |
| Critical | DooD 部署下 bind source 用了服务侧路径，宿主 daemon 会建空目录挂进来 | **已修**：`_team_specs_to_bind_mounts` 走 `_resolve_docker_host_data_path`，与公共 docs 同口径；存在性判断仍用服务侧路径 |
| Critical | 顶层同步推导与单飞内权威解析的「存在性过滤」口径不同 → 会话缓存每轮判过期 → 每轮重建容器 | **已修**：两条路径共用 `filter_existing_entries`（含 realpath containment 防软链逃逸） |
| Critical | 惰性代理把团队计划冻结在构造时刻 → 撤权后仍按旧计划拉起/复用，甚至重新物化已撤权目录 | **已修**：新增 `LazySandboxWorkspaceProxy.refresh_team_mounts()`，命中代理时比对签名；不一致则摘会话缓存重建（未拉起时直接换计划，零代价） |
| Important | 只读入口（终端/状态/exec）不核对团队维度，撤权后仍能 `cat` 到空闲回收 | **已修**：`_conversation_stale_skills_snapshot` 接入 `_expected_team_signature()`，比**完整**身份令牌（`_extract_full_identity_token`）；拿不到同步来源时返回 `None` 不误杀 |
| Important | `list_accessible_directories` 的 `paths.bash` 恒为空（赋值顺序错），与 docstring 承诺不符 | **已修**：策略解析前移；`paths.bash` 改为**由挂载计划派生**（只给真的挂上的空间，管理员分支不再给假路径） |
| Important | 降级缓存无 TTL、撤权不失效 → 「快照故障 + 撤权」时无限期沿用旧挂载 | **已修**：`_plan_cache` 带加载时刻，超过 `TEAM_MOUNT_PLAN_CACHE_TTL_SECONDS`（600s）即 fail-closed 到空计划 |
| Important | 单飞外两条 `_build_pair` 各自解析计划，可能各建一台容器 | **已修**：与 `cached_team_mount_plan_or_none` 签名一致时复用，免二次读快照 |
| Important | 文件工具映射把 `Write /workspace/.team/x` 翻译到用户自己工作区并写成功 | **已修**：映射表追加 `(/workspace/.team, None, "ro")` container-only 兜底 |
| Minor | 过期文案把「团队没变、技能内容变了」误报成团队授权变更 | **已修**：`_describe_stale_skill_change` 现在比较当前签名而不是「旧签名非空」 |
| Minor | tmpfs 挂载点会在用户工作区留空壳目录；用户自建 `team/` 被静默遮蔽 | **部分处理**：`team` 加入 `USER_WORKSPACE_RESERVED_DIR_NAMES`（新建同名目录被拦）；空壳目录由 Docker 创建，暂不主动清理（记入待办） |
| Minor | 容器标签 `nanzi.ai/team-mount-identity` 只写不读 | **保留**为可观测元数据（判定已由令牌 + 只读入口的完整令牌比对承担），注释已如实标注 |
| Minor | `TeamMountEntry` 无防御性校验、`_normalize_prefix` 遇到坏 rel_path 会让整份计划失败 | **未修**（上游 `_safe_slug` / `effective_permission` / containment 已挡住；记为纵深防御待办） |

## 13. 第二轮评审（针对上一轮修复本身）

| 级别 | 问题 | 处理 |
| --- | --- | --- |
| Important | 软链 containment 的基准是**团队总根**：指向 `data/team/<另一个 slug>` 的软链能通过（跨空间越权读） | **已修**：`filter_existing_entries` 改为「空间根必须是团队根的真实直接子目录」+ 前缀校验以**该空间根**为基准；`_resolve_team_readonly_specs` 展开子目录时同样以空间根为基准 |
| Important | 撤权 + 该容器有进行中任务时，会走「同令牌暂缓重建」分支继续复用**已撤权的旧容器**（撤权实际生效时间 = 长任务剩余时长） | **已修**：新增 `_is_same_identity_token()`（比完整令牌）替换暂缓判断——团队签名变了就是新容器名，不存在同名撞车，可以立刻换台；逐出 reason 拆出 `team mounts stale`（仍「有任务则延后关闭」，不打断） |
| Important | 挂载点 `/workspace/team` 会在用户工作区留下可见空壳目录，而 `team` 又被加进保留名 → 用户看得见、删不掉 | **已修**：挂载根改点开头 `/workspace/.team`（点开头在列表/搜索/统计里天然隐藏，空壳不可见即无害），并**撤销** `team` 保留名（用户自建 `team/` 不再被遮蔽） |
| Important（评审意见，未采纳） | 「根级散文件挂不了」是误诊，单文件 bind 可用 | **未采纳**（附实测）：本机 Docker 28.3.3 上 `-v` 与 `--mount type=bind` 在 tmpfs 父下都把目标建成目录；评审的相反结论可能来自源路径不存在或未叠 tmpfs 父。结论维持「散文件用宿主工具读」 |
| Minor | `rel_prefix` 含 `..` 时，容器内挂载点会被 Docker 归一化（实测 `.../sp-1/../..` 让 `/workspace` 被团队目录覆盖） | **已修**：`_normalize_prefix` 拒 `..` 并 WARN；正常写入口本来就拒 |
| Minor | `_resolve_exact_sandbox_cache_key_for_exec` 只按技能令牌拼键 → 团队容器恒 miss，心跳退化到「按用户扫全部沙箱」 | **已修**：改用完整身份令牌 |
| Minor | 名字解析不出时先跑了一次技能发现（兜底段顺序） | **已修**：先取令牌，解析不出直接放行 |
| Minor | `HOST_DATA_DIR` 配了但路径既不在 `/app/data` 也不在其下时，宿主 daemon 静默建空目录 | **已修**：`_resolve_docker_host_data_path` 对该情形打一次性 WARN（每个路径一条） |
| Minor | 映射表刷新时机、`store_team_mount_plan` 注释契约、总 bind 数上限、只读入口措辞 | **未修**（窗口窄/影响小，记为待办；文档已如实标注） |

## 14. P2 实施记录（K8s）

P1 把「ACL → 挂载计划 → 签名 → 身份令牌 → 路径映射 → 撤权核对 → 提示词」全部做成了策略无关层，
P2 只补「同一份计划在 K8s 上怎么表达」。改动面：`team_mounts.py`（PVC 相对路径）、
`workspace.py`（展开逻辑注入 + 两条链路接线）、`k8s_workspace.py`（Pod spec）。

1. **形态**：一条 emptyDir 遮罩 `/workspace/.team` + 每个可读前缀一条 `shared-data`
   只读 `subPath` volumeMount。Docker 的「每个遮罩空间一条 tmpfs」在 K8s 上不需要——
   一条 emptyDir 同时解决「成员空间根遮罩」与「挂载点目录不写回用户工作区（PVC 上不留空壳）」。
2. **展开逻辑复用**：`_resolve_team_readonly_specs(plan, source_for=...)`，Docker 传默认
   （服务侧绝对路径，后续再翻宿主路径），K8s 传 `lambda entry, rel: entry.pvc_subpath_for(rel)`。
   **存在性判断、子目录枚举、realpath containment 仍然全部基于服务侧路径**——K8s 侧能这么做
   的前提正是「后端 pod 挂着同一个共享 PVC」，服务侧路径与 PVC 内路径一一对应。
3. **预创建**：`_ensure_local_team_subpaths()` 在 `get_data_base_dir()`（PVC 挂载点）下
   `makedirs` 每条 subPath。best-effort，与 `ensure_k8s_public_data_subdirs` 同一假设；
   失败只 WARN（远端卷无法预判，宁可让 kubelet 报真实错误）。
4. **独立空卷降级**：`_k8s_shared_pvc_available_for_team()` 在**算身份令牌之前**判定，
   不可用（`sandbox_k8s_existing_pvc=none` 或探测失败）时把计划置空 → Pod 名不带 `-t<hash>`、
   也不挂载。顺序写反会得到「Pod 名宣称挂了团队目录、容器里一个都没有」的幽灵沙箱，且因签名
   固定会被反复复用（单测用变异验证钉住了这个顺序）。
5. **复连核对**：Pod 标签新增 `nanzi.ai/team-mount-hash`（仅可观测 + 复连前核对，主闸仍是
   Pod 名里的签名）。`_ensure_pod` 的失配判定除「期望的每个键都相等」外，还覆盖「现存 Pod 带
   团队标签、当前期望零挂载」——否则撤权后老 Pod 会带着已失效的 subPath 被永久复用。
6. **实施补充（计划里漏掉的坑）**：`build_k8s_workspace_with_nanzi_adapter` 末尾
   `return _NanZiK8sWorkspace(...)` 必须**显式转发** `team_mount_specs` / `team_mount_identity`；
   漏了会被 `**kwargs` 吞掉，Pod 既无挂载也无标签，而调用方的令牌仍带签名。
7. **已知取舍**（与 P1 一致，非新增）：遮罩形态下空间根散文件在 Bash 里看不到（用宿主 Read）；
   一级子目录增删不改签名，要等下次换台才可见。`/workspace/.team` 的 emptyDir 遮罩本身
   **不会**写回用户工作区；但 kubelet 创建该挂载点目录时，父路径 `/workspace` 已经挂在 PVC 的
   `agent_workspaces/<user>` 上，因此仍可能留下一个点开头空壳（与 Docker 同现象，不可见、
   无害，不主动清理；集群验收时确认一次即可）。

## 15. P2 第二轮评审（并发/生命周期 + 安全/集群语义）

两名独立评审（并发与生命周期视角、安全与 Kubernetes 语义视角）提的问题与处理：

| 级别 | 问题 | 处理 |
| --- | --- | --- |
| Critical | **降级只改了取用侧**：`_acquire_k8s_workspace` 把计划降级为空、Pod 名不带 `-t`，但期望侧（会话缓存过期核对 / `_expected_team_signature` / 目录清单 `paths.bash`）仍按非空计划算 → 每轮判失配、每轮重建 Pod，终端永久被拒，模型拿到打不开的 `/workspace/.team/<sid>` | **已修**：新增进程内能力结论 `k8s_team_mounts_capability_sync()`（带 60s TTL，`None` 一律按「判不了」不降级），由 `_k8s_shared_pvc_available_for_team()` 写入；三处同步消费方（`_expected_team_signature`、`get_local_workspace` 顶层计划、目录清单 `paths.bash`）在 `False` 时对齐成空；`_build_pair` 在单飞内先探测再定计划 |
| Critical | `team-view` emptyDir 无 `size_limit`（Docker 侧 tmpfs 有 `size=4m`）：遮罩根对容器可写，一条 `dd` 写满节点 ephemeral storage，同节点 Pod 吃 DiskPressure | **已修**：`TEAM_VIEW_EMPTYDIR_SIZE_LIMIT = "4Mi"`，Pod spec 断言钉住 |
| Important | subPath 预创建失败（PVC 缺目录 / 后端与沙箱不同源）会让 Pod 卡 `ContainerCreating` 直到超时，签名不变 → 每次取用撞同一台起不来的 Pod | **已修（第三轮重构后）**：带团队规格启动失败时 `_policy_k8s_workspace` 抛 `K8sTeamMountDegraded`，由**拥有 cache_key 的** `_acquire_k8s_workspace` 记熔断并用空计划重建（cache_key 与 Pod 名一起去签名），close 改到 `except BaseException`；熔断按 `(user_key, signature)` 记 10 分钟（`_K8S_TEAM_MOUNT_FAILURES`），只影响该用户 |
| Important | 共享 PVC 探测失败被负缓存 300s → 一次 RBAC/网络抖动会让所有团队用户令牌翻一轮 | **已修**：`detect_platform_data_pvc` 只在**成功**或**明确判定没有 PVC** 时写缓存，异常时沿用上次成功值 |
| Important | `_sanitize_team_mount_specs` 自称最后一道护栏，却不校验 `team/` 前缀，也不阻止挂到团队根本身（`team` 单段 = 总根，违反不变量 3；`mount == /workspace/.team` 会顶掉遮罩） | **已修**：`sub` 必须以 `team/` 开头且 ≥2 段，`mount` 必须是团队根下的严格子路径；补负例单测 |
| Important | 展开为空但签名不变：K8s 侧「PVC 与后端不同源 / 子目录枚举失败」都会触发，形成「令牌说挂 N 条、Pod 里 0 条」的稳定错配 | **已修**：展开抛 `ValueError` 时按 §8 跳过该条（不再打断建 Pod）；「整根」条目全部展开失败时记一次熔断，让下一轮期望侧对齐成空（遮罩形态的空空间不熔断，那是合法场景） |
| Important | 跨前缀软链仍可读（`team/<slug>/public -> ../secret`）：containment 基准是**空间根**，只保证不跨空间、不保证不跨前缀（继承 P1，非本轮引入） | **记录为已知边界**（见 §2 不变量 2 的注记）；修它要把基准改成「该条目授权前缀」，会改变既有挂载集合，留待 P3 与「会话级 opt-in」一起做 |
| Minor | 逐出 reason 的三元写反（技能令牌相同反而报 `skill snapshot stale`） | **已修**（P1 遗留） |
| Minor | `pvc_subpath_for` 抛的 `ValueError` 未被兜住，一条坏前缀会让整台沙箱创建失败 | **已修**（见上） |
| Minor | `_ensure_local_team_subpaths` 只捕 `OSError`（含 NUL 的路径抛 `ValueError`） | **已修**：放宽到 `(OSError, ValueError)` |
| Minor | `_ensure_pod` 复连日志写 `skills mount mismatch`，团队失配时会误导 | **已修**：改 `mount identity mismatch` |
| Minor | `_sanitize_team_mount_specs` 里冗余 re-import、契约测试用精确计数 `== 3` | 部分处理：冗余 import 删除；计数断言保留（同文件已有结构化断言兜底），记为待办 |
| Minor | 展开后条目上限实际是 32×64=2048（`TEAM_MOUNT_MAX_ENTRIES` 只约束 plan 条目） | **未修**，记为待办（K8s 还受 Pod 对象体积与启动耗时约束，需与 Docker 统一加全局上限） |
| Minor | 后端 WARN/错误信息里可能带 slug（Pod 创建失败会回显 subPath） | **未修**，记为待办（仅用户自己有权访问的空间，且不回显他人空间） |

## 16. P2 第三轮评审（针对第二轮修复本身）

第二轮修复引入了新的全局状态（能力标志、熔断表）与「就地重试」逻辑，第三轮独立评审专审这部分：

| 级别 | 问题 | 处理 |
| --- | --- | --- |
| Critical | 就地重试时把 `workspace_id` 改回**带签名**，造出「Pod 名说挂了、容器里零挂载」的幽灵 Pod：熔断到期（10 min）到空闲回收（约 18 min）之间有 ~8 分钟窗口，它会被**稳定复用**，且标签/名字/缓存键三者自洽，没有任何核对能发现 | **已修**：责任上移。`_policy_k8s_workspace` 只抛 `K8sTeamMountDegraded`（并已 close 失败对象），`_acquire_k8s_workspace` 捕获后记熔断、用空计划**重算 cache_key / workspace_id / 新锁**再建一次——令牌与挂载在同一个函数里一起降级，不再有半改状态 |
| Important | PVC 探测失败与「平台确实没挂 PVC」没区分：`_read_own_pvc_claim` 把所有异常都 `return None`，`detect_platform_data_pvc` 的失败分支进不去 → 一次 RBAC 抖动被当成结论缓存 300s，期间所有团队用户令牌翻一轮、Pod 重建一次，300s 后又翻回来 | **已修**：读 Pod 失败改为抛 `RuntimeError`，探测缓存只在「成功」或「明确无 PVC」时写入，失败沿用上次成功值 |
| Important | 能力标志 TTL（60s）短于底层 PVC 探测缓存（300s）→ 必然出现「能力结论已过期（判不了、不降级）而现役 Pod 无 `-t`」的窗口，表现为每轮判过期 | **已修**：TTL 对齐 300s |
| Important | 只读入口的「精确找期望 Pod」漏了团队签名（状态两处、终端 exec 一处）→ 带 `-t<hash>` 的 Pod 永远探不到，状态报「未启动」、终端把用户引去查技能集合 | **已修**：三处都拼 `_expected_team_signature(user_info, policy)` |
| Important | 熔断只覆盖 `Exception`：外层 `asyncio.wait_for` 超时抛 `CancelledError` 时，close / 熔断 / 重试全部跳过 → 卡住的 Pod 留集群、下一轮重复等 2 分钟 | **已修**：`except BaseException`（先 close，再按团队规格抛降级异常）。**未修**：把 120s 等待缩短为「读 Pod events 命中 `MountVolume.SetUp failed` 立即失败」——记为待办 |
| Important | 展开为空时只记熔断、没清 `team_plan`：对象上挂着非空计划，同轮内文件工具能读到团队文件、Bash 却看不到同一路径 | **已修**：改为抛 `K8sTeamMountDegraded`，由上层按空计划重建（与 Critical 同解） |
| Important | 熔断键依赖「多处重算的签名完全一致」；多 worker/多副本各存一份进程内表 | **记录为已知边界**：miss 即放行（fail-open），但最坏退化成「重建一次」而非错误数据；中期把能力与熔断移 Redis |
| Minor | sanitizer 没拒空段（`team//alpha`）、`_ensure_local_team_subpaths` 文案「4MB tmpfs」不覆盖 K8s 的 4Mi emptyDir | **已修** |
| Minor | 源码级契约测试用精确计数（`== 3`），加一个合法调用点就变红 | **已修**：改 `>=`，真正的接线由按实参文本的结构化断言承担 |
| Minor | `_sandbox_user_key_from_user_info` 是第二套 user_key 派生（`user_info` 有无 `user_name` 会派生出两个键） | **未修**（当前各链路来源一致），记为待办 |
| Minor | `_build_pair` 里即使计划为空也探测一次 PVC；`detect_platform_data_pvc` 无并发去重 | **未修**（成本一次 Redis 读），记为待办 |
