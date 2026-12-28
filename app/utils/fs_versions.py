"""团队空间文件的**历史副本**：覆盖写之前先把旧版本留一份。

为什么需要
----------
团队回收站只兜住「删除」——删除的条目能还原。但**覆盖写没有历史**：AI（或任何人）
把一份正式团队文档整篇覆盖掉，旧内容就永久消失了，回收站里也没有。

团队资料的风险比个人工作区高：影响的是整个团队，别人可能已经引用过那份文件。
所以在开放「AI 可写团队空间」的同时补上这一层。

放在哪
------
`<data>/team/<slug>/.versions/<相对路径>.<YYYYmmdd-HHMMSS>`

- **跟随空间权限**：谁有权写这个文件，谁就能看它的历史（不用另造一套权限模型）；
- **不出现在列表里**：目录名以点开头，`/fs/list` 的 `entry.name.startswith(".")`
  过滤天然跳过它；
- **不占用量统计**：用量口径同样跳过点开头目录；
- **随空间一起消失**：空间删除/迁移时历史跟着走，不会留下孤儿。

三条不变量
----------
1. **不备份非团队路径**：私有工作区不在本期范围（个人文件另有用户自己的习惯，
   无差别备份会把个人目录悄悄翻倍）。
2. **`.versions` 只由本模块写**：判定层（`fs_access.is_path_writable` /
   `assert_path_writable`）对该目录一律拒绝写入，删除/改名由
   `fs._is_protected_root_entry` 拦住；否则模型/用户可以把历史本身覆盖或删掉，
   回滚能力就没了。
3. **备份失败要 fail-closed**：调用方在备份抛错时**放弃本次写入**。宁可让一次写入
   失败，也不要留下「无法回滚的覆盖」——那正是这个模块存在的理由。

文件名匹配的唯一口径
--------------------
「某个文件的历史」= 同目录下名字为 `<文件名>.<YYYYmmdd-HHMMSS>[-<序号>]` 的副本。
**必须用正则校验后缀**，不能只做 `name.startswith(basename + ".")`：

- 同目录里 `a.md` 与 `a.md.bak` 并存时，纯字符串前缀会让两者的历史互相串门——
  `a.md` 的列表里出现 `a.md.bak.<stamp>`，回滚那条就会把 `a.md.bak` 的内容写进
  `a.md`；
- 清理（`_prune_versions`）也会把别的文件的历史当自己的配额删掉。

生成侧（`_version_target`）、清理侧、列举侧共用 `_match_version_name()`，三处永不漂移。
时间戳定长（`YYYYmmdd-HHMMSS`），但同秒重复写会追加 `-1`/`-2` 序号，**序号破坏定长**，
所以排序一律按 `(stamp, 序号数值)` 解析后比较，不能依赖纯字符串字典序
（否则 `-9` 会排在 `-11` 之后）。
"""
from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime
from typing import Iterable, Optional

from app.utils.fs_access import (
    canonical_fs_path,
    get_team_root,
    is_team_fs_path,
    normalize_fs_path,
    truncate_filename_utf8,
)

logger = logging.getLogger(__name__)

#: 历史副本目录名。以点开头，因此不会出现在 `/fs/list` 与用量统计里。
TEAM_VERSIONS_DIR_NAME = ".versions"

#: 同一文件最多保留多少份历史。超了删最旧的。
#: 20 份足够覆盖「今天被改坏了」的回滚需求，又不会让一个被频繁改写的文件吃掉磁盘。
DEFAULT_MAX_VERSIONS_PER_FILE = 20

#: 历史副本名的后缀格式：`YYYYmmdd-HHMMSS`，同秒重复写时追加 `-<序号>`。
_VERSION_SUFFIX_RE = re.compile(r"^(?P<stamp>\d{8}-\d{6})(?:-(?P<seq>\d+))?$")

#: 同秒内最多分配多少个序号（护栏，正常只会到个位数）。
_MAX_SAME_SECOND_VERSIONS = 1000

#: 回滚时把目标版本快照到同目录临时文件的命名前缀（点开头，不会被列表看到）。
_RESTORE_TMP_PREFIX = ".restore-"
#: 备份写入完成前的同目录临时文件前缀（点开头且 .tmp 后缀，永不匹配历史版本正则）。
_BACKUP_TMP_PREFIX = ".backup-"
#: 回收站内暂存已删条目历史副本的隐藏子目录（随 purge / empty-trash 清理，restore 时带回）。
TRASH_VERSIONS_ARCHIVE_DIR_NAME = ".versions_archive"


class VersionsPathError(ValueError):
    """参数 / 路径不合法（历史目录本身、非法版本标识等）。

    端点把它映射成 400：这是「你传的东西不对」，不是「服务坏了」。
    """


class VersionNotFoundError(VersionsPathError):
    """要操作的版本不在列举结果里（或已被清理）——端点映射 404。"""


class VersionTooLargeError(VersionsPathError):
    """历史版本超出预览上限——端点映射 400 并提示下载后查看。"""


class VersionSourceChangedError(ValueError):
    """备份源文件在预检与备份之间发生变化、已消失、变成符号链接或非普通文件。"""


class VersionsIOError(RuntimeError):
    """磁盘 IO 失败（读不出、写不进、权限不足）。

    与 `VersionsPathError` 分开，是为了不让「磁盘满 / 权限错 / 并发删」被报成
    404「该版本不存在（可能已被清理）」——那会把真实故障伪装成正常的版本回收。
    端点映射 500。
    """


