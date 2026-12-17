"""团队空间的**只读挂载计划**：把 ACL 快照翻译成「沙箱里能看见哪些团队目录」。

设计见 ``docs/superpowers/specs/2026-12-10-team-space-readonly-sandbox-mount-design.md``。
四条不变量（改动前先读一遍）：

1. **挂载点用 ``space_id``，不用 slug**：``ls /workspace/.team`` 只出现自己有授权的空间，
   别人的空间连名字都不出现（磁盘 slug 带业务含义，等于泄露空间存在性）。
2. **一个可读前缀一条 ro 挂载**：粒度等价于目录级 ACL，容器内不做逐条判权。
3. **``data/team`` 总根永不挂**：能列出所有空间名，等于泄露存在性。
4. **签名由实际挂载集合派生**：身份令牌带上它，容器才会「撤权即换台」；两边分别计算
   会出现「令牌说新的、挂载还是旧的」这种最难查的错。

模块不依赖 ``workspace.py``（避免循环导入），路径常量定义在这里，由运行时侧引用。
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass
from collections.abc import Mapping as _AbcMapping
from typing import Any, Iterable, Mapping

logger = logging.getLogger(__name__)

#: 沙箱内的团队挂载根：用 tmpfs 遮罩。
#:
#: **为什么是点开头的 `.team`**：Docker 为 tmpfs 建挂载点时会**在宿主工作区里留下同名
#: 空壳目录**（`agent_workspaces/<user>/.team/`），而 `/workspace` 就是用户工作区。
#: 用非点开头的 `team` 会让文件浏览器里多一个用户看得见、又（因为要做遮蔽保护）删不掉的
#: 幽灵目录；点开头目录在列表/搜索/统计里天然被跳过，空壳不可见也就无害。
TEAM_MOUNT_CONTAINER_ROOT = "/workspace/.team"

#: 单台沙箱最多挂几条前缀。几十条 bind mount 不会让 Docker 报错，但会让
#: 容器创建与 ``docker inspect`` 都变得难读；超出后按「整空间优先 + 字典序」截断。
TEAM_MOUNT_MAX_ENTRIES = 32

#: 只读挂载档位。写挂载是一期之外的事（写团队仍走宿主文件工具）。
TEAM_MOUNT_MODE = "ro"

#: 团队空间在共享 PVC / 平台 data 根下的目录名（K8s ``subPath`` 的基准前缀）。
#:
#: 必须与 :data:`app.utils.fs_access.TEAM_ROOT_DIR_NAME` 一致；这里**不 import** 它，
#: 是为了让本模块保持零依赖（`team_mounts` 不 import `fs_access`，避免循环导入）。
#: 一致性由单测 ``test_pvc_subpath_root_matches_team_root_dir_name`` 钉住。
TEAM_PVC_SUBPATH_ROOT = "team"

#: 可读权限（写隐含读）。
_READABLE_PERMISSIONS = frozenset({"read", "write"})


@dataclass(frozen=True)
class TeamMountEntry:
    """一条挂载：某个空间里的某个前缀目录。

    ``rel_prefix`` 为空串表示**整空间**授权（挂到空间根）。``slug`` 只用于拼宿主机
    路径，容器内一律用 ``space_id``。
    """

    space_id: str
    slug: str
    rel_prefix: str = ""
    #: 仅对「整空间授权」有意义：True 表示授权是给**成员**的（不是 owner），挂载时要用
    #: tmpfs 遮罩空间根、再逐一级子目录只读挂载，从而把 `.trash` / `.versions` 排除在外。
    #:
    #: 为什么必须这么做：`_team_permission` 对成员访问 `.trash` 是**硬拒绝**（回收站里是
    #: 别人删掉的文件），`.versions` 也对 AI 一律拒绝；但只读 bind 整根挂载会把这两个
    #: 点目录一起带进容器，Bash 里 `cat` 就绕过了判定层——那等于「删除不再等于撤权」。
    #: 实测过「在 ro bind 内部再叠 tmpfs 遮蔽」不可行（runc 建挂载点时父是只读，直接失败），
    #: 所以只能反过来：父层用 tmpfs，子目录逐个 bind（父 tmpfs + 子 bind 的组合已验证可用）。
    #:
    #: owner 不需要遮罩：平台本来就允许所有者访问自己空间的回收站与历史副本，
    #: 挂整根不增加任何越权面，还能保留「根目录下的散文件也能在 Bash 里读」。
    mask_dot_dirs: bool = False

    @property
    def container_path(self) -> str:
        return _join_container(self.space_id, self.rel_prefix)

    def host_path(self, team_root: str) -> str:
        parts = [part for part in self.rel_prefix.split("/") if part]
        return os.path.join(team_root, self.slug, *parts)

    def pvc_subpath_for(self, rel_prefix: str) -> str:
        """PVC 内相对路径（K8s ``subPath`` 用）：``team/<slug>[/<rel_prefix>]``。

        ``subPath`` 必须是相对路径且不能含 ``..``：kubelet 会做路径归一化，
        ``team/<slug>/../..`` 这类值能把父目录换成别的东西。正常写入口
        （``normalize_rel_path``）本来就拒 ``..``，这里是纵深防御。
        """
        parts = [part for part in str(rel_prefix or "").split("/") if part]
        if ".." in parts:
            raise ValueError(f"团队挂载前缀不得包含 '..': {rel_prefix!r}")
        return "/".join([TEAM_PVC_SUBPATH_ROOT, self.slug, *parts])

    def pvc_subpath(self) -> str:
        """整条 entry 对应的 PVC 相对路径（``rel_prefix`` 可能为空）。"""
        return self.pvc_subpath_for(self.rel_prefix)

    @property
    def identity_line(self) -> str:
        """进签名的规范行：``<space_id>|<slug>|<rel_prefix>|<挂载形态>``。

        挂载形态（整根 / 遮罩）必须进签名：同一条授权前缀在「owner」与「成员」两种身份下
        挂出来的容器内容不同，若签名相同就会出现「形态变了但身份没变」，旧容器一直被复用。
        """
        shape = "mask" if self.mask_dot_dirs else "full"
        return f"{self.space_id}|{self.slug}|{self.rel_prefix}|{shape}"


@dataclass(frozen=True)
class TeamMountPlan:
    """一套挂载集合 + 它的签名。**两者绑定在一起**，不允许分开传。"""

    entries: tuple[TeamMountEntry, ...] = ()
    signature: str = ""

    @property
    def is_empty(self) -> bool:
        return not self.entries

    @classmethod
    def from_entries(cls, entries: Iterable[TeamMountEntry]) -> "TeamMountPlan":
        frozen = tuple(entries)
        return cls(entries=frozen, signature=team_mount_signature(frozen))


EMPTY_TEAM_MOUNT_PLAN = TeamMountPlan()


def team_mount_signature(entries: Iterable[TeamMountEntry]) -> str:
    """挂载集合的稳定签名（12 位十六进制）；空集合返回空串。

    空集合返回空串而不是某个固定哈希：身份令牌只在**非空**时才拼 ``-t<hash>`` 后缀，
    于是「零团队授权」的用户容器名/缓存键与改造前逐字节一致——上线不会引发一次全平台
    沙箱重建。
    """
    lines = sorted(entry.identity_line for entry in entries)
    if not lines:
        return ""
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:12]


def _join_container(space_id: str, rel_prefix: str) -> str:
    base = f"{TEAM_MOUNT_CONTAINER_ROOT}/{space_id}"
    return f"{base}/{rel_prefix}" if rel_prefix else base


def _safe_slug(slug: str) -> bool:
    """磁盘目录名是否可用作挂载源。

    拒绝空、含分隔符、含 ``..``、以 ``~`` 开头（``~d`` 是回收中转目录的约定前缀），
    以及任何非预期字符。宁可不挂，也不要把一个拼错的路径挂进容器。
    """
    text = str(slug or "").strip()
    if not text or text.startswith("~") or text.startswith("."):
        return False
    if "/" in text or "\\" in text or ".." in text:
        return False
    return all(ch.isalnum() or ch in "-_" for ch in text)


def _normalize_prefix(raw: str) -> str | None:
    """规范化授权前缀；含 ``..`` 的一律视为非法（返回 ``None``，调用方跳过该前缀）。

    为什么必须拦：``..`` 会一路进到容器内挂载点（``/workspace/.team/<sid>/../../..``），
    而 Docker 会对挂载目标做路径归一化——实测把目标写成 ``.../sp-1/../..`` 时，容器里的
    ``/workspace`` 直接被那个团队目录覆盖。正常链路的写入口（``normalize_rel_path``）已经
    拒绝 ``..``，这里拦的是迁移脚本/直接改库带进来的坏数据。
    """
    parts = [
        part
        for part in str(raw or "").replace("\\", "/").split("/")
        if part and part != "."
    ]
    if any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def build_team_mount_entries(
    snapshot: Mapping[str, Any] | None,
    *,
    max_entries: int = TEAM_MOUNT_MAX_ENTRIES,
) -> list[TeamMountEntry]:
    """把 ACL 快照翻译成挂载条目（纯函数，便于单测）。

    快照结构：``{"spaces": {space_id: {"slug": ..., "prefixes": {rel: perm}, ...}}}``。
    ``prefixes`` 已经是「该用户」的有效授权（所有者恒 ``"" -> write``），
    ``build_acl_snapshot`` 只会给出启用中、非回收的空间。
    """
    from app.services.fs_share_policy import effective_permission, rel_path_covers_exact

    spaces = (snapshot or {}).get("spaces") or {}
    if not isinstance(spaces, _AbcMapping):
        return []

    candidates: list[TeamMountEntry] = []
    for space_id, entry in spaces.items():
        if not isinstance(entry, _AbcMapping):
            continue
        slug = str(entry.get("slug") or "").strip()
        if not _safe_slug(slug):
            logger.warning(
                "[team_mounts] 团队空间 %s 的磁盘目录名不可用，跳过挂载: %r",
                space_id,
                slug,
            )
            continue
        prefixes = entry.get("prefixes") or {}
        if not isinstance(prefixes, _AbcMapping):
            continue
        declared: dict[str, str] = {}
        for prefix, perm in prefixes.items():
            normalized = _normalize_prefix(prefix)
            if normalized is None:
                logger.warning(
                    "[team_mounts] 团队空间 %s 的授权前缀含 `..`，已忽略：%r",
                    space_id,
                    prefix,
                )
                continue
            declared[normalized] = perm
        readable = [
            prefix
            for prefix in declared
            if effective_permission(declared, prefix) in _READABLE_PERMISSIONS
        ]
        # 前缀合并：被更短的可读前缀覆盖的深层前缀不重复挂（整空间挂一条就够）。
        # 这里必须用大小写敏感覆盖：Linux 上 `Docs` 与 `docs` 是两个不同目录，
        # 用 casefold 匹配会让两条前缀互判为对方的子目录而被一起过滤，整个空间挂载丢失。
        merged = [
            prefix
            for prefix in readable
            if not any(
                other != prefix and rel_path_covers_exact(other, prefix)
                for other in readable
            )
        ]
        # 所有者对整空间不遮罩（平台本就允许他看自己空间的回收站/历史副本）；
        # 成员拿到整空间授权时才需要遮罩点目录。
        is_owner = bool(entry.get("owner"))
        for prefix in sorted(merged):
            candidates.append(
                TeamMountEntry(
                    space_id=str(space_id),
                    slug=slug,
                    rel_prefix=prefix,
                    mask_dot_dirs=(prefix == "" and not is_owner),
                )
            )

    # 整空间优先：条目多时先保住「整个空间可读」，再按字典序补深层目录。
    candidates.sort(key=lambda item: (item.rel_prefix != "", item.space_id, item.rel_prefix))
    if max_entries and len(candidates) > max_entries:
        logger.warning(
            "[team_mounts] 可读团队目录共 %d 条，超过单容器上限 %d，已截断（提示词会说明部分目录未挂载）",
            len(candidates),
            max_entries,
        )
        candidates = candidates[:max_entries]
    return candidates


def filter_existing_entries(
    entries: Iterable[TeamMountEntry],
    *,
    team_root: str | None = None,
    warn: bool = True,
) -> list[TeamMountEntry]:
    """剔除「磁盘上没有」与「软链逃出团队根」的条目。

    **两处调用必须是同一个口径**（同步推导 `plan_from_user_snapshot` 与异步权威解析
    `resolve_team_mount_plan`）：只要一处过滤、一处不过滤，两处算出的签名就会不同，
    会话缓存命中时的核对会**每轮都判过期**，表现为「每次发消息都重建容器」。

    软链为什么要拦：Docker 对 bind mount 的 source 会解析软链（挂的是目标真实路径），
    所以 `data/team/<slug>` 一旦被换成指向 `/etc` 的软链，容器里就会出现一个只读的
    系统目录视图。团队根之外的路径一律不挂。
    """
    from app.utils.fs_access import get_team_root

    team_root_path = team_root or get_team_root()
    kept: list[TeamMountEntry] = []
    for entry in entries:
        # 空间根本身必须是团队根的**真实**直接子目录：`data/team/<slug>` 若被换成软链
        # （指向系统目录或另一个空间），realpath 就会跳出去，必须在这里拦掉。
        team_root_real = os.path.realpath(team_root_path)
        space_root_real = os.path.realpath(os.path.join(team_root_path, entry.slug))
        try:
            slug_ok = (
                os.path.commonpath([team_root_real, space_root_real]) == team_root_real
                and os.path.dirname(space_root_real) == team_root_real
            )
        except ValueError:
            slug_ok = False
        if not slug_ok:
            logger.warning(
                "[team_mounts] 空间目录不是团队根下的真实子目录（软链？），不挂载：%s -> %s",
                entry.slug,
                space_root_real,
            )
            continue
        # 前缀的 containment 基准是**该空间自己的根**，不是团队总根：一个指向
        # `data/team/<另一个 slug>` 的软链在团队总根口径下是「合法」的，但成员并没有
        # 那个空间的授权——用总根做基准等于给软链留了一条跨空间越权读的路。
        source = entry.host_path(team_root_path)
        real = os.path.realpath(source)
        if not os.path.isdir(real):
            if warn:
                logger.warning(
                    "[team_mounts] 团队目录不存在，不挂载：%s（space_id=%s）",
                    source,
                    entry.space_id,
                )
            continue
        try:
            inside = os.path.commonpath([space_root_real, real]) == space_root_real
        except ValueError:
            inside = False
        if not inside:
            logger.warning(
                "[team_mounts] 团队目录解析到团队根之外（软链？），不挂载：%s -> %s",
                source,
                real,
            )
            continue
        kept.append(entry)
    return kept


def _snapshot_cache_key(user_info: Mapping[str, Any] | None) -> str | None:
    info = user_info or {}
    raw = info.get("user_id") or info.get("id")
    if raw in (None, ""):
        return None
    return str(raw)


#: 成功算出的计划按用户缓存：快照加载失败时沿用上一次，避免令牌抖动导致反复重建容器。
#: 值带加载时刻：**降级窗口必须有上限**，否则「撤权 + 快照故障」会无限期沿用旧计划，
#: 等于撤权不生效（比不降级更糟）。
_plan_cache: dict[str, tuple[TeamMountPlan, float]] = {}

#: 降级缓存的有效期（秒）。与 ACL 快照缓存同量级：超过它就只能 fail-closed 到空计划。
TEAM_MOUNT_PLAN_CACHE_TTL_SECONDS = 600.0


def _cache_get(user_info: Mapping[str, Any] | None) -> TeamMountPlan | None:
    """读缓存；**过期即视为没有**（顺带清掉，避免长跑进程里陈旧条目一直留着）。"""
    key = _snapshot_cache_key(user_info)
    if not key:
        return None
    item = _plan_cache.get(key)
    if item is None:
        return None
    plan, loaded_at = item
    if (time.monotonic() - loaded_at) > TEAM_MOUNT_PLAN_CACHE_TTL_SECONDS:
        _plan_cache.pop(key, None)
        return None
    return plan


def plan_from_user_snapshot(
    user_info: Mapping[str, Any] | None,
    *,
    require_existing: bool = True,
) -> TeamMountPlan | None:
    """用 ``user_info`` 里**已经注入**的 ACL 快照算挂载计划（同步、不发 IO）。

    为什么需要这条同步入口：会话缓存命中时的「团队授权是否变了」核对发生在单飞表之外，
    在那条路径上 ``await`` 一次快照加载会把并发请求的到达时序打散（会破坏
    ``_await_workspace_build`` 的单飞语义，实测同一 cache_key 被建了两遍）。请求入口
    （chat / 附件清洗）本来就会 ``hydrate_acl_snapshot``，快照就在手边，直接算即可。

    拿不到 ``fs_acl`` 时返回 ``None``，表示「本次无法判定」——调用方要么退回
    :func:`cached_team_mount_plan`，要么在单飞内部再 ``await`` 一次权威解析。
    """
    snapshot = (user_info or {}).get("fs_acl")
    if not isinstance(snapshot, _AbcMapping) or "spaces" not in snapshot:
        return None
    entries = build_team_mount_entries(snapshot)
    if require_existing and entries:
        # 与 resolve_team_mount_plan 同一口径：签名必须只反映「真的挂得上」的集合，
        # 否则两处签名会不同，会话缓存核对每轮判过期 → 每轮重建容器。
        entries = filter_existing_entries(entries, warn=False)
    return TeamMountPlan.from_entries(entries)


def cached_team_mount_plan_or_none(
    user_info: Mapping[str, Any] | None,
) -> TeamMountPlan | None:
    """取该用户上一次成功算出的计划；**从未算过返回 ``None``**（与空计划区分开）。

    只读入口（终端/状态）需要这个区分：拿到 ``None`` 表示「这一轮无法判定」，此时应跳过
    团队维度核对（不误杀）；而空计划表示「确实没有团队授权」，必须严格比对。
    """
    return _cache_get(user_info)


def cached_team_mount_plan(user_info: Mapping[str, Any] | None) -> TeamMountPlan:
    """取该用户上一次成功算出的计划（从未算过则为空计划）。只读，不发 DB 请求。"""
    return _cache_get(user_info) or EMPTY_TEAM_MOUNT_PLAN


async def resolve_team_mount_plan(
    user_info: Mapping[str, Any] | None,
    *,
    max_entries: int = TEAM_MOUNT_MAX_ENTRIES,
    require_existing: bool = True,
) -> TeamMountPlan:
    """加载 ACL 快照并产出挂载计划。

    **失败降级**：快照不可用时沿用该用户上一次成功的计划（不抖动）；从未成功过则返回
    空计划（fail-closed 到「不挂团队」，而不是「挂旧的」——令牌必须等于实际挂载）。

    ``require_existing=True`` 时会把「磁盘目录不存在」的条目剔除并**重算签名**：签名必须
    反映实际能挂上的集合，否则容器名说「挂了 3 条」而实际只有 2 条，下次判定又会 disagree。
    """
    key = _snapshot_cache_key(user_info)
    if not key:
        return EMPTY_TEAM_MOUNT_PLAN

    try:
        from app.services.fs_share_access import prime_acl_snapshot

        snapshot = await prime_acl_snapshot(dict(user_info or {}))
    except Exception:  # noqa: BLE001 - 团队挂载是可选能力，不能拖垮沙箱创建
        logger.warning(
            "[team_mounts] 用户 %s 的 ACL 快照加载失败，沿用上次挂载计划（可能为空）",
            key,
            exc_info=True,
        )
        # 降级到「进程内上一次成功算出的计划」，但只在 TTL 之内；否则必须 fail-closed
        # 到空计划——撤权后若一直沿用旧计划，等于撤权永远不生效。
        return _cache_get(user_info) or EMPTY_TEAM_MOUNT_PLAN

    entries = build_team_mount_entries(snapshot, max_entries=max_entries)
    if require_existing and entries:
        entries = filter_existing_entries(entries)

    plan = TeamMountPlan.from_entries(entries)
    _plan_cache[key] = (plan, time.monotonic())
    return plan


def store_team_mount_plan(
    user_info: Mapping[str, Any] | None, plan: TeamMountPlan
) -> None:
    """把「实际挂上的集合」记进进程内缓存（供下次降级复用）。

    挂载失败被跳过时调用方会用截断后的集合重新 ``from_entries`` 再调这里，保证缓存的
    永远是「真正生效」的那一份，而不是「理论上应该有」的那一份。
    """
    key = _snapshot_cache_key(user_info)
    if key:
        _plan_cache[key] = (plan, time.monotonic())


def evict_team_mount_plan_cache(user_ids: Iterable[int | str | None]) -> None:
    """精确清理指定用户的进程内团队挂载计划缓存（撤权/改权限后即时收敛）。"""
    for uid in user_ids:
        if uid in (None, ""):
            continue
        _plan_cache.pop(str(uid), None)


def reset_team_mount_plan_cache() -> None:
    """清空进程内计划缓存（单测与「空间被删除」后的收敛用）。"""
    _plan_cache.clear()
