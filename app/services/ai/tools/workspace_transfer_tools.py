"""把本人工作区里的文件/目录整体推进团队空间（AI 侧入口）。

为什么需要这个工具
------------------
「把生成好的交付物目录搬进团队空间」是高频诉求，但此前只有**人能点**的入口：
工作空间页的「复制到团队空间」菜单项走 ``POST /fs/copy-to-team-space``。模型只能
逐个文件 ``Write``/``write_file``，几百个文件的工程目录不现实。

而 B 计划里最自然的做法「在沙箱里 ``git clone`` 到 ``/workspace/.team/...``」是行不通的：
团队目录在容器里是**只读 bind**（见 ``docs/superpowers/specs/2026-12-10-team-space-
readonly-sandbox-mount-design.md``），写入不会进团队空间；写进未挂载的新路径只会落进容器私有的
临时层（Docker 是 4MB tmpfs、K8s 是 4Mi emptyDir）并在容器销毁时消失（幽灵写入）。

容器内团队根在 Docker、K8s 两种沙箱下一致（``/workspace/.team``）。

所以正确的路径是：在沙箱里把东西准备到**可写区**（``/workspace/projects/...``），
再让这个工具整体推进团队空间。

判权与复制口径
--------------
全部复用 :mod:`app.services.fs_team_copy_service`（与 HTTP 端点同一份实现）：
源必须是本人工作区、目标必须有**写**权限（逐子路径复验）、回收站与 ``.versions``
两头都不能碰、软链跳过、点名目录跳过、文件数/字节上限。这里只多做两件事：

1. **路径翻译**：模型给的很可能是沙箱逻辑路径（``/workspace/...``），而落盘用的是
   宿主路径；团队侧容器用 ``space_id``、磁盘用 ``slug``，一条通用映射翻译不了。
2. **身份**：从上下文取 ``user_info``（含 ACL 快照），取不到就 fail-closed。
"""
from __future__ import annotations

import logging
import os
import time
from typing import Annotated, Any

from fastapi import HTTPException
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from app.services.ai.tools.document_paths import current_user_info
from app.services.ai.tools.tool_compat import tool
from app.services.fs_team_copy_service import copy_entry_to_team_space

logger = logging.getLogger(__name__)

#: 沙箱策略为 local 时的兜底逻辑根（与 `workspace.py` 的历史默认一致）。
CONTAINER_WORKSPACE_ROOT = "/workspace"
#: 沙箱里的团队只读视图根。**不要硬编码**：真实值住在 `team_mounts`，它是点开头的
#: `/workspace/.team`（tmpfs 遮罩，不在用户工作区留空目录）。早期这里写成
#: `/workspace/team`，结果模型照清单传 `.team` 反而落进「宿主绝对路径」分支被 403，
#: 而照这里传 `team` 又会在真机上 404。
CONTAINER_TEAM_ROOT = "/workspace/.team"
#: 平台逻辑团队前缀：`team/<space_id|slug>/...`。
TEAM_LOGICAL_PREFIX = "team"
#: 容器里「只有容器内才有意义」的挂载点，当源/目标一律拒绝。
#:
#: - `skills`：直挂模式下是 tmpfs 遮蔽 + 逐技能 ro bind，宿主侧是另一份播种目录；
#: - `public` / `personal-skills`：**宿主上确实存在同名目录**，但它们只是平台给 ro bind
#:   留下的空挂载点（`workspace.py` 会 `makedirs(<host_workdir>/public/docs)`，
#:   前端 `HIDDEN_PRIVATE_ROOT_DIR_NAMES` 也正是为它们存在的）。不拒的话，复制
#:   `/workspace/public` 会"成功"把**一个空目录**推进团队空间——看起来复制了、实际什么都没有。
_CONTAINER_ONLY_PREFIXES = ("skills", "public", "personal-skills")
#: 有确定宿主对应路径、需要单独翻译的子挂载（必须排在 `_CONTAINER_ONLY_PREFIXES` 之前判）。
_REMAPPED_CONTAINER_PREFIXES = ("personal-skills", "public")


