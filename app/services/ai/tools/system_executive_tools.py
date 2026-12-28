import os
import os.path
import logging
import asyncio
import stat
import subprocess
import tempfile
import psutil
import json
import re
import fnmatch
import time
from typing import Any, Optional
from app.services.ai.tools.tool_compat import tool
from app.services.ai.code_execution_service import run_shell_command_capture
from app.services.ai.runtime.shell_deletion_policy import assess_shell_deletion
from app.services.skill_rename_service import SkillRenameError, validate_skill_id
from app.utils.skill_metadata import (
    SKILL_READ_MAX_CHARS,
    SKILL_RESOURCE_LIST_MAX_DEPTH as _SKILL_RESOURCE_LIST_MAX_DEPTH,
    SKILL_RESOURCE_LIST_MAX_ENTRIES as _SKILL_RESOURCE_LIST_MAX_ENTRIES,
    clip_skill_text,
    format_skill_resource_tree,
    is_skill_enabled,
    parse_skill_frontmatter,
)

logger = logging.getLogger(__name__)


def _current_tool_temperature() -> Optional[float]:
    """读取当前工具级温度覆盖（智能体「工具高级配置」里配的温度）。

    只有内部自调 LLM 的工具（如 read_image）才需要它：平台把工具级覆盖挂在调用上下文里，
    未配置或不在工具调用栈内时返回 None，调用方按各自历史的默认值处理。
    """
    try:
        from app.core.context import get_current_tool_temperature

        return get_current_tool_temperature()
    except Exception:  # noqa: BLE001 - 取不到上下文就退回默认行为
        return None


def _resolve_path_access_user_info() -> dict[str, Any] | None:
    """当前工具调用所属用户，供 ``read_image`` 做跨租户判定。

    返回 ``None`` 表示拿不到身份上下文（定时任务、内部自调用等）。此时调用方
    **跳过**跨租户比对而不是一律拒绝：没有身份就没有"他人"的概念，历史行为也是
    放行。真正基于身份的严格鉴权（``fs_access.is_runtime_path_allowed``）只用于
    Read/Write 这类走绑定层的文件工具，不套在 ``read_image`` 上——它的公共根口径
    太窄，会把 ``data/uploads``、``data/generated_files`` 这些既有图片入口全挡死。
    """
    try:
        from app.utils.context import current_user_info

        info = current_user_info.get()
        return info or None
    except Exception:  # noqa: BLE001 - 取不到上下文就当作无身份
        return None


_LOGICAL_WORKSPACE_ROOT = "/workspace"
_LOGICAL_PUBLIC_DOCS_ROOT = "/workspace/public/docs"


def _resolve_current_user_workspace_root_sync() -> Optional[str]:
    """同步解析当前用户的宿主机工作区根目录，用于将 ``/workspace/...`` 映射到宿主路径。"""
    from app.utils.fs_access import get_user_private_workspace_root

    user_info = _resolve_path_access_user_info()
    if user_info:
        root = get_user_private_workspace_root(user_info)
        if root:
            return os.path.abspath(root)
    try:
        from app.core.context import get_current_agent_context
        from app.services.ai.runtime.agentscope.workspace import (
            default_workspace_root,
            resolve_user_workspace_root,
        )

        ctx = get_current_agent_context()
        if ctx is not None and getattr(ctx, "user_id", None) is not None:
            dims = getattr(ctx, "user_dimensions", None) or {}
            user_name = dims.get("user_name") or dims.get("username")
            ws_dir = resolve_user_workspace_root(
                root=default_workspace_root(),
                user_id=ctx.user_id,
                user_name=str(user_name).strip() if user_name else None,
            )
            if ws_dir:
                return os.path.abspath(ws_dir)
    except Exception:  # noqa: BLE001 - 上下文缺失时交回后续安全拦截
        return None
    return None


def _is_path_inside_root(candidate: str, root: str) -> bool:
    """同时校验词法路径与解引用软链接后的真实路径均落在 root 内。"""
    abs_root = os.path.abspath(root)
    abs_cand = os.path.abspath(candidate)
    real_root = os.path.realpath(abs_root)
    real_cand = os.path.realpath(abs_cand)
    try:
        lexical_ok = os.path.commonpath([abs_cand, abs_root]) == abs_root
        real_ok = os.path.commonpath([real_cand, real_root]) == real_root
    except ValueError:
        return False
    return lexical_ok and real_ok


def _normalize_logical_workspace_path(path: str) -> Optional[str]:
    """若为 ``/workspace`` 逻辑路径则返回 posix 规范化后的路径；越出 ``/workspace`` 立即抛 ValueError。"""
    import posixpath

    raw = str(path or "").strip()
    if raw != _LOGICAL_WORKSPACE_ROOT and not raw.startswith(f"{_LOGICAL_WORKSPACE_ROOT}/"):
        return None
    normalized = posixpath.normpath(raw)
    if normalized != _LOGICAL_WORKSPACE_ROOT and not normalized.startswith(
        f"{_LOGICAL_WORKSPACE_ROOT}/"
    ):
        raise ValueError(
            f"安全拦截：路径越界！/workspace 路径不得跳出当前用户工作区，当前请求路径为 {path}"
        )
    return normalized


def _is_logical_public_docs_path(path: str) -> bool:
    try:
        normalized = _normalize_logical_workspace_path(path)
    except ValueError:
        return False
    if normalized is None:
        return False
    return normalized == _LOGICAL_PUBLIC_DOCS_ROOT or normalized.startswith(
        f"{_LOGICAL_PUBLIC_DOCS_ROOT}/"
    )


def _translate_logical_workspace_path_sync(path: str) -> tuple[str, Optional[str]]:
    """将沙箱逻辑路径 ``/workspace/...`` 转为宿主机物理路径。

    返回 ``(转换后的路径, 额外合法根前缀或 None)``；非 ``/workspace`` 开头原样返回。
    先做 posix 路径规范化消除 ``//``、``/./`` 与 ``uploads/../public/docs`` 变体，
    再同时校验词法路径与 realpath，杜绝 ``..`` 与符号链接越界。
    """
    raw = str(path or "").strip()
    normalized = _normalize_logical_workspace_path(raw)
    if normalized is None:
        return raw, None

    if normalized == _LOGICAL_PUBLIC_DOCS_ROOT or normalized.startswith(
        f"{_LOGICAL_PUBLIC_DOCS_ROOT}/"
    ):
        from app.utils.fs_paths import get_data_base_dir

        docs_root = os.path.abspath(os.path.join(get_data_base_dir(), "docs"))
        rel = normalized[len(_LOGICAL_PUBLIC_DOCS_ROOT) :].lstrip("/\\")
        candidate = os.path.abspath(os.path.join(docs_root, rel))
        if not _is_path_inside_root(candidate, docs_root):
            raise ValueError(f"安全拦截：路径越界！当前请求路径为 {path}")
        return candidate, docs_root

    user_root = _resolve_current_user_workspace_root_sync()
    if not user_root:
        return raw, None
    rel = normalized[len(_LOGICAL_WORKSPACE_ROOT) :].lstrip("/\\")
    candidate = os.path.abspath(os.path.join(user_root, rel))
    if not _is_path_inside_root(candidate, user_root):
        raise ValueError(
            f"安全拦截：路径越界！/workspace 路径不得跳出当前用户工作区，当前请求路径为 {path}"
        )
    return candidate, user_root


def validate_safe_path(path: str) -> str:
    """
    安全校验：限制物理读写仅允许在合法的 data 安全目录下，防止路径穿越 (..)。
    同时支持将沙箱逻辑路径 ``/workspace/...`` 安全映射到当前用户宿主工作区。
    """
    translated, extra_allowed_prefix = _translate_logical_workspace_path_sync(path)
    abs_path = os.path.abspath(translated)
    # 相对路径的第二候选：用户工作区根。
    #
    # 出图/改图返回的 ``path`` 是「相对用户工作区根」的（``generated/xxx.png``），但模型
    # 在对话里把自己当成在会话目录里干活，很容易拼成 ``sessions/<cid>/generated/xxx.png``
    # ——线上实测就这么错过一次，白跑一轮 Bash 找文件。这里按「cwd 版本不存在就试工作区根」
    # 兜一层：模型拼错也能读到，且候选仍限制在当前用户工作区内（后面 commonpath 会再校验）。
    if not os.path.exists(abs_path):
        _user_root = _resolve_current_user_workspace_root_sync()
        if _user_root and not os.path.isabs(translated):
            _candidate = os.path.abspath(os.path.join(_user_root, translated))
            if os.path.exists(_candidate):
                abs_path = _candidate
        elif _user_root and _is_path_inside_root(abs_path, _user_root):
            # 另一种已知错拼：把「相对工作区根」的路径拼进了会话目录
            # （``<user_key>/sessions/<cid>/generated/x.png``）。实测模型就是这么错的。
            # 只纠正这一种形态：确认原路径不存在、剥掉 sessions/<cid>/ 后仍在当前用户
            # 工作区内且文件存在，才采用——不做任何模糊搜索，避免读到别的同名文件。
            _marker = os.sep + "sessions" + os.sep
            _head, _sep, _tail = abs_path.partition(_marker)
            if _sep and os.sep in _tail:
                _rest = _tail.split(os.sep, 1)[1]
                _candidate = os.path.abspath(os.path.join(_user_root, _rest))
                if _rest and _is_path_inside_root(_candidate, _user_root) and os.path.exists(
                    _candidate
                ):
                    logger.info(
                        "[fs] 纠正会话目录错拼路径: %s -> %s", abs_path, _candidate
                    )
                    abs_path = _candidate

    # 获得当前项目的绝对路径和典型的 docker 挂载路径
    project_root = os.path.abspath(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))))

    # 合法的目录前缀列表
    allowed_prefixes = [
        os.path.join(project_root, "data"),
        "/app/data",
    ]
    if extra_allowed_prefix:
        allowed_prefixes.append(os.path.abspath(extra_allowed_prefix))

    # 额外兼容：支持直接操作相对路径的 data 目录
    allowed_prefixes.append(os.path.abspath("data"))

    # 额外允许技能物理目录，以便 create_skills 等工具能正常操作宿主机 ~/.agent/skills 或容器 /app/data/skills
    try:
        from app.core.config import settings
        if getattr(settings, "SKILLS_DIR", None):
            allowed_prefixes.append(os.path.abspath(settings.SKILLS_DIR))
    except Exception:
        pass

    is_safe = False
    for prefix in allowed_prefixes:
        try:
            if os.path.commonpath([abs_path, prefix]) == prefix:
                is_safe = True
                break
        except ValueError:
            continue

    if not is_safe:
        raise ValueError(f"安全拦截：路径越界！仅允许访问 data 及其子目录下的文件。当前请求路径为 {path}")

    # 团队空间单列一道闸门：只判「在 data 根内」是不够的——`<data>/team/<别人的空间>/x`
    # 同样在 data 下，但那是别人的授权内容。`read_file` / `search_text` 这类**同步**工具
    # 无法在这里 await 补快照，所以口径是「有快照就按快照判，没有快照一律拒绝」：
    # 会话开始时会预热快照（agent_service），预热失败最坏是这些工具读不到团队文件，
    # 而不是读到别人空间的文件。
    # ① 软链外逃：上面全部用 abspath 判定，`ln -s /etc/shadow <工作区>/x.png` 的
    #    字符串仍在 data 下，检查全过。解引用后必须仍落在同一批允许前缀里（review P3#9）。
    resolved_path = os.path.realpath(abs_path)
    if os.path.normpath(resolved_path) != os.path.normpath(abs_path):
        from app.utils.fs_access import is_path_allowed as _is_path_allowed

        # 白名单前缀之外还要认平台鉴权：`data/docs/platform -> 外部目录` 这类运维布局、
        # `SKILLS_DIR=~/.agents/skills`、以及 data 根本身是软链的部署，解引用后都落在
        # abspath 白名单之外，光看前缀会把合法路径一律判成「逃出安全目录」
        # （review P1 复核）。真正的判据交给 `is_path_allowed`（含软链归一与授权根）。
        if not any(_is_path_inside_root(resolved_path, prefix) for prefix in allowed_prefixes) and not _is_path_allowed(
            resolved_path, _resolve_path_access_user_info()
        ):
            raise ValueError(f"安全拦截：路径经符号链接逃出安全目录（{path}）")
        abs_path = resolved_path

    # ② 他人工作区、无身份访问工作区及被禁公共技能：
    #    `agent_workspaces/<别人>/x` 与被禁技能均在 data/skills 根内，只判前缀拦不住。
    from app.services.ai.runtime.agentscope.workspace import default_workspace_root
    from app.utils.fs_access import (
        is_forbidden_platform_skill_path,
        is_fs_admin,
        is_other_user_workspace_path,
    )

    _user_info = _resolve_path_access_user_info()
    if is_forbidden_platform_skill_path(abs_path, _user_info):
        logger.warning("被禁公共技能路径访问被拒绝: path=%s", path)
        raise ValueError(f"安全拦截：该技能已被平台禁用，禁止访问 {path}")

    real_abs_path = os.path.realpath(abs_path)
    real_ws_root = os.path.realpath(default_workspace_root())
    if _user_info is None and _is_path_inside_root(real_abs_path, real_ws_root):
        logger.warning("无用户身份上下文访问工作区路径被拒绝: path=%s", path)
        raise ValueError(f"安全拦截：缺少用户身份上下文，禁止访问工作区路径 {path}")

    # 管理员例外必须保留：`read_image` 等工具本来就有「管理员可跨工作区排查」的豁免，
    # 不加这个判断会让那条豁免变成死代码（review P1 复核）。
    if (
        _user_info is not None
        and not is_fs_admin(_user_info)
        and is_other_user_workspace_path(abs_path, _user_info)
    ):
        logger.warning("跨用户工作区访问被拒绝: path=%s", path)
        raise ValueError(f"安全拦截：无权访问他人工作区，当前请求路径为 {path}")

    from app.utils.fs_access import is_team_fs_path, is_team_path_allowed

    if is_team_fs_path(abs_path):
        user_info = _resolve_path_access_user_info()
        if not is_team_path_allowed(abs_path, user_info):
            logger.warning("团队空间路径未授权访问被拒绝: path=%s", path)
            raise ValueError(f"安全拦截：无团队空间访问权限，当前请求路径为 {path}")

    return abs_path


def _validate_skill_id(skill_id: str) -> str:
    """校验技能 ID（格式、长度 1-128、平台保留字），口径收敛到 skill_rename_service。

    此前这里是第二份正则：没有长度上限、也不认保留字，于是模型能创建出一个叫
    ``stats``/``export`` 的技能——它会命中更早注册的字面路由，技能永远打不开。
    """
    try:
        return validate_skill_id(skill_id)
    except SkillRenameError as exc:
        raise ValueError(str(exc)) from exc


def _parse_skill_frontmatter(skill_id: str, skill_md_path: str) -> dict:
    """读取 SKILL.md 元数据；解析实现只有 :func:`app.utils.skill_metadata.parse_skill_frontmatter` 一份。

    此前这里是第三份 frontmatter 解析（只认 name/description 两行、默认描述
    「暂无技能描述」），与列表页、运行时的结果可能不一致。统一后默认描述为空字符串；
    需要展示兜底文案的调用方自己补。
    """
    return parse_skill_frontmatter(skill_id, skill_md_path)


#: 技能文件单次读取上限（SKILL.md 与技能包内资源同一口径）；
#: 截断上限 SKILL_READ_MAX_CHARS 与资源树上限均统一收敛在 app.utils.skill_metadata。
SKILL_RESOURCE_MAX_BYTES = 262144


def _skill_allowed_roots(
    user_info: Optional[dict], *, scope: Optional[str] = None
) -> list[str]:
    """读取技能文件允许的物理根；按解析出的 scope 只放行对应技能库。

    ``abspath`` 与 ``realpath`` 两种形式都放进去：部署里 ``SKILLS_DIR`` 自身可能就是
    软链接，只留一种会把合法技能判成"路径越界"；任一命中即通过。
    """
    roots: list[str] = []

    def _add(raw: Optional[str]) -> None:
        if not raw:
            return
        for candidate in (os.path.abspath(raw), os.path.realpath(os.path.abspath(raw))):
            if candidate and candidate not in roots:
                roots.append(candidate)

    try:
        from app.core.config import settings

        if str(scope or "").strip().lower() != "personal":
            _add(getattr(settings, "SKILLS_DIR", None))
    except Exception:
        pass
    if user_info and str(scope or "").strip().lower() != "global":
        try:
            from app.services.ai.skill_resolver import get_user_personal_skills_dir

            _add(get_user_personal_skills_dir(user_info))
        except Exception:
            pass
    return roots