def _space_root_for(path: str) -> Optional[str]:
    """`path` 所属团队空间的磁盘根（`<data>/team/<slug>`）；非团队路径返回 None。"""
    if not path or not is_team_fs_path(path):
        return None
    team_root = canonical_fs_path(get_team_root())
    # 必须先走 normalize_fs_path（与 is_team_fs_path 同口径），否则传入相对路径
    # "team/<slug>/.versions/x" 或非 Docker 下的 "/app/data/team/..." 会失配返回 None。
    canonical = normalize_fs_path(path) or canonical_fs_path(path)
    if not canonical.startswith(team_root + os.sep):
        return None
    relative = os.path.relpath(canonical, team_root)
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    if len(parts) < 2:
        # `<team>/<slug>` 本身：空间根不是文件，没有历史可言
        return None
    return os.path.join(team_root, parts[0])


def versions_root_for(path: str) -> Optional[str]:
    """该文件所属空间的 `.versions` 目录；非团队路径返回 None。"""
    space_root = _space_root_for(path)
    return os.path.join(space_root, TEAM_VERSIONS_DIR_NAME) if space_root else None


def is_versions_path(path: str | None) -> bool:
    """路径是否落在某个空间的 `.versions` 子树内（含目录本身）。"""
    space_root = _space_root_for(path or "")
    if not space_root:
        return False
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    # 大小写不敏感比较：macOS / Windows 上 `.VERSIONS` 与 `.versions` 是同一个目录，
    # 而 `realpath` 不改大小写。判定区分大小写的话，`.VERSIONS/...` 能绕过
    # 「不可写 / 不可删」与「只由备份模块生成」两条不变量（生产 Linux 不受影响，
    # 但开发机与任何大小写不敏感部署会 100% 绕过）。
    canonical = (normalize_fs_path(path or "") or canonical_fs_path(path or "")).casefold()
    normalized_versions_root = canonical_fs_path(versions_root).casefold()
    return canonical == normalized_versions_root or canonical.startswith(
        normalized_versions_root + os.sep
    )


def assert_not_versions_path(path: str) -> None:
    """禁止直接写历史目录：历史只由 `backup_team_file_before_overwrite()` 生成。"""
    if is_versions_path(path):
        raise VersionsPathError(
            "团队空间的历史副本目录（.versions）不可直接写入；它只用于保存覆盖前的旧版本。"
        )


def _match_version_name(basename: str, name: str) -> Optional[tuple[str, int]]:
    """`name` 是否是 `basename` 的历史副本名；是则返回 `(stamp, 序号)`。

    序号默认 0（同秒第一次写）。后缀必须整体匹配 `YYYYmmdd-HHMMSS[-序号]`，
    因此 `a.md.bak.20260101-000000` **不**算 `a.md` 的历史（那是另一个文件）。
    """
    prefix = basename + "."
    if not name.startswith(prefix):
        return None
    matched = _VERSION_SUFFIX_RE.match(name[len(prefix):])
    if not matched:
        return None
    return matched.group("stamp"), int(matched.group("seq") or 0)


def _version_sort_key(name: str, basename: str) -> tuple[str, int]:
    """按 `(stamp, 序号)` 排序的 key；非本文件的历史排在 `("", 0)`（理论上不会出现）。"""
    return _match_version_name(basename, name) or ("", 0)


def _relative_parts(path: str, space_root: str) -> list[str]:
    """`path` 相对空间根的路径段（已 canonical）。"""
    relative = os.path.relpath(canonical_fs_path(path), canonical_fs_path(space_root))
    return [part for part in relative.split(os.sep) if part not in ("", ".", "..")]


#: 历史副本基名最大 UTF-8 字节数：预留 `.YYYYmmdd-HHMMSS-999`（20 字节）确保不超过 NAME_MAX=255。
_MAX_VERSION_BASE_UTF8_BYTES = 230


def _safe_version_basename(raw_base: str) -> str:
    """长文件名（>230 UTF-8 字节）做确定性截断 + 短哈希，避免拼时间戳超 255 字节触发 ENAMETOOLONG。

    短文件名原样返回，100% 兼容既有历史副本；生成 / 列举 / 清理 / 迁移全部共用此函数，口径永不漂移。
    """
    encoded = raw_base.encode("utf-8")
    if len(encoded) <= _MAX_VERSION_BASE_UTF8_BYTES:
        return raw_base
    digest = hashlib.sha1(encoded).hexdigest()[:8]
    return truncate_filename_utf8(
        raw_base,
        suffix=f"~{digest}",
        max_bytes=_MAX_VERSION_BASE_UTF8_BYTES,
    )


def _version_target(versions_root: str, path: str, space_root: str, stamp: str) -> str:
    """`<versions>/<相对路径>.<时间戳>`。

    相对路径保留原有层级（`docs/a/b.md` → `.versions/docs/a/b.md.<stamp>`），
    人一眼能看出是哪个文件的历史，不必再拼一张映射表。
    """
    parent, basename = _version_dir_and_basename(versions_root, path, space_root)
    return os.path.join(parent, f"{basename}.{stamp}")


def _version_dir_and_basename(
    versions_root: str, path: str, space_root: str
) -> tuple[str, str]:
    """该文件的历史副本应落在哪个目录、文件名前缀是什么。"""
    parts = _relative_parts(path, space_root)
    base = os.path.join(versions_root, *parts)
    return os.path.dirname(base), _safe_version_basename(os.path.basename(base))


def _list_version_names(parent: str, basename: str) -> list[str]:
    """`parent` 下属于该文件的历史副本名，**旧 → 新**排序。"""
    names = [
        name
        for name in _safe_listdir(parent)
        if _match_version_name(basename, name) is not None
    ]
    names.sort(key=lambda name: _version_sort_key(name, basename))
    return names