def _team_spaces_acl(user_info: dict[str, Any] | None) -> dict[str, Any]:
    spaces = (user_info or {}).get("fs_acl")
    if not isinstance(spaces, dict):
        return {}
    entries = spaces.get("spaces")
    return entries if isinstance(entries, dict) else {}


def _team_root() -> str:
    from app.utils.fs_access import get_team_root

    return get_team_root()


def _slug_for_space_id(user_info: dict[str, Any] | None, space_id: str) -> str | None:
    """把容器里用的 ``space_id`` 翻成磁盘上的 ``slug``（快照里没有就不翻译）。"""
    entry = _team_spaces_acl(user_info).get(space_id)
    if isinstance(entry, dict):
        slug = str(entry.get("slug") or "").strip()
        if slug:
            return slug
    return None


def _user_workspace_root(user_info: dict[str, Any] | None) -> str | None:
    from app.utils.fs_access import get_user_private_workspace_root

    if not user_info:
        return None
    root = get_user_private_workspace_root(user_info)
    return str(root) if root else None


def _space_dir_name(user_info: dict[str, Any] | None, raw: str) -> str | None:
    """把容器里用的 ``space_id``（或磁盘 ``slug``）解析成**磁盘目录名**。

    两种都认：模型可能照 `paths.bash` 写 `space_id`，也可能照 backend 路径写 `slug`。
    解析不出来返回 None——**不要**拿原样 `space_id` 去拼路径：`space_id` 与 `slug` 设计上就
    不相等，拼出来必然是个不存在的目录，最后报成「无权访问他人私有目录」这种误导性错误。
    """
    if not raw:
        return None
    slug = _slug_for_space_id(user_info, raw)
    if slug:
        return slug
    for entry in _team_spaces_acl(user_info).values():
        if isinstance(entry, dict) and str(entry.get("slug") or "").strip() == raw:
            return raw
    return None


def _is_under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


def _reject_parent_segments(normalized: str, field: str) -> None:
    """逻辑路径里出现 `..` 直接拒绝，不把归一化交给下游。

    下游（service）当然也会拦，但那时报的是「安全越权拦截 / 目标不属于团队空间」，
    模型会当成权限问题去换写法重试——而这其实是**格式错误**，当场说清楚更有用。
    """
    if any(part == ".." for part in normalized.split("/")):
        raise ValueError(f"{field} 不能包含 `..` 路径段：{normalized}")


def _remap_container_child(relative: str, workspace_root: str) -> str | None:
    """翻译容器内**有宿主对应路径**的子挂载；不认识就返回 None。

    - `/workspace/personal-skills/...` → `<私有根>/skills/...`（同一目录的 ro 挂载）。
      **不带子路径时拒绝**：那是挂载根本身，整根复制等于一次共享全部个人技能，
      与团队视图根 `/workspace/.team` 报错同口径。
    - `/workspace/public/docs/...` → `<data>/docs/...`。注意它是一个"死路"翻译：
      service 随后一定会以「源必须在本人私有根内」拒绝（公共目录只读）。之所以仍翻对，
      是为了让模型收到「公共目录请先复制到我的目录」这种准确提示，而不是「源文件不存在」。
    """
    # 走 `fs_access` 的再导出，而不是直接 import `fs_paths`：平台的 data 根口径统一从这里取
    # （`fs_access` 里 `get_team_root()` 等全部经由它），部署替换与测试打补丁都打在这一层。
    from app.utils.fs_access import get_data_base_dir

    head, _, tail = relative.partition("/")
    if head == "personal-skills":
        parts = [p for p in tail.split("/") if p]
        if not parts:
            raise ValueError(
                "source_path 不能是 /workspace/personal-skills 挂载根本身；"
                "请指定具体技能目录（如 /workspace/personal-skills/my-skill）。"
            )
        return os.path.normpath(os.path.join(workspace_root, "skills", *parts))
    if relative == "public/docs" or relative.startswith("public/docs/"):
        rest = relative[len("public/docs") :].lstrip("/")
        return os.path.normpath(
            os.path.join(get_data_base_dir(), "docs", *[p for p in rest.split("/") if p])
        )
    return None