def _path_within_roots(path: str, roots: list[str]) -> bool:
    """路径是否落在任一允许根内（不解析软链接，调用方自行决定传不传 realpath）。"""
    for root in roots:
        if not root:
            continue
        try:
            if os.path.commonpath([os.path.abspath(path), root]) == root:
                return True
        except (ValueError, TypeError):
            continue
    return False


def _decode_skill_resource(blob: bytes) -> Optional[str]:
    """技能资源按 UTF-8 文本解码；二进制（含 NUL 或非 UTF-8）返回 ``None``。"""
    if b"\x00" in blob:
        return None
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _format_skill_resource_tree(skill_dir: str) -> str:
    """技能包内资源清单（复用 ``app.utils.skill_metadata.format_skill_resource_tree``）。"""
    return format_skill_resource_tree(
        skill_dir,
        max_entries=_SKILL_RESOURCE_LIST_MAX_ENTRIES,
        max_depth=_SKILL_RESOURCE_LIST_MAX_DEPTH,
    )


def _clip_skill_text(text: str, *, max_chars: int = SKILL_READ_MAX_CHARS) -> tuple[str, int]:
    """把过长的技能正文裁成「头 + 尾」（复用 ``app.utils.skill_metadata.clip_skill_text``）。"""
    return clip_skill_text(text, max_chars=max_chars)


def _read_skill_resource_file(
    *,
    skill_id: str,
    skill_dir: str,
    rel_path: str,
    scope: str,
    allowed_roots: list[str],
) -> str:
    """读取技能包内单个资源文件（相对技能目录）；所有越界情形一律拒绝。"""
    raw = str(rel_path or "").strip().replace("\\", "/")
    if not raw:
        return "错误：path 不能为空；如需列出技能资源，直接调用 read_skill_instruction(skill_id)。"
    # 控制字符一律拒绝：技能包是用户可上传内容，带 \x1b 等转义序列的文件名会被原样回显到
    # 日志与模型上下文里（终端控制序列注入）。这里只拦控制字符，不学窄字符白名单——那会把
    # 中文名（references/边界规则.md）与带空格、括号的合法资源名一起挡掉。
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw):
        return "错误：path 含控制字符，技能资源路径只允许可打印字符。"
    if raw.startswith("/") or os.path.isabs(raw):
        return "错误：path 必须是技能目录内的相对路径（例如 references/calc-rules.md）。"
    parts = [part for part in raw.split("/") if part not in ("", os.curdir)]
    if not parts or any(part == os.pardir for part in parts):
        return "错误：path 不允许包含 .. 越界。"

    real_dir = os.path.realpath(skill_dir)
    try:
        target = os.path.abspath(os.path.join(real_dir, *parts))
    except (OSError, ValueError):
        return f"错误：非法的技能资源路径 {raw}。"
    # 技能包导入时 symlink/hardlink 一律不落盘（safe_extract_archive），这里保持一致口径：
    # 只读真实文件，避免软链接把读取引到同根下的其他技能、或绕过下面的越界判定。
    if os.path.islink(target):
        return f"错误：技能资源 {raw} 是软链接，技能入口只读取技能目录内的真实文件。"
    # 双重判定：解析软链接后仍在技能目录内，且技能目录本身仍在允许的技能根下。
    real_target = os.path.realpath(target)
    if not _path_within_roots(real_target, [real_dir]) or not _path_within_roots(
        real_target, allowed_roots
    ):
        return "错误：技能资源路径越界。"
    if os.path.isdir(real_target):
        return f"错误：{raw} 是目录，不是文件；不传 path 可列出该技能的资源清单。"
    if not os.path.isfile(real_target):
        return f"错误：技能 {skill_id} 中没有资源文件 {raw}。"

    try:
        with open(real_target, "rb") as handle:
            blob = handle.read(SKILL_RESOURCE_MAX_BYTES + 1)
    except OSError as exc:
        return f"错误：读取技能资源失败，原因: {exc}"

    read_truncated = len(blob) > SKILL_RESOURCE_MAX_BYTES
    text = _decode_skill_resource(blob[:SKILL_RESOURCE_MAX_BYTES])
    if text is None:
        return (
            f"错误：技能资源 {raw} 不是文本文件（二进制或非 UTF-8），本工具只读文本资源；"
            "如需在技能目录内处理二进制，请使用 Bash 或代码执行类工具。"
        )
    clipped, omitted = _clip_skill_text(text)
    header = f"[技能读取成功: {skill_id}/{raw} · scope={scope} · 共 {len(text)} 字符]"
    if omitted:
        header += (
            f"\n[已截断：仅显示开头与结尾，省略 {omitted} 字符；"
            "需要完整内容请改读更小的 references 分片]"
        )
    if read_truncated:
        header += (
            f"\n[文件超过 {SKILL_RESOURCE_MAX_BYTES} 字节，仅读取前 "
            f"{SKILL_RESOURCE_MAX_BYTES} 字节]"
        )
    return f"{header}\n{clipped}"


def _is_forbidden_shell_command(command: str) -> str | None:
    """
    Best-effort high-risk command blocker.
    Returns a human-readable reason string if forbidden, otherwise None.
    """
    cmd = (command or "").strip()
    if not cmd:
        return None

    # Normalize whitespace for more stable matching.
    normalized = re.sub(r"\s+", " ", cmd).strip().lower()

    # NOTE: We intentionally keep this conservative (block obvious destructive classes).
    patterns: list[tuple[str, str]] = [
        # Root filesystem destructive deletes
        (r"(^|[;&|]\s*)rm(\s+[-\w,=]+)*\s+/\s*($|[;&|])", "禁止删除根目录 /"),
        (r"(^|[;&|]\s*)rm(\s+[-\w,=]+)*\s+/\*\s*($|[;&|])", "禁止删除根目录下所有内容 /*"),
        (r"(^|[;&|]\s*)rm(\s+[-\w,=]+)*\s+/(\.\.\s*/)+\s*($|[;&|])", "禁止路径穿越删除"),
        (r"(^|[;&|]\s*)rm(\s+[-\w,=]+)*\s+~\s*($|[;&|])", "禁止删除用户主目录 ~"),
        (r"(^|[;&|]\s*)rm(\s+[-\w,=]+)*\s+\$home\b", "禁止删除 HOME 目录"),
        (r"(^|[;&|]\s*)rm(\s+[-\w,=]+)*\s+\$\(pwd\)\b", "禁止删除当前工作目录"),

        # Disk / filesystem destructive operations
        (r"\bmkfs(\.\w+)?\b", "禁止格式化文件系统 mkfs"),
        (r"\b(mount|umount)\b\s+/(dev|proc|sys|boot|etc)\b", "禁止对关键系统挂载点执行 mount/umount"),
        (r"\b(fdisk|sfdisk|cfdisk|parted|gdisk)\b", "禁止磁盘分区操作"),
        (r"\b(pvcreate|vgcreate|lvcreate|lvremove|vgremove|pvremove)\b", "禁止 LVM 破坏性操作"),
        (r"\b(zpool\s+destroy|zfs\s+destroy)\b", "禁止 ZFS 销毁操作"),

        # Raw disk writes / wipes
        (r"\bdd\b.*\bof=/dev/", "禁止 dd 写入块设备"),
        (r"\bdd\b.*\bif=/dev/(zero|random|urandom)\b", "禁止 dd 读取随机设备进行写盘"),
        (r"\bwipefs\b", "禁止 wipefs 擦除文件系统签名"),
        (r"\b(shred|blkdiscard)\b", "禁止 shred/blkdiscard 擦盘"),

        # System power / critical service disruption
        (r"\b(shutdown|reboot|poweroff|halt|init\s+[06])\b", "禁止关机/重启/停机"),

        # Kill critical processes (common footguns)
        # Allow normal process management (kill/pkill/killall), but protect PID 1 and a few core daemons
        (r"\bkill(\s+-\S+)*\s+1\b", "禁止对 PID 1 执行 kill"),
        (r"\bkillall\b\s+-9\s+(systemd|init|sshd|dockerd)\b", "禁止 killall -9 强杀关键系统进程"),
        (r"\bpkill\b\s+-9\b.*\b(systemd|init|sshd|dockerd)\b", "禁止 pkill -9 强杀关键系统进程"),

        # Fork bomb
        (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "禁止 fork bomb"),
    ]

    for pat, reason in patterns:
        if re.search(pat, normalized, flags=re.IGNORECASE):
            return reason

    return None


#: 技能清单单次默认返回条数 / 硬上限。
#:
#: 清单是「全序枚举」：模型靠"列表里有没有它"判断某个技能是否存在，因此一旦被截断
#: 而模型不知道，就会把"没看到"断言成"不存在"。默认值与上限要保证正常规模的清单
#: 一次就能拿全，超出时必须靠 ``truncated`` 让模型知道还有未展示的条目。
_SKILL_LIST_LIMIT_DEFAULT = 50
_SKILL_LIST_LIMIT_MAX = 200


def _coerce_skill_list_limit(limit: Optional[int]) -> int:
    """把 ``limit`` 规范化成 ``[1, _SKILL_LIST_LIMIT_MAX]``；非法值退回默认。"""
    if isinstance(limit, bool):
        return _SKILL_LIST_LIMIT_DEFAULT
    try:
        value = int(limit)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return _SKILL_LIST_LIMIT_DEFAULT
    if value <= 0:
        return _SKILL_LIST_LIMIT_DEFAULT
    return min(value, _SKILL_LIST_LIMIT_MAX)


def _skill_matches_keyword(item: dict, needle: str) -> bool:
    """技能是否命中 keyword（匹配 id / 名称 / 描述，不区分大小写）。"""
    if not needle:
        return True
    haystack = " ".join(
        str(item.get(key) or "") for key in ("id", "name", "description")
    ).lower()
    return needle in haystack


def _current_agent_skill_allowlist() -> Optional[set[str]]:
    """当前智能体的技能白名单；``None`` 表示没开自定义（不限制）。

    用途有限，刻意只覆盖两类写操作：
    * ``write_skill_file`` 改**平台技能**（共享资产，受限智能体不该动白名单外的公共技能）；
    * ``import_skill_from_sandbox`` **整份替换**已存在的技能（不可逆，且源可以是沙箱里能
      枚举到的任意技能目录）。

    个人技能的单文件写入放行：``create_skills`` 刚建好的技能必然不在白名单里，若连它都拦，
    "建技能 + 追加脚本"这条标准流程会在所有开了白名单的智能体里断掉。个人技能被误改的风险
    与「沙箱里能翻到技能目录」同级，属于已确认保留的残余。
    """
    try:
        from app.core.context import get_current_agent_context

        ctx = get_current_agent_context()
    except Exception:  # noqa: BLE001 - 上下文不可得时不收紧，保持原行为
        return None
    if not ctx or not bool(getattr(ctx, "skills_custom", False)):
        return None
    return {
        str(item).strip()
        for item in (getattr(ctx, "skills", None) or [])
        if str(item).strip()
    }


def _skill_allowlist_write_denial(skill_id: str, *, action: str) -> Optional[str]:
    """白名单外技能的写操作拒绝文案；允许时返回 None。"""
    allowlist = _current_agent_skill_allowlist()
    if allowlist is None or skill_id in allowlist:
        return None
    return (
        f"错误：技能 {skill_id} 不在当前智能体的技能白名单内，不能{action}。"
        "白名单对读写是同口径的——能改就该能读，否则等于绕过该智能体的技能边界。"
        "需要维护这个技能，请让管理员把它加入该智能体的技能配置，或换一个能使用它的智能体。"
    )


