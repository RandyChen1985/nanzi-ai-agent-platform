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
2. **`.versions` 只由本模块写**：调用方写入前必须过 `assert_not_versions_path()`，
   否则模型/用户可以把历史本身覆盖掉，回滚能力就没了。
3. **备份失败要 fail-closed**：调用方在备份抛错时**放弃本次写入**。宁可让一次写入
   失败，也不要留下「无法回滚的覆盖」——那正是这个模块存在的理由。
"""
from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime
from typing import Optional

from app.utils.fs_access import canonical_fs_path, get_team_root, is_team_fs_path

logger = logging.getLogger(__name__)

#: 历史副本目录名。以点开头，因此不会出现在 `/fs/list` 与用量统计里。
TEAM_VERSIONS_DIR_NAME = ".versions"

#: 同一文件最多保留多少份历史。超了删最旧的。
#: 20 份足够覆盖「今天被改坏了」的回滚需求，又不会让一个被频繁改写的文件吃掉磁盘。
DEFAULT_MAX_VERSIONS_PER_FILE = 20


class VersionsPathError(ValueError):
    """目标落在 `.versions` 里（不允许直接写历史本身）。"""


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
    canonical = canonical_fs_path(path or "")
    return canonical == versions_root or canonical.startswith(versions_root + os.sep)


def assert_not_versions_path(path: str) -> None:
    """禁止直接写历史目录：历史只由 `backup_team_file_before_overwrite()` 生成。"""
    if is_versions_path(path):
        raise VersionsPathError(
            "团队空间的历史副本目录（.versions）不可直接写入；它只用于保存覆盖前的旧版本。"
        )


def _version_target(versions_root: str, path: str, space_root: str, stamp: str) -> str:
    """`<versions>/<相对路径>.<时间戳>`。

    相对路径保留原有层级（`docs/a/b.md` → `.versions/docs/a/b.md.<stamp>`），
    人一眼能看出是哪个文件的历史，不必再拼一张映射表。
    """
    relative = os.path.relpath(canonical_fs_path(path), canonical_fs_path(space_root))
    parts = [part for part in relative.split(os.sep) if part not in ("", ".", "..")]
    return os.path.join(versions_root, *parts) + f".{stamp}"


def _prune_versions(versions_root: str, path: str, space_root: str, keep: int) -> int:
    """只保留该文件最近的 `keep` 份历史，返回删除数量。

    按「同前缀 + 时间戳后缀」精确匹配，不扫别的文件的历史——`docs/a.md` 的前缀
    也匹配不到 `docs/a.md.bak` 之外的东西。
    """
    relative = os.path.relpath(canonical_fs_path(path), canonical_fs_path(space_root))
    parts = [part for part in relative.split(os.sep) if part not in ("", ".", "..")]
    base = os.path.join(versions_root, *parts)
    parent = os.path.dirname(base)
    if not os.path.isdir(parent):
        return 0
    prefix = os.path.basename(base) + "."
    try:
        names = [name for name in os.listdir(parent) if name.startswith(prefix)]
    except OSError:
        return 0
    if len(names) <= keep:
        return 0
    removed = 0
    # 时间戳后缀是定长字典序（YYYYmmdd-HHMMSS），直接排序即时间序
    for name in sorted(names)[: len(names) - keep]:
        candidate = os.path.join(parent, name)
        if os.path.dirname(candidate) != parent or not os.path.isfile(candidate):
            continue
        try:
            os.remove(candidate)
            removed += 1
        except OSError:
            logger.debug("[fs_versions] 清理旧历史失败: %s", candidate, exc_info=True)
    return removed


def backup_team_file_before_overwrite(
    path: str,
    *,
    max_versions: int = DEFAULT_MAX_VERSIONS_PER_FILE,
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
    target = _version_target(versions_root, canonical, space_root, stamp)
    os.makedirs(os.path.dirname(target), mode=0o770, exist_ok=True)

    # 同一秒内重复写同一个文件：加序号，绝不覆盖已有历史（否则连历史都会丢）
    if os.path.exists(target):
        for index in range(1, 1000):
            candidate = f"{target}-{index}"
            if not os.path.exists(candidate):
                target = candidate
                break
        else:
            raise OSError("无法为该文件分配唯一的历史副本名")

    try:
        # copy2 保留 mtime：历史列表里能看到「这份是什么时候改成这样的」
        shutil.copy2(canonical, target)
    except OSError:
        try:
            if os.path.exists(target):
                os.remove(target)
        except OSError:
            pass
        raise

    _prune_versions(versions_root, canonical, space_root, max_versions)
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


def _version_entries(path: str) -> list[tuple[str, str]]:
    """`[(版本文件名, 绝对路径)]`，新 → 旧。

    与 `_prune_versions()` 同一套匹配规则（同前缀 + 时间戳后缀），保证
    「清理会留下哪些」与「界面能看到哪些」永远一致。
    """
    space_root = _space_root_for(path)
    if not space_root:
        return []
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    canonical = canonical_fs_path(path)
    relative = os.path.relpath(canonical, canonical_fs_path(space_root))
    parts = [part for part in relative.split(os.sep) if part not in ("", ".", "..")]
    base = os.path.join(versions_root, *parts)
    parent = os.path.dirname(base)
    if not os.path.isdir(parent):
        return []
    prefix = os.path.basename(base) + "."
    entries: list[tuple[str, str]] = []
    try:
        for name in os.listdir(parent):
            if not name.startswith(prefix):
                continue
            full = os.path.join(parent, name)
            if os.path.dirname(full) != parent or not os.path.isfile(full):
                continue
            entries.append((name, full))
    except OSError:
        return []
    # 时间戳后缀定长（YYYYmmdd-HHMMSS），同秒副本带 -1/-2 序号；倒序即最新在前
    entries.sort(key=lambda item: item[0], reverse=True)
    return entries


def list_file_versions(path: str) -> list[dict[str, object]]:
    """列出某团队文件的历史版本（新 → 旧）；非团队路径返回空列表。"""
    versions: list[dict[str, object]] = []
    for name, full in _version_entries(path):
        try:
            stat = os.stat(full)
        except OSError:
            continue
        # 版本文件名 = `<原文件名>.<时间戳>`，展示时去掉前缀
        original = os.path.basename(canonical_fs_path(path))
        stamp = name[len(original) + 1 :]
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
    for name, full in _version_entries(path):
        if name == wanted:
            return full
    raise VersionsPathError("该版本不存在（可能已被清理）")


def read_file_version(path: str, version_id: str) -> bytes:
    """读取某历史版本的原始字节（供预览/下载）。"""
    full = _resolve_version_file(path, version_id)
    try:
        with open(full, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise VersionsPathError(f"读取历史版本失败：{exc}") from exc


def restore_file_version(path: str, version_id: str) -> dict[str, object]:
    """把某历史版本回滚为当前内容。

    **回滚前先备份当前内容**：回滚本身也是一次覆盖写，如果不留旧版，用户点错一次
    就再也回不到回滚前的状态了——那等于用「回滚」制造出新的不可回滚损失。
    """
    full = _resolve_version_file(path, version_id)
    canonical = canonical_fs_path(path)
    if not os.path.isfile(canonical):
        raise VersionsPathError("原文件已不存在，无法回滚（可先重新创建该文件）")
    previous = backup_team_file_before_overwrite(canonical)
    try:
        shutil.copy2(full, canonical)
    except OSError as exc:
        # 回滚失败时不要留下「备份了一版但没改成」的误导：报告原因即可，
        # 备份本身无害（只是多一份历史）。
        raise VersionsPathError(f"回滚失败：{exc}") from exc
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
