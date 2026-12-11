"""上传类硬上限的单一来源。

技能包（zip / tar.gz / tgz）与工作空间文件是两条独立链路：后者按
`WORKSPACE_UPLOAD_MAX_MB` 配置、流式落盘；技能包由管理员或普通用户手工导入，
一次性读进内存再解压，所以上限写死在这里，两个端点模块共用同一份数字。

放核心层而不是端点层，是为了让 `skills.py` 与 `personal_skills.py` 不必互相
导入（端点模块互相 import 容易绕出循环依赖）。
"""

import os
import threading
import time

#: 技能包上传大小上限（MB）。100MB 足够装下一套带脚本、模板与少量资源的技能；
#: 再大更适合走工作空间或 Git 仓库，而不是塞进一次表单上传。
SKILL_PACKAGE_MAX_MB = 100

#: 同上，字节形式，供 `len(content) > ...` 直接比较。
SKILL_PACKAGE_MAX_BYTES = SKILL_PACKAGE_MAX_MB * 1024 * 1024

# ---------------------------------------------------------------------------
# 文件个数预算（单一来源）
# ---------------------------------------------------------------------------

#: 单个目录允许的文件总数上限，**全部链路共用这一个数字**。
#:
#: 口径是「目录累计」而不是「单次请求」：此前的实现只数本次归档/本次请求的条目数，
#: 于是同一个目录解两次 4000 条的包、或手工循环单文件上传，都能无限累计，上限形同虚设。
#:
#: 覆盖的入口：
#:
#: - 工作空间「解压到…」（目标目录已有文件 + 本次归档文件数）
#: - 工作空间「上传到此目录」（目标目录已有文件数 + 1）
#: - 技能/个人技能的压缩包上传与导入（技能目录已有文件 + 本次归档文件数）
#: - 技能/个人技能的单文件上传（此前完全没有校验，可循环突破）
#: - 模型侧 ``write_skill_file`` / ``import_skill_from_sandbox``（累计写入预算）
MAX_FILES_PER_DIRECTORY = 200_000

# ---------------------------------------------------------------------------
# 单个技能目录的写入预算
# ---------------------------------------------------------------------------

#: 单个技能目录内允许的文件总数与总字节数。
#:
#: 这两个数字原先写死在 ``app/api/portal/endpoints/skills.py``，只管「解压压缩包」这一个
#: 入口。但技能资产还有第二个写入口——模型侧的 ``write_skill_file`` 工具：它一次写一个
#: 文件，单次看永远不超标，循环几百次就能把目录灌满（inode 与磁盘都会遭殃）。
#: 因此把预算上移到核心层，解压与工具写入共用同一份口径。
#:
#: 文件数直接取 :data:`MAX_FILES_PER_DIRECTORY`——技能目录与工作空间目录不该有两套
#: 数字，否则「同一份预算」只是注释里的说法。
SKILL_DIR_MAX_FILES = MAX_FILES_PER_DIRECTORY

#: 500MB ≈ 上传上限（100MB）的 5 倍余量：正常技能包压缩率本来就高，卡太紧会误伤。
SKILL_DIR_MAX_BYTES = 500 * 1024 * 1024

#: 单个技能资产文件的大小上限，对齐 ``POST /personal-skills/{id}/upload`` 的 10MB。
SKILL_ASSET_MAX_FILE_MB = 10
SKILL_ASSET_MAX_FILE_BYTES = SKILL_ASSET_MAX_FILE_MB * 1024 * 1024