def _collect_unavailable_skill_entries(
    *,
    user_info,
    skills_custom: bool,
    forbidden_skill_ids,
    visible_entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """补出「用户名下存在、但当前智能体不可用」的技能（只用于回答「我有哪些技能」）。

    为什么需要：默认清单只含本智能体当前能用的技能。用户问「我有哪些技能」时，模型拿不到
    那些被白名单挡掉的条目，只能回答「你没有」，而事实是「你有，只是这个智能体没开」——
    用户会以为技能被删了。

    口径：全量清单走 ``list_skill_metas(user_info=...)``（不带白名单与禁用过滤），
    再排除已经在可用清单里的 id，剩下按优先级判定原因：
    停用 → 权限禁用（仅公共技能）→ 不在智能体白名单 → 其它过滤。

    这些条目**不能**被 read_skill_instruction 读取，所以返回值里的 available=false 必须
    连同 note 一起给模型，避免它拿这份清单去执行。
    """
    from app.services.ai.skill_resolver import list_skill_metas

    taken = {str(item.get("id") or "") for item in visible_entries}
    # forbidden_skills 在权限策略与其他调用方都按 strip().casefold() 比较，这里不能例外，
    # 否则仅大小写不同的禁用配置会让 unavailable 条目被错误解释为「白名单外」。
    forbidden = {
        str(s).strip().casefold()
        for s in (forbidden_skill_ids or set())
        if str(s).strip()
    }
    extras: list[dict[str, Any]] = []
    try:
        all_metas = list_skill_metas(user_info=user_info)
    except Exception as exc:  # noqa: BLE001 - 附带信息拿不到不能影响主清单
        logger.debug("[Skills] failed to collect unavailable skills: %s", exc)
        return extras

    for meta in all_metas:
        skill_id = str(meta.get("id") or "")
        if not skill_id or skill_id in taken:
            continue
        scope = meta.get("scope") or "global"
        is_personal = scope == "personal"
        if not is_skill_enabled(meta):
            reason = "disabled"
        elif not is_personal and skill_id.casefold() in forbidden:
            reason = "forbidden"
        elif skills_custom:
            reason = "not_in_allowlist"
        else:
            reason = "filtered"
        extras.append(
            {
                "id": skill_id,
                "name": meta.get("name") or skill_id,
                # 停用 / 权限禁用的描述与物理路径和清单接口一样属于秘密：这里只告诉模型
                # 「有这个技能、为什么不可用」，不能借着 unavailable 清单绕开脱敏。
                "description": (
                    ""
                    if reason in {"disabled", "forbidden"}
                    else meta.get("description") or ""
                ),
                "scope": scope,
                "available": False,
                "unavailable_reason": reason,
            }
        )
        taken.add(skill_id)
    return extras


@tool
async def list_available_skills(
    keyword: Optional[str] = None,
    limit: Optional[int] = _SKILL_LIST_LIMIT_DEFAULT,
    include_unavailable_skills: bool = False,
) -> str:
    """列出当前会话可用的技能摘要（已启用）。

    优先使用 system prompt 里每轮常驻的 `[Available Skills Catalog]` 来做语义选择；
    当目录因预算被截断、没看到目标技能，或需要按关键词查找时，再用本工具配合 keyword 搜索。

    返回 JSON 对象：`{"total": N, "returned": M, "truncated": bool, "skills": [...]}`，
    每个技能含 id / name / description / scope / available。
    - `total` 是当前会话可见技能总数，`returned` 是本次实际返回条数。
    - `truncated=true` 表示还有未展示的技能（`note` 会说明有多少条）。此时**必须**用
      `keyword` 收窄或调大 `limit` 再查一次，**不能**因为这次没看到某个技能就断言它不存在。
    - 清单较长时优先用 `keyword` 定位（匹配 id / 名称 / 描述，不区分大小写）。

    规则与运行时一致：未自定义时=全部已启用公共技能+当前用户个人技能；
    自定义开启时=**白名单内的技能**（公共与个人都在名单里，个人技能没有豁免）；
    两种情况都还要再扣掉权限侧禁用（forbidden_skills）的公共技能。
    只返回技能 ID、名称、描述与 scope，不读取完整 SKILL.md。

    **用户问「我有哪些技能」时用 `include_unavailable_skills=True`**：默认清单只含本智能体
    当前能用的技能，用户名下存在、但这个智能体没启用的技能不会出现。那样模型只能回答
    「你没有这个技能」，而事实是「你有，只是本智能体没开」——用户会以为技能丢了。
    打开后这些技能也会返回，带 `available: false` 与 `unavailable_reason`
    （`not_in_allowlist` / `disabled` / `forbidden`），据此回答才准确。
    日常挑选技能执行时不要打开：那份清单里的技能**不能**用 read_skill_instruction 读取。

    Args:
        keyword: 可选。按技能 id / 名称 / 描述模糊匹配（不区分大小写），用于在长清单里定位。
        limit: 可选。本次最多返回多少条，默认 50，最大 200。
        include_unavailable_skills: 可选。是否附带「本智能体未启用」的技能（默认 False）。
    """
    try:
        from app.core.context import get_current_agent_context
        from app.utils.context import current_user_info
        from app.services.ai.skill_resolver import list_skill_metas
        from app.services.ai.skills.policy import get_forbidden_skill_ids

        user_info = current_user_info.get()
        ctx = get_current_agent_context()
        skills_custom = bool(getattr(ctx, "skills_custom", False)) if ctx else False
        allowed = list(getattr(ctx, "skills", None) or []) if ctx else []
        forbidden_skill_ids = await get_forbidden_skill_ids()

        from app.services.skill_publication_service import (
            load_user_published_skill_lineage_safe,
        )

        metas = list_skill_metas(
            user_info=user_info,
            skills_custom=skills_custom,
            allowed_skill_ids=allowed if skills_custom else None,
            excluded_skill_ids=forbidden_skill_ids,
        )
        lineage = await load_user_published_skill_lineage_safe(user_info)
        personal_to_platform = lineage.get("personal_to_platform") or {}
        platform_to_personal = lineage.get("platform_to_personal") or {}

        visible = []
        for meta in metas:
            if not is_skill_enabled(meta):
                continue
            skill_id = str(meta.get("id") or "")
            scope = meta.get("scope") or "global"
            entry: dict[str, Any] = {
                "id": skill_id,
                "name": meta.get("name") or skill_id,
                "description": meta.get("description") or "",
                "scope": scope,
                "available": True,
            }
            if scope == "personal":
                pub_info = personal_to_platform.get(skill_id)
                if pub_info:
                    entry["published_platform_skill_id"] = pub_info["platform_skill_id"]
                    if pub_info.get("publication_version") is not None:
                        entry["published_version"] = pub_info["publication_version"]
            else:
                src_info = platform_to_personal.get(skill_id)
                if src_info:
                    entry["source_personal_skill_id"] = src_info["source_personal_skill_id"]
                    if src_info.get("publication_version") is not None:
                        entry["publication_version"] = src_info["publication_version"]
            visible.append(entry)

        # 用户问「我有哪些技能」时，默认清单答不全：它只含本智能体当前能用的。
        # 这里补出「存在但这个智能体没开」的那部分，让模型能区分「你没有」与「本智能体没启用」。
        if include_unavailable_skills:
            visible.extend(
                _collect_unavailable_skill_entries(
                    user_info=user_info,
                    skills_custom=skills_custom,
                    forbidden_skill_ids=forbidden_skill_ids,
                    visible_entries=visible,
                )
            )

        needle = str(keyword or "").strip().lower()
        page_size = _coerce_skill_list_limit(limit)
        matched = [item for item in visible if _skill_matches_keyword(item, needle)]
        # 可用项优先；可用项里个人技能排在同源平台技能之前，降低模型默认误选旧版平台副本的概率
        matched.sort(
            key=lambda item: (
                0 if item.get("available", True) else 1,
                0 if item.get("scope") == "personal" else 1,
            )
        )
        page = matched[:page_size]

        page_personal_ids = {
            str(item.get("id") or "")
            for item in page
            if item.get("scope") == "personal" and item.get("id")
        }
        has_sibling_pair = any(
            item.get("scope") == "global"
            and item.get("source_personal_skill_id") in page_personal_ids
            for item in page
        )

        payload: dict = {
            "total": len(matched),
            "returned": len(page),
            "truncated": len(matched) > len(page),
            "skills": page,
        }
        if needle:
            payload["keyword"] = needle
        notes: list[str] = []
        if payload["truncated"]:
            notes.append(
                f"另有 {len(matched) - len(page)} 个技能未展示；请用 keyword 收窄或调大 "
                f"limit（最大 {_SKILL_LIST_LIMIT_MAX}）再查，未展示不等于不存在。"
            )
        elif not matched:
            notes.append(
                f"没有技能匹配 keyword={needle!r}；可去掉 keyword 查看全部技能。"
                if needle
                else "当前会话没有可见技能。"
            )
        unavailable_count = sum(1 for item in matched if not item.get("available", True))
        if unavailable_count:
            notes.append(
                f"其中 {unavailable_count} 个技能当前智能体不可用（available=false，"
                "原因见 unavailable_reason；该计数按全部匹配项统计，截断时可能未在本次列表展示）。"
                "它们只用于回答「我有哪些技能」，"
                "**不能**用 read_skill_instruction 读取；执行任务请只用 available=true 的技能。"
            )
        if has_sibling_pair:
            notes.append(
                "带 source_personal_skill_id 的平台技能由当前用户的个人技能发布生成；"
                "除非用户明确要求使用平台/线上版，否则优先选用对应的 scope=personal 版本。"
            )
        if notes:
            payload["note"] = " ".join(notes)
        return json.dumps(payload, ensure_ascii=False)
    except Exception as e:
        return f"错误：列出技能失败，原因: {str(e)}"


def _normalize_skill_id_token(value: str) -> str:
    """技能 id 的宽松归一：忽略大小写与分隔符差异（``dsapi_admin`` vs ``dsapi-admin``）。"""
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _closest_skill_ids(skill_id: str, candidates: list[str], limit: int = 3) -> list[str]:
    """给出最接近的技能 id，帮模型自查拼写，而不是靠猜"是不是被禁用了"。"""
    if not skill_id or not candidates:
        return []
    import difflib

    target = _normalize_skill_id_token(skill_id)
    if not target:
        return []
    by_token: dict[str, str] = {}
    for candidate in candidates:
        token = _normalize_skill_id_token(candidate)
        # 只排除"和传入 id 完全相同"的那个；归一化后相同（下划线 vs 中划线这类常见手误）
        # 恰恰是最该提示的候选，不能一起排掉。
        if token and candidate != skill_id:
            by_token.setdefault(token, candidate)
    hits: list[str] = []
    if target in by_token:
        hits.append(by_token[target])
    for token in difflib.get_close_matches(target, list(by_token), n=limit, cutoff=0.6):
        candidate = by_token[token]
        if candidate not in hits:
            hits.append(candidate)
        if len(hits) >= limit:
            break
    return hits[:limit]


def _describe_skill_lookup_failure(
    skill_id: str,
    *,
    user_info,
    skills_custom: bool,
    forbidden_skill_ids,
    visible_skill_ids: Optional[list[str]] = None,
) -> str:
    """说明「技能读不到」的具体原因，并在拼写错误时从可见集合给出最接近的候选 id。

    旧文案把「不存在 / 已禁用 / 不在智能体范围 / 被权限禁用」压成一句三选一
    （"不存在、已禁用，或不在当前智能体可用 Skills 范围内"）。实测模型会把它读成
    "该技能被移出范围了"，据此向用户报告一个不存在的问题。这四种原因的处理动作
    完全不同（改 id / 找管理员启用 / 调整智能体白名单 / 联系管理员解禁），必须分开说。

    白名单是**硬边界**：个人技能不在白名单里同样走「不在白名单」这一支，文案里会明确
    说明「个人技能同样受白名单约束」——否则模型会以为这是个 bug 反复重试，或者转身去
    报告"平台故障"。

    候选建议**只能**从当前会话可见且已启用的技能里挑，绝不把被权限禁用、已停用或
    不在白名单里的技能 id 当候选暴露给模型；已明确判定为停用/禁用/白名单外时，
    也不再追加「不代表已被禁用，请重试」这类自相矛盾的提示。
    """
    from app.services.ai.skill_resolver import list_skill_metas

    try:
        # 不带过滤参数的全量清单：只用来区分"根本没这个技能"与"被过滤掉了"，不作为候选对外暴露。
        all_metas = list_skill_metas(user_info=user_info)
    except Exception as e:  # noqa: BLE001 - 诊断信息拿不到也不能盖掉原始错误
        logger.debug("[Skills] Failed to build lookup diagnostics for %s: %s", skill_id, e)
        all_metas = []
    known = {str(meta.get("id") or ""): meta for meta in all_metas}
    forbidden = {
        str(item).strip().casefold()
        for item in (forbidden_skill_ids or set())
        if str(item).strip()
    }

    meta = known.get(skill_id)
    if meta is not None:
        is_personal = (meta.get("scope") or "global") == "personal"
        if not is_skill_enabled(meta):
            reason = (
                f"技能 {skill_id} 存在，但它在 SKILL.md 里的 enabled 不是 true（已被停用），"
                "因此不会加载。需要启用请到技能管理里打开该技能。"
            )
        elif not is_personal and skill_id.casefold() in forbidden:
            reason = (
                f"技能 {skill_id} 在公共技能库里存在，但被权限规则禁用（forbidden_skills），"
                "当前用户不可读。需要解禁请让管理员调整权限。"
            )
        elif skills_custom:
            # 白名单是硬边界：个人技能也要在名单里。这里把「能用什么」直接给出来——
            # 只报一句"没权限"，模型只能反复重试或猜；给出可用清单它才能自己改道。
            available = [str(item) for item in (visible_skill_ids or []) if str(item)]
            available_hint = (
                f"该智能体当前允许使用的技能：{'、'.join(available[:6])}"
                + (f" 等 {len(available)} 个" if len(available) > 6 else "")
                if available
                else "该智能体当前没有允许使用的技能"
            )
            reason = (
                f"技能 {skill_id} 是{'个人技能' if is_personal else '公共技能'}，"
                "但不在当前智能体的技能白名单内（该智能体开启了「自定义技能」），因此不可读。"
                f"{available_hint}。个人技能同样受白名单约束；"
                "需要使用请让管理员把该技能加入这个智能体的技能配置，或换到允许使用它的智能体里执行。"
            )
        else:
            reason = f"技能 {skill_id} 当前不可读（可见性过滤后未命中）。"
        return f"错误：{reason}"

    reason = (
        f"技能 {skill_id} 不存在：公共技能库里没有它，当前用户的个人技能目录里也没有。"
    )
    candidates = [str(item) for item in (visible_skill_ids or []) if str(item)]
    suggestions = _closest_skill_ids(skill_id, candidates)
    if suggestions:
        reason += f" 最接近的候选 id：{', '.join(suggestions)}。"
    reason += (
        " 请先用 list_available_skills 核对 id（只能用小写英文、数字、中划线），"
        "确认无误后原样传入重试一次；单次读取失败不代表该技能已被删除或禁用。"
    )
    return f"错误：{reason}"


@tool
async def read_skill_instruction(skill_id: str, path: Optional[str] = None) -> str:
    """
    读取技能指令与技能包内资源。调用前先根据 `[Available Skills Catalog]` 或
    `[Active Skills Loaded]` 判断技能是否适用；目录里没看到时可用 list_available_skills
    （keyword=...）确认。
    不传 path：读取该技能 SKILL.md 全文，并附上技能包内其他资源文件清单（references/、scripts/ 等）。
    传 path：读取技能包内的单个资源文件，如 path="references/calc-rules.md"、"scripts/run.py"。
    仅允许读取当前会话可见技能：智能体开启「自定义技能」时，**公共技能与个人技能都必须
    出现在白名单里**（个人技能不再有豁免）；被权限侧禁用（forbidden_skills）的公共技能
    一律拒绝；path 不可越出该技能目录。

    Args:
        skill_id: 技能唯一 ID，仅允许英文、数字、中划线及下划线。
        path: 可选。技能包内的相对路径（相对技能根目录）。不传则读 SKILL.md 并列出资源清单。
    """
    try:
        from app.core.context import get_current_agent_context
        from app.utils.context import current_user_info
        from app.services.ai.skill_resolver import list_skill_metas
        from app.services.ai.skills.policy import (
            get_forbidden_skill_ids,
            get_forbidden_skill_ids_with_resolution,
        )

        safe_skill_id = _validate_skill_id(skill_id)
        user_info = current_user_info.get()
        ctx = get_current_agent_context()
        skills_custom = bool(getattr(ctx, "skills_custom", False)) if ctx else False
        allowed = list(getattr(ctx, "skills", None) or []) if ctx else []
        meta_kwargs = dict(
            user_info=user_info,
            skills_custom=skills_custom,
            allowed_skill_ids=allowed if skills_custom else None,
        )
        # 个人技能本来就不受全局 forbidden_skills 影响；先不带禁用集合找候选，
        # 只有全局技能才需要这次可能失败的权限查询。否则权限服务抖动会让用户
        # 连自己的个人技能都读不了。
        probe_metas = list_skill_metas(**meta_kwargs, excluded_skill_ids=None)
        probe = next(
            (
                m
                for m in probe_metas
                if m.get("id") == safe_skill_id and is_skill_enabled(m)
            ),
            None,
        )
        forbidden_skill_ids: set[str] = set()
        forbidden_resolved = True
        if probe is None or str(probe.get("scope") or "global") != "personal":
            forbidden_skill_ids, forbidden_resolved = (
                await get_forbidden_skill_ids_with_resolution()
            )
            # 无身份的受控内部调用沿用旧语义；有明确用户时查询失败必须 fail-closed。
            if not forbidden_resolved and user_info:
                return "错误：暂时无法确认当前账号的技能访问权限，请稍后重试。"
            metas = (
                list_skill_metas(**meta_kwargs, excluded_skill_ids=forbidden_skill_ids)
                if forbidden_skill_ids
                else probe_metas
            )
        else:
            metas = probe_metas
        matched = next(
            (
                m
                for m in metas
                if m.get("id") == safe_skill_id and is_skill_enabled(m)
            ),
            None,
        )
        if not matched:
            visible_ids = [
                str(m.get("id") or "")
                for m in metas
                if is_skill_enabled(m) and m.get("id")
            ]
            return _describe_skill_lookup_failure(
                safe_skill_id,
                user_info=user_info,
                skills_custom=skills_custom,
                forbidden_skill_ids=forbidden_skill_ids,
                visible_skill_ids=visible_ids,
            )

        skill_md_path = matched.get("skill_md_path")
        if not skill_md_path or not os.path.exists(skill_md_path):
            return f"错误：技能 {safe_skill_id} 缺少 SKILL.md。"
        if os.path.islink(skill_md_path):
            return "错误：技能 SKILL.md 不允许为符号链接。"

        # 路径安全：只允许所属 scope 的根，且 personal 父目录不能是软链。
        abs_md = os.path.realpath(skill_md_path)
        skill_dir = os.path.dirname(abs_md)
        # 检查软链必须用未展开的路径：部署根的祖先目录本身可能是软链（/var →
        # /private/var、/app/data → /mnt/nas），和 realpath 后的 skill_dir 做
        # commonpath 会把合法个人技能全部误判为越界，也漏掉同根内的软链段。
        raw_skill_dir = os.path.dirname(os.path.abspath(skill_md_path))
        scope = matched.get("scope") or "global"
        if scope == "personal":
            from app.services.ai.skill_resolver import (
                get_user_personal_skills_dir,
                is_personal_skill_dir_allowed,
            )

            personal_root = get_user_personal_skills_dir(user_info)
            if not personal_root or not is_personal_skill_dir_allowed(
                personal_root, raw_skill_dir
            ):
                return "错误：个人技能目录边界校验失败。"
        allowed_roots = [
            os.path.realpath(root)
            for root in _skill_allowed_roots(user_info, scope=scope)
        ]
        if not _path_within_roots(abs_md, allowed_roots):
            return "错误：技能路径越界。"

        # 按需读技能包内资源：模型不必自己探索 .seed 布局，也不会绕开技能白名单
        if path is not None and str(path).strip():
            return _read_skill_resource_file(
                skill_id=safe_skill_id,
                skill_dir=skill_dir,
                rel_path=str(path),
                scope=scope,
                allowed_roots=allowed_roots,
            )

        with open(abs_md, "r", encoding="utf-8", errors="ignore") as f:
            raw_content = f.read(SKILL_RESOURCE_MAX_BYTES + 1)
        read_truncated = len(raw_content) > SKILL_RESOURCE_MAX_BYTES
        raw_content = raw_content[:SKILL_RESOURCE_MAX_BYTES]
        content, omitted = _clip_skill_text(raw_content)

        header = (
            f"[技能读取成功: {safe_skill_id}/SKILL.md · scope={scope} · "
            f"共 {len(raw_content)} 字符]"
        )
        if omitted:
            header += (
                f"\n[已截断：仅显示开头与结尾，省略 {omitted} 字符；"
                "需要完整内容请改用 path 读取技能内的 references/ 分片]"
            )
        if read_truncated:
            header += (
                f"\n[文件超过 {SKILL_RESOURCE_MAX_BYTES} 字符，仅读取前 "
                f"{SKILL_RESOURCE_MAX_BYTES} 字符]"
            )
        resource_tree = _format_skill_resource_tree(skill_dir)
        if resource_tree:
            header += (
                "\n[技能自带资源（路径相对技能目录，可按需读取："
                f'read_skill_instruction(skill_id="{safe_skill_id}", path="<相对路径>")）]\n'
                f"{resource_tree}"
            )
        # 动态通过 read_skill_instruction 加载 SKILL.md 时补记技能激活统计（读取附带 path 不重复计数；
        # 若存在当前 AgentContext，同一轮内重复读取同一技能 SKILL.md 也只记 1 次，避免虚高）。
        # 用户可见的技能提示与追问缓存不依赖统计服务：每一步单独兜底，统计 Redis 抖动
        # 不能把「已启用技能」日志 / 最近技能缓存一起吞掉。
        try:
            recorded_set = None
            enabled_logged_ids = None
            if ctx is not None:
                recorded_set = getattr(ctx, "_recorded_skill_activations", None)
                if not isinstance(recorded_set, set):
                    recorded_set = set()
                    try:
                        setattr(ctx, "_recorded_skill_activations", recorded_set)
                    except Exception:
                        recorded_set = None
                # UI 状态单独去重：摘要态技能虽然已记过统计，但读全文后仍要把前端
                # 的「候选技能」升级成「已启用技能」，不能被统计去重一起挡住。
                enabled_logged_ids = getattr(ctx, "_skill_enabled_logged_ids", None)
                if not isinstance(enabled_logged_ids, set):
                    enabled_logged_ids = set()
                    try:
                        setattr(ctx, "_skill_enabled_logged_ids", enabled_logged_ids)
                    except Exception:
                        enabled_logged_ids = None
            if recorded_set is None or safe_skill_id not in recorded_set:
                # 目录常驻后，这条读取路径就是「模型选中技能」的主入口：读成功后把
                # 它记进会话级最近技能缓存，下一轮「按刚才流程再跑」才接得上追问延续。
                # 委派子智能体的 conversation_id 是 child_session_id，主会话下一轮读的是
                # parent_conversation_id，所以两层都记（没有父会话时只记当前会话）。
                try:
                    from app.services.ai.skills.injector import (
                        get_recent_session_skills,
                        remember_recent_session_skills,
                    )

                    conversation_ids = []
                    if ctx is not None:
                        current_cid = getattr(ctx, "conversation_id", None)
                        if current_cid:
                            conversation_ids.append(current_cid)
                        parent_cid = getattr(ctx, "parent_conversation_id", None)
                        if parent_cid and parent_cid not in conversation_ids:
                            conversation_ids.append(parent_cid)
                    for conversation_id in conversation_ids:
                        recent_ids = list(
                            get_recent_session_skills(user_info, conversation_id)
                        )
                        # 同一轮可能连续读 A、B 两个技能：当前读的放最前，保留之前读过的，
                        # 下一轮追问才能拿到最近两项；replace 会把 A 吃掉。
                        merged_ids = [
                            safe_skill_id,
                            *[rid for rid in recent_ids if rid != safe_skill_id],
                        ][:5]
                        remember_recent_session_skills(
                            user_info, conversation_id, merged_ids
                        )
                except Exception as remember_err:  # noqa: BLE001
                    logger.debug("[Skills] Remembering dynamic skill read failed: %s", remember_err)
            if enabled_logged_ids is None or safe_skill_id not in enabled_logged_ids:
                # 目录选中→read 是新的主路径：旧的词法扫描走 skills_log_callback 发
                # 「已启用技能」日志，这里也要补一条，前端 skillFlowBadges 才显示技能提示。
                try:
                    from app.services.ai.skills.injector import SkillInjector

                    skill_log_chunk = SkillInjector.build_skill_log_chunk(
                        safe_skill_id,
                        str(matched.get("name") or safe_skill_id),
                        (
                            "已读取完整技能说明，"
                            f"本轮可直接按该技能执行。scope={scope}"
                        ),
                    )
                    event_queue = getattr(ctx, "event_queue", None) if ctx is not None else None
                    if event_queue is not None:
                        event_queue.put_nowait(skill_log_chunk)
                except Exception as ui_log_err:  # noqa: BLE001 - 提示日志失败不能影响技能读取
                    logger.debug("[Skills] Emitting frontend skill log failed: %s", ui_log_err)
                if enabled_logged_ids is not None:
                    enabled_logged_ids.add(safe_skill_id)
            if (recorded_set is None or safe_skill_id not in recorded_set) and scope != "personal":
                # 统计是旁路：仅统计平台公共技能（避免把私有个人技能 ID 写入全局 Redis 统计键）。
                try:
                    from app.services.ai.skills_stats_service import skills_stats_service

                    await skills_stats_service.record_activations([safe_skill_id])
                except Exception as stats_err:  # noqa: BLE001
                    logger.debug("[SkillsStats] Recording dynamic skill read failed: %s", stats_err)
                if recorded_set is not None:
                    recorded_set.add(safe_skill_id)
        except Exception as record_err:
            logger.debug("[Skills] Post-read bookkeeping failed: %s", record_err)
        return f"{header}\n{content}"
    except ValueError as e:
        return f"错误：非法技能 ID，{str(e)}"
    except Exception as e:
        return f"错误：读取技能失败，原因: {str(e)}"

def _is_shared_file_allowed_sync(
    resolved_path: str,
    user_info: dict[str, Any] | None,
) -> bool:
    """委托公共实现（平台 read_file 与 AgentScope 原生 Read 共用同一份共享归属白名单）。"""
    from app.utils.fs_access import is_shared_file_read_allowed

    return is_shared_file_read_allowed(resolved_path, user_info)


@tool
def read_file(path: str, offset: int = 0, limit: int = 262144, tail: bool = False) -> str:
    """
    读取本地安全沙箱文件。用户要求查看、打开、读取、检查文件内容、查看日志文件、tail 日志或分析已知文件路径时应触发本工具。
    以分页、截断、倒序（Tail）的方式读取，限制单次读取的最大字节数以防止大模型 Token 暴涨，只允许读取 data 目录下的安全沙箱文件。
    
    Args:
        path: 目标文件路径 (如 data/uploads/logs.txt)。
        offset: 分页读取的开始字节偏移量。默认为 0。
        limit: 单次读取的最大字节长度限制，默认 256KB。
        tail: 为 True 时，直接读取文件末尾 limit 长度的内容。
    """
    try:
        from app.utils.fs_access import (
            get_team_root,
            is_runtime_path_allowed,
            is_team_fs_path,
        )
        from app.utils.fs_versions import is_versions_path

        abs_path = validate_safe_path(path)
        real_abs = os.path.realpath(abs_path)
        user_info = _resolve_path_access_user_info()

        if is_versions_path(real_abs):
            return f"错误：安全拦截：禁止直接读取团队空间历史版本目录（{path}）。"

        if is_team_fs_path(real_abs):
            team_root_real = os.path.realpath(get_team_root())
            rel_team = os.path.relpath(real_abs, team_root_real).replace("\\", "/")
            rel_parts = [p for p in rel_team.split("/") if p not in ("", ".")]
            if (
                (rel_parts and rel_parts[0].startswith("."))
                or any(part.startswith(".") for part in rel_parts[1:])
                or any(part.casefold() == ".trash" for part in rel_parts)
            ):
                return f"错误：安全拦截：团队空间隐藏文件或回收站不可读（{path}）。"
            if not is_runtime_path_allowed(real_abs, user_info):
                return f"错误：安全拦截：无权读取该团队空间文件（{path}）。"
        elif not is_runtime_path_allowed(real_abs, user_info):
            if not _is_shared_file_allowed_sync(real_abs, user_info):
                return f"错误：安全拦截：无权读取路径 {path}（仅允许读取本人工作区、授权团队目录、当前会话附件与平台公共目录）。"

        if not os.path.exists(abs_path):
            return f"错误：文件 {path} 不存在。"
        if os.path.isdir(abs_path):
            return f"错误：{path} 是一个目录，请使用 directory_tree_navigator 工具进行查看。"

        file_size = os.path.getsize(abs_path)
        
        with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
            if tail:
                if file_size > limit:
                    f.seek(file_size - limit)
                content = f.read()
                return f"[Tail 读取成功 ({file_size} 字节中的最后 {len(content.encode('utf-8'))} 字节)]\n{content}"
            else:
                f.seek(offset)
                content = f.read(limit)
                is_eof = (offset + len(content.encode('utf-8')) >= file_size)
                return f"[分页读取成功 (文件总长 {file_size} 字节，本次读取偏移量 {offset}，读取 {len(content.encode('utf-8'))} 字节，EOF={is_eof})]\n{content}"
    except Exception as e:
        return f"读取文件失败: {str(e)}"


async def _ensure_team_acl_snapshot(
    user_info: dict[str, Any] | None,
    *,
    fail_closed: bool = False,
) -> None:
    """做团队判定前确保 `user_info` 里有授权快照（Redis 优先，未命中才回源）。

    `read_image` 是**异步**自调工具，可以直接补一次快照；写路径传入 `fail_closed=True`
    时，刷新异常必须向上抛出阻断写入，避免 Redis/DB 抖动期间沿用过期快照放行已撤权写入。
    """
    if not isinstance(user_info, dict):
        return
    try:
        # 走「版本号 + 本地短 TTL」的刷新，而不是「有快照就直接跳过」：
        # 长会话里撤权后旧快照能活到会话结束，等于 read_image 一直看得见已撤权的团队图片
        # （review H12）。版本没变时这里只有一次 Redis GET，不会每张图都回源 DB。
        from app.services.fs_share_access import refresh_acl_snapshot_if_stale

        await refresh_acl_snapshot_if_stale(user_info)
    except Exception as exc:
        logger.debug("[acl] priming fs acl snapshot failed", exc_info=True)
        if fail_closed:
            raise ValueError("团队空间权限状态暂时无法核验，已中止写入（请稍后重试）。") from exc


async def _is_shared_image_allowed_for_user(
    resolved_path: str,
    user_info: dict[str, Any] | None,
) -> bool:
    """校验非管理员读取全局共享 `data/uploads` / `data/generated_files` 中图片的归属权。

    普通用户只能读取：当前会话附件白名单命中的图片、本人头像目录图片，或归属于本人的 AI 产物图片。
    """
    from app.utils.fs_access import is_fs_admin
    from app.utils.fs_paths import get_data_base_dir

    if is_fs_admin(user_info):
        return True

    data_base = os.path.realpath(get_data_base_dir())
    uploads_root = os.path.realpath(os.path.join(data_base, "uploads"))
    generated_root = os.path.realpath(os.path.join(data_base, "generated_files"))
    in_uploads = resolved_path == uploads_root or resolved_path.startswith(uploads_root + os.sep)
    in_generated = resolved_path == generated_root or resolved_path.startswith(
        generated_root + os.sep
    )
    if not (in_uploads or in_generated):
        return True
    # 无用户身份上下文禁止读取全局共享 uploads / generated_files（Review H4 fail-closed）
    if user_info is None:
        return False

    raw_uid = user_info.get("user_id")
    if raw_uid in (None, ""):
        raw_uid = user_info.get("id")
    uid_str = str(raw_uid or "").strip()

    # 1. 当前会话已授权附件白名单（含 `/app/data/uploads/<name>` 逻辑路径映射）
    try:
        from app.core.context import get_current_agent_context

        ctx = get_current_agent_context()
        if ctx is not None:
            for item in list(getattr(ctx, "authorized_attachment_paths", None) or []) + list(
                getattr(ctx, "current_turn_attachment_paths", None) or []
            ):
                candidate = str(item or "").strip()
                if not candidate:
                    continue
                if os.path.realpath(candidate) == resolved_path:
                    return True
                for prefix in ("/app/data/uploads/", "/static/uploads/"):
                    if not candidate.startswith(prefix):
                        continue
                    rel = candidate[len(prefix):].replace("\\", "/").strip("/")
                    parts = [part for part in rel.split("/") if part not in ("", ".")]
                    if not parts or any(part == ".." for part in parts):
                        continue
                    # 优先匹配完整多级相对子路径（如 avatars/<uid>/x.png），仅对单段路径兼容扁平 basename
                    mapped = os.path.realpath(os.path.join(uploads_root, *parts))
                    if (
                        mapped == uploads_root or mapped.startswith(uploads_root + os.sep)
                    ) and mapped == resolved_path:
                        return True
                    if len(parts) == 1:
                        flat = os.path.realpath(os.path.join(uploads_root, parts[0]))
                        if flat == resolved_path:
                            return True
    except Exception:
        pass

    # 2. `data/uploads/avatars/<uid>/...` 本人头像目录
    if in_uploads and uid_str:
        own_avatar_dir = os.path.realpath(os.path.join(uploads_root, "avatars", uid_str))
        if resolved_path == own_avatar_dir or resolved_path.startswith(own_avatar_dir + os.sep):
            return True

    # 3. `data/generated_files/` 归属本人的产物记录（或用户目录前缀）
    if in_generated and uid_str:
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                extract_workspace_identity,
                resolve_workspace_user_key,
            )

            uid_val, uname_val = extract_workspace_identity(user_info=user_info)
            if uid_val is not None:
                user_key = resolve_workspace_user_key(user_id=uid_val, user_name=uname_val)
                own_gen_dir = os.path.realpath(os.path.join(generated_root, user_key))
                if resolved_path == own_gen_dir or resolved_path.startswith(own_gen_dir + os.sep):
                    return True
        except Exception:
            pass
        try:
            owner_int = int(uid_str)
            from sqlalchemy import select
            from app.core.orm import AsyncSessionLocal
            from app.models.artifact import AiArtifact

            async with AsyncSessionLocal() as session:
                matched = (
                    await session.execute(
                        select(AiArtifact.id)
                        .where(
                            AiArtifact.owner_user_id == owner_int,
                            AiArtifact.storage_path == resolved_path,
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if matched is not None:
                    return True
        except Exception:
            logger.debug("[read_image] 查询共享产物归属失败，按拒绝处理", exc_info=True)

    return False


@tool
async def read_image(path: str, question: str = "") -> str:
    """
    读取并解析本地安全沙箱或工作区中的图片文件（PNG/JPEG/WEBP/GIF/BMP 等）。
    当用户或智能体需要查看、检查、识别本地图片、提取图中文字/表格、分析图表曲线、查看代码生成的图片产物或进行视觉问答时，应触发本工具。
    系统将使用配置的默认多模态视觉模型对图片进行深度理解。

    Args:
        path: 图片文件的物理或相对路径 (如 data/uploads/screenshot.png 或 data/agent_workspaces/.../chart.png)。
        question: 可选针对该图片的具体问题或提取指令 (如 '提取图中的表格数据'、'检查折线图是否有异常'；留空时提取完整图文描述)。
    """
    try:
        from app.utils.fs_access import (
            is_forbidden_platform_skill_path,
            is_fs_admin,
            is_other_user_workspace_path,
            is_team_fs_path,
            is_team_path_allowed,
        )
        from app.utils.fs_versions import is_versions_path

        # 必须在 validate_safe_path 之前刷新团队 ACL 快照：否则首次或撤权后的团队图片
        # 会在 validate_safe_path 中基于过期/空快照误判（修复刷新顺序反转）。
        user_info = _resolve_path_access_user_info()
        if user_info is not None and not is_fs_admin(user_info):
            await _ensure_team_acl_snapshot(user_info)
            try:
                from app.services.ai.skills.policy import prime_forbidden_skill_cache
                from app.services.ai.skills.platform_admin import (
                    ensure_platform_skill_admin_primed,
                )

                await prime_forbidden_skill_cache(user_info=user_info)
                await ensure_platform_skill_admin_primed(user_info)
            except Exception:
                logger.debug("[read_image] priming skill access cache failed", exc_info=True)

        abs_path = validate_safe_path(path)
        # ① 软链接逃逸：对 realpath 再校验一次，解引用后仍必须落在安全目录内。
        resolved_path = os.path.realpath(abs_path)
        if resolved_path != os.path.normpath(abs_path):
            validate_safe_path(resolved_path)

        # ② 禁读面：历史副本、被禁用的公共技能、团队回收站（大小写不敏感）。
        if is_versions_path(resolved_path):
            return f"错误：历史副本目录（.versions）不通过 read_image 读取（{path}）。"
        if is_forbidden_platform_skill_path(resolved_path, user_info):
            return f"错误：无权访问图片路径 {path}（该技能已被平台禁用）。"
        if is_team_fs_path(resolved_path) and any(
            part.casefold() == ".trash" for part in resolved_path.replace("\\", "/").split("/")
        ):
            return f"错误：无权访问图片路径 {path}（团队回收站不可读）。"

        # ③ 团队空间：按刷新后的 fs_acl 快照严格收口（按内容读口径，非管理员必须具备具体读权限）。
        if is_team_fs_path(resolved_path):
            from app.utils.fs_access import team_path_permission

            if not is_fs_admin(user_info) and team_path_permission(resolved_path, user_info) is None:
                logger.warning("read_image 团队空间未授权读取被拒绝: path=%s", path)
                return f"错误：无权访问图片路径 {path}（该团队空间未授权给当前用户）。"
        # ④ 跨用户工作区与全局共享目录（data/uploads、data/generated_files）归属校验。
        if (
            user_info
            and not is_fs_admin(user_info)
            and is_other_user_workspace_path(resolved_path, user_info)
        ):
            logger.warning("read_image 跨用户工作区读取被拒绝: path=%s", path)
            return f"错误：无权访问图片路径 {path}（仅限本人工作区与平台公共目录）。"
        if not await _is_shared_image_allowed_for_user(resolved_path, user_info):
            logger.warning("read_image 全局共享目录未授权读取被拒绝: path=%s", path)
            return f"错误：无权访问图片路径 {path}（仅允许读取本人会话附件或自有产物图片）。"
        if not os.path.exists(abs_path):
            return f"错误：图片文件 {path} 不存在。"
        if os.path.isdir(abs_path):
            return f"错误：{path} 是一个目录，不是图片文件。"

        ext = os.path.splitext(abs_path)[1].lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
            return f"错误：文件 {path} 不是支持的图片格式（仅支持 .png, .jpg, .jpeg, .webp, .gif, .bmp）。"

        file_size = os.path.getsize(abs_path)
        if file_size > 20 * 1024 * 1024:
            return f"错误：图片文件过大（{file_size / (1024 * 1024):.1f}MB），最大支持 20MB。"

        from app.services.ai.multimodal_support import resolve_default_multimodal_model_name

        vision_model = await resolve_default_multimodal_model_name()
        if not vision_model:
            return "错误：系统未配置或未启用默认多模态模型（multimodal_model_name），无法执行图片解析。"

        import base64

        with open(abs_path, "rb") as f:
            raw_bytes = f.read()
        mime_subtype = ext.lstrip(".")
        if mime_subtype == "jpg":
            mime_subtype = "jpeg"
        data_url = f"data:image/{mime_subtype};base64,{base64.b64encode(raw_bytes).decode('utf-8')}"

        prompt_text = (
            f"请针对以下图片回答问题或提供详细分析。\n用户指令/问题：{question.strip()}"
            if question and question.strip()
            else "请详细描述此图片的内容，并提取其中的关键文字、图表数据及核心信息。"
        )

        from app.services.ai.config import AgentConfigProvider
        from app.services.ai.runtime.agentscope.compat import HumanMessage

        configured_temperature = _current_tool_temperature()
        human = HumanMessage(
            content=[
                {"type": "text", "text": prompt_text},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]
        )

        llm = await AgentConfigProvider.get_configured_llm(
            streaming=False,
            model_override=vision_model,
            # 工具级温度覆盖：智能体「工具高级配置」里给 read_image 调过温度才生效，
            # 没配时保持历史上的 0.0（最精确）。纯函数工具不会走到这里。
            temp_override=(
                0.0 if configured_temperature is None else configured_temperature
            ),
        )
        response = await llm.ainvoke([human])

        res_content = getattr(response, "content", None)
        if isinstance(res_content, list):
            parts = [str(item.get("text") if isinstance(item, dict) else item) for item in res_content]
            text = "".join(parts).strip()
        else:
            text = str(res_content or response or "").strip()

        if not text:
            return f"提示：多模态模型 {vision_model} 未能识别出图片有效内容。"

        return f"[图片解析成功 ({os.path.basename(path)} · 模型: {vision_model})]\n{text}"
    except Exception as e:
        logger.warning("read_image execution failed for %s: %s", path, e, exc_info=True)
        return f"解析图片失败: {str(e)}"


def _write_team_text_atomic_sync(path: str, content: str) -> str:
    """legacy ``write_file`` 的团队分支：共享校验 + 写锁 + 备份 + 原子替换。

    主运行链已经把 ``write_file`` 映射为 AgentScope 原生 Write，但该 legacy 工具
    仍可能被旧执行器调用；这里统一到团队写入的安全口径，避免留下「有备份但无锁、
    有旧扩展名校验、非原子截断写」的旁路。
    """
    from app.utils.fs_versions import (
        VersionSourceChangedError,
        VersionsPathError,
        backup_team_file_before_overwrite,
        prune_team_file_versions,
    )
    from app.utils.team_write_guard import (
        TeamWriteLockError,
        assert_team_write_target_allowed,
        fsync_directory,
        team_file_write_lock,
    )

    try:
        assert_team_write_target_allowed(path)
    except PermissionError as exc:
        raise ValueError(f"安全拦截：{exc}") from exc

    data = content.encode("utf-8")

    def _snapshot_matches(current: os.stat_result, expected: os.stat_result) -> bool:
        return (
            stat.S_ISREG(current.st_mode)
            and current.st_dev == expected.st_dev
            and current.st_ino == expected.st_ino
            and current.st_size == expected.st_size
            and current.st_mtime_ns == expected.st_mtime_ns
        )

    def _target_unchanged(expected: os.stat_result | None) -> bool:
        if expected is None:
            return not os.path.lexists(path)
        try:
            current = os.lstat(path)
        except OSError:
            return False
        return _snapshot_matches(current, expected)

    try:
        with team_file_write_lock(path):
            try:
                target_stat = os.lstat(path)
            except FileNotFoundError:
                target_stat = None
            except OSError as exc:
                raise ValueError(
                    f"写入团队空间失败：无法检查目标文件状态（{exc}）"
                ) from exc
            if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
                raise ValueError("安全拦截：目标团队文件已不是普通文件或为符号链接")

            backup_path: str | None = None
            if target_stat is not None:
                try:
                    backup_path = backup_team_file_before_overwrite(
                        path,
                        prune=False,
                        expected_stat=target_stat,
                    )
                except VersionSourceChangedError as exc:
                    raise ValueError(
                        f"写入团队空间失败：目标文件在写入前发生变化（{exc}）"
                    ) from exc
                except VersionsPathError as exc:
                    raise ValueError(str(exc)) from exc
                except OSError as exc:
                    raise ValueError(
                        f"写入团队空间失败：无法保留覆盖前的历史副本（{exc}），已放弃本次写入"
                    ) from exc
                if not backup_path:
                    raise ValueError(
                        "写入团队空间失败：无法保留覆盖前的历史副本，已放弃本次写入"
                    )

            parent = os.path.dirname(path) or "."
            os.makedirs(parent, exist_ok=True)
            tmp_name = ""
            replaced = False
            try:
                fd, tmp_name = tempfile.mkstemp(
                    dir=parent, prefix=".write-", suffix=".tmp"
                )
                try:
                    handle = os.fdopen(fd, "wb")
                except BaseException:
                    os.close(fd)
                    raise
                with handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                mode = (
                    stat.S_IMODE(target_stat.st_mode) & 0o0777
                    if target_stat is not None
                    else 0o660
                )
                try:
                    os.chmod(tmp_name, mode)
                except OSError:
                    pass
                if target_stat is not None:
                    try:
                        current = os.lstat(path)
                    except OSError as exc:
                        raise ValueError(
                            f"写入团队空间失败：目标在写入前已不可访问（{exc}）"
                        ) from exc
                    if not _snapshot_matches(current, target_stat):
                        raise ValueError(
                            "写入团队空间失败：目标在写入前已被其他操作修改"
                        )
                elif os.path.lexists(path):
                    raise ValueError(
                        "写入团队空间失败：目标在写入前已被其他操作创建"
                    )
                os.replace(tmp_name, path)
                replaced = True
                tmp_name = ""
                fsync_directory(parent)
                if backup_path:
                    try:
                        prune_team_file_versions(
                            path,
                            protect={os.path.basename(backup_path)},
                        )
                    except Exception:  # noqa: BLE001 - 清理失败不影响已成功的写入
                        logger.warning(
                            "[write_file] 写入成功但清理团队文件旧历史失败: %s",
                            path,
                            exc_info=True,
                        )
            finally:
                if tmp_name:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                if backup_path and not replaced and _target_unchanged(target_stat):
                    try:
                        os.unlink(backup_path)
                    except OSError:
                        logger.warning(
                            "[write_file] 清理失败写入的新建历史副本失败: %s",
                            backup_path,
                            exc_info=True,
                        )
            return (
                f"（已保留覆盖前的历史副本：{os.path.basename(backup_path)}）"
                if backup_path
                else ""
            )
    except TeamWriteLockError as exc:
        raise ValueError(
            f"写入团队空间失败：团队空间写锁不可用（{exc}），已放弃本次写入"
        ) from exc


@tool
async def write_file(
    path: str,
    content: str,
    save_artifact: bool = False,
    artifact_type: str = "document",
) -> str:
    """
    写入或覆盖本地安全沙箱文件。用户要求保存内容、生成文件、修改文件、写入配置或把结果落盘到 data/skills 等安全目录时应触发本工具。
    只允许写入安全沙箱 data 目录或已配置的 skills 目录，若父级目录不存在将自动创建。

    当且仅当用户要求把该文件作为可交付产物保存（如"把这段内容保存成文档给我/输出一份文档"）时，
    应传 save_artifact=True；此时若目标位于用户工作区内，将自动登记到 AI 产物产出并返回可下载链接，
    便于前端检索与下载。默认写入代码、技能、配置、缓存等过程文件时保持 save_artifact=False，不污染产出表。

    Args:
        path: 物理写入目标路径 (如 data/skills/my_skill.py 或 data/agent_workspaces/{user_key}/docs/xxx.md)。
        content: 写入文件的完整文本内容。
        save_artifact: 是否把该文件登记为 AI 产物（需位于用户工作区内才可登记）。默认 False。
        artifact_type: 产物类型，仅当 save_artifact=True 时生效（如 document/txt/markdown），默认 "document"。
    """
    try:
        if _is_logical_public_docs_path(path):
            raise ValueError(
                f"安全拦截：{_LOGICAL_PUBLIC_DOCS_ROOT} 为只读公共文档目录，禁止写入（{path}）"
            )

        from app.utils.fs_access import (
            is_fs_admin,
            is_public_fs_path,
            is_runtime_path_writable,
            is_team_fs_path,
        )

        user_info = _resolve_path_access_user_info()
        acl_refresh_error: Exception | None = None
        if user_info is not None and not is_fs_admin(user_info):
            try:
                await _ensure_team_acl_snapshot(user_info, fail_closed=True)
            except Exception as exc:
                acl_refresh_error = exc

        abs_path = validate_safe_path(path)

        backup_note = ""
        team_written = False
        if is_team_fs_path(abs_path):
            if acl_refresh_error is not None:
                raise acl_refresh_error
            if not is_runtime_path_writable(abs_path, user_info):
                raise ValueError(
                    f"安全拦截：你在团队空间里对 {path} 没有可编辑权限（只有只读，或未授权该目录）"
                )
            from app.core.upload_limits import workspace_upload_max_bytes

            max_bytes = workspace_upload_max_bytes()
            if len(content.encode("utf-8")) > max_bytes:
                raise ValueError("安全拦截：写入内容超出单文件体积上限。")
            backup_note = await asyncio.to_thread(
                _write_team_text_atomic_sync, abs_path, content
            )
            team_written = True
        elif user_info is not None and not is_fs_admin(user_info):
            # 普通用户统一走 `is_runtime_path_writable`：拦截写入公共目录（data/docs、
            # data/skills、data/branding、data/uploads）以及他人工作区。
            if not is_runtime_path_writable(abs_path, user_info):
                raise ValueError(
                    f"安全拦截：无权写入路径 {path}（仅允许写入本人工作区或有编辑权限的团队目录）"
                )
        elif user_info is None:
            # 无用户身份上下文禁止写入平台数据目录（data/uploads、data/generated_files、data 根及公共目录；Review H4）
            raise ValueError(
                f"安全拦截：缺少用户身份上下文，禁止写入路径（{path}）"
            )

        if not team_written:
            # 自动创建父级目录
            dir_name = os.path.dirname(abs_path)
            if dir_name:
                os.makedirs(dir_name, exist_ok=True)

            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)

        size = len(content.encode("utf-8"))
        base_msg = f"物理写入成功！路径：{path}，写入大小：{size} 字节。{backup_note}"

        if not save_artifact:
            return base_msg

        # 需登记到 AI 产物产出：要求文件位于用户工作区内，且能拿到归属用户上下文。
        try:
            from app.core.context import get_current_agent_context
            from app.services.ai.tools.generated_file_service import register_artifact
            from pathlib import Path as _Path

            ctx = get_current_agent_context()
            owner_user_id = ctx.user_id if ctx else None
            source = _Path(abs_path).resolve()
            if owner_user_id is None:
                return base_msg + "（提示：当前会话无归属用户上下文，未能登记到 AI 产物，请直接使用文件路径访问。）"
            # register_artifact 内部会校验是否位于工作区内；不在工作区内会抛错。
            artifact = await register_artifact(
                source_path=source,
                filename=os.path.basename(abs_path),
                owner_user_id=owner_user_id,
                artifact_type=artifact_type or "document",
                conversation_id=ctx.conversation_id if ctx else None,
                trace_id=ctx.trace_id if ctx else None,
            )
            payload = artifact.to_tool_payload()
            return (
                base_msg
                + f"\n【已登记到 AI 产物】文件名:{payload['filename']}，"
                f"大小:{payload['size']} 字节，下载链接:{payload['download_url']}"
            )
        except ValueError as e:
            return base_msg + f"\n（提示：未能登记到 AI 产物，原因：{e}。文件已落盘，可直接访问路径。）"
        except Exception as e:
            return base_msg + f"\n（提示：产物登记失败，原因：{e}。文件已落盘，可直接访问路径。）"
    except Exception as e:
        return f"写入文件失败: {str(e)}"


@tool
def search_text(
    pattern: str,
    path: str = "data",
    file_glob: str = None,
    case_sensitive: bool = False,
    context_lines: int = 2,
    max_results: int = 100,
) -> str:
    """
    在安全目录内搜索文本，等价于安全、受控的 grep/ripgrep。
    用户要求搜索、查找、grep、定位文本、查日志关键字、查代码引用、查配置项、找报错堆栈、找包含某字符串的文件时，应优先触发本工具。
    只允许搜索 data 目录或已配置的 skills 目录，返回结果会按数量和上下文行数截断以避免上下文过大。

    Args:
        pattern: 要搜索的文本或正则表达式。
        path: 搜索起点路径，必须在安全目录内，默认 data。
        file_glob: 可选文件名通配符过滤，如 *.log、*.txt、*.md。
        case_sensitive: 是否大小写敏感，默认 False。
        context_lines: 每条命中前后返回的上下文行数，默认 2。
        max_results: 最多返回的命中数量，默认 100。
    """
    try:
        if not pattern:
            return "错误：pattern 不能为空。"

        abs_path = validate_safe_path(path)
        if not os.path.exists(abs_path):
            return f"错误：路径 {path} 不存在。"

        from app.utils.fs_access import (
            get_allowed_fs_roots,
            get_team_root,
            is_forbidden_platform_skill_path,
            is_runtime_path_allowed,
            is_team_fs_path,
            is_team_path_allowed,
        )
        from app.utils.fs_versions import is_versions_path

        user_info = _resolve_path_access_user_info()
        allowed_roots = [os.path.realpath(r) for r in get_allowed_fs_roots(user_info)]
        team_root_real = os.path.realpath(get_team_root())

        def _is_ancestor_of_allowed_root(real_dir: str) -> bool:
            return any(
                root.startswith(real_dir + os.sep)
                for root in allowed_roots
            )

        def _search_allowed(candidate: str, *, is_dir: bool = False) -> bool:
            """目录与文件统一走运行期读口径（团队目录剪枝用 is_team_path_allowed）。"""
            real_candidate = os.path.realpath(candidate)
            if is_versions_path(real_candidate):
                return False
            if is_team_fs_path(real_candidate):
                rel_team = os.path.relpath(real_candidate, team_root_real).replace("\\", "/")
                rel_parts = [p for p in rel_team.split("/") if p not in ("", ".")]
                # 团队空间内任一段（跳过第一段 slug）或根下点目录（如 .deleted）以 "." 开头一律拦截（Review M2）
                if rel_parts and rel_parts[0].startswith("."):
                    return False
                if any(part.startswith(".") for part in rel_parts[1:]):
                    return False
                if any(part.casefold() == ".trash" for part in rel_parts):
                    return False
                if is_dir:
                    return is_team_path_allowed(real_candidate, user_info)
                return is_runtime_path_allowed(real_candidate, user_info)
            if user_info is None:
                # 无用户上下文统一 fail-closed：仅放行公共可读目录（拦截 data/uploads、data/generated_files 及私有/团队目录；Review H4）
                if is_forbidden_platform_skill_path(real_candidate, None):
                    return False
                if is_runtime_path_allowed(real_candidate, None):
                    return True
                if is_dir and _is_ancestor_of_allowed_root(real_candidate):
                    return True
                return False
            if is_runtime_path_allowed(real_candidate, user_info):
                return True
            if is_dir and _is_ancestor_of_allowed_root(real_candidate):
                return True
            return False

        if os.path.isdir(abs_path):
            if is_team_fs_path(abs_path) and not _search_allowed(abs_path, is_dir=True):
                return f"错误：无权搜索该团队空间路径 {path}。"
        else:
            if not _search_allowed(abs_path, is_dir=False):
                return f"错误：无权搜索路径 {path}。"

        context_lines = max(0, min(int(context_lines), 20))
        max_results = max(1, min(int(max_results), 500))

        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            regex = re.compile(pattern, flags)
        except re.error:
            regex = re.compile(re.escape(pattern), flags)

        candidate_files = []
        if os.path.isfile(abs_path):
            candidate_files = [abs_path]
        else:
            for root, dirs, files in os.walk(abs_path):
                dirs[:] = [
                    d for d in dirs if _search_allowed(os.path.join(root, d), is_dir=True)
                ]
                for filename in files:
                    if file_glob and not fnmatch.fnmatch(filename, file_glob):
                        continue
                    file_path = os.path.join(root, filename)
                    if not _search_allowed(file_path, is_dir=False):
                        continue
                    candidate_files.append(file_path)

        matches = []
        scanned_files = 0
        for file_path in sorted(candidate_files):
            if len(matches) >= max_results:
                break
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                scanned_files += 1
            except (OSError, UnicodeError):
                continue

            for idx, line in enumerate(lines):
                if not regex.search(line):
                    continue
                start = max(0, idx - context_lines)
                end = min(len(lines), idx + context_lines + 1)
                rel_path = os.path.relpath(file_path, os.getcwd())
                snippet = []
                for line_idx in range(start, end):
                    marker = ">" if line_idx == idx else " "
                    snippet.append(f"{marker} {line_idx + 1}: {lines[line_idx].rstrip()}")
                matches.append(f"{rel_path}:{idx + 1}\n" + "\n".join(snippet))
                if len(matches) >= max_results:
                    break

        if not matches:
            return f"未找到匹配内容。扫描文件数: {scanned_files}。"

        truncated = "，结果已截断" if len(matches) >= max_results else ""
        return (
            f"搜索完成。扫描文件数: {scanned_files}，命中数: {len(matches)}{truncated}。\n\n"
            + "\n\n".join(matches)
        )
    except Exception as e:
        return f"搜索文本失败: {str(e)}"


#: exec_command 的配置读取缓存（秒）：一轮对话里命令可能被调几十次，不必每次都读配置。
_EXEC_COMMAND_TIMEOUT_CACHE_TTL_SECONDS = 60.0
#: 配置读取失败时的回退值：保守沿用旧的 30 秒，不因配置抖动而放宽。
_EXEC_COMMAND_TIMEOUT_FALLBACK_SECONDS = 30.0
#: 比外层包装的 deadline 提前的余量（秒），让更具体的「命令执行超时」先返回。
_EXEC_COMMAND_TIMEOUT_MARGIN_SECONDS = 0.5

_exec_command_timeout_cache: "tuple[float, float] | None" = None


async def _resolve_exec_command_timeout() -> float:
    """命令执行的超时（秒），跟随平台「工具调用超时」配置。

    外层 ``RuntimeToolSpec.invoke`` 用同一个配置做 ``asyncio.wait_for`` 的 deadline，
    两层几乎同时开始计时；数值相同时外层会先到，模型只能看到泛化的「工具调用超时」。
    因此内层预留 :data:`_EXEC_COMMAND_TIMEOUT_MARGIN_SECONDS`，让
    「命令执行超时（上限 N 秒）」这条更具体的错误先返回，进程也就由内层 killpg 收掉。

    读配置失败时回退 30 秒：老行为是硬编码 30 秒，这里不因为一次读不到配置就放宽上限。
    """
    global _exec_command_timeout_cache

    now = time.monotonic()
    cached = _exec_command_timeout_cache
    if cached is not None and cached[0] > now:
        return cached[1]

    try:
        from app.services.ai.runtime.agentscope.tool_timeout import (
            load_agent_max_toolcall_timeout,
        )

        configured = float(await load_agent_max_toolcall_timeout())
    except Exception as exc:  # noqa: BLE001 - 读不到配置不能把命令执行整体禁用
        logger.warning(
            "[exec_command] 读取工具超时配置失败，回退 %.0f 秒：%s",
            _EXEC_COMMAND_TIMEOUT_FALLBACK_SECONDS,
            exc,
        )
        timeout = _EXEC_COMMAND_TIMEOUT_FALLBACK_SECONDS
    else:
        timeout = max(1.0, configured - _EXEC_COMMAND_TIMEOUT_MARGIN_SECONDS)

    _exec_command_timeout_cache = (
        now + _EXEC_COMMAND_TIMEOUT_CACHE_TTL_SECONDS,
        timeout,
    )
    return timeout


@tool
async def exec_command(command: str) -> str:
    """
    执行 shell 命令以获取真实系统状态或完成明确的系统操作。
    用户询问系统负载、CPU、内存、磁盘、进程、端口、网络连通性、服务状态、日志 tail、当前目录文件或要求执行命令时，应优先触发本工具后再回答。
    亦可用于执行通用的命令行程序（如 `git` 进行版本控制及拉取代码、`curl` 访问网络、`python/node` 运行脚本等）。
    安装 Python 依赖：沙箱内不要用裸 `pip`，请用 `uv pip install --target /workspace/.pylibs <包名>` 并设 `PYTHONPATH=/workspace/.pylibs`（容器可写层是临时的，只有 `/workspace` 会保留；裸 `pip` 装到系统 Python，默认 `python` import 不到）；local 策略下可直接 `pip install <包名>`，包装进后端宿主机环境、**对所有用户全局生效**，装完要告知用户这是平台级变更（避免随手 `--upgrade` 升级平台已有依赖）。
    查看负载建议使用非交互命令，例如 uptime、top -b -n 1、ps aux --sort=-%cpu | head、df -h、free -h、ss -tulnp。
    超时上限跟随平台「工具调用超时」配置（默认 180 秒、可在 1–3600 之间调整），到达上限会强制终止进程；标准输出有长度截断。

    Args:
        command: 要执行的 Shell 命令。
    """
    try:
        deletion_assessment = assess_shell_deletion(command, cwd=os.getcwd())
        if deletion_assessment.action == "deny":
            return f"安全拦截：{deletion_assessment.reason}。该删除命令被禁止执行。"
        if deletion_assessment.action == "ask":
            return f"需要用户确认：{deletion_assessment.reason}。该删除命令未执行。"

        forbidden_reason = _is_forbidden_shell_command(command)
        if forbidden_reason:
            return f"安全拦截：{forbidden_reason}。该命令被禁止执行。"

        timeout_seconds = await _resolve_exec_command_timeout()
        capture = await run_shell_command_capture(
            command, cwd=os.getcwd(), timeout_seconds=timeout_seconds
        )
        if capture.timed_out:
            return (
                f"错误：命令执行超时（上限 {timeout_seconds:g} 秒）。已强制终止命令进程。"
            )

        stdout_str = capture.stdout
        stderr_str = capture.stderr
        truncated = capture.truncated
        if truncated:
            stdout_str += "\n...[部分输出已截断]..."
            
        result = []
        if stdout_str:
            result.append(f"--- [stdout] ---\n{stdout_str}")
        if stderr_str:
            result.append(f"--- [stderr] ---\n{stderr_str}")
            
        if not result:
            return f"命令执行成功，无任何控制台输出。ExitCode={capture.exit_code}"
            
        return "\n".join(result) + (f"\nExitCode={capture.exit_code}" if not truncated else "")
    except Exception as e:
        return f"命令执行异常: {str(e)}"

def _format_process_list() -> str:
    current_pid = os.getpid()
    parent_pids = []
    try:
        p = psutil.Process(current_pid)
        while p.parent():
            parent_pids.append(p.parent().pid)
            p = p.parent()
    except:
        pass

    protected_pids = set([current_pid, 1] + parent_pids)
    processes = []
    try:
        for proc in psutil.process_iter(['pid', 'name', 'username', 'cpu_percent', 'memory_info']):
            try:
                info = proc.info
                pid_val = info['pid']
                is_protected = pid_val in protected_pids
                processes.append({
                    "pid": pid_val,
                    "name": info['name'],
                    "username": info['username'],
                    "cpu": f"{proc.cpu_percent()}%",
                    "memory": f"{round(info['memory_info'].rss / (1024 * 1024), 2)} MB",
                    "status": "核心受保护" if is_protected else "可控"
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except (PermissionError, psutil.AccessDenied) as e:
        current_proc = psutil.Process(current_pid)
        info = current_proc.as_dict(attrs=['pid', 'name', 'username', 'memory_info'])
        processes.append({
            "pid": info['pid'],
            "name": info['name'],
            "username": info.get('username') or "unknown",
            "cpu": "unknown",
            "memory": f"{round(info['memory_info'].rss / (1024 * 1024), 2)} MB",
            "status": f"核心受保护；全量进程受限: {str(e)}"
        })

    lines = [f"{'PID':<8} {'进程名':<25} {'CPU占用':<10} {'物理内存':<12} {'状态':<10}"]
    lines.append("-" * 70)
    for p in sorted(processes, key=lambda x: x['pid']):
        lines.append(f"{p['pid']:<8} {p['name']:<25} {p['cpu']:<10} {p['memory']:<12} {p['status']:<10}")
    return "\n".join(lines)


def _protected_process_ids() -> set[int]:
    current_pid = os.getpid()
    parent_pids = []
    try:
        p = psutil.Process(current_pid)
        while p.parent():
            parent_pids.append(p.parent().pid)
            p = p.parent()
    except:
        pass
    return set([current_pid, 1] + parent_pids)


@tool
def list_process() -> str:
    """
    列出当前系统进程及 CPU、内存占用。用户询问正在运行的进程、进程列表、哪个进程占资源、服务是否在跑时应触发本工具。
    如果用户还要求查看整体系统负载、磁盘、端口或执行 ps/top/grep 等组合命令，应使用 exec_command。
    """
    try:
        return _format_process_list()
    except Exception as e:
        return f"进程列表读取异常: {str(e)}"


@tool
def manage_process(action: str, pid: int = None) -> str:
    """
    管理系统进程。用户要求查看进程列表或终止/杀掉指定 PID 时应触发本工具；只查看列表时优先使用 list_process。
    防止误杀核心 Uvicorn/FastAPI 主进程以及开发守护进程。
    
    Args:
        action: 只能是 "list" (列出进程) 或 "kill" (终止进程)。
        pid: 当 action="kill" 时，必须提供指定的目标 PID。
    """
    try:
        protected_pids = _protected_process_ids()

        action = action.lower()
        if action == "list":
            return _format_process_list()
            
        elif action == "kill":
            if pid is None:
                return "错误：当 action='kill' 时，必须指定目标 pid。"
                
            if pid in protected_pids:
                return f"安全越权拦截：PID {pid} 是系统核心 Web 服务或守护进程，受到强制保护，禁止终止！"
                
            try:
                proc = psutil.Process(pid)
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except psutil.TimeoutExpired:
                    proc.kill()
                return f"成功终止进程 PID {pid} ({proc.name()})。"
            except psutil.NoSuchProcess:
                return f"错误：未查找到 PID {pid} 的进程。"
            except psutil.AccessDenied:
                return f"错误：权限不足，无法终止 PID {pid} 进程。"
        else:
            return "错误：不支持的 action 参数。仅支持 'list' 或 'kill'。"
    except Exception as e:
        return f"进程管理操作异常: {str(e)}"


@tool
def create_skills(
    skill_id: str,
    name: str,
    description: str,
    skill_md_content: str,
    scope: str = "personal",
    overwrite: bool = False,
) -> str:
    """
    根据当前的聊天会话内容与用户意图，按照 Anthropic Skills 生态规范在 skills 目录下物理创建或初始化一个智能体技能（Skill）。
    这会创建一个技能文件夹，并强制写入包含 Frontmatter 触发定义的 SKILL.md 规范守则文件。

    如果该技能 ID **已经存在**，默认什么都不会写入，只返回提示；只有在用户明确同意覆盖后，
    才带 overwrite=true 重新调用。这样避免「以为在新建、实际把已有技能整份替换掉」。

    Args:
        skill_id: 技能唯一英文标识 (如 translate-helper)，仅支持英文、数字、中划线及下划线。
        name: 技能的人类可读名称 (如 多语言智能翻译官)。
        description: 技能的核心应用场景与触发场景说明。
        skill_md_content: 该技能核心 SKILL.md 文件的完整 Markdown 文本。
                          必须符合规范：开头需包含 YAML Frontmatter 描述（以 --- 包裹，内含 name: <名称> 与 description: <描述> 属性），随后为 imperative 操作指令。
        scope: 技能的共享范围：'personal'（个人独享，默认）或 'global'（平台全局，仅管理员可创建）。
        overwrite: 是否允许覆盖同名已存在的技能。默认 false。为 false 且技能已存在时，
                   本工具不会修改磁盘上的任何内容，而是返回 NANZI_SKILL_EXISTS 提示；
                   必须先向用户确认「确实要整份替换现有技能」，再带 overwrite=true 重试。

    本工具只写 SKILL.md。若技能还需要脚本、模板、参考资料、图片等资源文件，
    建好技能后用 write_skill_file 逐个写入（否则 SKILL.md 里引用的 scripts/xxx.py
    在磁盘上并不存在，技能是半残的）。

    如果技能**已经存在于沙箱磁盘上**（例如用户让你用 `npx skills add <包>` 装了第三方技能，
    产物在 `scratch/.agents/skills/<id>/`），不要用本工具逐字重抄——那种场景请改用
    import_skill_from_sandbox：它会把整个目录（含脚本、图片等二进制资源）一次性收录进
    平台个人技能库。
    """
    try:
        # ID 校验与端点/重命名/上传共用同一份实现：格式、128 长度上限、平台保留字。
        # 此前这里绕过保留字与长度校验，模型可以造出叫 stats/export 的「幽灵技能」
        # （目录建成了，但详情路由被更早注册的字面路由遮蔽，用户永远打不开）。
        try:
            skill_id = validate_skill_id(skill_id)
        except SkillRenameError as exc:
            return f"错误：{exc}"

        # 获取当前运行上下文中的用户信息
        from app.utils.context import current_user_info
        user_info = current_user_info.get()

        # 决定写入目录
        resolved_scope = str(scope or "personal").strip().lower()
        if resolved_scope not in ("personal", "global"):
            return "错误：scope 仅支持 personal 或 global"
        existing_personal_dir: str | None = None
        if resolved_scope == "global":
            # 与技能广场入口同一口径：element:skills:admin（admin 角色恒放行）。
            # 此前只看 role 字符串：被单独授予该权限的角色在页面看得见按钮、在这里被拒；
            # 而 `if user_info and not is_admin` 又让**无身份**调用直接落盘。
            from app.services.ai.skills.platform_admin import can_manage_platform_skills

            if not can_manage_platform_skills(user_info):
                return "错误：权限不足，仅持有平台技能管理权限（element:skills:admin）的用户可以创建或修改平台全局技能（global）。已自动拦截。"
            from app.core.config import settings
            skills_dir = settings.SKILLS_DIR
            if not skills_dir:
                return "错误：未配置全局 SKILLS_DIR 目录。"
        else:
            # 默认为个人技能
            if not user_info:
                return "错误：未在当前会话中检测到有效的用户身份，无法创建个人技能。"
            from app.services.ai.skill_resolver import get_user_personal_skills_dir
            from app.services.ai.skill_resolver import resolve_personal_skill_dir

            skills_dir = get_user_personal_skills_dir(user_info)
            if not skills_dir:
                return "错误：无法解析个人技能目录，请确认账号工作区已正确初始化。"
            # 存量技能可能位于历史遗留的 .seed 布局下：就地更新，否则会在平铺位置
            # 再造一份副本（同一技能两份，且公共技能同 ID 时还会覆盖公共的那份）
            existing_personal_dir = resolve_personal_skill_dir(skills_dir, skill_id)

        # 拼接物理路径
        skill_path = existing_personal_dir or os.path.join(skills_dir, skill_id)
        
        # 安全防御拦截
        validate_safe_path(skill_path)

        skill_md_path = os.path.join(skill_path, "SKILL.md")
        # 写入前拒绝软链：open("w") 会跟随 SKILL.md 软链改库外文件，且悬空软链在
        # os.path.exists 看来「不存在」，会被当成新技能直接写穿（overwrite=false 也中招）。
        if os.path.islink(skill_path) or os.path.islink(skill_md_path):
            return "错误：技能目录或 SKILL.md 不允许为符号链接，已拒绝写入。"
        real_skills_root = os.path.realpath(skills_dir)
        real_skill_md_path = os.path.realpath(skill_md_path)
        try:
            if os.path.commonpath([real_skills_root, real_skill_md_path]) != real_skills_root:
                return "错误：技能路径越出技能库边界，已拒绝写入。"
        except ValueError:
            return "错误：技能路径越出技能库边界，已拒绝写入。"
        # 同名技能已存在时默认拒写。此前这里是静默 upsert：makedirs(exist_ok=True) 后直接
        # 整份覆盖，却返回「创建成功」、前端弹「已创建个人技能」横幅——用户以为新增了一个
        # 技能，实际把已有技能（可能已被发布、已被智能体挂载）的正文清空替换了。
        already_exists = os.path.exists(skill_md_path)
        if already_exists and not overwrite:
            return (
                f"技能 {skill_id} 已存在（{skill_md_path}），本次**未做任何修改**。\n"
                "如果用户确实要用新内容整份替换它，请在获得用户明确确认后，"
                "带 overwrite=true 重新调用本工具；如果只是想补充或修改其中部分内容，"
                "请改用技能文件编辑能力，不要整份覆盖。\n"
                + "NANZI_SKILL_EXISTS:"
                + json.dumps(
                    {
                        "skill_id": skill_id,
                        "scope": resolved_scope,
                        "name": name or skill_id,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )

        # overwrite=true 整份替换**已有的平台技能** = 改写共享资产，与 write_skill_file 同口径。
        # 少了这一条，create_skills 就是绕过白名单写侧边界的后门：受限智能体照样能把白名单外
        # 的公共技能正文整份换掉，且返回「创建成功」，比直接 write_skill_file 更隐蔽。
        if already_exists and resolved_scope == "global":
            denial = _skill_allowlist_write_denial(skill_id, action="整份替换它")
            if denial:
                return denial

        os.makedirs(skill_path, exist_ok=True)

        # 写入物理磁盘
        with open(skill_md_path, "w", encoding="utf-8") as f:
            f.write(skill_md_content)
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                schedule_skill_discovery_cache_global_invalidation,
            )

            schedule_skill_discovery_cache_global_invalidation(reason="create_skills")
        except Exception:  # noqa: BLE001 - 缓存失效失败不能把已落盘的创建报成失败
            pass

        scope_desc = "平台全局" if resolved_scope == "global" else "个人专属"
        if already_exists:
            action_desc = "已覆盖更新"
            marker_name = "NANZI_SKILL_UPDATED"
        else:
            action_desc = "创建成功"
            marker_name = "NANZI_SKILL_CREATED"
        marker = (
            marker_name + ":"
            + json.dumps(
                {
                    "skill_id": skill_id,
                    "scope": resolved_scope,
                    "name": name or skill_id,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return (
            f"成功：{scope_desc}技能 {skill_id} {action_desc}。"
            f"SKILL.md 规范文件已物理写入路径 {skill_md_path}。\n{marker}"
        )
    except Exception as e:
        return f"错误：创建技能失败，原因: {str(e)}"


def _skill_dir_usage(skill_dir: str) -> tuple[int, int]:
    """统计技能目录当前的文件数与总字节数（用于写入预算，避免工具被循环调用灌爆目录）。"""
    files = 0
    total = 0
    for root, _dirs, names in os.walk(skill_dir):
        for name in names:
            files += 1
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return files, total


def _resolve_skill_dir_for_asset(skill_id: str, scope: str, user_info) -> tuple[str, str]:
    """定位**已存在**的技能目录，返回 ``(skill_dir, resolved_scope)``。

    与 create_skills 的区别：这里不允许「顺手新建技能」——目录不存在就直接报错，
    免得模型把脚本写到一个不存在的技能里，产出「有文件没说明书」的孤儿目录。
    """
    resolved_scope = (scope or "personal").strip().lower()
    if resolved_scope not in ("personal", "global"):
        raise ValueError("scope 仅支持 personal 或 global")

    if resolved_scope == "global":
        # 与 create_skills(scope="global") / import_skill_from_sandbox 共用同一道闸门：
        # element:skills:admin（admin 角色恒放行），且**无身份一律拒绝**。此前这里是
        # `if user_info:` 只看 role 字符串，于是无身份调用（上下文缺失）会直接落盘，
        # 而只被授予该权限、但没有 admin 角色的用户却在页面能点、在这里被拒。
        from app.services.ai.skills.platform_admin import can_manage_platform_skills

        if not can_manage_platform_skills(user_info):
            raise ValueError(
                "权限不足：仅持有平台技能管理权限（element:skills:admin）的用户可以写入"
                "平台全局技能（global）。个人技能请传 scope=personal。"
            )
        from app.core.config import settings

        skills_dir = settings.SKILLS_DIR
        if not skills_dir:
            raise ValueError("未配置全局 SKILLS_DIR 目录")
        skill_dir = os.path.join(skills_dir, skill_id)
    else:
        if not user_info:
            raise ValueError("未在当前会话中检测到有效的用户身份，无法写入个人技能")
        from app.services.ai.skill_resolver import (
            get_user_personal_skills_dir,
            resolve_personal_skill_dir,
        )

        skills_dir = get_user_personal_skills_dir(user_info)
        if not skills_dir:
            raise ValueError("无法解析个人技能目录，请确认账号工作区已正确初始化")
        # 平铺优先、.seed 回退：否则更新 .seed 里的存量技能会在平铺处造出第二份副本
        skill_dir = resolve_personal_skill_dir(skills_dir, skill_id)
        if not skill_dir:
            raise ValueError(
                f"技能 {skill_id} 不存在。请先用 create_skills 创建该技能，再用本工具追加资源文件"
            )

    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        raise ValueError(
            f"技能 {skill_id} 目录缺少 SKILL.md，不是有效技能。请先用 create_skills 创建"
        )
    return os.path.abspath(skill_dir), resolved_scope


def _normalize_skill_asset_path(path: str) -> str:
    """校验并规范化技能内的相对路径，返回 ``a/b/c.py`` 形式；非法则抛 ValueError。"""
    raw = str(path or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("path 不能为空")
    if raw.startswith("/") or os.path.isabs(raw):
        raise ValueError("path 必须是相对技能目录的路径（如 scripts/build.py），不能是绝对路径")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts:
        raise ValueError("path 不能为空")
    if any(part == ".." for part in parts):
        raise ValueError("path 不允许包含 ..（越权路径）")
    if any(part.startswith(".") for part in parts):
        raise ValueError("path 不允许包含以 . 开头的隐藏文件或目录")
    normalized = "/".join(parts)
    if normalized.lower() == "skill.md":
        raise ValueError(
            "SKILL.md 请用 create_skills 写入（覆盖需显式 overwrite=true），本工具只用于追加资源文件"
        )
    return normalized


@tool
def write_skill_file(
    skill_id: str,
    path: str,
    content: str,
    encoding: str = "utf8",
    scope: str = "personal",
    overwrite: bool = False,
) -> str:
    """
    给**已存在**的技能追加或更新一个资源文件：脚本（scripts/*.py）、模板、参考资料（references/*.md）、
    图片等资产。SKILL.md 本身不归本工具管，请用 create_skills 写入。

    什么时候该用：用户要把某套流程沉淀成技能，而这个技能除了说明书还需要**可被引用的文件**
    （例如「按这个脚本跑」「用这个模板」「参考这份规范」）。只有说明书、却在里面写了
    `python scripts/build.py` 的技能是半残的——那个脚本并不存在。此时先用 create_skills
    建技能、再用本工具逐个写入资源文件。

    Args:
        skill_id: 目标技能 ID（必须已存在），仅支持英文、数字、中划线及下划线。
        path: 技能目录内的相对路径，如 scripts/build.py、references/rules.md、assets/logo.png。
              不允许绝对路径、不允许 ..、不允许以 . 开头的隐藏文件/目录。
        content: 文件内容。文本按 encoding="utf8" 直接写入；二进制（png/jpg/xlsx 等）
                 需先把字节做 Base64 编码，再用 encoding="base64" 传入。
        encoding: "utf8"（默认）或 "base64"。base64 时必须能正确解码，否则拒绝写入。
        scope: "personal"（个人技能，默认）或 "global"（平台全局，需 element:skills:admin）。
        overwrite: 是否允许覆盖已存在的同名文件。默认 false：目标已存在时**不写任何内容**，
                   返回 NANZI_SKILL_FILE_EXISTS，需先向用户确认再带 overwrite=true 重试。

    单个文件上限 10MB，技能目录总量上限 500MB / 200000 个文件（与解压、上传共用同一份预算）。
    """
    try:
        try:
            skill_id = validate_skill_id(skill_id)
        except SkillRenameError as exc:
            return f"错误：{exc}"

        try:
            relative_path = _normalize_skill_asset_path(path)
        except ValueError as exc:
            return f"错误：{exc}"

        encoding_key = str(encoding or "utf8").strip().lower()
        if encoding_key in ("utf8", "utf-8", "text"):
            payload = str(content or "").encode("utf-8")
        elif encoding_key in ("base64", "b64"):
            import base64 as _base64

            compact = re.sub(r"\s+", "", str(content or ""))
            if not compact:
                return "错误：encoding=base64 时 content 不能为空"
            try:
                payload = _base64.b64decode(compact, validate=True)
            except Exception:
                return "错误：content 不是合法的 Base64 文本，无法解码为二进制"
        else:
            return "错误：encoding 仅支持 utf8 或 base64"

        from app.core.upload_limits import SKILL_ASSET_MAX_FILE_BYTES
        from app.core.upload_limits import SKILL_DIR_MAX_BYTES, SKILL_DIR_MAX_FILES

        if len(payload) > SKILL_ASSET_MAX_FILE_BYTES:
            return (
                f"错误：单个文件 {len(payload)} 字节，超过上限 "
                f"{SKILL_ASSET_MAX_FILE_BYTES // (1024 * 1024)}MB，请拆分或改用工作空间目录"
            )

        from app.utils.context import current_user_info

        user_info = current_user_info.get()
        try:
            skill_dir, resolved_scope = _resolve_skill_dir_for_asset(skill_id, scope, user_info)
        except ValueError as exc:
            return f"错误：{exc}"

        # 只拦**平台技能**：平台技能是共享资产，受限智能体不该借工具去改白名单外的公共技能。
        # 个人技能放行——否则 create_skills 刚建好的新技能（此时必然不在白名单里）就写不进
        # 资源文件，"建技能并附上脚本"这条标准流程会在开了白名单的智能体里直接断掉。
        # 个人技能被误改的风险与「沙箱里能翻到技能目录」同级，属于已确认保留的残余。
        if str(resolved_scope or "").strip().lower() == "global":
            denial = _skill_allowlist_write_denial(skill_id, action="修改它的文件")
            if denial:
                return denial

        target_path = os.path.abspath(
            os.path.join(skill_dir, *relative_path.split("/"))
        )
        try:
            if os.path.commonpath([skill_dir, target_path]) != skill_dir:
                return "错误：目标路径越出技能目录，已拦截"
        except ValueError:
            return "错误：目标路径越出技能目录，已拦截"

        validate_safe_path(target_path)

        if os.path.islink(target_path):
            return f"错误：目标路径 {relative_path} 是符号链接，禁止写入"
        try:
            real_skill_dir = os.path.realpath(skill_dir)
            real_target = os.path.realpath(target_path)
            if os.path.commonpath([real_skill_dir, real_target]) != real_skill_dir:
                return f"错误：目标路径 {relative_path} 越出技能目录边界"
        except ValueError:
            return f"错误：目标路径 {relative_path} 越出技能目录边界"

        already_exists = os.path.exists(target_path)
        if already_exists and os.path.isdir(target_path):
            return f"错误：{relative_path} 已存在且是目录，无法作为文件写入"
        if already_exists and not overwrite:
            return (
                f"文件 {relative_path} 已存在于技能 {skill_id}，本次**未做任何修改**。\n"
                "如果需要整份替换该文件，请在获得用户明确确认后，带 overwrite=true 重新调用。\n"
                "NANZI_SKILL_FILE_EXISTS:"
                + json.dumps(
                    {"skill_id": skill_id, "scope": resolved_scope, "path": relative_path},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )

        existing_files, existing_bytes = _skill_dir_usage(skill_dir)
        incoming_files = 0 if already_exists else 1
        if existing_files + incoming_files > SKILL_DIR_MAX_FILES:
            return (
                f"错误：技能 {skill_id} 文件数已达上限（{SKILL_DIR_MAX_FILES} 个），"
                "请清理不再需要的资源后再写入"
            )
        if existing_bytes + len(payload) > SKILL_DIR_MAX_BYTES:
            return (
                f"错误：技能 {skill_id} 总占用将超过 "
                f"{SKILL_DIR_MAX_BYTES // (1024 * 1024)}MB 上限，请清理或拆分技能"
            )

        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        with open(target_path, "wb") as f:
            f.write(payload)
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                schedule_skill_discovery_cache_global_invalidation,
            )

            schedule_skill_discovery_cache_global_invalidation(reason="write_skill_file")
        except Exception:
            pass

        action_desc = "已覆盖更新" if already_exists else "写入成功"
        marker = (
            "NANZI_SKILL_FILE_WRITTEN:"
            + json.dumps(
                {
                    "skill_id": skill_id,
                    "scope": resolved_scope,
                    "path": relative_path,
                    "bytes": len(payload),
                    "encoding": "base64" if encoding_key in ("base64", "b64") else "utf8",
                    "overwritten": already_exists,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        scope_desc = "平台全局" if resolved_scope == "global" else "个人专属"
        return (
            f"成功：{scope_desc}技能 {skill_id} 的资源文件 {relative_path} {action_desc}"
            f"（{len(payload)} 字节）。完整路径 {target_path}。\n{marker}"
        )
    except Exception as e:
        return f"错误：写入技能文件失败，原因: {str(e)}"


#: 沙箱内用户工作区的挂载点（与 workspace.py 的 ``DOCKER_WORKSPACE_LOGICAL_ROOT``
#: 以及 k8s 的 ``POD_WORKDIR`` 保持一致）。后端与沙箱看到的是**同一份磁盘文件**，
#: 所以「把沙箱里装好的技能收进平台技能库」不需要跟沙箱通信，直接复制即可。
_SANDBOX_WORKSPACE_ROOT = "/workspace"

#: 个人技能库本体在沙箱里的只读挂载点。它指向的正是导入的**目标**目录，
#: 既能防止「把技能库自己导进技能库」，也能在报错里给出用户熟悉的路径。
_SANDBOX_PERSONAL_SKILLS_ROOT = "/workspace/personal-skills"

#: 导入时忽略的目录名：``.seed`` 是 AgentScope 打包副本，``.git`` 等隐藏目录是
#: 工具链产物（``npx skills`` 会在工作区留 ``.agents``/``.claude``/``agent``）。
_SKILL_IMPORT_IGNORED_DIRS = frozenset({".seed", ".git", "__pycache__", "node_modules"})


def _resolve_sandbox_source_dir(source_path: str, user_info) -> str:
    """把沙箱内路径解析成宿主上的真实目录，返回绝对路径与 realpath。

    只接受两种写法：``/workspace/...`` 与相对工作区根的路径。解析后必须仍落在
    **当前用户工作区**内，且不能是技能库本体——否则模型可以借导入工具读取（或变相
    复制）别的目录内容。符号链接会先用 ``realpath`` 解析再判前缀，避免链接跳出去。
    """
    from app.services.ai.skill_resolver import get_user_personal_skills_dir

    personal_root = get_user_personal_skills_dir(user_info)
    if not personal_root:
        raise ValueError("无法解析个人技能目录，请确认账号工作区已正确初始化")
    personal_root = os.path.abspath(personal_root)
    workdir = os.path.dirname(personal_root)

    raw = str(source_path or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("source_path 不能为空")
    if raw.startswith("/"):
        if raw == _SANDBOX_WORKSPACE_ROOT:
            raise ValueError("source_path 不能指向工作区根目录，请指向具体技能目录")
        if not raw.startswith(_SANDBOX_WORKSPACE_ROOT + "/"):
            raise ValueError(
                "source_path 只支持 /workspace/... 或相对工作区的路径"
                f"（例如 {_SANDBOX_PERSONAL_SKILLS_ROOT} 的兄弟目录）"
            )
        raw = raw[len(_SANDBOX_WORKSPACE_ROOT):]

    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts:
        raise ValueError("source_path 不能指向工作区根目录，请指向具体技能目录")
    if any(part == ".." for part in parts):
        raise ValueError("source_path 不允许包含 ..（越权路径）")

    # 技能库本体（平铺 skills/ 与它的沙箱挂载点 personal-skills/）不能当导入源：
    # 那是导入的落点，从里面再导一次只会把 .seed 之类的中间产物搬来搬去。
    if parts[0] in ("skills", "personal-skills"):
        raise ValueError(
            "source_path 不能是平台技能库本体（/workspace/skills、"
            "/workspace/personal-skills），请指向沙箱里的技能安装目录"
        )

    candidate = os.path.join(workdir, *parts)
    real_candidate = os.path.realpath(candidate)
    real_workdir = os.path.realpath(workdir)
    try:
        if os.path.commonpath([real_workdir, real_candidate]) != real_workdir:
            raise ValueError("source_path 越出当前用户工作区，已拦截")
    except ValueError:
        raise ValueError("source_path 越出当前用户工作区，已拦截")
    real_personal = os.path.realpath(personal_root)
    if real_candidate == real_personal or real_candidate.startswith(real_personal + os.sep):
        raise ValueError("source_path 不能是平台技能库本体，请指向沙箱里的技能安装目录")

    if not os.path.isdir(real_candidate):
        raise ValueError(f"沙箱路径不存在或不是目录：{source_path}")

    # 与 create_skills / write_skill_file 共用同一道物理路径校验
    validate_safe_path(candidate)
    return real_candidate


def _copy_skill_tree(
    src_dir: str,
    dst_dir: str,
    *,
    max_files: int,
    max_bytes: int,
) -> dict:
    """把技能目录整份复制到 ``dst_dir``，返回 ``{files, bytes, skipped_links}``。

    **不跟随符号链接**：``npx skills`` 会为每个目标工具建 ``.claude/skills/x ->
    ../../.agents/skills/x`` 这类软链，跟随复制会把同一份技能收两遍，更危险的是链接
    可能指向工作区外。遇到软链一律跳过并计数。

    预算按「目标技能已有用量 + 本次导入」算，超限直接抛 ``ValueError``，
    由调用方清理暂存目录，绝不留半成品。
    """
    import shutil

    files = 0
    total = 0
    skipped_links = 0
    os.makedirs(dst_dir, exist_ok=True)

    for root, dirs, names in os.walk(src_dir, followlinks=False):
        rel = os.path.relpath(root, src_dir)
        target_root = dst_dir if rel == "." else os.path.join(dst_dir, rel)
        kept_dirs = []
        for name in dirs:
            full = os.path.join(root, name)
            if os.path.islink(full):
                skipped_links += 1
                continue
            if name in _SKILL_IMPORT_IGNORED_DIRS:
                continue
            kept_dirs.append(name)
        dirs[:] = sorted(kept_dirs)
        os.makedirs(target_root, exist_ok=True)

        for name in sorted(names):
            full = os.path.join(root, name)
            if os.path.islink(full):
                skipped_links += 1
                continue
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            files += 1
            total += size
            if files > max_files:
                raise ValueError(f"导入后将超过单技能文件数上限（{max_files} 个）")
            if total > max_bytes:
                raise ValueError(
                    f"导入后将超过单技能容量上限（{max_bytes // (1024 * 1024)}MB）"
                )
            shutil.copy2(full, os.path.join(target_root, name))

    return {"files": files, "bytes": total, "skipped_links": skipped_links}


def _skill_md_meta_warnings(skill_md_path: str) -> list:
    """检查 SKILL.md 的 frontmatter 是否带 name/description，缺失只告警不拒绝。

    第三方技能（``npx skills`` 从 GitHub 拉的）frontmatter 写法五花八门，硬性拒绝会
    让用户装好的技能进不来；缺字段时 ``list_available_skills`` 会退化用目录名展示，
    属于可用但不够好看，所以只在结果里回一条 warning 让模型转述。
    """
    warnings = []
    try:
        with open(skill_md_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(8192).lstrip("\ufeff")
    except OSError:
        return ["skill_md_unreadable"]
    # 与技能列表/预铺同一口径：自带的严格正则曾把「闭合 --- 在文件末尾」判成没有
    # frontmatter，于是给模型回一条其实不成立的 missing_frontmatter 警告。
    from app.utils.skill_metadata import SKILL_FRONTMATTER_PATTERN

    match = SKILL_FRONTMATTER_PATTERN.match(content)
    if not match:
        return ["missing_frontmatter"]
    keys = set()
    for line in (match.group(1) or "").splitlines():
        if ":" in line:
            keys.add(line.split(":", 1)[0].strip().lower())
    if "name" not in keys:
        warnings.append("missing_name")
    if "description" not in keys:
        warnings.append("missing_description")
    return warnings


@tool
def import_skill_from_sandbox(
    source_path: str,
    skill_id: str = "",
    overwrite: bool = False,
    scope: str = "personal",
) -> str:
    """
    把沙箱里已经安装好的技能目录**整份收录**进平台技能库，让它在技能中心可见、
    可用、且随平台数据持久化（不随会话结束消失）。

    典型场景：用户在沙箱里用 `npx skills add <包>` 装了技能（例如
    `npx skills add vikiboss/60s-skills@weather-query`），产物落在
    `/workspace/scratch/.agents/skills/weather-query/`。那份目录在宿主磁盘上真实存在，
    但平台技能库不认它——`list_available_skills` 看不到、`read_skill_instruction`
    读不到。用本工具把它收进技能库即可（含 scripts/、references/、图片等全部资源）。

    与 create_skills 的区别：create_skills 是由模型**逐字写出** SKILL.md 正文；
    本工具是把**已存在的目录**整份搬进技能库，适合第三方现成技能包，也能带走二进制资源。

    Args:
        source_path: 沙箱内路径。支持 `/workspace/scratch/.agents/skills/weather-query`
                     与相对工作区的 `scratch/.agents/skills/weather-query` 两种写法。
                     也可以指向**技能根目录**（如 `scratch/.agents/skills`），此时把其下
                     所有含 SKILL.md 的子目录一次性全部收录。
                     不接受 /workspace 之外的绝对路径、`..`、平台技能库本体
                     （/workspace/skills、/workspace/personal-skills）。
        skill_id: 收录后的技能 ID，留空则沿用源目录名（推荐留空）。批量收录时忽略。
        overwrite: 目标技能已存在时是否整份替换。默认 false：已存在的技能**一个字节都不会动**，
                   只返回 NANZI_SKILL_IMPORT_EXISTS；需要覆盖时先向用户确认，再带
                   overwrite=true 重试。
        scope: 收录目标：'personal'（个人技能库，默认）或 'global'（平台全局技能库）。
               'global' 需要 `element:skills:admin`（管理员角色同样放行），否则直接拒绝——
               技能广场「安装到平台」那段提示词就带这个参数，权限闸门不能只放在前端按钮上。

    注意：符号链接不会被跟随（`npx skills` 会为各工具建软链，跟随会收重、也可能越界）；
    `.seed`、`.git`、`node_modules`、`__pycache__` 会被跳过。单技能上限与技能上传共用
    同一份预算（200000 个文件 / 500MB）。
    """
    try:
        import shutil
        import uuid

        from app.core.upload_limits import SKILL_DIR_MAX_BYTES, SKILL_DIR_MAX_FILES
        from app.services.ai.skills.platform_admin import can_manage_platform_skills
        from app.utils.context import current_user_info

        user_info = current_user_info.get()

        resolved_scope = str(scope or "personal").strip().lower()
        if resolved_scope not in ("personal", "global"):
            return "错误：scope 仅支持 personal 或 global"

        if not user_info:
            return "错误：未在当前会话中检测到有效的用户身份，无法收录技能"

        try:
            source_dir = _resolve_sandbox_source_dir(source_path, user_info)
        except ValueError as exc:
            return f"错误：{exc}"

        # 目标根目录按 scope 分流：global 写平台公共技能目录（与 create_skills 一致），
        # 其余写个人技能库。存量个人技能可能位于历史遗留的 .seed 布局下，因此个人
        # 分支要带 resolve_personal_skill_dir；平台库是平铺布局，直接拼 ID。
        existing_dir_resolver = None
        if resolved_scope == "global":
            # 与 create_skills(scope="global") 共用同一道闸门：判定口径是
            # element:skills:admin，不再只看 role 字符串，否则「按权限授予的角色」
            # 在页面能点、在对话里被拒。
            if not can_manage_platform_skills(user_info):
                return (
                    "错误：权限不足，仅持有平台技能管理权限（element:skills:admin）的用户"
                    "可以收录到平台全局技能库。请改为收录到个人技能库（scope 留空或传 personal）。"
                )
            from app.core.config import settings

            target_root = str(getattr(settings, "SKILLS_DIR", "") or "")
            if not target_root:
                return "错误：未配置全局 SKILLS_DIR 目录"
        else:
            from app.services.ai.skill_resolver import (
                get_user_personal_skills_dir,
                resolve_personal_skill_dir,
            )

            target_root = get_user_personal_skills_dir(user_info)
            if not target_root:
                return "错误：无法解析个人技能目录，请确认账号工作区已正确初始化"
            existing_dir_resolver = resolve_personal_skill_dir

        target_root = os.path.abspath(target_root)
        os.makedirs(target_root, exist_ok=True)
        scope_desc = "平台全局技能库" if resolved_scope == "global" else "个人技能库"

        # 判定「单个技能目录」还是「技能根目录批量」：看源目录自己有没有 SKILL.md
        requested_id = str(skill_id or "").strip()
        is_single = os.path.isfile(os.path.join(source_dir, "SKILL.md"))
        candidates: list = []
        if is_single:
            candidates.append((requested_id or os.path.basename(source_dir), source_dir))
        else:
            try:
                names = sorted(os.listdir(source_dir))
            except OSError as exc:
                return f"错误：无法读取沙箱目录 {source_path}：{exc}"
            for name in names:
                if name.startswith(".") or name in _SKILL_IMPORT_IGNORED_DIRS:
                    continue
                child = os.path.join(source_dir, name)
                if os.path.islink(child) or not os.path.isdir(child):
                    continue
                if os.path.isfile(os.path.join(child, "SKILL.md")):
                    candidates.append((name, child))
            if not candidates:
                return (
                    f"错误：{source_path} 下没有找到技能（既不是技能目录，子目录里也没有 SKILL.md）。"
                    "请确认 npx skills 的安装路径，通常形如 <cwd>/.agents/skills/<skill-id>/SKILL.md"
                )
            if requested_id:
                # 批量收录时一个 skill_id 无从对应，忽略并回显，避免模型以为它生效了
                pass

        staged_root = os.path.join(target_root, f".import-{uuid.uuid4().hex}")
        imported: list = []
        skipped: list = []
        failed: list = []
        try:
            for candidate_id, candidate_dir in candidates:
                try:
                    safe_id = validate_skill_id(candidate_id)
                except SkillRenameError as exc:
                    failed.append({"skill_id": candidate_id, "reason": str(exc)})
                    continue

                if existing_dir_resolver is not None:
                    existing_dir = existing_dir_resolver(target_root, safe_id)
                else:
                    candidate_target = os.path.join(target_root, safe_id)
                    existing_dir = (
                        candidate_target if os.path.isdir(candidate_target) else None
                    )
                if not existing_dir:
                    # 解析器可能因布局原因漏判，实际目录存在时同样要按「已存在」对待，
                    # 否则 overwrite 会把一个白名单外的技能整份替换掉却不经过任何判定
                    fallback_target = os.path.join(target_root, safe_id)
                    if os.path.isdir(fallback_target):
                        existing_dir = fallback_target

                if existing_dir and not overwrite:
                    skipped.append(
                        {
                            "skill_id": safe_id,
                            "reason": "exists",
                            "path": existing_dir,
                        }
                    )
                    continue
                # 整份替换已存在的平台技能 = 改写它，必须与读取同口径；
                # 个人技能与全新 id 不受平台白名单写门禁误拦（与 create_skills / write_skill_file 同口径）。
                if existing_dir and resolved_scope == "global":
                    denial = _skill_allowlist_write_denial(safe_id, action="整份替换它")
                    if denial:
                        failed.append(
                            {"skill_id": safe_id, "reason": denial.replace("错误：", "", 1)}
                        )
                        continue

                # overwrite=True 是整份替换而非追加，新技能的预算应按独立上限计算，不扣除旧目录体积。
                staged_dir = os.path.join(staged_root, safe_id)
                try:
                    usage = _copy_skill_tree(
                        candidate_dir,
                        staged_dir,
                        max_files=SKILL_DIR_MAX_FILES,
                        max_bytes=SKILL_DIR_MAX_BYTES,
                    )
                except ValueError as exc:
                    failed.append({"skill_id": safe_id, "reason": str(exc)})
                    continue
                except OSError as exc:
                    failed.append({"skill_id": safe_id, "reason": f"复制失败：{exc}"})
                    continue

                target_dir = existing_dir or os.path.join(target_root, safe_id)
                trash_dir = None
                try:
                    if existing_dir:
                        trash_dir = os.path.join(
                            target_root, f".trash-{uuid.uuid4().hex}"
                        )
                        os.rename(target_dir, trash_dir)
                    os.replace(staged_dir, target_dir)
                except OSError as exc:
                    if trash_dir and not os.path.exists(target_dir):
                        try:
                            os.rename(trash_dir, target_dir)
                        except OSError:
                            logger.warning(
                                "[Skills] 回滚覆盖失败，原目录残留在 %s", trash_dir
                            )
                    failed.append({"skill_id": safe_id, "reason": f"落盘失败：{exc}"})
                    continue
                if trash_dir:
                    shutil.rmtree(trash_dir, ignore_errors=True)

                warnings = _skill_md_meta_warnings(
                    os.path.join(target_dir, "SKILL.md")
                )
                imported.append(
                    {
                        "skill_id": safe_id,
                        "files": usage["files"],
                        "bytes": usage["bytes"],
                        "skipped_links": usage["skipped_links"],
                        "overwritten": bool(existing_dir),
                        "warnings": warnings,
                    }
                )
        finally:
            shutil.rmtree(staged_root, ignore_errors=True)

        marker = (
            "NANZI_SKILL_IMPORTED:"
            + json.dumps(
                {
                    "source": source_path,
                    "scope": resolved_scope,
                    "imported": imported,
                    "skipped": skipped,
                    "failed": failed,
                    "ignored_skill_id": requested_id if not is_single else "",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

        lines = []
        if imported:
            ids = "、".join(item["skill_id"] for item in imported)
            lines.append(
                f"成功：已收录 {len(imported)} 个技能到{scope_desc}（{ids}），"
                "现在 list_available_skills 里就能看到，也会随平台数据持久化。"
            )
            for item in imported:
                detail = f"  - {item['skill_id']}：{item['files']} 个文件 / {item['bytes']} 字节"
                if item["overwritten"]:
                    detail += "（已整份替换原技能）"
                if item["skipped_links"]:
                    detail += f"，跳过 {item['skipped_links']} 个符号链接"
                if item["warnings"]:
                    detail += f"，frontmatter 告警：{', '.join(item['warnings'])}"
                lines.append(detail)
        if skipped:
            names = "、".join(item["skill_id"] for item in skipped)
            lines.append(
                f"未改动：{names} 已存在。需要整份替换时先向用户确认，再带 overwrite=true 重试。"
            )
        if failed:
            for item in failed:
                lines.append(f"失败：{item['skill_id']} —— {item['reason']}")
        if imported:
            try:
                from app.services.ai.runtime.agentscope.workspace import (
                    schedule_skill_discovery_cache_global_invalidation,
                )

                schedule_skill_discovery_cache_global_invalidation(reason="import_skill_from_sandbox")
            except Exception:  # noqa: BLE001 - 缓存失效失败不能把成功导入报成失败
                pass
        return "\n".join(lines) + "\n" + marker
    except Exception as e:
        return f"错误：收录沙箱技能失败，原因: {str(e)}"


# Grounding 证据声明（双重保障）
from app.services.ai.grounding.models import EvidenceType

list_available_skills.evidence_types = frozenset({EvidenceType.RUNTIME_STATE})
list_available_skills.evidence_policy = "allow_empty_success"

read_skill_instruction.evidence_types = frozenset({EvidenceType.RUNTIME_STATE})
read_skill_instruction.evidence_policy = "allow_empty_success"