def _safe_listdir(directory: str) -> list[str]:
    """`os.listdir` 的静默版：目录不存在 / 无权限时当作空目录。

    历史副本的读写都不该因为「目录暂时读不到」而抛裸 OSError 到端点层——
    备份路径要 fail-closed（由调用方判断），列举路径要降级成「没有历史」。
    """
    try:
        return os.listdir(directory)
    except OSError:
        return []


def _prune_versions(
    versions_root: str,
    path: str,
    space_root: str,
    keep: int,
    *,
    protect: Optional[Iterable[str]] = None,
) -> int:
    """只保留该文件最近的 `keep` 份历史，返回删除数量。

    `protect` 是本次调用**必须保住**的副本名（刚创建的那份、和用户正在回滚的那份）：
    满额时它们可能正好排在最旧，被当成清理对象删掉——「备份成功但当场消失」
    比备份失败更难查；而回滚时删掉「正要读的那份」会让回滚 100% 失败。

    必须能同时保护多个名字：回滚会一次产生两份受保护副本（新备份 + 被回滚的原版本），
    只保一个等于没保。
    """
    parent, basename = _version_dir_and_basename(versions_root, path, space_root)
    if not os.path.isdir(parent):
        return 0
    names = _list_version_names(parent, basename)
    excess = len(names) - keep
    if excess <= 0:
        return 0
    guarded = {protect} if isinstance(protect, str) else set(protect or ())
    removed = 0
    # 旧 → 新：从最旧的开始删
    for name in names:
        if excess <= 0:
            break
        if name in guarded:
            continue
        candidate = os.path.join(parent, name)
        if not os.path.isfile(candidate) or os.path.islink(candidate):
            continue
        try:
            os.remove(candidate)
            removed += 1
            excess -= 1
        except OSError:
            logger.debug("[fs_versions] 清理旧历史失败: %s", candidate, exc_info=True)
    return removed


def _resolve_source_path_without_following_leaf(path: str) -> str:
    """规范化父目录路径但保留末段文件名不解引用，便于 ``O_NOFOLLOW`` 拦截末段软链。"""
    from app.utils import fs_access

    raw = str(path or "")
    data_base = fs_access.get_data_base_dir()
    if raw == "/app/data":
        candidate = data_base
    elif raw.startswith("/app/data/"):
        candidate = os.path.join(data_base, raw.removeprefix("/app/data/"))
    elif not os.path.isabs(raw):
        candidate = os.path.join(data_base, raw)
    else:
        candidate = raw
    candidate = os.path.normpath(os.path.abspath(candidate))
    parent, leaf = os.path.split(candidate)
    if not leaf or leaf in (".", ".."):
        return canonical_fs_path(path)
    return os.path.join(os.path.realpath(parent), leaf)


def _space_root_for_unfollowed_path(open_path: str) -> Optional[str]:
    """根据父目录已 realpath、末段未解引用的 ``open_path`` 归属到团队空间根。"""
    team_root = canonical_fs_path(get_team_root())
    if not open_path.startswith(team_root + os.sep):
        return None
    relative = os.path.relpath(open_path, team_root)
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    if len(parts) < 2 or any(part == ".." for part in parts):
        return None
    return os.path.join(team_root, parts[0])


