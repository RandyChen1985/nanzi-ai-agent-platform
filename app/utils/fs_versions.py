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

import logging
import os
import re
import shutil
import tempfile
from datetime import datetime
from typing import Iterable, Optional

from app.utils.fs_access import canonical_fs_path, get_team_root, is_team_fs_path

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


class VersionsPathError(ValueError):
    """参数 / 路径不合法（历史目录本身、非法版本标识等）。

    端点把它映射成 400：这是「你传的东西不对」，不是「服务坏了」。
    """


class VersionNotFoundError(VersionsPathError):
    """要操作的版本不在列举结果里（或已被清理）——端点映射 404。"""


class VersionTooLargeError(VersionsPathError):
    """历史版本超出预览上限——端点映射 400 并提示下载后查看。"""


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
    canonical = canonical_fs_path(path)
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
    canonical = canonical_fs_path(path or "").casefold()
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


def _version_target(versions_root: str, path: str, space_root: str, stamp: str) -> str:
    """`<versions>/<相对路径>.<时间戳>`。

    相对路径保留原有层级（`docs/a/b.md` → `.versions/docs/a/b.md.<stamp>`），
    人一眼能看出是哪个文件的历史，不必再拼一张映射表。
    """
    parts = _relative_parts(path, space_root)
    return os.path.join(versions_root, *parts) + f".{stamp}"


def _version_dir_and_basename(
    versions_root: str, path: str, space_root: str
) -> tuple[str, str]:
    """该文件的历史副本应落在哪个目录、文件名前缀是什么。"""
    parts = _relative_parts(path, space_root)
    base = os.path.join(versions_root, *parts)
    return os.path.dirname(base), os.path.basename(base)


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


def backup_team_file_before_overwrite(
    path: str,
    *,
    max_versions: int = DEFAULT_MAX_VERSIONS_PER_FILE,
    protect: Optional[Iterable[str]] = None,
) -> Optional[str]:
    """覆盖写团队文件前，把现有内容复制一份历史；返回历史路径。

    - 非团队路径 / 目标不存在 / 目标不是文件 → 返回 `None`（无需备份）；
    - 目标在 `.versions` 里 → 抛 `VersionsPathError`（不允许写历史本身）；
    - 其它 IO 错误**向上抛**：调用方必须据此放弃写入（fail-closed），
      否则会留下无法回滚的覆盖。
    """
    if not path:
        return None
    if is_versions_path(path):
        raise VersionsPathError(
            "团队空间的历史副本目录（.versions）不可直接写入。"
        )
    space_root = _space_root_for(path)
    if not space_root:
        return None
    canonical = canonical_fs_path(path)
    if not os.path.isfile(canonical):
        # 新建文件没有旧版本可留
        return None

    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    os.makedirs(versions_root, mode=0o770, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base_target = _version_target(versions_root, canonical, space_root, stamp)
    parent, basename = _version_dir_and_basename(
        versions_root, canonical, space_root
    )
    os.makedirs(parent, mode=0o770, exist_ok=True)

    # 同一秒内重复写同一个文件：加序号，绝不覆盖已有历史（否则连历史都会丢）。
    #
    # 序号必须**单调递增**，不能去「找第一个空位」：文件名里没有别的时间信息，
    # 「新 → 旧」完全靠 `(stamp, 序号)` 排序。空位（序号小的那些）恰好是
    # `_prune_versions` 刚从「旧的」那一头删掉的，复用它会得到一个「名字最旧、
    # 内容最新」的副本——它会被下一次 pruner 优先删除，界面上也会被排到最后。
    # 所以序号从「该时间戳下已有的最大序号 + 1」开始。
    #
    # 分配用 `O_CREAT|O_EXCL` 排他创建：`exists()` 探测 + 复制之间没有原子性，
    # 两个并发覆盖同一文件的请求可能抢到同一个名字，后者会把前者刚写的历史覆盖掉
    # （丢一份历史且不报错）。排他创建让冲突变成 `FileExistsError`，顺延下一个序号。
    same_stamp_seqs = [
        matched[1]
        for matched in (
            _match_version_name(basename, name)
            for name in _safe_listdir(parent)
        )
        if matched is not None and matched[0] == stamp
    ]
    next_seq = (max(same_stamp_seqs) + 1) if same_stamp_seqs else 0
    target = ""
    for seq in range(next_seq, _MAX_SAME_SECOND_VERSIONS):
        candidate = base_target if seq == 0 else f"{base_target}-{seq}"
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
        except FileExistsError:
            continue
        except OSError:
            raise
        os.close(fd)
        target = candidate
        break
    if not target:
        raise OSError("无法为该文件分配唯一的历史副本名")

    try:
        # copyfile + copystat 而不是 copy2：目标文件已由上面的 O_EXCL 创建，
        # copy2 会把它当作「已存在」直接覆盖写（这没问题，但拿不到排他性保证）。
        # 这里保留 mtime（历史列表里能看到「这份是什么时候改成这样的」）。
        shutil.copyfile(canonical, target)
        shutil.copystat(canonical, target)
    except OSError:
        try:
            if os.path.exists(target):
                os.remove(target)
        except OSError:
            pass
        raise

    version_name = os.path.basename(target)
    guarded = {version_name}
    if isinstance(protect, str):
        guarded.add(protect)
    elif protect:
        guarded.update(protect)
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
        if not os.path.isfile(full):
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
    full = _resolve_version_file(path, version_id)
    canonical = canonical_fs_path(path)
    if not os.path.isfile(canonical):
        raise VersionNotFoundError("原文件已不存在，无法回滚（可先重新创建该文件）")

    target_dir = os.path.dirname(canonical) or None
    try:
        fd, snapshot_path = tempfile.mkstemp(
            dir=target_dir, prefix=_RESTORE_TMP_PREFIX, suffix=".tmp"
        )
        os.close(fd)
    except OSError as exc:
        raise VersionsIOError(f"回滚失败：无法创建临时文件（{exc}）") from exc

    try:
        shutil.copy2(full, snapshot_path)
        previous = backup_team_file_before_overwrite(
            canonical, protect=os.path.basename(full)
        )
        os.replace(snapshot_path, canonical)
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