def resolve_workspace_source(
    source_path: str,
    user_info: dict[str, Any] | None,
    *,
    logical_root: str = CONTAINER_WORKSPACE_ROOT,
    team_container_root: str = CONTAINER_TEAM_ROOT,
) -> str:
    """把「源路径」翻成宿主绝对路径；团队路径一律拒绝（源只能是本人工作区）。

    团队目录在容器里是只读视图，把它当源既读不到容器里那份 tmpfs，也没有落盘对象；
    更要紧的是「从团队 A 复制到团队 B」会绕开用户对内容进团队的人工确认，本期不开。
    """
    raw = str(source_path or "").strip()
    if not raw:
        raise ValueError("缺少 source_path（要复制的文件或目录）。")
    normalized = raw.replace("\\", "/")
    _reject_parent_segments(normalized, "source_path")

    if _is_under(normalized, team_container_root):
        raise ValueError(
            f"source_path 不能是团队空间路径（沙箱里是只读视图 {team_container_root}/<space_id>/…）："
            "本工具只把**本人工作区**的内容复制进团队空间。"
        )
    if normalized == TEAM_LOGICAL_PREFIX or normalized.startswith(TEAM_LOGICAL_PREFIX + "/"):
        raise ValueError(
            "source_path 不能是团队空间路径（team/...）；请先从工作区或沙箱可写区准备内容。"
        )

    if _is_under(normalized, logical_root):
        workspace_root = _user_workspace_root(user_info)
        if not workspace_root:
            raise ValueError("当前账号没有私有工作区，无法复制。")
        import posixpath

        raw_relative = normalized[len(logical_root) :].lstrip("/")
        if not raw_relative:
            return workspace_root
        relative = posixpath.normpath(raw_relative)
        if relative in ("", "."):
            return workspace_root
        if relative == ".." or relative.startswith("../"):
            raise ValueError(f"source_path 越界：{source_path}")
        # 顺序很重要：**先**翻译有宿主对应路径的子挂载，**再**拒绝纯挂载点。
        # 反过来的话 `personal-skills/my-skill`、`public/docs/x` 会被一起打死。
        remapped = _remap_container_child(relative, workspace_root)
        if remapped:
            return remapped
        head = relative.split("/", 1)[0]
        if head in _CONTAINER_ONLY_PREFIXES:
            raise ValueError(
                f"source_path 指向沙箱内的 {head}/（容器挂载点：宿主侧是空壳或另一份内容），"
                "不能作为复制来源；要共享内容请先复制到本人 docs/ 或 projects/ 再复制进团队。"
            )
        return os.path.normpath(os.path.join(workspace_root, *[p for p in relative.split("/") if p]))

    expanded = os.path.expanduser(normalized)
    if os.path.isabs(expanded):
        resolved_abs = os.path.normpath(expanded)
        # 兼容 `/app/data/...` 等逻辑别名：统一映射到真实 data 根后再做私有根与容器挂载点
        # 判定，否则非标准部署（data 根不是字面 /app/data，或 /app/data 是软链）下
        # `/app/data/agent_workspaces/<key>/public` 会绕过空壳挂载点拦截。
        # 注意不能用 `normalize_under_base`：它带「幻觉前缀重映射」，会把任意包含
        # `agent_workspaces/` 的宿主路径改写到别的 data 根（误伤真实临时目录/自定义根）。
        from app.utils.fs_access import get_data_base_dir

        if resolved_abs == "/app/data" or resolved_abs.startswith("/app/data/"):
            data_base = os.path.normpath(get_data_base_dir())
            suffix = resolved_abs[len("/app/data") :].lstrip("/")
            resolved_abs = (
                os.path.normpath(os.path.join(data_base, *suffix.split("/")))
                if suffix
                else data_base
            )
        workspace_root = _user_workspace_root(user_info)
        if workspace_root:
            # 两侧都取 realpath 再比：`agent_workspaces` 等中间目录为软链时，别名映射后的
            # 字面路径与 canonical 私有根前缀不一致，会绕过下面的空壳挂载点拦截。
            ws_norm = os.path.normpath(os.path.realpath(workspace_root))
            abs_norm = os.path.normpath(os.path.realpath(resolved_abs))
            if abs_norm.startswith(ws_norm + os.sep):
                rel_host = os.path.relpath(abs_norm, ws_norm).replace(os.sep, "/")
                remapped = _remap_container_child(rel_host, workspace_root)
                if remapped:
                    return remapped
                head = rel_host.split("/", 1)[0]
                if head in _CONTAINER_ONLY_PREFIXES:
                    raise ValueError(
                        f"source_path 指向沙箱内的 {head}/（容器挂载点：宿主侧是空壳或另一份内容），"
                        "不能作为复制来源；要共享内容请先复制到本人 docs/ 或 projects/ 再复制进团队。"
                    )
        return resolved_abs
    # 相对路径：按「本人工作区根」解析（模型给 `projects/demo` 这种很常见）。
    #
    # 这里必须与上面的容器路径分支**同口径**：`personal-skills` / `public` / `skills` 作为
    # 相对路径写时同样指向容器挂载点，裸 join 会摸到宿主上的空壳目录并"复制成功"。
    workspace_root = _user_workspace_root(user_info)
    if not workspace_root:
        raise ValueError(f"相对路径需要私有工作区才能解析：{source_path}")
    # 注意不能用 `lstrip("./")`：那是**字符集**剥离，会把 `.github/x` 剥成 `github/x`。
    relative = os.path.normpath(expanded)
    remapped = _remap_container_child(relative, workspace_root)
    if remapped:
        return remapped
    head = relative.split("/", 1)[0]
    if head in _CONTAINER_ONLY_PREFIXES:
        raise ValueError(
            f"source_path 指向容器的挂载点 {head}/（宿主侧是空壳或另一份内容），不能作为复制来源；"
            "要共享内容请先复制到本人 docs/ 或 projects/。"
        )
    return os.path.normpath(os.path.join(workspace_root, expanded))