def count_files_under(root: str, *, stop_above: int | None = None) -> int:
    """统计目录树内的文件个数（不跟随符号链接），供「目录累计」口径使用。

    为什么带上 ``stop_above``：调用方通常只关心「是否已超上限」，而不关心精确到达
    二十几万。命中 ``stop_above`` 后立刻返回（返回值只保证 ``> stop_above``），
    避免每次上传都在一个已经很大的目录上白走一遍完整遍历。

    统计口径是**目录项里的非目录条目**：目录本身不计数；符号链接（含软链目录）一律
    跳过且不跟随；其余条目（普通文件、FIFO、socket 等）各计一个。实现用 ``os.scandir``
    迭代目录项，借系统提供的目录项类型信息避免对每个文件额外发起 ``lstat`` 系统调用。
    """
    limit = stop_above
    root_str = str(root or "")
    if not root_str or not os.path.isdir(root_str):
        return 0
    count = 0
    stack = [root_str]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            count += 1
                            if limit is not None and count > limit:
                                return count
                    except OSError:
                        continue
        except OSError:
            continue
    return count


# ---------------------------------------------------------------------------
# 工作空间写入上限（工作区容量与「复制到团队空间」共用）
# ---------------------------------------------------------------------------

#: 单次写入/复制的默认字节上限（`WORKSPACE_UPLOAD_MAX_MB` 缺失或非法时的回退值）。
#: 按 `WORKSPACE_UPLOAD_MAX_MB` 配置；该键缺失或非法时才用这个数字。
DEFAULT_UPLOAD_MAX_BYTES = 200 * 1024 * 1024

#: 「判目录文件数是否已满」的短缓存 TTL（秒）。
#:
#: 单文件上传时每个请求扫一次 parent 子树无所谓；文件夹上传是**一个文件一个请求**，
#: 5000 个文件的目录就会把同一棵子树遍历 5000 次（O(N²)，实测大文件夹明显变慢）。
#: 缓存 1 秒足以覆盖一批连续请求（前端队列并发 3，单文件间隔远小于 1 秒）。
#:
#: 代价是「何时触发 413」最多滞后 1 秒：上限本身不变，只是刚删完大量文件后可能还拒一次。
COUNT_FILES_CACHE_TTL_SECONDS = 1.0

#: 缓存条目上限：超过就整体清空，避免长期运行后按目录无界增长。
COUNT_FILES_CACHE_MAX_ENTRIES = 4096

_count_files_cache: dict[str, tuple[float, int]] = {}
_count_files_lock = threading.Lock()


def workspace_upload_max_bytes() -> int:
    """读取工作空间写入上限（字节）。配置缺失或非法时回退默认值，保证接口始终可用。"""
    try:
        from app.core.config import settings

        megabytes = int(getattr(settings, "WORKSPACE_UPLOAD_MAX_MB", 0) or 0)
    except Exception:  # noqa: BLE001 - 配置读取失败不该让写入链路整体不可用
        megabytes = 0
    if megabytes <= 0:
        return DEFAULT_UPLOAD_MAX_BYTES
    return megabytes * 1024 * 1024


def format_size_limit(limit_bytes: int) -> str:
    """把字节上限格式化成提示语里的「NMB / NGB」。"""
    if limit_bytes >= 1024 * 1024 * 1024:
        return f"{max(1, limit_bytes // (1024 * 1024 * 1024))}GB"
    return f"{max(1, limit_bytes // (1024 * 1024))}MB"


def count_files_for_limit(directory: str) -> int:
    """判「目录文件数上限」用的计数，1 秒内同一目录复用上一次结果。

    口径（父目录累计、不跟随软链）与 :func:`count_files_under` 完全一致，只是外面包了
    一层短缓存，把一批连续上传请求摊平成接近一次遍历。

    调用方必须放进线程池（本函数会做真实磁盘遍历）。
    """
    key = os.path.normpath(str(directory or ""))
    if not key:
        return 0
    now = time.monotonic()
    with _count_files_lock:
        cached = _count_files_cache.get(key)
    if cached is not None and (now - cached[0]) < COUNT_FILES_CACHE_TTL_SECONDS:
        return cached[1]

    counted = count_files_under(key, stop_above=MAX_FILES_PER_DIRECTORY)
    with _count_files_lock:
        if len(_count_files_cache) >= COUNT_FILES_CACHE_MAX_ENTRIES:
            _count_files_cache.clear()
        _count_files_cache[key] = (now, counted)
    return counted
