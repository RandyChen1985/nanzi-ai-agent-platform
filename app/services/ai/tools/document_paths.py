"""Path validation shared by Office document tools."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import stat
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Iterable

from app.utils.fs_paths import get_data_base_dir

MAX_DOCUMENT_BYTES = 20 * 1024 * 1024

logger = logging.getLogger(__name__)

# 邮件附件：类型白名单 + 数量/合计上限。
# 白名单不是「懒得判断」而是刻意收窄：模型可能被诱导把 .env、密钥、脚本当附件外发，
# 而这类文件恰好也是邮箱网关最爱拦的，放开等于两头挨打。
EMAIL_ATTACHMENT_EXTENSIONS = frozenset(
    {
        ".docx",
        ".xlsx",
        ".pptx",
        ".pdf",
        ".csv",
        ".txt",
        ".md",
        ".json",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".zip",
    }
)
MAX_EMAIL_ATTACHMENTS = 5
# 与 MAX_DOCUMENT_BYTES 同口径：单文件与合计都不超过 20MB 原始字节。
# 注意 base64 编码后报文约膨胀到 26.7MB，超出部分邮箱服务商的 25MB 单封上限时
# 由 SMTP 服务端返回真实错误——不做静默截断。
MAX_EMAIL_ATTACHMENT_TOTAL_BYTES = MAX_DOCUMENT_BYTES


class DocumentPathError(ValueError):
    """A document path is not safe for the current request."""


class EmailAttachmentError(DocumentPathError):
    """邮件附件不合法：类型、体量或数量不满足约定。"""


async def resolve_workspace_root() -> str:
    from app.services.ai.runtime.agentscope.workspace import resolve_workspace_root as resolver

    return await resolver()


def resolve_session_workdir(
    *,
    root: str,
    user_id: int | str | None,
    conversation_id: str,
    user_name: str | None = None,
    user_info: dict | None = None,
) -> str:
    from app.services.ai.runtime.agentscope.workspace import resolve_session_workdir as resolver

    return resolver(
        root=root,
        user_id=user_id,
        conversation_id=conversation_id,
        user_name=user_name,
        user_info=user_info,
    )


def resolve_user_docs_dir(
    *,
    root: str,
    user_id: int | str | None,
    user_name: str | None = None,
    user_info: dict | None = None,
) -> str:
    from app.services.ai.runtime.agentscope.workspace import resolve_user_docs_dir as resolver

    return resolver(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )


def resolve_context_user_name(context: Any) -> str | None:
    """从 AgentContext 的 user_dimensions 取用户名，用于工作区目录解析。

    这段取值规则原先在 word / excel / notification 三个工具里各抄一份。它直接决定
    代码去哪个用户目录找文件，一旦某处漂移就会「同一个文件在 A 工具能读、在 B 工具
    读不到」，所以收敛到这里。
    """
    dimensions = getattr(context, "user_dimensions", None) or {}
    raw = dimensions.get("user_name") or dimensions.get("username")
    if not raw:
        return None
    return str(raw).strip() or None


def current_user_info() -> dict[str, Any] | None:
    """当前工具调用所属用户（含 `fs_acl` 快照），供团队空间授权判定使用。

    从 `app.utils.context` 取而不是要求调用方层层传参：word / excel / knowledge 三处
    都要，逐个透传容易漏掉一个，而漏掉的表现是「同一个文件在 A 工具能读、B 工具读不到」。
    返回 `None` 表示没有身份上下文（定时任务 / 内部自调用），此时团队分支一律拒绝
    （团队文件必须有明确身份才能判定，没有身份就不该放行）。
    """
    try:
        # 注意：`current_user_info` 是 ContextVar，取值必须 `.get()`。
        # 早期写成 `current_user_info()` 会抛 TypeError，被下面的 except 吞掉后
        # 永远返回 None——表现为「团队目录明明授权了却一直报没有权限」，且不报错。
        from app.utils.context import current_user_info as _ctx

        info = _ctx.get()
        return info or None
    except Exception:  # noqa: BLE001 - 取不到上下文即视为无身份
        return None


def _path_under(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


_DOCKER_WORKSPACE_LOGICAL_ROOT = "/workspace"


def _normalize_platform_path(path: str) -> Path:
    data_root = Path(get_data_base_dir()).resolve()
    raw_path = str(path or "")
    if raw_path == "/app/data":
        return data_root
    if raw_path.startswith("/app/data/"):
        raw_path = str(data_root / raw_path.removeprefix("/app/data/"))
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = data_root / candidate
    return candidate.resolve()


def _is_logical_workspace_path(raw_path: str) -> bool:
    return raw_path == _DOCKER_WORKSPACE_LOGICAL_ROOT or raw_path.startswith(
        f"{_DOCKER_WORKSPACE_LOGICAL_ROOT}/"
    )


def _resolve_logical_workspace_candidate(
    raw_path: str,
    *,
    user_workspace_dir: Path | None,
    session_workdir: Path | None,
) -> Path | None:
    """将 ``/workspace/...`` 或用户工作区相对路径映射为当前用户的宿主物理路径。

    仅在路径以 ``/workspace`` 开头、或为非绝对相对路径且命中当前用户工作区/会话目录时生效；
    任何 ``..`` 逃逸出当前用户工作区均直接拒绝。
    """
    cleaned = str(raw_path or "").strip()
    if not cleaned:
        return None

    if _is_logical_workspace_path(cleaned):
        if user_workspace_dir is None:
            raise DocumentPathError("当前会话缺少工作目录，无法访问该文件")
        rel = cleaned[len(_DOCKER_WORKSPACE_LOGICAL_ROOT) :].lstrip("/\\")
        candidate = (user_workspace_dir / rel).resolve()
        if not _path_under(candidate, user_workspace_dir):
            raise DocumentPathError("文件不在当前会话允许访问的目录中")
        return candidate

    if os.path.isabs(cleaned):
        return None

    if user_workspace_dir is not None:
        ws_candidate = (user_workspace_dir / cleaned).resolve()
        if _path_under(ws_candidate, user_workspace_dir) and ws_candidate.is_file():
            return ws_candidate
    if session_workdir is not None:
        sess_candidate = (session_workdir / cleaned).resolve()
        if _path_under(sess_candidate, session_workdir) and sess_candidate.is_file():
            return sess_candidate
    return None


def _validate_extension(path: Path, allowed_extensions: Iterable[str]) -> None:
    allowed = {str(ext).lower() for ext in allowed_extensions}
    if path.suffix.lower() not in allowed:
        supported = ", ".join(sorted(allowed))
        raise DocumentPathError(f"不支持的文件类型，仅支持：{supported}")


async def resolve_document_input_path(
    path: str,
    *,
    allowed_attachment_paths: Iterable[str],
    user_id: int | str | None,
    conversation_id: str | None,
    allowed_extensions: Iterable[str],
    user_name: str | None = None,
    max_bytes: int = MAX_DOCUMENT_BYTES,
    user_info: dict[str, Any] | None = None,
    allow_team: bool = False,
) -> Path:
    """Resolve one existing document, limited to this request's attachments or workspace.

    ``max_bytes`` 默认 20MB（Office 工具的解析内存上限）。知识库上传允许 256MB，
    由调用方显式传自己的上限——上限是业务口径，不该由「路径校验」替他决定。

    ``allow_team`` 决定是否放行**团队空间**（`data/team/<slug>/`），默认 **False**。
    只有 Office 工具（word / excel 的 read）显式打开它；邮件附件刻意保持关闭——
    团队文件作为附件外发的面太宽，而附件白名单本来就是收窄的。
    """
    raw_input = str(path or "").strip()
    workspace_root_cached: Path | None = None
    user_workspace_path_cached: Path | None = None
    session_workdir_cached: Path | None = None

    async def _load_user_workspace_dirs() -> tuple[Path, Path | None, Path | None]:
        nonlocal workspace_root_cached, user_workspace_path_cached, session_workdir_cached
        if workspace_root_cached is None:
            workspace_root_cached = Path(await resolve_workspace_root()).resolve()
            from app.services.ai.runtime.agentscope.workspace import resolve_user_workspace_root

            user_ws_str = resolve_user_workspace_root(
                root=str(workspace_root_cached),
                user_id=user_id,
                user_name=user_name,
            )
            user_workspace_path_cached = Path(user_ws_str).resolve() if user_ws_str else None
            if conversation_id:
                session_workdir_cached = Path(
                    resolve_session_workdir(
                        root=str(workspace_root_cached),
                        user_id=user_id,
                        conversation_id=conversation_id,
                        user_name=user_name,
                    )
                ).resolve()
        return workspace_root_cached, user_workspace_path_cached, session_workdir_cached

    candidate: Path | None = None
    if _is_logical_workspace_path(raw_input):
        _, user_ws_path, sess_dir = await _load_user_workspace_dirs()
        candidate = _resolve_logical_workspace_candidate(
            raw_input,
            user_workspace_dir=user_ws_path,
            session_workdir=sess_dir,
        )
    else:
        default_candidate = _normalize_platform_path(raw_input)
        if default_candidate.is_file() or os.path.isabs(raw_input):
            candidate = default_candidate
        else:
            # 相对路径（如 uploads/xxx.docx、docs/report.docx）优先回退到当前用户工作区 / 会话目录
            _, user_ws_path, sess_dir = await _load_user_workspace_dirs()
            candidate = (
                _resolve_logical_workspace_candidate(
                    raw_input,
                    user_workspace_dir=user_ws_path,
                    session_workdir=sess_dir,
                )
                or default_candidate
            )

    if candidate is None or not candidate.is_file():
        raise DocumentPathError("文件不存在或不可访问")
    if candidate.stat().st_size > max_bytes:
        limit_mb = max(1, max_bytes // (1024 * 1024))
        raise DocumentPathError(f"文件大小超出 {limit_mb}MB 限制")
    _validate_extension(candidate, allowed_extensions)

    # 附件白名单只用于**收窄**（「这个上传文件属于本会话吗」），绝不能再当成放行凭证。
    # 过去这里是 `if candidate in allowed_resolved: return candidate`——而白名单来自请求里的
    # `files[].url`，等于「请求自称是附件」就免掉全部根校验：伪造一个指向 `/etc/passwd`
    # 或别人工作区的绝对路径即可读取并外发（review C8）。现在先定「落点属于哪个允许根」。
    allowed_resolved = {_normalize_platform_path(item) for item in allowed_attachment_paths}

    data_root = Path(get_data_base_dir()).resolve()
    uploads_root = (data_root / "uploads").resolve()
    if _path_under(candidate, uploads_root):
        if candidate not in allowed_resolved:
            raise DocumentPathError("该上传文件不属于当前会话附件")
        return candidate

    workspace_root, user_workspace_path, session_workdir = await _load_user_workspace_dirs()
    if user_workspace_path is not None and _path_under(candidate, user_workspace_path):
        return candidate

    if not conversation_id:
        raise DocumentPathError("当前会话缺少工作目录，无法访问该文件")
    user_docs_dir = Path(
        resolve_user_docs_dir(
            root=str(workspace_root),
            user_id=user_id,
            user_name=user_name,
        )
    ).resolve()
    if _path_under(candidate, user_docs_dir):
        return candidate
    if session_workdir is not None and _path_under(candidate, session_workdir):
        return candidate
    from app.services.ai.runtime.agentscope.workspace import resolve_legacy_session_workdir

    legacy_workdir = Path(
        resolve_legacy_session_workdir(
            root=str(workspace_root),
            user_id=user_id,
            conversation_id=conversation_id,
            user_name=user_name,
        )
    ).resolve()
    if legacy_workdir != session_workdir and _path_under(candidate, legacy_workdir):
        return candidate

    # 团队空间：不在上面任何一条白名单里（那是「本会话/本人工作区」口径），
    # 单独按目录授权判定。必须用 `team_path_permission`（严格口径：这条路径本身
    # 被授权覆盖），不能用 `is_team_path_allowed`——后者是「可进入」语义，祖先目录
    # 放行，拿它判等于把整个空间开给只被授权了某个子目录的人。
    if allow_team and user_info is not None:
        # 长会话/长回合里撤权必须及时生效：版本号一变就重算快照，而不是沿用会话开头那份
        # （review H12）。只对允许读团队文件的调用做，普通解析不付这次 Redis 查询。
        from app.services.fs_share_access import refresh_acl_snapshot_if_stale

        await refresh_acl_snapshot_if_stale(user_info)
    if allow_team:
        from app.utils.fs_access import is_team_fs_path, team_path_permission

        if is_team_fs_path(str(candidate)):
            permission = team_path_permission(str(candidate), user_info)
            if permission in {"read", "write"}:
                return candidate
            raise DocumentPathError("无权访问该团队空间文件（未授权该目录）")

    if candidate in allowed_resolved:
        # 少见情况：白名单里的路径既不在 uploads、也不在本人工作区/会话目录/授权团队目录内。
        # 说明这份「附件」指向了平台数据根之外的落点（伪造的 url / 脏数据），一律拒绝。
        raise DocumentPathError("该附件路径不在允许访问的目录中")
    raise DocumentPathError("文件不在当前会话允许访问的目录中")


async def resolve_email_attachments(
    paths: Iterable[str],
    *,
    allowed_attachment_paths: Iterable[str],
    user_id: int | str | None,
    conversation_id: str | None,
    user_name: str | None = None,
) -> list[Path]:
    """校验邮件附件，返回可直接读取的绝对路径。

    单个文件的授权范围、扩展名与 20MB 上限全部复用 ``resolve_document_input_path``，
    这里只叠三条批量规则：去重保序、数量上限、合计大小上限。

    **任一附件不合法就整批抛错**：调用方据此整封不发。若改成「跳过坏附件照发」，
    用户会收到一封「看起来发了三个附件、实际只发了两个」的邮件，而发信人无从察觉。
    """
    requested = [str(item).strip() for item in paths or [] if str(item).strip()]
    if not requested:
        return []

    # 先按原始条目粗判数量：模型可能一口气给几十上百个路径，而每条都会触发一次
    # 「解析工作区根目录（内含读配置）+ stat」，等到全跑完再报数量错纯属浪费。
    # 用字符串去重而不是解析后去重，是为了这一步不碰磁盘。
    unique_requested = list(dict.fromkeys(requested))
    if len(unique_requested) > MAX_EMAIL_ATTACHMENTS:
        raise EmailAttachmentError(
            f"附件数量超限：最多 {MAX_EMAIL_ATTACHMENTS} 个，"
            f"当前 {len(unique_requested)} 个"
        )

    resolved: list[Path] = []
    seen: set[Path] = set()
    for raw in requested:
        try:
            path = await resolve_document_input_path(
                raw,
                allowed_attachment_paths=allowed_attachment_paths,
                user_id=user_id,
                conversation_id=conversation_id,
                allowed_extensions=EMAIL_ATTACHMENT_EXTENSIONS,
                user_name=user_name,
            )
        except DocumentPathError as exc:
            # 必须点名是哪个文件：多附件时只说「不支持的文件类型」，用户得逐个去猜。
            # raw 可能是目录写法（结尾带 /），此时 basename 为空，退回原串。
            label = Path(raw).name or raw
            raise EmailAttachmentError(f"附件 {label} 不可用：{exc}") from None
        if path in seen:
            continue
        seen.add(path)
        resolved.append(path)

    total_bytes = 0
    for path in resolved:
        try:
            total_bytes += path.stat().st_size
        except OSError:
            # 校验与汇总之间文件被删：包成业务错误，别让 OSError 穿透工具边界。
            raise EmailAttachmentError(
                f"附件 {path.name} 不可用：文件已不存在或无法读取"
            ) from None
        if total_bytes > MAX_EMAIL_ATTACHMENT_TOTAL_BYTES:
            total_mb = MAX_EMAIL_ATTACHMENT_TOTAL_BYTES // (1024 * 1024)
            raise EmailAttachmentError(
                f"附件合计大小超限：最多 {total_mb}MB，"
                f"当前 {total_bytes / (1024 * 1024):.1f}MB"
            )
    return resolved


def sanitize_output_filename(filename: str, allowed_extensions: Iterable[str]) -> str:
    raw_name = os.path.basename(str(filename or "")).strip()
    clean_name = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "_", raw_name)
    if not clean_name or clean_name in {".", ".."}:
        raise DocumentPathError("输出文件名不能为空")
    _validate_extension(Path(clean_name), allowed_extensions)
    return clean_name


async def resolve_document_output_path(
    filename: str,
    *,
    user_id: int | str | None,
    conversation_id: str | None,
    allowed_extensions: Iterable[str],
    user_name: str | None = None,
    target_dir: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> Path:
    """解析 Office 文件的输出路径。

    两条分支：

    - **默认（``target_dir`` 为空）**：落在本人 ``docs/``，与历史行为完全一致；
    - **``target_dir`` 指定目录**：目前只接受**团队空间内的目录**（写权限覆盖才行）。
      其它位置一律拒绝——个人文件的出口只有 ``docs/``，放开任意目录等于把
      「AI 能写哪里」这个边界交给了模型。

    本函数只负责解析与权限校验，**不写历史副本**：Office 工具真正保存时必须使用
    :func:`team_document_write_transaction`，由它在写锁内完成备份、临时文件落盘、
    fsync 与原子替换；失败时回收本次新建的备份与临时文件。
    """
    if not conversation_id:
        raise DocumentPathError("当前会话缺少工作目录，无法生成文件")
    clean_name = sanitize_output_filename(filename, allowed_extensions)

    if target_dir:
        from app.utils.fs_access import (
            is_fs_admin,
            is_runtime_path_writable,
            is_team_fs_path,
        )
        resolved_dir = _normalize_platform_path(str(target_dir))
        if not resolved_dir.is_dir():
            raise DocumentPathError(f"目标目录不存在：{target_dir}")
        if not is_team_fs_path(str(resolved_dir)):
            raise DocumentPathError(
                "只能写入本人 docs/ 目录或团队空间目录；个人文件的其它位置请用写文件工具"
            )
        # 写团队目录前刷新 ACL 快照（版本号 + 短 TTL），防长会话撤权后继续写入。
        if isinstance(user_info, dict) and not is_fs_admin(user_info):
            try:
                from app.services.fs_share_access import refresh_acl_snapshot_if_stale

                await refresh_acl_snapshot_if_stale(user_info)
            except Exception:
                pass
        # 用 `is_runtime_path_writable` 而不是 `team_path_permission == "write"`：
        # 后者的 owner / admin 分支恒为 write，等于允许把 Office 文档直接写进
        # 团队回收站 `.trash` 与历史副本 `.versions`（review P2#10）。运行时判定里
        # 这两类目录是**所有人**（含管理员）都不可写的。
        if not is_runtime_path_writable(str(resolved_dir), user_info):
            raise DocumentPathError("你在该团队空间目录没有可编辑权限（只读、未授权或为回收站/历史目录）")
        raw_output = resolved_dir / clean_name
        if raw_output.is_symlink():
            raise DocumentPathError("输出文件路径不能是符号链接")
        output_path = raw_output.resolve()
        if not _path_under(output_path, resolved_dir):
            raise DocumentPathError("输出文件路径不安全")
        if not is_runtime_path_writable(str(output_path), user_info):
            raise DocumentPathError("你在该团队空间目录没有可编辑权限（只读、未授权或为回收站/历史目录）")
        return output_path

    workspace_root = Path(await resolve_workspace_root()).resolve()
    docs_dir = Path(
        resolve_user_docs_dir(
            root=str(workspace_root),
            user_id=user_id,
            user_name=user_name,
        )
    ).resolve()
    docs_dir.mkdir(parents=True, exist_ok=True)
    raw_output = docs_dir / clean_name
    if raw_output.is_symlink():
        raise DocumentPathError("输出文件路径不能是符号链接")
    output_path = raw_output.resolve()
    if not _path_under(output_path, docs_dir):
        raise DocumentPathError("输出文件路径不安全")
    return output_path


def _document_file_snapshot_matches(
    current: os.stat_result, expected: os.stat_result
) -> bool:
    return (
        stat.S_ISREG(current.st_mode)
        and current.st_dev == expected.st_dev
        and current.st_ino == expected.st_ino
        and current.st_size == expected.st_size
        and current.st_mtime_ns == expected.st_mtime_ns
    )


def _document_target_unchanged(
    target: str, expected_stat: os.stat_result | None
) -> bool:
    if expected_stat is None:
        return not os.path.lexists(target)
    try:
        current = os.lstat(target)
    except OSError:
        return False
    return _document_file_snapshot_matches(current, expected_stat)


def _discard_failed_document_backup(
    backup_path: str | None,
    target: str,
    expected_stat: os.stat_result | None,
) -> None:
    """写入未成功时只回收本次新建的重复备份；目标被他人改动则保留。"""
    if backup_path and _document_target_unchanged(target, expected_stat):
        try:
            os.unlink(backup_path)
        except OSError:
            logger.warning(
                "[document] 清理失败写入的新建历史副本失败: %s",
                backup_path,
                exc_info=True,
            )


@asynccontextmanager
async def team_document_write_transaction(output_path: Path) -> AsyncIterator[Path]:
    """Office 团队文件写入事务：写锁 → 备份 → 临时文件 → fsync → 原子替换。

    调用方在 ``async with`` 内写入 ``yield`` 出来的临时路径（而不是直接写最终路径）。
    只有调用方正常返回后才 ``os.replace`` 到目标路径；保存抛错时删除临时文件，并在
    目标未被其他写者改动的前提下回收本次新建的备份。非团队路径（个人 docs）保持
    原有直接写入语义，不做锁与备份。
    """
    from app.utils.fs_access import is_team_fs_path

    if not is_team_fs_path(str(output_path)):
        yield output_path
        return

    from app.utils.fs_versions import (
        VersionSourceChangedError,
        VersionsPathError,
        backup_team_file_before_overwrite,
        prune_team_file_versions,
    )
    from app.utils.team_write_guard import (
        TeamWriteLockError,
        assert_team_write_target_allowed,
        fsync_file,
        fsync_parent_directory,
        run_blocking_result_cancellation_safe,
        team_file_write_lock_async,
    )

    target = str(output_path)
    try:
        assert_team_write_target_allowed(target)
    except PermissionError as exc:
        raise DocumentPathError(str(exc)) from exc

    try:
        async with team_file_write_lock_async(target):
            try:
                target_stat = os.lstat(target)
            except FileNotFoundError:
                target_stat = None
            except OSError as exc:
                raise DocumentPathError(
                    f"无法检查团队输出文件状态，已放弃本次写入：{exc}"
                ) from exc
            if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
                raise DocumentPathError(
                    "目标团队文件已不是普通文件（或为符号链接），已放弃本次写入"
                )

            backup_path: str | None = None
            if target_stat is not None:
                try:
                    backup_path = await run_blocking_result_cancellation_safe(
                        backup_team_file_before_overwrite,
                        target,
                        prune=False,
                        expected_stat=target_stat,
                        on_cancelled_result=lambda result: (
                            _discard_failed_document_backup(
                                result, target, target_stat
                            )
                        ),
                    )
                except VersionSourceChangedError as exc:
                    raise DocumentPathError(
                        f"目标文件在写入前发生变化或为符号链接，已放弃本次写入：{exc}"
                    ) from exc
                except VersionsPathError as exc:
                    raise DocumentPathError(str(exc)) from exc
                except OSError as exc:
                    raise DocumentPathError(
                        f"无法保留覆盖前的历史副本，已放弃本次写入：{exc}"
                    ) from exc
                if not backup_path:
                    raise DocumentPathError(
                        "无法保留覆盖前的历史副本，已放弃本次写入。"
                    )

            tmp_name = ""
            replaced = False
            try:
                parent = os.path.dirname(target)
                try:
                    fd, tmp_name = tempfile.mkstemp(
                        dir=parent,
                        prefix=".office-write-",
                        suffix=output_path.suffix or ".tmp",
                    )
                    os.close(fd)
                except OSError as exc:
                    tmp_name = ""
                    raise DocumentPathError(
                        f"无法创建 Office 临时输出文件，已放弃本次写入：{exc}"
                    ) from exc
                yield Path(tmp_name)

                # 只有保存正常返回才走到这里。先 fsync 临时文件，再在替换前复核目标
                # 仍是进入事务时的那一份，避免覆盖别人刚写入的内容。
                try:
                    fsync_file(tmp_name)
                except OSError as exc:
                    raise DocumentPathError(
                        f"Office 临时文件落盘失败，已放弃本次写入：{exc}"
                    ) from exc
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
                        current = os.lstat(target)
                    except OSError as exc:
                        raise DocumentPathError(
                            f"目标文件在写入过程中已不可访问，已放弃本次写入：{exc}"
                        ) from exc
                    if not _document_file_snapshot_matches(current, target_stat):
                        raise DocumentPathError(
                            "目标文件在写入过程中被其他操作修改，已放弃本次写入"
                        )
                elif os.path.lexists(target):
                    raise DocumentPathError(
                        "目标文件在写入过程中已被其他操作创建，已放弃本次写入"
                    )
                os.replace(tmp_name, target)
                replaced = True
                tmp_name = ""
                fsync_parent_directory(target)
                if backup_path:
                    try:
                        await asyncio.to_thread(
                            prune_team_file_versions,
                            target,
                            protect={os.path.basename(backup_path)},
                        )
                    except Exception:  # noqa: BLE001 - 清理失败不影响已成功的写入
                        logger.warning(
                            "[document] 写入成功但清理团队文件旧历史失败: %s",
                            target,
                            exc_info=True,
                        )
            finally:
                if tmp_name:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                if backup_path and not replaced:
                    _discard_failed_document_backup(
                        backup_path, target, target_stat
                    )
    except TeamWriteLockError as exc:
        raise DocumentPathError(
            f"无法获取团队空间写锁，已放弃本次写入：{exc}"
        ) from exc