def resolve_team_target(
    target_dir: str,
    user_info: dict[str, Any] | None,
    *,
    logical_root: str = CONTAINER_WORKSPACE_ROOT,
    team_container_root: str = CONTAINER_TEAM_ROOT,
) -> str:
    """把「团队目标目录」翻成宿主绝对路径。

    接受三种写法（都要求落在当前用户有授权的团队空间里，最终由 service 判写权限）：

    - 沙箱逻辑路径：``/workspace/.team/<space_id>/<rel>``
    - 平台简写：``team/<space_id>/<rel>``、``team/<slug>/<rel>``、``<空间名>/<rel>``
    - 宿主机绝对路径：``/app/data/team/<slug>/<rel>``
    """
    raw = str(target_dir or "").strip()
    if not raw:
        raise ValueError("缺少 target_dir（团队空间里的目标目录）。")
    normalized = raw.replace("\\", "/")
    _reject_parent_segments(normalized, "target_dir")
    team_root = _team_root()

    if _is_under(normalized, team_container_root):
        rest = normalized[len(team_container_root) :].lstrip("/")
        if not rest:
            raise ValueError("target_dir 要指向某个团队空间（或其子目录），不能是团队根。")
        space_id, _, rel = rest.partition("/")
        slug = _space_dir_name(user_info, space_id)
        if not slug:
            raise ValueError(
                f"团队空间 {space_id} 不在你的授权快照里（或已停用）。"
                "请先用 list_accessible_directories 看 team_directories 里的 space_id 与 backend_service_path。"
            )
        return os.path.normpath(os.path.join(team_root, slug, *[p for p in rel.split("/") if p]))

    if _is_under(normalized, logical_root):
        raise ValueError(
            "target_dir 必须是团队空间目录；沙箱里的逻辑工作区是本人工作区，"
            f"不能作为复制目标（要写到工作区直接用写文件工具）。收到的值：{target_dir}"
        )

    if normalized == TEAM_LOGICAL_PREFIX or normalized.startswith(TEAM_LOGICAL_PREFIX + "/"):
        rest = normalized[len(TEAM_LOGICAL_PREFIX) :].lstrip("/")
        space_or_slug, _, rel = rest.partition("/")
        if not space_or_slug:
            raise ValueError("target_dir 要指向某个团队空间（或其子目录），不能是团队根。")

        from app.utils.fs_access import resolve_team_shorthand

        slug = _space_dir_name(user_info, space_or_slug)
        if slug:
            return os.path.normpath(
                os.path.join(team_root, slug, *[p for p in rel.split("/") if p])
            )
        # 写法兼容：`team/<空间名|slug>/…` 与裸相对的 `<空间名>/…` 必须同口径。
        # 早期实现直接拿 `space_or_slug` 当 slug 拼路径，用空间名写就会拼出一个不存在的
        # 目录，报错落在「目标路径不是目录」上，模型只能反复换写法重试。
        resolved = resolve_team_shorthand(rest, user_info)
        if resolved:
            return os.path.normpath(resolved)
        raise ValueError(
            f"无法解析团队空间目录：{target_dir}。"
            "请用 list_accessible_directories 给出的 backend_service_path、"
            "`team/<space_id>/<相对路径>`，或 `<空间名>/<相对路径>`。"
        )

    expanded = os.path.expanduser(normalized)
    if os.path.isabs(expanded):
        return os.path.normpath(expanded)

    # 纯相对路径（如 `share_space/交付物`）：按「空间名 + 空间内相对路径」解析。
    from app.utils.fs_access import resolve_team_shorthand

    resolved = resolve_team_shorthand(expanded, user_info)
    if not resolved:
        raise ValueError(
            f"无法把 target_dir 解析成团队空间目录：{target_dir}。"
            "请用 list_accessible_directories 给出的 backend_service_path 或 team/<space_id>/<相对路径>。"
        )
    return os.path.normpath(resolved)