def backup_team_file_before_overwrite(
    path: str,
    *,
    max_versions: int = DEFAULT_MAX_VERSIONS_PER_FILE,
    protect: Optional[Iterable[str]] = None,
    prune: bool = True,
    expected_stat: Optional[os.stat_result] = None,
    nofollow: bool = True,
) -> Optional[str]:
    """覆盖写团队文件前，把现有内容复制一份历史；返回历史路径。

    - 非团队路径 / 目标不存在（未传 ``expected_stat``）/ 目标不是普通文件（未传 ``expected_stat``）
      → 返回 ``None``（无需备份）；
    - 目标在 ``.versions`` 里 → 抛 ``VersionsPathError``（不允许写历史本身）；
    - 默认 ``nofollow=True`` 时以 ``O_RDONLY | O_NOFOLLOW`` 打开源文件并校验 ``S_ISREG``，
      再直接从已验证 fd 拷贝到临时备份文件，避免按路径二次解析跟随软链；
    - 传入 ``expected_stat`` 时额外核验 ``(st_dev, st_ino, st_size, st_mtime_ns)``，
      不一致、文件消失或变为软链/非普通文件时抛 :class:`VersionSourceChangedError`；
    - 其它 IO 错误**向上抛**：调用方必须据此放弃写入（fail-closed），
      否则会留下无法回滚的覆盖。
    - ``prune=False`` 时只创建历史、不按上限清理旧历史：用于一次要备份多个文件的
      批量写入。调用方必须等所有写入成功后再调 :func:`prune_team_file_versions`
      统一清理；中途失败不清理，避免失败操作反而永久删掉旧历史。
    """
    if not path:
        return None
    open_path = _resolve_source_path_without_following_leaf(path)
    if is_versions_path(path) or is_versions_path(open_path):
        raise VersionsPathError(
            "团队空间的历史副本目录（.versions）不可直接写入。"
        )
    if nofollow:
        space_root = _space_root_for_unfollowed_path(open_path)
    else:
        space_root = _space_root_for(path)
    if not space_root:
        if expected_stat is not None:
            raise VersionSourceChangedError(
                "目标文件已不在当前团队空间内，无法备份"
            )
        return None

    open_flags = os.O_RDONLY | (getattr(os, "O_NOFOLLOW", 0) if nofollow else 0)
    target_to_open = open_path if nofollow else canonical_fs_path(path)
    try:
        src_fd = os.open(target_to_open, open_flags)
    except FileNotFoundError as exc:
        if expected_stat is not None:
            raise VersionSourceChangedError("备份源文件已不存在，已中止备份。") from exc
        # 新建文件没有旧版本可留
        return None
    except OSError as exc:
        if nofollow and exc.errno == getattr(errno, "ELOOP", -1):
            raise VersionSourceChangedError(
                "备份源文件是符号链接，已中止备份。"
            ) from exc
        raise

    try:
        src_stat = os.fstat(src_fd)
        if not stat.S_ISREG(src_stat.st_mode):
            if expected_stat is not None:
                raise VersionSourceChangedError(
                    "备份源文件已不是普通文件，已中止备份。"
                )
            return None
        if expected_stat is not None and (
            src_stat.st_dev != expected_stat.st_dev
            or src_stat.st_ino != expected_stat.st_ino
            or src_stat.st_size != expected_stat.st_size
            or src_stat.st_mtime_ns != expected_stat.st_mtime_ns
        ):
            raise VersionSourceChangedError(
                "备份源文件在预检后已发生变化，已中止备份。"
            )

        canonical = target_to_open if nofollow else canonical_fs_path(path)
        versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
        os.makedirs(versions_root, mode=0o770, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base_target = _version_target(versions_root, canonical, space_root, stamp)
        parent, basename = _version_dir_and_basename(
            versions_root, canonical, space_root
        )
        os.makedirs(parent, mode=0o770, exist_ok=True)

        # 原子发布历史副本：直接从已验证的 src_fd 写入隐藏临时文件，再通过 `os.link`
        # 排他挂到最终名，绝不在拷贝中途暴露 0 字节/半截版本名，也不再按路径跟随软链。
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=parent, prefix=_BACKUP_TMP_PREFIX, suffix=".tmp"
        )
        target = ""
        try:
            with os.fdopen(tmp_fd, "wb") as dst_handle:
                tmp_fd = -1
                with os.fdopen(src_fd, "rb") as src_handle:
                    src_fd = -1
                    shutil.copyfileobj(src_handle, dst_handle, length=1024 * 1024)
                dst_handle.flush()
                # 历史副本在发布前必须落盘；否则覆盖写成功但主机掉电后，.versions 里
                # 可能留下 0 字节/半截的历史，回滚能力静默失效。
                os.fsync(dst_handle.fileno())
            try:
                os.utime(tmp_path, ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns))
            except OSError:
                pass
            try:
                os.chmod(tmp_path, 0o660)
            except OSError:
                pass

            same_stamp_seqs = [
                matched[1]
                for matched in (
                    _match_version_name(basename, name)
                    for name in _safe_listdir(parent)
                )
                if matched is not None and matched[0] == stamp
            ]
            next_seq = (max(same_stamp_seqs) + 1) if same_stamp_seqs else 0
            for seq in range(next_seq, _MAX_SAME_SECOND_VERSIONS):
                candidate = base_target if seq == 0 else f"{base_target}-{seq}"
                try:
                    os.link(tmp_path, candidate)
                except FileExistsError:
                    continue
                except OSError as exc:
                    # 极少数不支持硬链的文件系统：降级为 O_EXCL 占位 + 替换
                    if exc.errno not in (
                        errno.EPERM,
                        errno.EXDEV,
                        getattr(errno, "EOPNOTSUPP", 95),
                        getattr(errno, "ENOTSUP", 45),
                    ):
                        raise
                    try:
                        fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
                    except FileExistsError:
                        continue
                    os.close(fd)
                    os.replace(tmp_path, candidate)
                    tmp_path = ""
                    target = candidate
                    break
                target = candidate
                break
            if not target:
                raise OSError("无法为该文件分配唯一的历史副本名")
            from app.utils.team_write_guard import fsync_directory

            fsync_directory(parent)
        finally:
            if tmp_fd >= 0:
                try:
                    os.close(tmp_fd)
                except OSError:
                    pass
            if tmp_path:
                try:
                    if os.path.lexists(tmp_path):
                        os.unlink(tmp_path)
                except OSError:
                    pass
    finally:
        if src_fd >= 0:
            try:
                os.close(src_fd)
            except OSError:
                pass

    version_name = os.path.basename(target)
    guarded = {version_name}
    if isinstance(protect, str):
        guarded.add(protect)
    elif protect:
        guarded.update(protect)
    if prune:
        _prune_versions(
            versions_root,
            canonical,
            space_root,
            max_versions,
            protect=guarded,
        )
    if not os.path.exists(target):
        # 理论上被 protect 保住了；真丢了就 fail-closed，别把幽灵路径交出去
        raise OSError("历史副本在清理后丢失")
    logger.info("[fs_versions] 已保留团队文件历史: %s -> %s", canonical, target)
    return target


def prune_team_file_versions(
    path: str,
    *,
    max_versions: int = DEFAULT_MAX_VERSIONS_PER_FILE,
    protect: Optional[Iterable[str]] = None,
) -> int:
    """按上限清理某个团队文件的旧历史；配合 ``prune=False`` 的延迟清理使用。

    非团队路径 / 目标不存在 / 目标不是文件 → 返回 0。``protect`` 与
    :func:`backup_team_file_before_overwrite` 同义：这些历史副本名即使超限也保留。
    """
    if not path or is_versions_path(path):
        return 0
    space_root = _space_root_for(path)
    if not space_root:
        return 0
    canonical = canonical_fs_path(path)
    if not os.path.isfile(canonical):
        return 0
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    return _prune_versions(
        versions_root,
        canonical,
        space_root,
        max_versions,
        protect=protect,
    )


