"""Personal skill publication snapshots and platform materialization."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import desc, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.upload_limits import SKILL_PACKAGE_MAX_BYTES, SKILL_PACKAGE_MAX_MB
from app.models.permission import ResourcePermission, UserRoleRelation
from app.models.skill_publication import SkillPublication, SkillPublicationVersion
from app.models.user import User
from app.services.ai.skill_resolver import (
    get_user_personal_skills_dir,
    resolve_personal_skill_dir,
)
from app.services.portal_notification_service import PortalNotificationService
from app.services.skill_rename_service import SkillRenameError, validate_skill_id
from app.utils.skill_metadata import parse_skill_frontmatter

logger = logging.getLogger(__name__)

# 发布/提交审核要对整个技能目录做快照：单文件上限跟导入包一致，
# 总量按解压后 5 倍余量——技能包压缩比普遍很高，按压缩包大小卡会误伤。
MAX_FILE_SIZE = SKILL_PACKAGE_MAX_BYTES
MAX_SNAPSHOT_SIZE = 5 * SKILL_PACKAGE_MAX_BYTES
MAX_SNAPSHOT_MB = MAX_SNAPSHOT_SIZE // (1024 * 1024)


@dataclass(frozen=True)
class SnapshotStats:
    content_sha256: str
    file_count: int
    total_size: int


@dataclass(frozen=True)
class SnapshotInfo(SnapshotStats):
    snapshot_path: str
    source_path: str
    publication_id: str
    version_number: int


@dataclass(frozen=True)
class MaterializeResult:
    materialized_path: str
    content_sha256: str
    file_count: int
    total_size: int
    backup_path: str | None = None


_DEFERRED_DISK_ACTIONS_KEY = "_nanzi_deferred_disk_actions"
_DEFERRED_DISK_HOOKS_INSTALLED_KEY = "_nanzi_deferred_disk_hooks_installed"


def _on_deferred_disk_commit(sess: Any) -> None:
    actions = sess.info.pop(_DEFERRED_DISK_ACTIONS_KEY, None) or []
    for on_commit, _on_rollback in actions:
        if on_commit is not None:
            try:
                on_commit()
            except Exception:
                logger.warning("[SkillPublication] after_commit 磁盘清理失败", exc_info=True)


def _on_deferred_disk_rollback(sess: Any) -> None:
    actions = sess.info.pop(_DEFERRED_DISK_ACTIONS_KEY, None) or []
    for _on_commit, on_rollback in reversed(actions):
        if on_rollback is not None:
            try:
                on_rollback()
            except Exception:
                logger.warning("[SkillPublication] after_rollback 磁盘回滚失败", exc_info=True)


def _defer_disk_action(
    session: AsyncSession,
    *,
    on_commit: Any = None,
    on_rollback: Any = None,
) -> None:
    """将不可逆磁盘清理/回滚绑定到 SQLAlchemy 真实事务的 commit/rollback 钩子。

    - 真实 AsyncSession（带 sync_session）：通过 ``sync_session.info`` 队列按 session
      仅注册一次常驻监听器，绝不在事件回调内 ``event.remove``（SQLAlchemy 2.x 内部用
      deque 迭代监听器，回调中 remove 会触发 ``RuntimeError: deque mutated during iteration``）；
    - 轻量假 Session（单元测试无 sync_session）：降级为立即执行 on_commit。
    """
    sync_session = getattr(session, "sync_session", None)
    if sync_session is None or not isinstance(getattr(sync_session, "info", None), dict):
        if on_commit is not None:
            on_commit()
        return

    info = sync_session.info
    if not info.get(_DEFERRED_DISK_HOOKS_INSTALLED_KEY):
        from sqlalchemy import event

        event.listen(sync_session, "after_commit", _on_deferred_disk_commit)
        event.listen(sync_session, "after_rollback", _on_deferred_disk_rollback)
        info[_DEFERRED_DISK_HOOKS_INSTALLED_KEY] = True

    info.setdefault(_DEFERRED_DISK_ACTIONS_KEY, []).append((on_commit, on_rollback))


def _restore_materialized_backup(target_path: str, backup_path: str | None) -> None:
    """将 approve_publication 期间新落地的目录回滚到原备份（首次发布则删新目录）。"""
    try:
        if os.path.islink(target_path):
            os.unlink(target_path)
        elif os.path.isdir(target_path):
            shutil.rmtree(target_path, ignore_errors=True)
    except OSError:
        logger.warning("[SkillPublication] 回滚删除新物化目录失败: %s", target_path, exc_info=True)
    if backup_path and os.path.lexists(backup_path):
        try:
            os.replace(backup_path, target_path)
        except OSError:
            logger.warning(
                "[SkillPublication] 还原旧线上平台目录失败 backup=%s target=%s",
                backup_path,
                target_path,
                exc_info=True,
            )


class PublicationNotFoundError(LookupError):
    pass


class PublicationConflictError(RuntimeError):
    pass


def publication_snapshot_root() -> str:
    """Return the durable snapshot root beside the configured platform skills root."""

    root = os.path.join(os.path.dirname(os.path.abspath(settings.SKILLS_DIR)), "skill_publication_snapshots")
    os.makedirs(root, mode=0o700, exist_ok=True)
    return root


def _validate_skill_id(skill_id: str) -> None:
    """校验技能 ID（格式/长度/保留字），口径收敛到 skill_rename_service.validate_skill_id。

    此前这里是第三份正则（无长度上限、无保留字），与端点/重命名两处口径漂移时，同一个 ID
    可能在端点上合法、在发布服务里非法（或反过来），报错时机取决于用户走了哪条路。
    """
    try:
        validate_skill_id(skill_id)
    except SkillRenameError as exc:
        raise ValueError(str(exc)) from exc


def _assert_inside(root: str, path: str) -> None:
    """拒绝对 root 之外的路径操作；同时解析软链接，避免词法路径看似在根内。"""

    real_root = os.path.realpath(root)
    real_path = os.path.realpath(path)
    try:
        inside = os.path.commonpath([real_root, real_path]) == real_root
    except ValueError as exc:
        raise ValueError("skill path escapes root") from exc
    if not inside:
        raise ValueError("skill path escapes root")


def _is_inside(root: str, path: str) -> bool:
    """非抛出版本：用于「不可信的记录位置」，越界时跳过而不是中断整个操作。"""
    try:
        _assert_inside(root, path)
    except ValueError:
        return False
    return True


def _walk_files(root: str):
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise ValueError("skill snapshot root does not exist")

    for current, dirnames, filenames in os.walk(root_path, followlinks=False):
        current_path = Path(current)
        dirnames[:] = sorted(dirnames)
        filenames[:] = sorted(filenames)
        for name in [*dirnames, *filenames]:
            if name.startswith("."):
                raise ValueError("hidden files are not publishable")
            path = current_path / name
            if path.is_symlink():
                raise ValueError("symlink files are not publishable")
            _assert_inside(str(root_path), str(path))
        for name in filenames:
            yield current_path / name


def validate_snapshot_tree(root: str) -> SnapshotStats:
    """Validate a skill tree and calculate a deterministic content fingerprint."""

    # 快照根自身也必须检查：Path.resolve() 会把根软链解析到目标目录，
    # 后续逐项校验只看「解引用后的根」与子项，于是根软链可把根外目录整棵复制走。
    if os.path.islink(str(root)):
        raise ValueError("snapshot root must not be a symlink")
    root_path = Path(root).resolve()
    skill_md = root_path / "SKILL.md"
    if not skill_md.is_file() or skill_md.is_symlink():
        raise ValueError("SKILL.md is required")

    hasher = hashlib.sha256()
    file_count = 0
    total_size = 0
    files = sorted(_walk_files(str(root_path)), key=lambda path: path.relative_to(root_path).as_posix())
    for path in files:
        size = path.stat().st_size
        if size > MAX_FILE_SIZE:
            raise ValueError(f"skill file exceeds {SKILL_PACKAGE_MAX_MB}MB")
        total_size += size
        if total_size > MAX_SNAPSHOT_SIZE:
            raise ValueError(f"skill snapshot exceeds {MAX_SNAPSHOT_MB}MB")
        relative = path.relative_to(root_path).as_posix().encode("utf-8")
        hasher.update(relative)
        hasher.update(b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)
        file_count += 1
    return SnapshotStats(hasher.hexdigest(), file_count, total_size)


def copy_tree_contents(source: Path, target: Path) -> None:
    """把技能目录内容复制到 target（target 需已存在或可创建）。

    发布快照与点对点分享快照共用这一份实现。两处都必须拒绝符号链接：
    快照会被复制进别人的个人技能目录，跟随链接会把技能目录之外的任意文件
    （例如密钥、其它用户的技能）一并带过去。
    """
    if source.is_symlink():
        raise ValueError("symlink files are not publishable")
    target.mkdir(parents=True, exist_ok=True)
    for entry in sorted(source.iterdir(), key=lambda item: item.name):
        destination = target / entry.name
        if entry.is_symlink():
            raise ValueError("symlink files are not publishable")
        if entry.is_dir():
            shutil.copytree(entry, destination, symlinks=False)
        else:
            shutil.copy2(entry, destination)


# 兼容旧引用（本模块历史调用与外部可能仍在用私有名）
_copy_tree_contents = copy_tree_contents


def create_personal_skill_snapshot(
    *,
    user: dict[str, Any],
    skill_id: str,
    publication_id: str,
    version_number: int,
) -> SnapshotInfo:
    """Copy the current personal skill into an immutable, validated snapshot."""

    _validate_skill_id(skill_id)
    if not publication_id or int(version_number) < 1:
        raise ValueError("invalid publication version")
    personal_root = get_user_personal_skills_dir(user)
    if not personal_root:
        raise ValueError("user workspace is unavailable")
    # 兼容历史遗留的 .seed 布局（发布对象也是存量技能）
    source_path = resolve_personal_skill_dir(
        personal_root, skill_id
    ) or os.path.abspath(os.path.join(personal_root, skill_id))
    _assert_inside(personal_root, source_path)
    if os.path.islink(source_path):
        raise ValueError("symlink files are not publishable")
    if not os.path.isdir(source_path):
        raise FileNotFoundError("personal skill does not exist")
    stats = validate_snapshot_tree(source_path)

    publication_root = Path(publication_snapshot_root()) / publication_id
    publication_root.mkdir(parents=True, exist_ok=True)
    destination = publication_root / f"v{int(version_number)}"
    if destination.exists():
        raise FileExistsError("publication snapshot already exists")
    temporary = Path(tempfile.mkdtemp(prefix=f".v{int(version_number)}-", dir=str(publication_root)))
    try:
        _copy_tree_contents(Path(source_path), temporary)
        copied_stats = validate_snapshot_tree(str(temporary))
        if copied_stats != stats:
            raise ValueError("snapshot changed while copying")
        os.replace(str(temporary), str(destination))
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return SnapshotInfo(
        snapshot_path=str(destination),
        source_path=source_path,
        publication_id=publication_id,
        version_number=int(version_number),
        content_sha256=stats.content_sha256,
        file_count=stats.file_count,
        total_size=stats.total_size,
    )


def _validate_platform_skill_id(platform_skill_id: str) -> None:
    _validate_skill_id(platform_skill_id)


def _write_platform_metadata(
    skill_dir: Path,
    *,
    platform_skill_id: str,
    version_number: int,
    publication_id: str | None = None,
) -> None:
    skill_md = skill_dir / "SKILL.md"
    content = skill_md.read_text(encoding="utf-8")
    # UTF-8 BOM 会让严格 frontmatter 正则匹配不到 `^---`，走 else 分支再补一份
    # frontmatter，发布后的 SKILL.md 就出现「双 Frontmatter」。读入即剥离 BOM。
    content = content.lstrip("\ufeff")
    metadata = [
        f"platform_skill_id: {platform_skill_id}",
        f"publication_version: {int(version_number)}",
        # 审核通过是平台有意的「上架」动作，落库必须可用。此前原样保留源技能的
        # enabled，于是作者若禁用了自己的私有副本，发布出来的平台技能默认禁用：
        # 审核双方都看到「已通过并发布」，运行时却谁都加载不到。
        "enabled: true",
    ]
    if publication_id:
        metadata.append(f"publication_id: {publication_id}")
    # 与技能列表/预铺同一口径：自带的严格正则把「闭合 --- 在文件末尾」当成没有
    # frontmatter，于是走 else 分支**再补一份**，发布出来的 SKILL.md 会出现两个 frontmatter
    # 块，第二块（真正的 name/description）被当成正文，技能名退化回目录名。
    from app.utils.skill_metadata import (
        SKILL_FRONTMATTER_PATTERN,
        _atomic_write_text,
        _frontmatter_root_indent,
        _frontmatter_strip_root_indent,
        _is_top_level_frontmatter_key,
    )

    managed_keys = ("platform_skill_id", "publication_version", "publication_id", "enabled")
    match = SKILL_FRONTMATTER_PATTERN.match(content)
    if match:
        block = match.group(1) or ""
        base_indent = _frontmatter_root_indent(block)
        frontmatter = []
        for raw_line in block.splitlines():
            line = _frontmatter_strip_root_indent(raw_line, base_indent)
            # 只清理顶层键（兼容 `key : value` 写法）：嵌套 YAML 子块里的同名键
            # （例如 metadata:\n  enabled: false）不是平台元数据，不能顺手删掉。
            if not any(_is_top_level_frontmatter_key(line, key) for key in managed_keys):
                frontmatter.append(line)
        frontmatter_text = "\n".join([*frontmatter, *metadata])
        replacement = f"---\n{frontmatter_text}\n---\n"
        _atomic_write_text(str(skill_md), replacement + content[match.end():])
    else:
        metadata_text = "\n".join(metadata)
        _atomic_write_text(str(skill_md), f"---\n{metadata_text}\n---\n\n{content}")


class SnapshotFileError(ValueError):
    """审核快照内文件访问被拒绝（不存在、非文本、过大或越界）。"""


#: 审核预览允许的文本扩展名（可执行脚本同样要能看，否则等于没审）
SNAPSHOT_PREVIEW_EXTENSIONS = frozenset(
    {
        ".md", ".markdown", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
        ".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".sql",
        ".csv", ".tsv", ".env", ".html", ".htm", ".css", ".xml", ".rst",
    }
)

#: 单个预览文件的大小上限
SNAPSHOT_PREVIEW_MAX_BYTES = 1024 * 1024


def resolve_snapshot_file(snapshot_root: str, relative_path: str) -> str:
    """把审核快照内的相对路径解析为**确定落在快照目录内**的真实文件路径。

    审核面板需要逐个打开包内文件（``scripts/*.py`` 这类可执行内容也在其中），因此
    这里必须自己把关：``realpath`` 解析完成后再比对前缀，软链接指到快照外也会被拒；
    同时限制为文本扩展名与单文件大小，避免把快照当任意文件读取器或 OOM 入口。

    raises SnapshotFileError: 路径越界、文件不存在、非文本或超出大小上限。
    """
    if not snapshot_root or not os.path.isdir(snapshot_root):
        raise SnapshotFileError("发布快照不存在或已被清理")

    root = os.path.realpath(snapshot_root)
    raw = str(relative_path or "").strip()
    if not raw:
        raise SnapshotFileError("缺少文件路径")
    if os.path.isabs(raw):
        raise SnapshotFileError("只允许快照内的相对路径")

    candidate = os.path.realpath(os.path.join(root, raw))
    if candidate != root and not candidate.startswith(root + os.sep):
        raise SnapshotFileError("非法的文件路径")
    if not os.path.isfile(candidate):
        raise SnapshotFileError("文件不存在")

    _, ext = os.path.splitext(candidate.lower())
    if ext not in SNAPSHOT_PREVIEW_EXTENSIONS:
        raise SnapshotFileError("该文件类型不支持在线预览")
    if os.path.getsize(candidate) > SNAPSHOT_PREVIEW_MAX_BYTES:
        raise SnapshotFileError("单个文件超出 1MB 预览上限")
    return candidate


def read_snapshot_text_file(snapshot_root: str, relative_path: str) -> str:
    """按 :func:`resolve_snapshot_file` 的约束读取快照内文本文件内容。"""
    candidate = resolve_snapshot_file(snapshot_root, relative_path)
    with open(candidate, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def cleanup_publication_snapshot(snapshot_path: str | None) -> None:
    """删除某个**已终结**版本（驳回 / 撤销 / 下架）的物化快照目录，尽力而为。

    这三条路径上的快照都不会再被任何流程使用：``approve_publication`` 只接受 ``PENDING``
    版本，作者重新提交时 ``create_personal_skill_snapshot`` 会为新版本号重新物化一份。
    此前从不清理，于是每驳回/撤销一次就在快照根下留一份 20MB 级的孤儿副本，长期只增不减。

    **不动 approve 之后的目录**：已发布版本的快照是重新物化的唯一来源（下架后重新上架、
    版本回溯都靠它），删除等于把平台技能变成不可恢复的空中楼阁。

    安全约束：目标必须严格位于 :func:`publication_snapshot_root` 之下且不等于该根目录本身
    （防目录穿越 / 误删整个快照库）；越界只记日志不抛异常——清理是收尾动作，不能反过来让
    驳回/撤销失败。``skill_publication_versions.snapshot_path`` 列是 NOT NULL，故保留原值
    作为历史记录（该目录此后不再存在，读取侧已按 ``os.path.isdir`` 兜底）。
    """
    if not snapshot_path:
        return
    try:
        root = os.path.realpath(publication_snapshot_root())
        target = os.path.realpath(str(snapshot_path))
        if target == root or not target.startswith(root + os.sep):
            logger.warning("[SkillPublication] 拒绝清理快照根之外的目录: %s", snapshot_path)
            return
        if os.path.isdir(target):
            shutil.rmtree(target)
            # 该 publication 下已无任何版本快照时，顺手收掉空壳目录
            parent = os.path.dirname(target)
            if parent.startswith(root + os.sep) and os.path.isdir(parent) and not os.listdir(parent):
                os.rmdir(parent)
    except OSError as exc:  # pragma: no cover - 仅日志
        logger.warning("[SkillPublication] 快照目录清理失败 %s: %s", snapshot_path, exc)


def remove_materialized_skill(
    *, platform_skill_id: str, materialized_path: str | None = None
) -> list[str]:
    """删除已物化的平台技能目录，返回真正被删掉的路径列表。

    两个都删、都不容越界：
    1. ``materialized_path``（发布时记录的位置，可能是历史遗留的别处）；
    2. ``SKILLS_DIR/<platform_skill_id>``（当前约定位置）。

    只按记录删会漏掉「记录为空」的旧数据（那时还没写 ``materialized_path``）；只按约定
    位置删又会漏掉历史遗留布局，因此两者都删。路径先过 ``_validate_skill_id`` 与
    ``_assert_inside``，任何一步越界都直接抛异常——这是删除操作，宁可失败也不能删到
    技能库之外。
    """
    _validate_skill_id(platform_skill_id)
    skills_root = os.path.abspath(settings.SKILLS_DIR)
    candidates = [os.path.abspath(os.path.join(skills_root, platform_skill_id))]
    if materialized_path:
        recorded = os.path.abspath(str(materialized_path))
        # 记录位置是**库里的字符串**，属于不可信输入：
        # ① 越界（历史部署换过 SKILLS_DIR、或数据被改过）→ 跳过，绝不能删库外的目录；
        # ② 目录名与技能 ID 不一致 → 说明它指的是**另一个**技能，跟着删就是连坐误删。
        # 两种情况都只跳过 + 告警：一条陈旧记录不该让管理员的「下架」整体失败，
        # 约定位置（SKILLS_DIR/<id>）仍然照删，运行时看到的公共技能照样消失。
        if _is_inside(skills_root, recorded) and os.path.basename(recorded) == platform_skill_id:
            candidates.append(recorded)
        else:
            logger.warning(
                "[SkillPublication] 跳过不可信的物化记录: %s (技能 %s，技能库 %s)",
                recorded,
                platform_skill_id,
                skills_root,
            )
    # 先整体校验、再动手删除：任何一条越界都必须在删掉第一条之前失败，避免「删了一半」
    for target in candidates:
        _assert_inside(skills_root, target)
        if target == skills_root:  # 纵深防御：白名单之外再挡一次「删整库」
            raise ValueError("skill path escapes root")
    removed: list[str] = []
    for target in candidates:
        if os.path.isdir(target):
            shutil.rmtree(target)
            removed.append(target)
    return removed


def materialize_snapshot(
    *,
    snapshot_path: str,
    platform_skill_id: str,
    version_number: int,
    publication_id: str | None = None,
    keep_backup: bool = False,
) -> MaterializeResult:
    """Atomically replace the active platform directory with a snapshot."""

    _validate_platform_skill_id(platform_skill_id)
    stats = validate_snapshot_tree(snapshot_path)
    skills_root = Path(os.path.abspath(settings.SKILLS_DIR))
    skills_root.mkdir(parents=True, exist_ok=True)
    target = skills_root / platform_skill_id
    staged = Path(tempfile.mkdtemp(prefix=f".{platform_skill_id}-", dir=str(skills_root)))
    backup: Path | None = None
    # ``replaced`` 记录"新内容是否已经就位"。只有它为 True 时才能删 ``target``：
    # 此前不管是哪一步失败都无条件 ``rmtree(target)``，于是**准备阶段**（拷快照、校验、
    # 甚至 ``os.replace(target, backup)`` 本身）失败都会把**正在线上服务的**平台技能目录
    # 删掉——审核这次通过失败，代价是线上技能消失，且没有备份可恢复。
    replaced = False
    try:
        _copy_tree_contents(Path(snapshot_path), staged)
        copied_stats = validate_snapshot_tree(str(staged))
        if copied_stats != stats:
            raise ValueError("materialized skill changed while copying")
        # 在目录原子切换上线之前写入平台元数据，避免并发读窗口看到旧/半截 SKILL.md
        _write_platform_metadata(
            staged,
            platform_skill_id=platform_skill_id,
            version_number=version_number,
            publication_id=publication_id,
        )
        if os.path.lexists(str(target)):
            backup = skills_root / f".{platform_skill_id}.backup-{uuid.uuid4().hex}"
            os.replace(str(target), str(backup))
        os.replace(str(staged), str(target))
        replaced = True
        if backup is not None and not keep_backup:
            shutil.rmtree(backup, ignore_errors=True)
            backup = None
    except Exception:
        shutil.rmtree(staged, ignore_errors=True)
        if replaced and os.path.lexists(str(target)):
            # 只清理"我们自己刚放上去的那一份"，随后把备份放回原位
            if os.path.islink(str(target)):
                os.unlink(str(target))
            else:
                shutil.rmtree(target, ignore_errors=True)
        if backup is not None and os.path.lexists(str(backup)):
            os.replace(str(backup), str(target))
        raise
    return MaterializeResult(
        materialized_path=str(target),
        content_sha256=stats.content_sha256,
        file_count=stats.file_count,
        total_size=stats.total_size,
        backup_path=str(backup) if backup is not None else None,
    )


def _user_id(user: dict[str, Any]) -> int:
    try:
        return int(user.get("user_id") or user.get("id"))
    except (TypeError, ValueError):
        raise ValueError("invalid user id")


def _meta_for_personal_skill(*, user: dict[str, Any], skill_id: str) -> dict[str, str]:
    personal_root = get_user_personal_skills_dir(user)
    if not personal_root:
        raise ValueError("user workspace is unavailable")
    skill_dir = resolve_personal_skill_dir(personal_root, skill_id) or os.path.join(
        personal_root, skill_id
    )
    if not os.path.isdir(skill_dir) or not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        raise FileNotFoundError("personal skill does not exist or is missing SKILL.md")
    return parse_skill_frontmatter(skill_id, os.path.join(skill_dir, "SKILL.md"))


def _platform_skill_id(name: str, publication_id: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.lower()).strip("-") or "skill"
    return f"public-{slug[:80]}-{publication_id.replace('-', '')[:8]}"


def _publication_payload(publication: SkillPublication, version: SkillPublicationVersion | None) -> dict[str, Any]:
    effective_status = publication.status
    # REVOKED 是「管理员下架」：作者必须看到「已下架」+ 下架原因，而不是继续显示「已发布」。
    if version is not None and version.status in {"REJECTED", "WITHDRAWN", "REVOKED"}:
        effective_status = version.status
    # 下架字段用 getattr 读取：DB 列一定存在，但轻量对象/单测替身可能没有这几个新列，
    # 不能因为少一个审计字段就让整个发布列表 500。
    revoked_at = getattr(publication, "revoked_at", None)
    return {
        "publication_id": publication.id,
        "version_id": version.id if version else None,
        "skill_id": publication.source_personal_skill_id,
        "platform_skill_id": publication.platform_skill_id,
        "name": publication.name,
        "description": publication.description or "",
        "publication_status": effective_status,
        "version_number": version.version_number if version else publication.current_version,
        "version_status": version.status if version else None,
        "current_public_version": publication.current_version,
        "pending_version": version.version_number if version and version.status == "PENDING" else None,
        "last_review_comment": version.review_comment if version else None,
        "content_sha256": version.content_sha256 if version else None,
        "withdrawn_by": version.withdrawn_by if version else None,
        "withdrawn_at": version.withdrawn_at.isoformat() if version and version.withdrawn_at else None,
        "revoked_by": getattr(publication, "revoked_by", None),
        "revoked_at": revoked_at.isoformat() if revoked_at else None,
    }


async def _versions_for_publication(session: AsyncSession, publication_id: str) -> list[SkillPublicationVersion]:
    result = await session.execute(
        select(SkillPublicationVersion)
        .where(SkillPublicationVersion.publication_id == publication_id)
        .order_by(desc(SkillPublicationVersion.version_number))
    )
    return list(result.scalars().all())


async def _skill_publication_reviewer_ids(session: AsyncSession) -> list[int]:
    direct_reviewer_ids = select(ResourcePermission.user_id).where(
        ResourcePermission.resource_type == "element",
        ResourcePermission.resource_id == "element:skills:admin",
        ResourcePermission.enabled.is_(True),
        ResourcePermission.user_id.is_not(None),
        ResourcePermission.user_id > 0,
    )
    role_reviewer_ids = (
        select(UserRoleRelation.user_id)
        .join(ResourcePermission, ResourcePermission.role_id == UserRoleRelation.role_id)
        .where(
            ResourcePermission.resource_type == "element",
            ResourcePermission.resource_id == "element:skills:admin",
            ResourcePermission.enabled.is_(True),
            ResourcePermission.role_id.is_not(None),
            ResourcePermission.role_id > 0,
        )
    )
    result = await session.execute(
        select(User.id)
        .where(
            User.status == 1,
            or_(
                User.role == "admin",
                User.id.in_(direct_reviewer_ids),
                User.id.in_(role_reviewer_ids),
            ),
        )
        .order_by(User.id.asc())
    )
    return [int(user_id) for user_id in result.scalars().all()]


async def notify_skill_publication_reviewers(
    session: AsyncSession,
    *,
    publication: SkillPublication,
    version: SkillPublicationVersion,
    submitted_by: dict[str, Any],
) -> None:
    reviewer_ids = await _skill_publication_reviewer_ids(session)
    submitter_name = str(
        submitted_by.get("real_name")
        or submitted_by.get("user_name")
        or submitted_by.get("user_id")
        or "用户"
    )
    for reviewer_id in reviewer_ids:
        await PortalNotificationService.create(
            session,
            user_id=reviewer_id,
            title=f"技能发布待审核：{publication.name}",
            content=(
                f"用户 {submitter_name} 提交了个人技能「{publication.name}」"
                f" v{version.version_number}，请前往技能工作台的“待审核”Tab 处理。"
            ),
            level="info",
            category="skill_publication",
            resource_type="skill_publication",
            resource_id=version.id,
            metadata={
                "action": "open_skill_publication_review",
                "publication_id": publication.id,
                "version_id": version.id,
                "version_number": version.version_number,
            },
        )


async def withdraw_personal_skill_publication(
    session: AsyncSession,
    *,
    user: dict[str, Any],
    skill_id: str,
) -> dict[str, Any]:
    """Withdraw the current user's pending publication without deleting its audit record."""

    user_id = _user_id(user)
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(
            SkillPublication.source_user_id == user_id,
            SkillPublication.source_personal_skill_id == skill_id,
        )
        .order_by(desc(SkillPublicationVersion.version_number))
        # 行锁：两个并发的撤销/提交不会各自读到 PENDING 再双双写状态
        .with_for_update()
    )
    row = result.first()
    if not row:
        raise PublicationNotFoundError("publication not found")
    version, publication = row
    if version.status != "PENDING":
        raise PublicationConflictError("publication version is no longer pending")

    version.status = "WITHDRAWN"
    version.withdrawn_by = user_id
    version.withdrawn_at = datetime.now()
    if publication.current_version is None:
        publication.status = "UNPUBLISHED"
    else:
        publication.status = "PUBLISHED"
    publication.updated_at = datetime.now()
    await session.flush()
    # 撤销后该快照再无用途（重新提交会为新版本号重新物化），顺手清掉，避免孤儿副本堆积。
    # 绑定到真实事务 after_commit：DB 回滚时快照保留，不会把仍为 PENDING 的记录弄成坏快照。
    snapshot_to_clean = getattr(version, "snapshot_path", None)
    _defer_disk_action(
        session,
        on_commit=lambda path=snapshot_to_clean: cleanup_publication_snapshot(path),
    )
    return _publication_payload(publication, version)


async def submit_personal_skill(session: AsyncSession, *, user: dict[str, Any], skill_id: str) -> dict[str, Any]:
    """Create a pending immutable snapshot for the current user's personal skill."""

    user_id = _user_id(user)
    # 首次提交时下面的谱系 SELECT ... FOR UPDATE 查不到行，零行不产生锁；两个并发
    # 首次提交仍会各建一条谱系。先锁始终存在的作者 User 行，作为该用户所有
    # 发布/分享变更的统一串行化点（不依赖新加的数据库唯一约束）。
    await session.execute(
        select(User.id).where(User.id == user_id).with_for_update()
    )
    meta = _meta_for_personal_skill(user=user, skill_id=skill_id)
    publication_result = await session.execute(
        select(SkillPublication)
        .where(
            SkillPublication.source_user_id == user_id,
            SkillPublication.source_personal_skill_id == skill_id,
        )
        .order_by(desc(SkillPublication.updated_at))
        # 并发提交同一谱系时串行化：否则两个请求都先读「暂无 PENDING」并各自算出
        # 同一个 vN，一个快照目录被另一个 os.replace 覆盖，或版本号撞唯一键后留下
        # 一份没有 DB 记录的孤儿快照，之后用户永远卡在「快照已存在」。
        .with_for_update()
    )
    publication = publication_result.scalars().first()
    if publication is None:
        publication = SkillPublication(
            id=str(uuid.uuid4()),
            source_user_id=user_id,
            source_personal_skill_id=skill_id,
            name=meta.get("name") or skill_id,
            description=meta.get("description") or "",
            status="PENDING",
        )
        session.add(publication)
        await session.flush()
    else:
        publication.name = meta.get("name") or publication.name or skill_id
        publication.description = meta.get("description") or publication.description or ""

    versions = await _versions_for_publication(session, publication.id)
    pending = next((version for version in versions if version.status == "PENDING"), None)
    source_root = get_user_personal_skills_dir(user)
    if not source_root:
        raise ValueError("user workspace is unavailable")
    resolved_source = resolve_personal_skill_dir(source_root, skill_id) or os.path.join(
        source_root, skill_id
    )
    source_stats = validate_snapshot_tree(resolved_source)
    if pending is not None:
        if pending.content_sha256 == source_stats.content_sha256:
            return _publication_payload(publication, pending)
        raise PublicationConflictError("a different publication version is already pending")

    next_version = (max((version.version_number for version in versions), default=0) + 1)
    snapshot = create_personal_skill_snapshot(
        user=user,
        skill_id=skill_id,
        publication_id=publication.id,
        version_number=next_version,
    )
    # 快照已落盘但后续 DB 写入 / 通知任一步失败时，事务会回滚而目录不会自动消失；
    # 不清理就会把 vN 永久占住（create_personal_skill_snapshot 遇到目录已存在会抛
    # FileExistsError），作者之后再也提交不了这个技能。
    snapshot_needs_rollback = False
    try:
        snapshot_needs_rollback = True
        version = SkillPublicationVersion(
            id=str(uuid.uuid4()),
            publication_id=publication.id,
            version_number=next_version,
            status="PENDING",
            snapshot_path=snapshot.snapshot_path,
            content_sha256=snapshot.content_sha256,
            file_count=snapshot.file_count,
            total_size=snapshot.total_size,
            submitted_by=user_id,
        )
        session.add(version)
        # 已经上线过的谱系重新提交新版本时，**线上版本仍然在线**（current_version 非空），
        # publication.status 必须保持 PUBLISHED：此前无条件写 PENDING，会让「下架」彻底不可用
        # ——下架要求 status=PUBLISHED，管理端的可下架列表也只列 PUBLISHED，于是作者提交一次
        # 新版本，管理员就再也下架不了正在线上服务的那一版（真实故障）。是否有待审版本由
        # **版本行**表达（payload.pending_version / version_status），不靠这条汇总状态。
        publication.status = "PUBLISHED" if publication.current_version else "PENDING"
        await session.flush()
        await notify_skill_publication_reviewers(
            session,
            publication=publication,
            version=version,
            submitted_by=user,
        )
        snapshot_needs_rollback = False
    except Exception:
        if snapshot_needs_rollback:
            cleanup_publication_snapshot(snapshot.snapshot_path)
        raise
    # 即使函数内 flush/通知都成功，外层请求 commit() 仍可能回滚：绑定 after_rollback
    # 回收新建快照目录，防止残留 vN 目录导致作者后续重新提交永久报 409。
    _defer_disk_action(
        session,
        on_rollback=lambda p=snapshot.snapshot_path: cleanup_publication_snapshot(p),
    )
    return _publication_payload(publication, version)


async def list_my_publication_summaries(
    session: AsyncSession,
    *,
    user_id: int,
    skill_ids: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    query = (
        select(SkillPublication)
        .where(SkillPublication.source_user_id == int(user_id))
        # 与 get_publication_history 同一口径：重复谱系时稳定取最近更新的那条
        .order_by(desc(SkillPublication.updated_at))
    )
    if skill_ids:
        query = query.where(SkillPublication.source_personal_skill_id.in_(skill_ids))
    result = await session.execute(query)
    summaries: dict[str, dict[str, Any]] = {}
    for publication in result.scalars().all():
        # 查询按 updated_at DESC 排序：同类历史脏数据（同一作者+技能存在多条谱系）时
        # 必须保留最新那条，setdefault 让第一条（最新）胜出；覆盖写会把旧谱系的
        # 状态盖掉新谱系，前端看到的发布状态/版本号全部错位。
        if publication.source_personal_skill_id in summaries:
            continue
        versions = await _versions_for_publication(session, publication.id)
        latest = versions[0] if versions else None
        summaries.setdefault(
            publication.source_personal_skill_id,
            _publication_payload(publication, latest),
        )
    return summaries


async def list_pending_publications(session: AsyncSession) -> list[dict[str, Any]]:
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(SkillPublicationVersion.status == "PENDING")
        .order_by(SkillPublicationVersion.submitted_at.asc())
    )
    return [_publication_payload(publication, version) for version, publication in result.all()]


async def get_publication_version(
    session: AsyncSession,
    *,
    version_id: str,
    include_snapshot: bool = False,
) -> dict[str, Any]:
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(SkillPublicationVersion.id == version_id)
    )
    row = result.first()
    if not row:
        raise PublicationNotFoundError("publication version not found")
    version, publication = row
    payload = _publication_payload(publication, version)
    payload.update(
        {
            "snapshot_path": version.snapshot_path if include_snapshot else None,
            "file_count": version.file_count,
            "total_size": version.total_size,
            "submitted_by": version.submitted_by,
            "submitted_at": version.submitted_at.isoformat() if version.submitted_at else None,
            "reviewed_by": version.reviewed_by,
            "reviewed_at": version.reviewed_at.isoformat() if version.reviewed_at else None,
            "review_comment": version.review_comment,
            "materialized_path": version.materialized_path,
        }
    )
    return payload


async def approve_publication(
    session: AsyncSession,
    *,
    version_id: str,
    reviewer: dict[str, Any],
) -> dict[str, Any]:
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(SkillPublicationVersion.id == version_id)
        # 行锁：两位审核人同时点"通过"时，第二个必须等第一个提交后再读，
        # 从而看到 APPROVED 并得到 409，而不是也去物化一遍（两份新目录 + 状态互相覆盖）
        .with_for_update()
    )
    row = result.first()
    if not row:
        raise PublicationNotFoundError("publication version not found")
    version, publication = row
    if version.status != "PENDING":
        raise PublicationConflictError("publication version is no longer pending")
    reviewer_id = _user_id(reviewer)
    platform_id = publication.platform_skill_id or _platform_skill_id(publication.name, publication.id)

    # 复用 platform_skill_id 前先确认同名平台目录不是别人的技能。只靠 DB 唯一索引
    # 挡不住「同名目录已由人工/旧流程放进技能库」的情况：materialize 会把它整份替换，
    # 发布完别人在线的技能就静默消失了。目录 SKILL.md 里的 platform_skill_id /
    # publication_id 匹配本谱系才允许复用；无元数据时再查有没有其它谱系占用该 ID。
    existing_target = Path(os.path.abspath(settings.SKILLS_DIR)) / platform_id
    if os.path.lexists(str(existing_target)):
        conflict = _platform_skill_dir_belongs_to_other_lineage(
            existing_target,
            platform_skill_id=platform_id,
            publication_id=publication.id,
        )
        if conflict is None:
            # 目录存在且无谱系元数据（常见于管理员手工创建、ZIP 导入或内置平台技能）：
            # 只有本谱系此前已正式占用过该 platform_skill_id（存量未写 metadata 的旧发布）
            # 才允许复用；首次发布的新谱系撞上已有无元数据目录一律判冲突，禁止静默覆盖。
            if publication.platform_skill_id != platform_id:
                conflict = True
            else:
                other_publication = await session.execute(
                    select(SkillPublication.id)
                    .where(
                        SkillPublication.platform_skill_id == platform_id,
                        SkillPublication.id != publication.id,
                    )
                    .limit(1)
                )
                conflict = other_publication.first() is not None
        if conflict:
            raise PublicationConflictError(
                f"平台技能目录 {platform_id} 已被其他技能谱系占用，无法覆盖；请先处理该目录"
            )
    materialized = materialize_snapshot(
        snapshot_path=version.snapshot_path,
        platform_skill_id=platform_id,
        version_number=version.version_number,
        publication_id=publication.id,
        keep_backup=True,
    )
    backup_path = materialized.backup_path
    try:
        await session.execute(
            update(SkillPublicationVersion)
            .where(
                SkillPublicationVersion.publication_id == publication.id,
                SkillPublicationVersion.status == "APPROVED",
            )
            .values(status="SUPERSEDED")
        )
        now = datetime.now()
        publication.platform_skill_id = platform_id
        publication.current_version = version.version_number
        publication.status = "PUBLISHED"
        # 重新上架要清掉上一次下架的审计痕迹：否则管理端会一边显示"已发布"、一边带着
        # revoked_at/revoked_by（"这版什么时候被下架的"变成误导信息）。
        if getattr(publication, "revoked_at", None) is not None:
            publication.revoked_at = None
            publication.revoked_by = None
        publication.updated_at = now
        version.status = "APPROVED"
        version.reviewed_by = reviewer_id
        version.reviewed_at = now
        version.published_at = now
        version.materialized_path = materialized.materialized_path
        await session.flush()
    except Exception:
        _restore_materialized_backup(materialized.materialized_path, backup_path)
        raise

    source_user_id = publication.source_user_id

    def _on_approve_commit() -> None:
        if backup_path:
            shutil.rmtree(backup_path, ignore_errors=True)
        clear_published_skill_lineage_cache(source_user_id)

    _defer_disk_action(
        session,
        on_commit=_on_approve_commit,
        on_rollback=lambda tp=materialized.materialized_path, bp=backup_path: _restore_materialized_backup(
            tp, bp
        ),
    )
    return _publication_payload(publication, version)


def _platform_skill_dir_belongs_to_other_lineage(
    target_dir: Path,
    *,
    platform_skill_id: str,
    publication_id: str,
) -> bool | None:
    """判断已存在的平台技能目录是否属于别的谱系。

    返回 ``True``=其它谱系占用（必须拒绝）；``False``=就是本谱系的目录（可以覆盖）；
    ``None``=没有可判定元数据（调用方需再核查本谱系历史占用及 DB）。
    """
    if target_dir.is_symlink():
        return True
    skill_md = target_dir / "SKILL.md"
    if not target_dir.is_dir() or skill_md.is_symlink() or not skill_md.is_file():
        # 同名目录不是有效平台技能目录，照样视为占用：materialize 会整份替换它，
        # 不能把里面可能存在的用户数据静默删掉。
        return True
    try:
        meta = parse_skill_frontmatter(platform_skill_id, str(skill_md))
    except Exception:
        return True
    existing_platform_id = str(meta.get("platform_skill_id") or "").strip()
    existing_publication_id = str(meta.get("publication_id") or "").strip()
    # publication_id 是更稳定的谱系身份：旧版 rename 曾经只改目录/DB 没同步 SKILL.md
    # 的 platform_skill_id，这种存量目录的 publication_id 仍然匹配本谱系，必须允许
    # 覆盖并由 _write_platform_metadata 顺手把旧 platform 字段修正。反过来两者都在
    # 但 publication_id 是别家的，即使 platform 同名也绝对不能让。
    if existing_publication_id:
        return existing_publication_id != publication_id
    if existing_platform_id:
        # 仅有 platform_skill_id（无 publication_id）且不匹配时必属他家；
        # 匹配时返回 None 交由调用方继续核验本谱系历史占用及 DB 无其他谱系冲突。
        if existing_platform_id != platform_skill_id:
            return True
        return None
    return None


async def reject_publication(
    session: AsyncSession,
    *,
    version_id: str,
    reviewer: dict[str, Any],
    comment: str,
) -> dict[str, Any]:
    if not (comment or "").strip():
        raise ValueError("reject comment is required")
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(SkillPublicationVersion.id == version_id)
        .with_for_update()  # 与"通过"同一把锁：驳回 vs 通过不能再各写一半
    )
    row = result.first()
    if not row:
        raise PublicationNotFoundError("publication version not found")
    version, publication = row
    if version.status != "PENDING":
        raise PublicationConflictError("publication version is no longer pending")
    version.status = "REJECTED"
    version.reviewed_by = _user_id(reviewer)
    version.reviewed_at = datetime.now()
    version.review_comment = comment.strip()
    if publication.current_version is None:
        # 从未发布过的谱系：驳回后既没有线上版本、也没有待审版本，状态是 UNPUBLISHED。
        # 此前写回 "PENDING"，于是列表里出现「状态待审、却一条待审版本都没有」的幽灵记录。
        publication.status = "UNPUBLISHED"
    await session.flush()
    # 驳回的版本永远不会再被 approve（approve 只接受 PENDING），快照在真实 commit 后回收
    snapshot_to_clean = getattr(version, "snapshot_path", None)
    _defer_disk_action(
        session,
        on_commit=lambda path=snapshot_to_clean: cleanup_publication_snapshot(path),
    )
    return _publication_payload(publication, version)


async def list_published_publications(session: AsyncSession) -> list[dict[str, Any]]:
    """列出**当前已发布**的公共技能，供管理端「下架」列表使用。

    判据是**版本事实**：``version.status == "APPROVED"`` 且版本号正是
    ``publication.current_version``。刻意不再要求 ``publication.status == "PUBLISHED"``
    ——那条汇总状态会被"作者又提交了一版"改写成 PENDING（老数据里已经被写坏），
    用它过滤会让仍然在线、且必须能下架的技能从列表里消失。``SUPERSEDED`` 的历史版本、
    ``REJECTED``/``WITHDRAWN``/``REVOKED`` 的版本都不该出现在可下架列表里
    （对它们下架没有意义，只会得到 409）。
    """
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(
            SkillPublicationVersion.status == "APPROVED",
            SkillPublicationVersion.version_number == SkillPublication.current_version,
        )
        .order_by(desc(SkillPublicationVersion.published_at))
    )
    return [
        {
            "publication_id": publication.id,
            "version_id": version.id,
            "skill_id": publication.source_personal_skill_id,
            "platform_skill_id": publication.platform_skill_id,
            "name": publication.name,
            "description": publication.description or "",
            "publication_status": "PUBLISHED",
            "version_number": version.version_number,
            "source_user_id": publication.source_user_id,
            "submitted_by": version.submitted_by,
            "published_at": version.published_at.isoformat() if version.published_at else None,
            "reviewed_by": version.reviewed_by,
            "file_count": version.file_count,
            "total_size": version.total_size,
        }
        for version, publication in result.all()
    ]


async def list_publication_lineages(session: AsyncSession) -> list[dict[str, Any]]:
    """列出**曾经发布过**的谱系（含已下架），每条谱系一行、取最新版本。

    与 ``list_published_publications`` 的区别只在范围：

    * 那个函数回答「现在线上一共有什么、能下架哪个」，所以只列当前 APPROVED 版本；
    * 这个函数回答「历史上发布过什么」，已下架的谱系也要在——否则技能一下架，
      管理员就从列表里彻底找不到它，连历史都点不进去。

    只统计出现过 APPROVED 的谱系：从未审核通过的（PENDING / 全程 REJECTED）属于
    「待审核」和作者侧，不该混进发布记录里。
    """

    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(
            SkillPublicationVersion.status.in_(["APPROVED", "SUPERSEDED", "REVOKED"]),
        )
        .order_by(
            desc(SkillPublication.updated_at),
            desc(SkillPublicationVersion.version_number),
        )
    )

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for version, publication in result.all():
        if publication.id in seen:
            continue
        seen.add(publication.id)

        online = (
            version.status == "APPROVED"
            and publication.current_version == version.version_number
        )
        items.append(
            {
                "publication_id": publication.id,
                "version_id": version.id,
                "skill_id": publication.source_personal_skill_id,
                "platform_skill_id": publication.platform_skill_id,
                "name": publication.name,
                "description": publication.description or "",
                "publication_status": (
                    "PUBLISHED"
                    if online
                    else ("REVOKED" if version.status == "REVOKED" else "HISTORY")
                ),
                "version_number": version.version_number,
                "source_user_id": publication.source_user_id,
                "submitted_by": version.submitted_by,
                "published_at": _iso(version.published_at),
                "reviewed_by": version.reviewed_by,
                "file_count": version.file_count,
                "total_size": version.total_size,
                # 下架时刻写在 reviewed_at（revoke 复用该列），只在 REVOKED 时对外给
                "revoked_at": _iso(version.reviewed_at) if version.status == "REVOKED" else None,
            }
        )
    return items


def _assert_current_published(version: SkillPublicationVersion, publication: SkillPublication) -> None:
    """下架前的状态校验：只有「当前已发布版本」能下架，其余一律 409（而不是 500）。"""
    if version.status == "REVOKED":
        raise PublicationConflictError("publication version is already revoked")
    # 只看版本事实，不看 publication.status：那条汇总状态可能因为"又提交了一版"而被写成
    # PENDING（老缺陷留下的数据），此处若跟着它判，正在线上服务的版本就永远下架不掉。
    if (
        version.status != "APPROVED"
        or publication.current_version != version.version_number
    ):
        raise PublicationConflictError("publication version is not the current published version")


async def revoke_published_version(
    session: AsyncSession,
    *,
    version_id: str,
    reviewer: dict[str, Any],
    comment: str,
) -> dict[str, Any]:
    """下架一个已发布的平台技能版本，返回该发布谱系的 payload。

    语义（与「删除个人技能」「删除平台技能」都不同）：
    * **删除已物化的平台技能目录**——技能必须真的从公共库消失，否则运行时照样能扫到；
    * ``skill_publication_versions.status = "REVOKED"``、``skill_publications.status =
      "UNPUBLISHED"``，写 ``revoked_at`` / ``revoked_by``；
    * **保留** ``platform_skill_id`` 与 ``snapshot_path``：作者重新提交、审核通过时复用同一个
      ``platform_skill_id``（``approve_publication`` 只在它为 None 时才新生成），目录名因此
      保持稳定，历史引用（智能体白名单、会话挂载）在重新上架后重新生效；
    * 下架原因写入 ``review_comment``，作者端 ``_publication_payload`` 会把它作为
      ``last_review_comment`` 展示，状态显示为 ``REVOKED``（已下架）。

    重复下架是**幂等**的：第二次调用命中 ``_assert_current_published`` 后返回 409，不会 500。
    """
    if not (comment or "").strip():
        raise ValueError("revoke comment is required")
    result = await session.execute(
        select(SkillPublicationVersion, SkillPublication)
        .join(SkillPublication, SkillPublication.id == SkillPublicationVersion.publication_id)
        .where(SkillPublicationVersion.id == version_id)
        # 行锁：并发下架（或"下架 vs 重新提交"）时第二个必须重读到最新状态
        .with_for_update()
    )
    row = result.first()
    if not row:
        raise PublicationNotFoundError("publication version not found")
    version, publication = row
    _assert_current_published(version, publication)

    platform_id = publication.platform_skill_id
    if not platform_id:
        # 已发布版本必然有平台技能 ID；缺失说明数据被人工改坏，明确报冲突而不是删错目录
        raise PublicationConflictError("published version has no platform skill id")
    # 先校验再改库：ID 不合法要立刻失败，不能先写状态再抛异常
    try:
        validate_skill_id(platform_id)
    except SkillRenameError as exc:
        # 数据被人工改坏（平台技能 ID 非法）：报冲突让管理员人工核对，既不要 500，也不能删错目录
        raise PublicationConflictError(
            f"published version has an illegal platform skill id: {exc}"
        ) from exc
    # 记录物化位置后置空（下面删目录还要用原始值）
    recorded_path = version.materialized_path

    now = datetime.now()
    version.status = "REVOKED"
    version.review_comment = comment.strip()
    version.reviewed_by = _user_id(reviewer)
    version.reviewed_at = now
    # 物化位置与下架状态一起落库（下面 commit 后再按 recorded_path 删目录）
    version.materialized_path = None
    publication.status = "UNPUBLISHED"
    publication.current_version = None
    publication.revoked_at = now
    publication.revoked_by = _user_id(reviewer)
    publication.updated_at = now
    await session.flush()
    # 磁盘删除与血缘缓存清理延后至真实事务 commit() 之后：
    # 若外层 commit 失败回滚，线上目录仍完好无损，并发读也不会把未提交旧状态回填进 30s 缓存。
    source_user_id = publication.source_user_id

    def _on_revoke_commit() -> None:
        remove_materialized_skill(
            platform_skill_id=platform_id, materialized_path=recorded_path
        )
        clear_published_skill_lineage_cache(source_user_id)

    _defer_disk_action(session, on_commit=_on_revoke_commit)
    return _publication_payload(publication, version)


async def mark_platform_skill_publications_revoked(
    session: AsyncSession,
    *,
    platform_skill_id: str,
    actor_user_id: int | None = None,
    comment: str | None = None,
) -> int:
    """把某个平台技能名下**仍在线**的发布谱系标记为下架（UNPUBLISHED），返回条数。

    删除平台技能目录时复用下架语义，而不是物理删发布记录：

    * 删除记录会毁掉审核审计轨迹（谁提交、谁审核、审核意见全没了），也没有任何备份；
    * ``platform_skill_id`` 是唯一索引，记录删掉后作者重新提交同一技能会拿到一个**全新的**
      平台技能 ID，历史发布与技能对不上，智能体白名单/会话挂载也永远回不来；
    * 保留 ``platform_skill_id`` + ``snapshot_path``，删除后重新提交并通过审核即可复用同一
      ID 重新物化——「技能没了但发布能力还在」正是下架的定义。

    **判据是版本事实（``current_version`` 非空），不是汇总状态 ``status``**：那条状态会被
    「作者又提交了一版」改写，老数据里已经存在 ``status="PENDING"`` 但仍有 ``current_version``
    的谱系（同一判据见 :func:`list_published_publications` 与 ``_assert_current_published``）。
    只看 ``status == "PUBLISHED"`` 会把它们漏掉，于是目录已删、库里仍写着「在线已发布」，
    重新提交也拿不回同一个 ID。真正没有在线版本的谱系（从未通过审核 / 已下架）一律不动。
    """
    result = await session.execute(
        select(SkillPublication).where(
            SkillPublication.platform_skill_id == platform_skill_id,
            or_(
                SkillPublication.status == "PUBLISHED",
                SkillPublication.current_version.isnot(None),
            ),
        )
    )
    publications = list(result.scalars().all())
    if not publications:
        return 0
    now = datetime.now()
    for publication in publications:
        publication.status = "UNPUBLISHED"
        publication.current_version = None
        publication.revoked_at = now
        publication.revoked_by = actor_user_id
        publication.updated_at = now
    publication_ids = [publication.id for publication in publications]
    versions = await session.execute(
        select(SkillPublicationVersion).where(
            SkillPublicationVersion.publication_id.in_(publication_ids),
            SkillPublicationVersion.status == "APPROVED",
        )
    )
    for version in versions.scalars().all():
        version.status = "REVOKED"
        version.reviewed_at = now
        # 与 revoke_published_version 保持一致：这三条置 REVOKED 的写路径（下架、
        # 删除平台技能、删除账号）都必须让 reviewed_by 指向本次操作人（或 None），
        # 否则历史读侧无法判断「审核人」是否已被覆盖，会把人名归错。
        version.reviewed_by = actor_user_id
        version.materialized_path = None
        if comment and not (version.review_comment or "").strip():
            version.review_comment = comment
    await session.commit()
    clear_published_skill_lineage_cache()
    return len(publications)


async def list_active_platform_skills_for_personal_skill(
    session: AsyncSession, *, user_id: int, skill_id: str
) -> list[str]:
    """返回该个人技能当前在平台上**仍处于发布态**的 ``platform_skill_id`` 列表。

    删除个人副本时用它给用户一句实话：个人技能删掉后平台上的那一份照样在跑，要下架得走
    技能管理端的下架功能（不能让用户以为「删了个人技能 = 技能没了」）。
    """
    result = await session.execute(
        select(SkillPublication.platform_skill_id).where(
            SkillPublication.source_user_id == int(user_id),
            SkillPublication.source_personal_skill_id == skill_id,
            SkillPublication.status == "PUBLISHED",
            SkillPublication.platform_skill_id.isnot(None),
        )
    )
    return [str(item) for item in result.scalars().all() if item]


async def get_user_published_skill_lineage(
    session: AsyncSession,
    *,
    user_id: int,
) -> dict[str, dict[str, dict[str, Any]]]:
    """查询某用户当前**仍在线发布**的个人技能与平台技能双向血缘映射。

    用于运行时自动匹配去重与 ``list_available_skills`` 血缘标注：
    - 判据与下架/在线列表一致：``platform_skill_id`` 非空且
      ``status == "PUBLISHED"`` 或 ``current_version`` 非空（避免新版本待审期间漏掉线上旧版）。
    """
    result = await session.execute(
        select(SkillPublication)
        .where(
            SkillPublication.source_user_id == int(user_id),
            SkillPublication.platform_skill_id.isnot(None),
            or_(
                SkillPublication.status == "PUBLISHED",
                SkillPublication.current_version.isnot(None),
            ),
        )
        .order_by(SkillPublication.updated_at.asc())
    )
    personal_to_platform: dict[str, dict[str, Any]] = {}
    platform_to_personal: dict[str, dict[str, Any]] = {}
    for publication in result.scalars().all():
        personal_id = str(publication.source_personal_skill_id or "").strip()
        platform_id = str(publication.platform_skill_id or "").strip()
        if not personal_id or not platform_id:
            continue
        version_num = publication.current_version
        personal_to_platform[personal_id] = {
            "platform_skill_id": platform_id,
            "publication_version": version_num,
            "publication_id": publication.id,
        }
        platform_to_personal[platform_id] = {
            "source_personal_skill_id": personal_id,
            "publication_version": version_num,
            "publication_id": publication.id,
        }
    return {
        "personal_to_platform": personal_to_platform,
        "platform_to_personal": platform_to_personal,
    }


def _extract_optional_user_id(user_info: dict[str, Any] | None) -> int | None:
    if not isinstance(user_info, dict):
        return None
    for key in ("user_id", "id", "u_id_val", "uid"):
        raw = user_info.get(key)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            return int(raw)
        except (TypeError, ValueError):
            continue
    return None


_LINEAGE_CACHE_TTL_SECONDS = 30.0
_LINEAGE_CACHE_MAX_ENTRIES = 512
_published_lineage_cache: "OrderedDict[int, tuple[float, dict[str, dict[str, dict[str, Any]]]]]" = OrderedDict()
_published_lineage_cache_lock = threading.RLock()


def clear_published_skill_lineage_cache(user_id: int | None = None) -> None:
    """清理发布血缘短缓存（发布通过、下架或测试场景调用）。"""
    with _published_lineage_cache_lock:
        if user_id is None:
            _published_lineage_cache.clear()
        else:
            try:
                _published_lineage_cache.pop(int(user_id), None)
            except (TypeError, ValueError):
                pass


def _copy_lineage(
    lineage: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, dict[str, dict[str, Any]]]:
    return {
        "personal_to_platform": {
            k: dict(v) for k, v in (lineage.get("personal_to_platform") or {}).items()
        },
        "platform_to_personal": {
            k: dict(v) for k, v in (lineage.get("platform_to_personal") or {}).items()
        },
    }


async def load_user_published_skill_lineage_safe(
    user_info: dict[str, Any] | None,
) -> dict[str, dict[str, dict[str, Any]]]:
    """安全加载当前用户的技能发布血缘（带 30s 短缓存；无个人技能或无 DB 环境时零开销/静默降级）。"""
    empty: dict[str, dict[str, dict[str, Any]]] = {
        "personal_to_platform": {},
        "platform_to_personal": {},
    }
    user_id = _extract_optional_user_id(user_info)
    if user_id is None:
        return empty
    personal_root = get_user_personal_skills_dir(user_info)
    if not personal_root or not os.path.isdir(personal_root):
        return empty
    try:
        from app.services.ai.skill_resolver import iter_personal_skill_dirs

        if not iter_personal_skill_dirs(personal_root):
            return empty
    except Exception:
        return empty

    now = time.monotonic()
    with _published_lineage_cache_lock:
        cached = _published_lineage_cache.get(user_id)
        if cached and now - cached[0] <= _LINEAGE_CACHE_TTL_SECONDS:
            _published_lineage_cache.move_to_end(user_id)
            return _copy_lineage(cached[1])
        if cached:
            _published_lineage_cache.pop(user_id, None)

    try:
        from app.core.orm import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            lineage = await get_user_published_skill_lineage(session, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[SkillPublication] 加载发布血缘映射跳过（已降级）: %s", exc)
        return empty

    with _published_lineage_cache_lock:
        _published_lineage_cache[user_id] = (time.monotonic(), _copy_lineage(lineage))
        _published_lineage_cache.move_to_end(user_id)
        while len(_published_lineage_cache) > _LINEAGE_CACHE_MAX_ENTRIES:
            _published_lineage_cache.popitem(last=False)
    return lineage


# --------------------------------------------------------------------------- #
# 发布历史：把版本行展开成审核时间线
#
# 只读出口。数据全部来自既有的 skill_publication_versions —— 一次提交就是一行，
# 状态与各阶段时间戳把「谁在什么时候做了什么」完整保留，因此不需要新表、也不改状态机。
# --------------------------------------------------------------------------- #

HISTORY_ACTION_SUBMITTED = "SUBMITTED"
HISTORY_ACTION_APPROVED = "APPROVED"
HISTORY_ACTION_REJECTED = "REJECTED"
HISTORY_ACTION_WITHDRAWN = "WITHDRAWN"
HISTORY_ACTION_REVOKED = "REVOKED"

#: 操作人查不到时的兜底文案（用户被删后外键置 NULL，或数据被人工改坏）。
DELETED_ACTOR_NAME = "已注销用户"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _event(
    version: SkillPublicationVersion,
    *,
    action: str,
    at: datetime | None,
    actor_id: int | None,
    actor_role: str,
    comment: str | None,
    members: dict[int, str],
    note: str | None = None,
    actor_name: str | None = None,
) -> dict[str, Any]:
    return {
        "action": action,
        "version_number": int(getattr(version, "version_number", 0) or 0),
        "at": _iso(at),
        "actor_id": actor_id,
        "actor_name": actor_name if actor_name is not None else _actor_display_name(actor_id, members),
        "actor_role": actor_role,
        "comment": comment or None,
        # 供界面说明「这条事件的操作人为什么不可信 / 为空」；正常事件为 None
        "note": note,
        # 快照元数据跟着事件走：历史里要能说清「当时提了多少文件、多大」
        "file_count": int(getattr(version, "file_count", 0) or 0),
        "total_size": int(getattr(version, "total_size", 0) or 0),
        "content_sha256": getattr(version, "content_sha256", None) or None,
    }


def _actor_display_name(actor_id: int | None, members: dict[int, str]) -> str:
    if actor_id is None:
        return DELETED_ACTOR_NAME
    return members.get(int(actor_id)) or DELETED_ACTOR_NAME


def build_publication_events(
    versions: list[SkillPublicationVersion],
    *,
    members: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """把版本行展开成按时间倒序的事件列表（纯函数，便于单测）。

    每个版本最多产生三条事件：

    * ``SUBMITTED`` —— 提交审核（``submitted_at`` / ``submitted_by``）
    * ``APPROVED``  —— 审核通过并发布（``published_at`` / ``reviewed_by``）。
      已下架、已被新版本取代的版本**仍保留**这条：历史要说清它曾经上线过。
      注意：下架会就地覆盖同一行的 ``reviewed_by`` / ``reviewed_at``（模型没有独立的
      revoked 列），因此 REVOKED 版本的通过事件不输出操作人（``actor_name="—"``），
      改用 ``note`` 说明记录已被覆盖——否则会把「周敏审核通过」显示成「陈立审核通过」。
    * ``REJECTED`` / ``WITHDRAWN`` / ``REVOKED`` —— 终态事件，时间分别取
      ``reviewed_at`` / ``withdrawn_at`` / ``reviewed_at``（下架时该列写过下架时刻）。

    ``SUPERSEDED`` 不单独产生事件：它没有自己的时间戳，且「被谁取代」由同一谱系里
    更高版本的 APPROVED 事件即可读出，硬造一条只会让时间线出现无法解释的重复。
    """

    members = members or {}
    events: list[dict[str, Any]] = []

    for version in versions:
        status = getattr(version, "status", None)
        submitted_at = getattr(version, "submitted_at", None)
        published_at = getattr(version, "published_at", None)
        reviewed_at = getattr(version, "reviewed_at", None)
        withdrawn_at = getattr(version, "withdrawn_at", None)
        review_comment = getattr(version, "review_comment", None)

        if submitted_at:
            events.append(
                _event(
                    version,
                    action=HISTORY_ACTION_SUBMITTED,
                    at=submitted_at,
                    actor_id=getattr(version, "submitted_by", None),
                    actor_role="作者",
                    comment=None,
                    members=members,
                )
            )

        if published_at:
            # 下架会就地改写同一行的 reviewed_by/reviewed_at（模型里没有独立的 revoked 列），
            # 所以 REVOKED 版本的「审核人」此刻指向下架管理员，不是当初批准发布的人。
            # 宁可显示「—」并说明原因，也不要把发布归因给下架操作者。
            revoked_after_publish = status == "REVOKED"
            events.append(
                _event(
                    version,
                    action=HISTORY_ACTION_APPROVED,
                    at=published_at,
                    actor_id=None if revoked_after_publish else getattr(version, "reviewed_by", None),
                    actor_role="审核员",
                    comment=None,
                    members=members,
                    note=(
                        "该版本已被下架，审核人记录可能已被下架操作覆盖"
                        if revoked_after_publish
                        else None
                    ),
                    actor_name="—" if revoked_after_publish else None,
                )
            )

        if status == "REJECTED" and reviewed_at:
            events.append(
                _event(
                    version,
                    action=HISTORY_ACTION_REJECTED,
                    at=reviewed_at,
                    actor_id=getattr(version, "reviewed_by", None),
                    actor_role="审核员",
                    comment=review_comment,
                    members=members,
                )
            )
        elif status == "WITHDRAWN" and withdrawn_at:
            events.append(
                _event(
                    version,
                    action=HISTORY_ACTION_WITHDRAWN,
                    at=withdrawn_at,
                    actor_id=getattr(version, "withdrawn_by", None),
                    actor_role="作者",
                    comment=None,
                    members=members,
                )
            )
        elif status == "REVOKED" and reviewed_at:
            # 下架人可能为空：删除账号导致的系统下架会显式把 reviewed_by 置 None
            revoker_id = getattr(version, "reviewed_by", None)
            events.append(
                _event(
                    version,
                    action=HISTORY_ACTION_REVOKED,
                    at=reviewed_at,
                    actor_id=revoker_id,
                    actor_role="系统" if revoker_id is None else "管理员",
                    comment=review_comment,
                    members=members,
                    actor_name="系统" if revoker_id is None else None,
                )
            )

    # 倒序：同一时刻（比如通过并发布的 published_at == reviewed_at）按版本号大的在前
    events.sort(
        key=lambda e: (e["at"] or "", e["version_number"]),
        reverse=True,
    )
    return events


async def _actor_names_by_id(session: AsyncSession, actor_ids: set[int]) -> dict[int, str]:
    """批量取操作人显示名：优先 real_name，没有则退回登录名。

    单独一次 ``IN`` 查询而不是 join 进版本查询：一条谱系的版本往往由同两三个人反复操作，
    逐版本 join 会把同样的用户行重复拉几遍。
    """

    ids = sorted({int(i) for i in actor_ids if i is not None})
    if not ids:
        return {}
    result = await session.execute(
        select(User.id, User.real_name, User.user_name).where(User.id.in_(ids))
    )
    names: dict[int, str] = {}
    for user_id, real_name, user_name in result.all():
        names[int(user_id)] = (real_name or user_name or "").strip() or DELETED_ACTOR_NAME
    return names


async def get_publication_history(
    session: AsyncSession,
    *,
    user_id: int | None = None,
    skill_id: str | None = None,
    publication_id: str | None = None,
) -> dict[str, Any]:
    """读取一条发布谱系的时间线。

    两种定位方式：

    * ``user_id`` + ``skill_id``：作者看自己的个人技能（端点固定传当前登录用户，
      因此不可能读到别人的谱系）；
    * ``publication_id``：管理员按已发布记录查看任意谱系。

    找不到谱系时抛 ``PublicationNotFoundError``（由端点映射成 404）。
    """

    query = select(SkillPublication)
    if publication_id:
        query = query.where(SkillPublication.id == publication_id)
    else:
        if not skill_id:
            raise PublicationNotFoundError("publication history requires skill_id")
        query = query.where(SkillPublication.source_personal_skill_id == skill_id)
        if user_id is not None:
            query = query.where(SkillPublication.source_user_id == int(user_id))

    # 库上没有 (user_id, skill_id) 唯一约束：人工改库或早期并发可能留下重复谱系。
    # 固定取最近更新的那条，避免历史在重复数据之间随机串条。
    query = query.order_by(desc(SkillPublication.updated_at))

    publication = (await session.execute(query)).scalars().first()
    if publication is None:
        raise PublicationNotFoundError("publication not found")

    versions = await _versions_for_publication(session, publication.id)

    actor_ids: set[int] = set()
    for version in versions:
        for attr in ("submitted_by", "reviewed_by", "withdrawn_by"):
            value = getattr(version, attr, None)
            if value is not None:
                actor_ids.add(int(value))

    members = await _actor_names_by_id(session, actor_ids)
    events = build_publication_events(versions, members=members)

    pending_version = next(
        (
            int(version.version_number)
            for version in versions
            if getattr(version, "status", None) == "PENDING"
        ),
        None,
    )

    return {
        "publication_id": publication.id,
        "skill_id": publication.source_personal_skill_id,
        "platform_skill_id": publication.platform_skill_id,
        "name": publication.name,
        "current_version": publication.current_version,
        "pending_version": pending_version,
        "events": events,
    }