#: `_sandbox_roots()` 的进程内缓存（按用户键隔离）：每个键存
#: ``(取到的时刻, 逻辑工作区根, 团队视图根)``。SSH 的用户根形如
#: ``<remote_workdir>/.nanzi-users/<user_key>``，不能跨用户复用同一个逻辑根。
#:
#: 为什么要缓存：`ConfigService.get("sandbox_policy")` 是 Redis 优先、miss 就查一次库，
#: 而这条路径在**每次**工具调用都会走一遍。策略是管理台低频改动，60 秒的滞后完全可接受
#: （最坏情况是刚切策略时有几条路径翻译不中，表现为明确的报错而不是写错位置）。
_sandbox_roots_cache: dict[str, tuple[float, str, str]] = {}
_SANDBOX_ROOTS_CACHE_TTL_SECONDS = 60.0
_SANDBOX_ROOTS_CACHE_MAX_ENTRIES = 4096


def _store_sandbox_roots_cache(
    cache_key: str,
    now: float,
    logical_root: str,
    team_root: str,
) -> None:
    """写入 ``_sandbox_roots_cache`` 并维持容量上限：先清过期项，仍超限则淘汰最旧项。"""
    if (
        cache_key not in _sandbox_roots_cache
        and len(_sandbox_roots_cache) >= _SANDBOX_ROOTS_CACHE_MAX_ENTRIES
    ):
        expired_keys = [
            key
            for key, entry in _sandbox_roots_cache.items()
            if (now - entry[0]) >= _SANDBOX_ROOTS_CACHE_TTL_SECONDS
        ]
        for key in expired_keys:
            _sandbox_roots_cache.pop(key, None)
        if len(_sandbox_roots_cache) >= _SANDBOX_ROOTS_CACHE_MAX_ENTRIES:
            overflow = (
                len(_sandbox_roots_cache) - _SANDBOX_ROOTS_CACHE_MAX_ENTRIES + 1
            )
            oldest_keys = sorted(
                _sandbox_roots_cache.keys(),
                key=lambda k: _sandbox_roots_cache[k][0],
            )[:overflow]
            for key in oldest_keys:
                _sandbox_roots_cache.pop(key, None)
    _sandbox_roots_cache[cache_key] = (now, logical_root, team_root)