# --------------------------------------------------------------------------- #
# 历史查看与回滚
#
# 用户在界面上要能「看到某份团队文件改过几次、每次是什么、能不能退回去」。
# 备份一直在落盘，但没有读取入口等于没有——出事时只能让运维进机器捞文件。
#
# 安全不变量：`version_id` 只能取**列举结果里出现过的名字**，绝不拿用户输入拼路径。
# 版本文件名里本身就带时间戳，攻击者若能把 `../` 塞进来就能读到空间内任意文件。
# --------------------------------------------------------------------------- #


def _version_entries(path: str) -> list[tuple[str, str, str]]:
    """`[(版本文件名, 绝对路径, stamp)]`，新 → 旧。

    与 `_prune_versions()` 共用 `_match_version_name()` / `_version_sort_key()`，
    保证「清理会留下哪些」「界面能看到哪些」「按什么顺序」三处永远一致。
    """
    space_root = _space_root_for(path)
    if not space_root:
        return []
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    parent, basename = _version_dir_and_basename(
        versions_root, canonical_fs_path(path), space_root
    )
    if not os.path.isdir(parent):
        return []
    entries: list[tuple[str, str, str]] = []
    # 新 → 旧
    for name in reversed(_list_version_names(parent, basename)):
        full = os.path.join(parent, name)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        matched = _match_version_name(basename, name)
        if not matched:
            continue
        entries.append((name, full, matched[0]))
    return entries


def list_file_versions(
    path: str,
    *,
    limit: int = DEFAULT_MAX_VERSIONS_PER_FILE,
) -> list[dict[str, object]]:
    """列出某团队文件的历史版本（新 → 旧）；非团队路径返回空列表。

    `limit` 与 `_prune_versions()` 的保留上限同一口径：正常路径上磁盘不会超过它，
    但手工拷入 / 历史配置变更 / 旧版本残留都可能让目录里多出副本，
    接口侧按上限截断才是规格 §14.3「同一文件最多 20 份」的兜底。
    """
    versions: list[dict[str, object]] = []
    for name, full, stamp in _version_entries(path)[: max(0, int(limit))]:
        try:
            stat = os.stat(full)
        except OSError:
            continue
        versions.append(
            {
                "version_id": name,
                "stamp": stamp,
                "size": int(stat.st_size),
                "mtime": float(stat.st_mtime),
            }
        )
    return versions


def _resolve_version_file(path: str, version_id: str) -> str:
    """把 `version_id` 映射成绝对路径；不在列举结果里一律拒绝。"""
    wanted = str(version_id or "").strip()
    if not wanted or os.sep in wanted or (os.altsep and os.altsep in wanted) or "/" in wanted:
        raise VersionsPathError("版本标识不合法")
    if wanted in {".", ".."}:
        raise VersionsPathError("版本标识不合法")
    for name, full, _stamp in _version_entries(path):
        if name == wanted:
            return full
    raise VersionNotFoundError("该版本不存在（可能已被清理）")


