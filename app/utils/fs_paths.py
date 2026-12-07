"""安全数据目录路径工具（文件浏览器、附件预览、多模态读图共用）。"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional


def get_data_base_dir() -> str:
    """平台数据根（唯一口径：绝对化 + 解引用软链 + normpath）。

    必须 realpath：浏览列表下发、可写判定、授权比对拿到的路径都经
    ``normalize_fs_path()`` 解引用过软链，data 根若返回未解引用的逻辑路径
    （例如部署把 ``data`` 软链到别的盘），管理员/用户访问 data 下任意目录都会被判
    「安全越权」或「只读」。无软链时结果与之前完全一致。
    """
    base = "/app/data"
    if not os.path.exists(base):
        base = os.path.abspath("data")
    os.makedirs(base, exist_ok=True)
    return os.path.normpath(os.path.realpath(base))


def _is_under_base(normalized_path: str, normalized_base: str) -> bool:
    """判断规范化后的路径是否位于基础目录之下（等于 base 或在其子目录中）。

    使用 Path.is_relative_to 避免 sibling 目录前缀混淆（如 /app/data2），
    同时天然正确支持根目录 / 边界与跨平台路径分隔符。
    """
    try:
        return Path(normalized_path).is_relative_to(Path(normalized_base))
    except (ValueError, TypeError):
        return False


def normalize_under_base(path: str, base: Optional[str] = None) -> Optional[str]:
    """将路径规范化为绝对路径，且必须在 base 目录下，否则返回 None。"""
    if not path:
        return None
    base_dir = base or get_data_base_dir()
    normalized_base = os.path.normpath(base_dir)

    # 1. 兼容性：大模型在生成文件绝对路径时可能由于幻觉产生错误的工作空间名前缀（例如多写 yovole- ）
    # 只要绝对路径中包含 data/agent_workspaces/ 或 agent_workspaces/，将其前半截重映射为真实 data 基础前缀。
    # 例外：若路径本身已落在团队空间 `<base>/team/`（或 `/app/data/team/`、`data/team/`）下，绝不能
    # 把团队空间内的同名子目录 `agent_workspaces/` 劫持重映射到私有工作区根，否则会跳过团队 ACL 校验！
    norm_slash_path = path.replace("\\", "/")
    collapsed_slash_path = re.sub(r"/{2,}", "/", norm_slash_path)
    norm_slash_base = normalized_base.replace("\\", "/").rstrip("/")
    logical_local_data = os.path.normpath(os.path.abspath("data")).replace("\\", "/").rstrip("/")
    in_team_prefix = (
        collapsed_slash_path.startswith(f"{norm_slash_base}/team/")
        or collapsed_slash_path.startswith("/app/data/team/")
        or collapsed_slash_path.startswith("data/team/")
        or collapsed_slash_path.startswith("./data/team/")
        or collapsed_slash_path.startswith("team/")
        or collapsed_slash_path.startswith("./team/")
        or (
            logical_local_data != norm_slash_base
            and collapsed_slash_path.startswith(f"{logical_local_data}/team/")
        )
    )
    if not in_team_prefix:
        if "data/agent_workspaces/" in path:
            parts = path.split("data/agent_workspaces/")
            path = os.path.join(normalized_base, "agent_workspaces", parts[-1])
        elif "agent_workspaces/" in path:
            parts = path.split("agent_workspaces/")
            path = os.path.join(normalized_base, "agent_workspaces", parts[-1])

    # 2. 兼容性：若输入为 Docker 下的绝对路径 /app/data，或逻辑 data 根（data 根为软链部署时的
    #    旧书签 `<repo>/data/...`），重映射到真实的 normalized_base 下（保留后段，不提前解引用
    #    子目录内挂的合法软链如 data/docs/platform）。
    if path.startswith("/app/data/"):
        path = os.path.join(normalized_base, path[len("/app/data/"):])
    elif path == "/app/data":
        path = normalized_base
    else:
        logical_local_data = os.path.normpath(os.path.abspath("data"))
        if logical_local_data != normalized_base and os.path.normpath(os.path.realpath(logical_local_data)) == normalized_base:
            norm_input = os.path.normpath(os.path.abspath(path)) if os.path.isabs(path) else ""
            if norm_input == logical_local_data:
                path = normalized_base
            elif norm_input.startswith(logical_local_data + os.sep):
                path = os.path.join(normalized_base, norm_input[len(logical_local_data) + len(os.sep):])
        
    # 2. 兼容性：如果输入的是相对路径，尝试拼接在 base_dir 之下
    target_abs = os.path.abspath(path)
    if not _is_under_base(os.path.normpath(target_abs), normalized_base):
        cleaned_path = path
        if cleaned_path.startswith("./"):
            cleaned_path = cleaned_path[2:]
        elif cleaned_path.startswith("../"):
            cleaned_path = cleaned_path[3:]

        target_relative = os.path.normpath(os.path.join(normalized_base, cleaned_path))
        if _is_under_base(target_relative, normalized_base):
            target_abs = target_relative

    normalized_target = os.path.normpath(target_abs)
    if not _is_under_base(normalized_target, normalized_base):
        return None
    return normalized_target