async def _sandbox_roots(user_info: dict[str, Any] | None = None) -> tuple[str, str]:
    """取本轮沙箱的「逻辑工作区根」与「团队只读视图根」。

    `resolve_sandbox_logical_root()` 是平台唯一口径（docker/k8s=`/workspace`、
    e2b=`/home/user/workspace`、ssh=管理员配置的 remote_workdir + 当前用户根），
    别再硬编码 `/workspace`。
    """
    from app.services.ai.runtime.agentscope.workspace import (
        resolve_sandbox_user_key,
        resolve_sandbox_logical_root,
    )

    user_key: str | None = None
    if user_info:
        try:
            user_key = resolve_sandbox_user_key(
                user_id=user_info.get("user_id") or user_info.get("id"),
                user_name=user_info.get("user_name") or user_info.get("username"),
                user_info=user_info,
            )
        except Exception:  # noqa: BLE001 - 无身份时仍保持历史全局缓存口径
            user_key = None
    cache_key = user_key or ""

    cached = _sandbox_roots_cache.get(cache_key)
    now = time.monotonic()
    if cached is not None and (now - cached[0]) < _SANDBOX_ROOTS_CACHE_TTL_SECONDS:
        return cached[1], cached[2]

    logical_root = CONTAINER_WORKSPACE_ROOT
    try:
        from app.services.config_service import ConfigService

        policy = await ConfigService.get("sandbox_policy", "local")
        resolved = await resolve_sandbox_logical_root(policy, user_key=user_key)
        if resolved:
            logical_root = str(resolved).rstrip("/") or CONTAINER_WORKSPACE_ROOT
    except Exception:  # noqa: BLE001 - 读不到策略就按 docker 历史默认
        logger.debug("[copy_to_team_space] 读取沙箱策略失败，按 %s 兜底", CONTAINER_WORKSPACE_ROOT, exc_info=True)

    team_root = CONTAINER_TEAM_ROOT
    try:
        from app.services.ai.runtime.agentscope.team_mounts import TEAM_MOUNT_CONTAINER_ROOT

        team_root = str(TEAM_MOUNT_CONTAINER_ROOT).rstrip("/") or CONTAINER_TEAM_ROOT
    except Exception:  # noqa: BLE001
        logger.debug("[copy_to_team_space] 读取团队挂载根失败，按 %s 兜底", CONTAINER_TEAM_ROOT, exc_info=True)

    _store_sandbox_roots_cache(cache_key, now, logical_root, team_root)
    return logical_root, team_root


async def _refresh_team_acl(user_info: dict[str, Any] | None) -> None:
    """团队判定前刷新 ACL 快照（版本号 + 短 TTL），防长会话里撤权后仍能写。

    - 管理员也同步刷新，避免管理员用 `/workspace/.team/<space_id>` 等逻辑路径时因快照缺失报错；
    - 非管理员写路径刷新异常必须 fail-closed，避免撤权后在 Redis/DB 抖动窗口仍沿用旧快照写入。
    """
    if not isinstance(user_info, dict):
        return
    from app.utils.fs_access import is_fs_admin

    admin = is_fs_admin(user_info)
    try:
        from app.services.fs_share_access import refresh_acl_snapshot_if_stale

        await refresh_acl_snapshot_if_stale(user_info)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[copy_to_team_space] 刷新团队 ACL 快照失败", exc_info=True)
        if not admin:
            raise ValueError("团队空间权限状态暂时无法核验，已中止复制（请稍后重试）。") from exc