def read_file_version(
    path: str,
    version_id: str,
    *,
    max_bytes: Optional[int] = None,
) -> bytes:
    """读取某历史版本的原始字节（供预览/下载）。

    `max_bytes` 是**读之前**的大小校验：历史副本可能比预览上限大得多（它是原文件的
    完整拷贝），先整读再判会让一次预览就把整个文件吃进内存。
    """
    full = _resolve_version_file(path, version_id)
    if max_bytes is not None:
        try:
            size = os.path.getsize(full)
        except OSError as exc:
            raise VersionsIOError(f"读取历史版本失败：{exc}") from exc
        if size > max_bytes:
            raise VersionTooLargeError(
                f"该版本过大（>{max_bytes // 1024}KB），无法在线预览；需要它请先回滚再打开查看。"
            )
    try:
        with open(full, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise VersionsIOError(f"读取历史版本失败：{exc}") from exc


def restore_file_version(path: str, version_id: str) -> dict[str, object]:
    """把某历史版本回滚为当前内容。

    **回滚前先备份当前内容**：回滚本身也是一次覆盖写，如果不留旧版，用户点错一次
    就再也回不到回滚前的状态了——那等于用「回滚」制造出新的不可回滚损失。

    顺序是「先把目标版本快照到临时文件 → 再备份当前内容 → 最后原子替换」：
    备份会触发保留上限清理，满额时被删掉的可能正是用户要回滚的那一份
    （最旧的那份），先备份再读就会 100% 失败——而这恰恰是最需要回滚的场景。
    """
    from app.utils.team_write_guard import team_file_write_lock

    canonical = canonical_fs_path(path)
    with team_file_write_lock(canonical):
        full = _resolve_version_file(path, version_id)
        try:
            current_stat = os.lstat(canonical)
        except FileNotFoundError as exc:
            raise VersionNotFoundError(
                "原文件已不存在，无法回滚（可先重新创建该文件）"
            ) from exc
        if not stat.S_ISREG(current_stat.st_mode):
            raise VersionNotFoundError("原文件已不存在，无法回滚（可先重新创建该文件）")

        target_dir = os.path.dirname(canonical) or None
        try:
            fd, snapshot_path = tempfile.mkstemp(
                dir=target_dir, prefix=_RESTORE_TMP_PREFIX, suffix=".tmp"
            )
            os.close(fd)
        except OSError as exc:
            raise VersionsIOError(f"回滚失败：无法创建临时文件（{exc}）") from exc

        previous: Optional[str] = None
        replaced = False
        try:
            shutil.copy2(full, snapshot_path)
            # 回滚不应该改变当前文件的权限位 / 属主：copy2 带过来的是历史副本自身的
            # mode（备份模块统一设成 0660），直接 replace 会把 0640 放大成 0660，或把
            # 可执行位抹掉。快照落盘后立即恢复成「当前目标」的安全元数据。
            try:
                os.chmod(snapshot_path, stat.S_IMODE(current_stat.st_mode))
            except OSError:
                pass
            if hasattr(os, "chown"):
                try:
                    os.chown(snapshot_path, current_stat.st_uid, current_stat.st_gid)
                except OSError:
                    pass
            from app.utils.team_write_guard import fsync_file, fsync_parent_directory

            fsync_file(snapshot_path)
            previous = backup_team_file_before_overwrite(
                canonical,
                protect=os.path.basename(full),
                prune=False,
                expected_stat=current_stat,
            )
            if not previous:
                raise OSError("无法保留回滚前的当前版本")
            os.replace(snapshot_path, canonical)
            replaced = True
            fsync_parent_directory(canonical)
        except VersionSourceChangedError as exc:
            raise VersionsIOError(f"回滚失败：{exc}") from exc
        except OSError as exc:
            # 回滚失败时不要留下「备份了一版但没改成」的误导：报告原因即可，
            # 备份本身无害（只是多一份历史）。
            raise VersionsIOError(f"回滚失败：{exc}") from exc
        finally:
            try:
                if os.path.exists(snapshot_path):
                    os.remove(snapshot_path)
            except OSError:
                logger.debug("[fs_versions] 清理回滚临时文件失败: %s", snapshot_path, exc_info=True)
            if not replaced and previous:
                # 目标未被本次操作替换成功时，只删除刚建的重复备份；若目标已被
                # 其他写者改动（例如外部进程不认锁），备份可能是唯一旧版本，必须保留。
                try:
                    current_now = os.lstat(canonical)
                    if (
                        current_now.st_dev == current_stat.st_dev
                        and current_now.st_ino == current_stat.st_ino
                        and current_now.st_size == current_stat.st_size
                        and current_now.st_mtime_ns == current_stat.st_mtime_ns
                    ):
                        os.unlink(previous)
                except OSError:
                    logger.debug(
                        "[fs_versions] 清理回滚失败后的本次备份失败: %s",
                        previous,
                        exc_info=True,
                    )

        if previous:
            try:
                prune_team_file_versions(
                    canonical,
                    protect={os.path.basename(full), os.path.basename(previous)},
                )
            except Exception:  # noqa: BLE001 - 清理旧历史失败不影响已成功的回滚
                logger.warning(
                    "[fs_versions] 已回滚 %s，但清理旧历史失败", canonical, exc_info=True
                )

        try:
            size = os.stat(canonical).st_size
        except OSError:
            size = 0
    logger.info(
        "[fs_versions] 已回滚 %s 到版本 %s（回滚前已备份为 %s）", canonical, version_id, previous
    )
    return {
        "path": canonical,
        "version_id": str(version_id),
        "size": int(size),
        "backup_of_previous": os.path.basename(previous) if previous else None,
    }


# --------------------------------------------------------------------------- #
# 历史副本生命周期联动（重命名 / 移动 / 删除进回收站 / 还原 / 彻底清空）
#
# 历史副本按相对路径镜像存放在 `<space>/.versions/` 下。如果文件被删、移走或改名时
# 不联动 `.versions`：
# 1. 同目录有写权限的成员新建同名空文件就能直接预览/回滚已被彻底删除或移入机密目录
#    的原文件历史正文（安全越权）；
# 2. 正常重命名/移动后历史版本凭空消失，永久沦为磁盘孤儿垃圾。
# --------------------------------------------------------------------------- #


def _prune_empty_version_dirs(directory: str, stop_at: str) -> None:
    """自底向上清理 `.versions` 下搬空后的中间目录，止步于 `stop_at`（不含）。"""
    stop_real = canonical_fs_path(stop_at)
    current = canonical_fs_path(directory)
    while current and current != stop_real and current.startswith(stop_real + os.sep):
        try:
            os.rmdir(current)
        except OSError:
            break
        current = os.path.dirname(current)


def _rollback_moved(moved: list[tuple[str, str]], *, what: str) -> None:
    """把已搬走的副本按相反顺序搬回去（失败只记日志，绝不掩盖原始异常）。

    `relocate_team_versions` / `archive_versions_for_trash` 中途失败时，若只是裸抛，
    调用方拿不到「已经搬走了哪些」，于是只搬回条目本身 —— 历史副本留在新路径，
    `.versions` 进入「一半在新名」的分裂态（review P1 复核）。
    """
    for dst, src in reversed(moved):
        try:
            if os.path.lexists(dst) and not os.path.lexists(src):
                os.makedirs(os.path.dirname(src), mode=0o770, exist_ok=True)
                shutil.move(dst, src)
        except OSError:
            logger.warning("[versions] %s 回滚失败，请人工核对: %s -> %s", what, dst, src, exc_info=True)


def _merge_move_tree(src_dir: str, dst_dir: str) -> list[tuple[str, str]]:
    """将 `src_dir` 搬到 `dst_dir`（若 `dst_dir` 已存在则逐文件安全合并），返回 `(dst, src)` 列表。"""
    moved: list[tuple[str, str]] = []
    if not os.path.isdir(src_dir):
        return moved
    if not os.path.lexists(dst_dir):
        os.makedirs(os.path.dirname(dst_dir), mode=0o770, exist_ok=True)
        shutil.move(src_dir, dst_dir)
        moved.append((dst_dir, src_dir))
        return moved
    try:
        for walk_root, dirs, files in os.walk(src_dir, followlinks=False):
            rel = os.path.relpath(walk_root, src_dir)
            target_root = dst_dir if rel == "." else os.path.join(dst_dir, rel)
            os.makedirs(target_root, mode=0o770, exist_ok=True)
            for fname in files:
                sfile = os.path.join(walk_root, fname)
                if os.path.islink(sfile):
                    continue
                dfile = os.path.join(target_root, fname)
                if os.path.lexists(dfile):
                    # 极少数目标历史已重名：必须传纯文件名 fname 保持原时间戳并递增序号，
                    # 绝不传绝对路径 dfile（否则无法匹配正则导致篡改 stamp 或产生隐形垃圾）。
                    owner_base = fname.rsplit(".", 1)[0] if "." in fname else fname
                    allocated = _alloc_conflict_free_version_name(
                        target_root, owner_base, fname
                    )
                    if not allocated:
                        raise OSError(f"无法为冲突历史副本分配新名称: {fname}")
                    dfile = allocated
                shutil.move(sfile, dfile)
                moved.append((dfile, sfile))
    except OSError:
        _rollback_moved(moved, what="历史副本合并")
        raise
    shutil.rmtree(src_dir, ignore_errors=True)
    return moved

def relocate_team_versions(
    old_path: str,
    new_path: str,
    *,
    is_dir: bool,
) -> list[tuple[str, str]]:
    """同空间重命名或移动团队文件/目录后，同步迁移 `.versions` 下的历史副本。

    返回 `[(新路径, 旧路径)]`，供数据库事务失败回滚时反向还原。
    """
    old_space = _space_root_for(old_path)
    new_space = _space_root_for(new_path)
    if not old_space or not new_space or canonical_fs_path(old_space) != canonical_fs_path(new_space):
        return []
    versions_root = os.path.join(old_space, TEAM_VERSIONS_DIR_NAME)
    if not os.path.isdir(versions_root):
        return []

    old_parts = _relative_parts(old_path, old_space)
    new_parts = _relative_parts(new_path, new_space)
    if not old_parts or not new_parts:
        return []

    moved: list[tuple[str, str]] = []
    if is_dir:
        src_dir = os.path.join(versions_root, *old_parts)
        dst_dir = os.path.join(versions_root, *new_parts)
        if os.path.isdir(src_dir) and canonical_fs_path(src_dir) != canonical_fs_path(dst_dir):
            moved.extend(_merge_move_tree(src_dir, dst_dir))
            _prune_empty_version_dirs(os.path.dirname(src_dir), versions_root)
        return moved

    old_parent, old_base = _version_dir_and_basename(versions_root, old_path, old_space)
    new_parent, new_base = _version_dir_and_basename(versions_root, new_path, new_space)
    if not os.path.isdir(old_parent):
        return []
    names = _list_version_names(old_parent, old_base)
    if not names:
        return []
    os.makedirs(new_parent, mode=0o770, exist_ok=True)
    for name in names:
        src_file = os.path.join(old_parent, name)
        if os.path.islink(src_file) or not os.path.isfile(src_file):
            continue
        suffix = name[len(old_base):]
        target_name = f"{new_base}{suffix}"
        dst_file = os.path.join(new_parent, target_name)
        if os.path.lexists(dst_file):
            # 防止目标位置已有旧残留撞名：传纯文件名 target_name 保留原 stamp 递增序号，
            # 分配失败必须抛错触发回滚，绝不静默覆盖目标已有历史副本。
            allocated = _alloc_conflict_free_version_name(
                new_parent, new_base, target_name
            )
            if not allocated:
                _rollback_moved(moved, what="历史副本迁移")
                raise OSError(f"无法为冲突历史副本分配新名称: {target_name}")
            dst_file = allocated
        try:
            shutil.move(src_file, dst_file)
        except OSError:
            _rollback_moved(moved, what="历史副本迁移")
            raise
        moved.append((dst_file, src_file))
    _prune_empty_version_dirs(old_parent, versions_root)
    return moved


def rollback_relocated_versions(moved: list[tuple[str, str]]) -> None:
    """将 `relocate_team_versions` 搬移的历史副本逆序回退。"""
    for dst, src in reversed(moved):
        try:
            if not os.path.lexists(dst):
                continue
            os.makedirs(os.path.dirname(src), mode=0o770, exist_ok=True)
            shutil.move(dst, src)
        except OSError:
            logger.warning("[fs_versions] 回退历史版本失败: %s -> %s", dst, src, exc_info=True)


def archive_versions_for_trash(
    source_path: str,
    trash_dir: str,
    trashed_name: str,
    *,
    is_dir: bool,
) -> Optional[str]:
    """删除团队文件/目录移入回收站时，把对应的 `.versions` 历史副本一并隔离到回收站归档区。

    隔离后原路径在 `.versions` 下不再有任何副本：即便有写权限的成员立刻新建同名空文件，
    也绝不会继承/读取到被删除文件的历史正文；所有者还原条目时由 `restore_versions_from_trash`
    再把副本完整带回。
    """
    space_root = _space_root_for(source_path)
    if not space_root:
        return None
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    if not os.path.isdir(versions_root):
        return None

    archive_root = os.path.join(trash_dir, TRASH_VERSIONS_ARCHIVE_DIR_NAME)
    slot_dir = os.path.join(archive_root, trashed_name)

    if is_dir:
        parts = _relative_parts(source_path, space_root)
        if not parts:
            return None
        src_dir = os.path.join(versions_root, *parts)
        if not os.path.isdir(src_dir):
            return None
        os.makedirs(archive_root, mode=0o770, exist_ok=True)
        shutil.move(src_dir, slot_dir)
        _prune_empty_version_dirs(os.path.dirname(src_dir), versions_root)
        return slot_dir

    old_parent, old_base = _version_dir_and_basename(versions_root, source_path, space_root)
    if not os.path.isdir(old_parent):
        return None
    names = _list_version_names(old_parent, old_base)
    if not names:
        return None
    os.makedirs(slot_dir, mode=0o770, exist_ok=True)
    archived: list[tuple[str, str]] = []
    for name in names:
        src_file = os.path.join(old_parent, name)
        if os.path.islink(src_file) or not os.path.isfile(src_file):
            continue
        dst_file = os.path.join(slot_dir, name)
        try:
            shutil.move(src_file, dst_file)
        except OSError:
            # 归档失败必须把已挪走的搬回 `.versions`：否则历史一半在回收站、
            # 一半在原处，还原时只能拼回一部分（review P1 复核）。
            _rollback_moved(archived, what="历史副本归档")
            raise
        archived.append((dst_file, src_file))
    moved_any = bool(archived)
    _prune_empty_version_dirs(old_parent, versions_root)
    if not moved_any:
        shutil.rmtree(slot_dir, ignore_errors=True)
        return None
    return slot_dir


def _alloc_conflict_free_version_name(
    parent: str, base: str, target_name: str
) -> Optional[str]:
    """为已存在的 `target_name` 分配一个**仍能被识别**的历史名。

    历史副本名必须是 `<base>.<stamp>[-seq]`（`_VERSION_SUFFIX_RE`）：只保留文件却换成
    `.restoredN` 这类后缀，`_match_version_name` 认不出，`list_file_versions()` 不展示、
    pruner 也不清理，界面上等于历史丢了。所以撞名时保留原 stamp、递增序号。
    """
    prefix = base + "."
    suffix = target_name[len(prefix):] if target_name.startswith(prefix) else ""
    matched = _VERSION_SUFFIX_RE.match(suffix)
    if matched:
        stamp = matched.group("stamp")
        start = int(matched.group("seq") or 0) + 1
    else:  # pragma: no cover - 归档名理论上一定匹配，兜底用当前时间戳
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        start = 1
    for seq in range(start, start + _MAX_SAME_SECOND_VERSIONS):
        candidate = os.path.join(parent, f"{base}.{stamp}-{seq}")
        if not os.path.lexists(candidate):
            return candidate
    return None


def restore_versions_from_trash(
    trash_dir: str,
    trashed_name: str,
    restored_path: str,
    *,
    is_dir: bool,
    original_name: Optional[str] = None,
) -> bool:
    """从回收站还原团队条目时，将暂存的历史副本恢复到新落点对应的 `.versions` 路径。

    返回是否实际回迁了历史副本，供调用方在后续授权恢复失败时决定是否重新隔离回回收站。
    """
    slot_dir = os.path.join(trash_dir, TRASH_VERSIONS_ARCHIVE_DIR_NAME, trashed_name)
    if not os.path.isdir(slot_dir):
        return False
    space_root = _space_root_for(restored_path)
    if not space_root:
        return False
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    os.makedirs(versions_root, mode=0o770, exist_ok=True)

    if is_dir:
        parts = _relative_parts(restored_path, space_root)
        if not parts:
            return False
        has_entries = any(bool(files or dirs) for _, dirs, files in os.walk(slot_dir))
        dst_dir = os.path.join(versions_root, *parts)
        _merge_move_tree(slot_dir, dst_dir)
        return has_entries

    new_parent, new_base = _version_dir_and_basename(versions_root, restored_path, space_root)
    os.makedirs(new_parent, mode=0o770, exist_ok=True)
    # 归档目录里的历史文件名同样经过 _safe_version_basename 截断，必须同口径匹配。
    old_base = _safe_version_basename(original_name) if original_name else new_base
    restored_any = False
    for name in _safe_listdir(slot_dir):
        src_file = os.path.join(slot_dir, name)
        if os.path.islink(src_file) or not os.path.isfile(src_file):
            continue
        matched = _match_version_name(old_base, name)
        if matched is not None:
            suffix = name[len(old_base):]
            target_name = f"{new_base}{suffix}"
        else:
            # 若原名与归档前缀不完全匹配，尝试剥除旧前缀按正则后缀保留
            dot_idx = name.rfind(".")
            if dot_idx > 0 and _VERSION_SUFFIX_RE.match(name[dot_idx + 1:]):
                target_name = f"{new_base}{name[dot_idx:]}"
            else:
                target_name = name
        dst_file = os.path.join(new_parent, target_name)
        if os.path.lexists(dst_file):
            dst_file = _alloc_conflict_free_version_name(new_parent, new_base, target_name) or ""
            if not dst_file:
                logger.warning(
                    "[versions] 历史副本撞名且无法分配新名，保留在回收站: %s", target_name
                )
                continue
        shutil.move(src_file, dst_file)
        restored_any = True
    # 只删**空**目录：还有没搬走的副本时（上面 continue 的分支）必须留着，
    # 否则等于把它们删了却没有任何提示。
    try:
        if not os.listdir(slot_dir):
            os.rmdir(slot_dir)
    except OSError:
        pass
    return restored_any


def purge_archived_versions(trash_dir: str, trashed_name: Optional[str] = None) -> None:
    """彻底删除单条回收项或清空回收站时，同步销毁暂存的 `.versions` 历史副本。"""
    archive_root = os.path.join(trash_dir, TRASH_VERSIONS_ARCHIVE_DIR_NAME)
    if not os.path.isdir(archive_root):
        return
    if trashed_name is None:
        shutil.rmtree(archive_root, ignore_errors=True)
        return
    slot_dir = os.path.join(archive_root, trashed_name)
    if os.path.lexists(slot_dir):
        shutil.rmtree(slot_dir, ignore_errors=True)