async def _resolve_admin_team_target_from_db(
    target_dir: str,
    *,
    logical_root: str,
    team_container_root: str,
) -> str | None:
    """管理员目标未命中个人 fs_acl 快照时，按 id → slug → name 严格优先级回源查询启用中的团队空间。"""
    normalized = str(target_dir or "").strip().replace("\\", "/")
    if not normalized:
        return None
    if _is_under(normalized, team_container_root):
        rest = normalized[len(team_container_root) :].lstrip("/")
    elif _is_under(normalized, logical_root):
        # 绝不把个人工作区逻辑路径（如 /workspace/docs）误当成名为 workspace 的团队空间
        return None
    elif normalized == TEAM_LOGICAL_PREFIX or normalized.startswith(TEAM_LOGICAL_PREFIX + "/"):
        rest = normalized[len(TEAM_LOGICAL_PREFIX) :].lstrip("/")
    elif normalized.startswith("/"):
        # 其它宿主绝对路径不走空间名模糊反查
        return None
    else:
        rest = normalized.lstrip("/")
    if not rest:
        return None
    parts = [p for p in rest.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    token, sub = parts[0], parts[1:]

    from sqlalchemy import select
    from app.core.orm import AsyncSessionLocal
    from app.models.fs_share import SPACE_STATUS_ENABLED, FsShareSpace
    from app.utils.fs_access import get_team_root

    slug: str | None = None
    try:
        async with AsyncSessionLocal() as session:
            # 严格优先级：id（唯一）→ slug（唯一）→ name（不唯一，命中多条直接报错防误写）
            for col in (FsShareSpace.id, FsShareSpace.slug):
                matched = (
                    await session.execute(
                        select(FsShareSpace.slug)
                        .where(FsShareSpace.status == SPACE_STATUS_ENABLED, col == token)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if matched:
                    slug = str(matched)
                    break
            if slug is None:
                name_rows = (
                    await session.execute(
                        select(FsShareSpace.slug)
                        .where(
                            FsShareSpace.status == SPACE_STATUS_ENABLED,
                            FsShareSpace.name == token,
                        )
                        .limit(2)
                    )
                ).scalars().all()
                if len(name_rows) > 1:
                    raise ValueError(
                        f"存在多个同名团队空间「{token}」，请改用 space_id 或 slug（如 team/<space_id>/...）指定目标。"
                    )
                if len(name_rows) == 1:
                    slug = str(name_rows[0])
    except ValueError:
        raise
    except Exception:
        logger.debug("[copy_to_team_space] 管理员回源解析团队空间失败", exc_info=True)
        return None
    if not slug or "/" in slug or "\\" in slug or slug in (".", ".."):
        return None
    return os.path.normpath(os.path.join(get_team_root(), slug, *sub))


@tool
async def copy_to_team_space(
    source_path: Annotated[
        str,
        Field(
            description=(
                "要复制的**本人工作区**文件或目录。可传沙箱路径（如 /workspace/projects/demo）"
                "或相对本人工作区根的路径（如 projects/demo）。不能是团队空间路径。"
            )
        ),
    ],
    target_dir: Annotated[
        str,
        Field(
            description=(
                "团队空间里的目标**目录**，必须对当前用户可写。可传沙箱只读视图路径 "
                "（/workspace/.team/<space_id>/<子目录>）、平台简写（team/<space_id>/<子目录>、"
                "或 <空间名>/<子目录>），或宿主绝对路径（/app/data/team/<slug>/<子目录>）。"
            )
        ),
    ],
    overwrite: Annotated[
        bool,
        Field(
            description=(
                "是否覆盖更新同名文件。默认 false：同名文件自动追加短后缀、不覆盖，"
                "同名目录直接报错。传 true：同名文件用源内容覆盖（覆盖前自动把旧内容"
                "备份到团队空间 .versions），同名目录逐层合并（目标里源没有的旧文件保留）；"
                "文件与目录类型不一致仍报错。只有用户明确要求覆盖更新时才传 true。"
            )
        )
    ] = False,
) -> dict[str, Any]:
    """Copy a file or directory from the caller's own workspace into a team space.

    默认行为（``overwrite=false``）与工作空间页的「复制到团队空间」完全一致；
    ``overwrite=true`` 是工具侧扩展（HTTP 端点未暴露该参数）：

    - **只复制不移动**，源保留；
    - 目标目录与每个子路径都必须有**写**权限，只读或未授权一律拒绝；
    - 默认（``overwrite=false``）：目标已有同名**目录** → 报错不合并；同名**文件** →
      自动追加短后缀，不覆盖；
    - 显式 ``overwrite=true``：同名**文件**用源内容覆盖（覆盖前把旧内容备份到团队空间
      ``.versions``，备份失败就放弃），同名**目录**逐层合并——同名文件覆盖，目标里源没有
      的旧文件保留；文件与目录类型不一致仍报错；
    - 递归时跳过点开头目录/文件（含 `.git`）与软链——因此把 ``git clone`` 出来的仓库
      复制进团队空间得到的是**工作树快照**，不是可 clone 的仓库；
    - **被复制的顶层条目本身不能以点开头**（`.git`、`.env` 这类）：直接报错而不是静默跳过，
      避免一句「已跳过」让人以为共享的是干净目录；要共享其内容请复制父目录或先改名/挪位置；
    - 单次复制有字节上限（默认 200MB，随 ``WORKSPACE_UPLOAD_MAX_MB``）与文件数上限。

    **大目录可能超时**：复制在线程池里跑，工具超时只会取消「等待」，线程会把剩下的文件
    写完。收到超时/失败时**不要直接重试**——先用 list_accessible_directories 或目录树看
    目标里是否已经有同名目录，有就说明已经落地（默认口径下重试会撞同名目录，或者产生
    带后缀的第二份；overwrite=true 下重试会再次合并、并重复生成 `.versions` 历史）。

    成功后用户能在工作空间的团队目录里直接看到这些文件，无需下载链接。
    """
    user_info = current_user_info()
    if not user_info:
        raise ValueError("缺少用户身份，无法复制到团队空间（定时任务 / 内部调用请改用受控接口）。")

    await _refresh_team_acl(user_info)
    logical_root, team_container_root = await _sandbox_roots(user_info)
    source = resolve_workspace_source(
        source_path, user_info, logical_root=logical_root, team_container_root=team_container_root
    )
    try:
        target = resolve_team_target(
            target_dir, user_info, logical_root=logical_root, team_container_root=team_container_root
        )
    except ValueError:
        from app.utils.fs_access import is_fs_admin

        if not is_fs_admin(user_info):
            raise
        admin_target = await _resolve_admin_team_target_from_db(
            target_dir, logical_root=logical_root, team_container_root=team_container_root
        )
        if not admin_target:
            raise
        target = admin_target

    try:
        result = await run_in_threadpool(
            copy_entry_to_team_space,
            source=source,
            target_dir=target,
            user_info=user_info,
            overwrite=overwrite,
        )
    except HTTPException as exc:
        # 端点层把 HTTPException 转成 HTTP 响应；工具层要把它变成模型能读懂的失败原因，
        # 模型据此向用户解释「你没权限 / 目标重名 / 超上限」，而不是抛栈。
        raise ValueError(f"复制到团队空间失败：{exc.detail}") from exc
    except OSError as exc:
        raise ValueError(f"复制到团队空间失败：{exc}") from exc

    overwritten_files = result.overwritten_files
    overwrite_note = (
        f"其中覆盖了 {overwritten_files} 个同名文件（旧内容已备份到团队空间 .versions）。"
        if overwritten_files
        else ""
    )
    return {
        "status": "ok",
        "summary": (
            f"已把「{result.source_name}」复制到团队空间"
            f"（{'目录' if result.is_dir else '文件'}，{result.copied_files} 个文件，"
            f"{result.copied_bytes} 字节）。{overwrite_note}"
        ),
        "source_name": result.source_name,
        "target_path": result.target_path,
        "target_dir": result.target_dir,
        "is_dir": result.is_dir,
        "copied_files": result.copied_files,
        "copied_bytes": result.copied_bytes,
        "overwritten_files": overwritten_files,
        "note": (
            "团队成员在工作空间的团队目录里可以直接看到这些文件。"
            "点开头目录（含 .git）与软链已被跳过；如果需要保留 git 历史，"
            "请把仓库放到 Git 服务，而不是团队空间。"
            + (
                "本次开启 overwrite=true：同名文件按覆盖更新处理，同名目录逐层合并"
                "（目标里源没有的旧文件仍保留）。"
                if overwrite
                else ""
            )
        ),
    }
