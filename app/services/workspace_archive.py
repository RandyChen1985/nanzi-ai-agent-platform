"""工作空间压缩包解压。

只做「把一个压缩包安全地解到某个目录」这一件事，不关心 HTTP 与权限：

- 权限（源可读 / 目标可写）由 ``app/api/v1/endpoints/fs.py`` 在路由层收口；
- 这里负责格式识别、路径穿越防护、压缩炸弹配额、失败回滚。

刻意不引入第三方解压库：``zipfile`` / ``tarfile`` 足够覆盖产品支持的格式，
而 rar/7z 需要额外二进制依赖，收益不抵维护成本（前端会置灰并提示转换）。
"""

from __future__ import annotations

import os
import shutil
import tarfile
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List

from app.core.upload_limits import MAX_FILES_PER_DIRECTORY, count_files_under
from app.utils.fs_access import MAX_FILENAME_UTF8_BYTES, _truncate_utf8_prefix

#: 解压禁止落盘的高危扩展名（与复制到团队空间同口径：允许代码项目常见的 .py / .sh，
#: 但拦截双击可执行文件与 Web 服务端脚本，避免借 zip 上传再解压绕过上传黑名单）。
FORBIDDEN_EXTRACT_EXTENSIONS = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".com",
        ".msi",
        ".php",
        ".jsp",
        ".asp",
    }
)

# 解压后总字节数上限与文件个数上限的兜底默认值（路由层会用 settings 覆盖）。
DEFAULT_MAX_TOTAL_BYTES = 1024 * 1024 * 1024
#: 文件个数上限取核心层的同一份口径（与技能目录共用 200000）。
DEFAULT_MAX_ENTRIES = MAX_FILES_PER_DIRECTORY

# 顺序有意义：先匹配两级后缀，避免 ".tar.gz" 被当成 ".gz" 之类的误判。
SUPPORTED_SUFFIXES = (".tar.gz", ".tgz", ".tar", ".zip")
UNSUPPORTED_SUFFIXES = (".rar", ".7z", ".bz2", ".xz", ".zst")
_CHUNK_BYTES = 1024 * 1024


class ArchiveExtractError(Exception):
    """带 HTTP 语义的解压失败；路由层据此直接抛 ``HTTPException``。"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class ArchiveExtractResult:
    path: str
    file_count: int
    total_bytes: int
    skipped: List[Dict[str, str]] = field(default_factory=list)


def archive_suffix(path: str) -> str:
    """返回命中的受支持后缀（小写），不支持时返回空串。"""
    lower = str(path or "").lower()
    for suffix in SUPPORTED_SUFFIXES:
        if lower.endswith(suffix):
            return suffix
    return ""


def is_supported_archive(path: str) -> bool:
    return bool(archive_suffix(path))


def archive_stem(path: str) -> str:
    """压缩包名去掉后缀，作为默认子文件夹名；``.tar.gz`` 会去掉两层。"""
    base = os.path.basename(str(path or ""))
    suffix = archive_suffix(base)
    if suffix:
        return base[: -len(suffix)]
    return os.path.splitext(base)[0]


def extract_archive(
    archive_path: str,
    target_dir: str,
    subdir: str | None = None,
    *,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    max_entries: int = DEFAULT_MAX_ENTRIES,
    blocked_first_segments: tuple[str, ...] = (),
    can_write_path: Callable[[str], bool] | None = None,
    forbidden_extensions: frozenset[str] = FORBIDDEN_EXTRACT_EXTENSIONS,
) -> ArchiveExtractResult:
    """把 ``archive_path`` 解到 ``target_dir``（或其中的 ``subdir`` 子目录）。

    ``subdir`` 为空串时直接解到 ``target_dir`` 本身，为 ``None`` 时默认用压缩包文件名去后缀建子目录；
    同名子目录已存在时自动追加 ``_1``、``_2``，不覆盖也不合并。任何失败都会回滚本次写出的内容。
    """
    source = os.path.abspath(str(archive_path or ""))
    if not os.path.isfile(source):
        raise ArchiveExtractError("压缩包不存在或不是文件。", 404)
    suffix = archive_suffix(source)
    if not suffix:
        if str(source).lower().endswith(UNSUPPORTED_SUFFIXES):
            raise ArchiveExtractError("暂不支持 rar/7z 等格式，请先转换成 zip。", 400)
        raise ArchiveExtractError("不支持的压缩格式，仅支持 zip / tar / tar.gz / tgz。", 400)

    target_root = os.path.abspath(str(target_dir or ""))
    if not os.path.isdir(target_root):
        raise ArchiveExtractError("目标路径不是目录。", 400)

    # None = 调用方没指定，落默认同名子文件夹；空串 = 用户显式清空，直接解到目标目录。
    if subdir is None:
        # 默认子文件夹名来自压缩包文件名，用户**没有**指定过：`.backup.zip` 推导出
        # `.backup` 或 `public.zip` 撞保留名会被规则整包 400，而用户只是上传/解压了一个
        # 名字奇怪但合法的包。这里只对「推导名」做清洗回退，用户显式传入的仍严格拒绝。
        try:
            desired_name = _safe_subdir_name(
                archive_stem(source), blocked_names=blocked_first_segments
            )
        except ArchiveExtractError:
            sanitized = str(archive_stem(source) or "").strip().lstrip(".")
            try:
                desired_name = _safe_subdir_name(
                    sanitized or "extracted", blocked_names=blocked_first_segments
                )
            except ArchiveExtractError:
                desired_name = _safe_subdir_name(
                    "extracted", blocked_names=blocked_first_segments
                )
    elif not str(subdir).strip():
        desired_name = ""
    else:
        desired_name = _safe_subdir_name(
            str(subdir), blocked_names=blocked_first_segments
        )
    created_final_dir = False
    if desired_name:
        final_dir = os.path.join(target_root, desired_name)
        if os.path.lexists(final_dir):
            final_dir = _next_available_dir(target_root, desired_name)
        if can_write_path is not None and not can_write_path(final_dir):
            raise ArchiveExtractError("目标目录无写入权限，已中止解压。", 403)
        try:
            os.makedirs(final_dir, exist_ok=False)
        except FileExistsError:
            # 并发解压同名包时重试一次分配可用序号，仍冲突则返回 409 而非裸 500
            final_dir = _next_available_dir(target_root, desired_name)
            if can_write_path is not None and not can_write_path(final_dir):
                raise ArchiveExtractError("目标目录无写入权限，已中止解压。", 403)
            try:
                os.makedirs(final_dir, exist_ok=False)
            except FileExistsError as exc:
                raise ArchiveExtractError("目标位置已存在同名目录，请重试。", 409) from exc
        created_final_dir = True
    else:
        final_dir = target_root

    entry_limit = max(1, int(max_entries))
    # 累计口径：目标目录**已有**的文件也占预算。只数本次归档的话，同一个目录
    # 解两次 4000 条的包就能突破 5000，上限等于没有。
    existing_files = count_files_under(final_dir, stop_above=entry_limit)
    state = _ExtractState(
        final_dir=final_dir,
        max_total_bytes=max(1, int(max_total_bytes)),
        max_entries=entry_limit,
        existing_files=existing_files,
        blocked_first_segments=tuple(blocked_first_segments or ()),
        can_write_path=can_write_path,
        forbidden_extensions=frozenset(ext.lower() for ext in (forbidden_extensions or ())),
        # 数到「上限+1」就早停了：多出来的部分没数，消息里只能说「超过上限」
        existing_files_truncated=existing_files > entry_limit,
    )
    try:
        if suffix == ".zip":
            _extract_zip(source, state)
        else:
            _extract_tar(source, state)
    except ArchiveExtractError:
        _rollback(state, created_final_dir)
        raise
    except Exception as exc:  # 损坏的包、编码异常等
        _rollback(state, created_final_dir)
        raise ArchiveExtractError(f"解压失败：{exc}", 500) from exc

    return ArchiveExtractResult(
        path=final_dir,
        file_count=state.file_count,
        total_bytes=state.total_bytes,
        skipped=state.skipped,
    )


#: 响应里最多回报多少条「跳过」：再多也没有阅读价值，只会把 HTTP 响应撑爆。
MAX_SKIPPED_REPORTED = 200

#: 成员路径最大目录深度：限制隐式父目录的层数（`a/a/a/...` 也能把 inode 吃光）。
MAX_MEMBER_DEPTH = 32


@dataclass
class _ExtractState:
    final_dir: str
    max_total_bytes: int
    max_entries: int
    existing_files: int = 0
    # 早停时 existing_files 只是「已超过上限」的哨兵值，真实数量可能大得多
    existing_files_truncated: bool = False
    file_count: int = 0
    dir_count: int = 0
    total_bytes: int = 0
    skipped: List[Dict[str, str]] = field(default_factory=list)
    #: 跳过条目是否被截断（只回报前 `MAX_SKIPPED_REPORTED` 条）。
    skipped_truncated: bool = False
    written_paths: List[str] = field(default_factory=list)
    created_dirs: List[str] = field(default_factory=list)
    #: 落点首段不允许出现的目录名（团队空间传 `.versions` / `.trash`）。见 `_member_target()`。
    blocked_first_segments: tuple[str, ...] = ()
    #: 可选写权限回调（团队空间场景用于阻断解压进入只读收窄子目录）。
    can_write_path: Callable[[str], bool] | None = None
    #: 禁止解压落盘的扩展名集合（小写含点）。
    forbidden_extensions: frozenset[str] = field(default_factory=frozenset)

    @property
    def remaining_bytes(self) -> int:
        return self.max_total_bytes - self.total_bytes

    @property
    def existing_files_hint(self) -> str:
        """既有文件数的用户可读描述：早停后不能把哨兵值当精确数报出去。"""
        if self.existing_files_truncated:
            return f"已有超过 {self.max_entries} 个"
        return f"已有 {self.existing_files} 个"

    def ensure_entry_headroom(self, incoming: int) -> None:
        """本归档的文件数 + 目录已有文件数不得越过上限（累计口径）。"""
        if self.existing_files + incoming > self.max_entries:
            raise ArchiveExtractError(
                f"目标目录文件数将超过上限（{self.max_entries} 个，"
                f"{self.existing_files_hint}），已中止并回滚。",
                413,
            )

    def ensure_dir_headroom(self, incoming_dirs: int) -> None:
        """目录条目同样受上限约束：防止极小压缩包内含数十万空目录耗尽 inode。"""
        if incoming_dirs > self.max_entries:
            raise ArchiveExtractError(
                f"压缩包目录数超过上限（{self.max_entries} 个），已中止并回滚。",
                413,
            )

    def assert_writable(self, target_path: str, member_name: str) -> None:
        """校验成员落盘路径具备写权限（防止团队空间解压绕过只读收窄子目录）。"""
        if self.can_write_path is None:
            return
        if not self.can_write_path(target_path):
            raise ArchiveExtractError(
                f"无权写入压缩包成员所在目录（只读或未授权），已中止并回滚：{member_name}",
                403,
            )

    def assert_allowed_extension(self, target_path: str, member_name: str) -> None:
        """拦截压缩包内的高危可执行/服务端脚本扩展名（同时防尾随空格与尾随点号绕过）。"""
        if not self.forbidden_extensions:
            return
        base = os.path.basename(target_path).strip().rstrip(".")
        ext = os.path.splitext(base)[1].lower()
        if ext in self.forbidden_extensions:
            raise ArchiveExtractError(
                f"压缩包包含禁止解压的文件类型（{ext}），已中止并回滚：{member_name}",
                403,
            )

    def skip(self, name: str, reason: str) -> None:
        # 上限保护：非文件条目（symlink/hardlink）与越界名都会走到这里，一个 940KB 的
        # 包能产出 20 万条 skipped，这些还会原样进 HTTP 响应（review P0 复核）。
        if len(self.skipped) >= MAX_SKIPPED_REPORTED:
            self.skipped_truncated = True
            return
        self.skipped.append({"name": name, "reason": reason})

    def record_created_dirs(self) -> None:
        """隐式父目录同样计入上限。

        成员路径（`a/b/c/.../file`）会为每一级父目录 `os.makedirs` 建目录，这些目录
        既没有显式条目、也逃过了 `ensure_dir_headroom`：510KB 的 tar 就能建出 8 万个
        目录，把 data 卷的 inode 吃光（review P0 复核，已实测复现）。
        """
        if len(self.created_dirs) > self.max_entries:
            raise ArchiveExtractError(
                f"压缩包目录数超过上限（{self.max_entries} 个），已中止并回滚。",
                413,
            )


def _safe_subdir_name(
    raw: str | None,
    *,
    blocked_names: tuple[str, ...] = (),
) -> str:
    """子文件夹只能是单层非隐藏合法目录名；挡住分隔符、控制字符、点开头及保留名。"""
    name = str(raw or "").strip().replace("\\", "/")
    if not name:
        return ""
    if "/" in name or name in {".", ".."}:
        raise ArchiveExtractError("子文件夹名不合法，不能包含路径分隔符。", 400)
    if name.startswith("."):
        raise ArchiveExtractError("子文件夹名不能以 . 开头。", 400)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ArchiveExtractError("子文件夹名含非法控制字符。", 400)
    try:
        encoded = name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ArchiveExtractError("子文件夹名含非法字符。", 400) from exc
    if len(encoded) > 255:
        raise ArchiveExtractError("子文件夹名过长。", 400)
    if blocked_names and name.casefold() in {item.casefold() for item in blocked_names}:
        raise ArchiveExtractError(f"「{name}」是保留目录名，不能用作解压子文件夹。", 400)
    return name


def _next_available_dir(root: str, name: str) -> str:
    for index in range(1, 100):
        # 目录名没有扩展名语义：直接按 UTF-8 字节截断前缀再追加 `_index`，
        # 避免 `release.1.0` 被 os.path.splitext 误拆成 `release.1_1.0`，同时防止超过 255 字节触发 ENAMETOOLONG。
        suffix = f"_{index}"
        max_prefix_bytes = max(1, MAX_FILENAME_UTF8_BYTES - len(suffix.encode("utf-8")))
        prefix = _truncate_utf8_prefix(name, max_prefix_bytes) or "extracted"
        candidate = os.path.join(root, f"{prefix}{suffix}")
        if not os.path.lexists(candidate):
            return candidate
    raise ArchiveExtractError("同名目录过多，请先清理目标位置。", 409)


def _member_target(
    final_dir: str,
    member_name: str,
    blocked_first_segments: tuple[str, ...] = (),
) -> "str | None":
    """把成员名映射到最终路径，越界（zip slip）直接拒绝。

    `blocked_first_segments` 是「不允许出现在落点首段的目录名」（大小写不敏感比较）。
    团队空间用它挡住 `.versions` / `.trash`：这两个目录在判定层是**不可写**的
    （`fs_versions` 只允许备份模块写历史、回收站只给 owner/admin），如果压缩包的成员名
    直接写成 `.versions/docs/a.md.20991231-235959`，就能绕过所有 HTTP 写入口的检查，
    伪造出一份「未来时间戳」的历史——它会被界面当成最新版、还能被回滚进正文。

    命中时返回 `None`，由调用方 `state.skip()`（而不是整包失败）：一个正常包里混进
    点目录是很常见的事（`.DS_Store`、`.gitignore`），没必要因为它在团队目录就拒绝整个包。
    """
    normalized = str(member_name or "").replace("\\", "/")
    if not normalized:
        raise ArchiveExtractError("压缩包包含空成员名。", 400)
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        raise ArchiveExtractError(f"压缩包包含绝对路径成员：{member_name}", 400)
    # 深度上限：`a/a/a/.../f` 这种成员名会逐级建目录，PATH_MAX 之内也能堆出上千层，
    # 每层都是一个真实 inode（review P0 复核）。
    if normalized.count("/") > MAX_MEMBER_DEPTH:
        raise ArchiveExtractError(
            f"压缩包成员目录层级过深（上限 {MAX_MEMBER_DEPTH} 层）：{member_name}",
            400,
        )

    root = os.path.normpath(final_dir)
    target = os.path.normpath(os.path.join(root, normalized))
    if target != root and not target.startswith(root + os.sep):
        raise ArchiveExtractError(f"压缩包包含越界路径成员：{member_name}", 400)

    # 字符串路径落在界内还不够：界内可能早就有符号链接（用户或别的工具建的），
    # 沿它写下去就出了包外。对最近一个已存在的祖先做 realpath 校验。
    real_root = os.path.realpath(root)
    ancestor = os.path.dirname(target)
    while ancestor and not os.path.isdir(ancestor):
        parent = os.path.dirname(ancestor)
        if parent == ancestor:
            ancestor = ""
            break
        ancestor = parent
    real_ancestor = ""
    if ancestor:
        real_ancestor = os.path.realpath(ancestor)
        if real_ancestor != real_root and not real_ancestor.startswith(real_root + os.sep):
            raise ArchiveExtractError(
                f"压缩包成员会写入符号链接目录，已拒绝：{member_name}", 400
            )

    if blocked_first_segments:
        blocked = {name.casefold() for name in blocked_first_segments}
        relative = os.path.relpath(target, root)
        first_segment = "" if relative in ("", os.curdir) else relative.split(os.sep, 1)[0]
        if first_segment and first_segment.casefold() in blocked:
            return None
        # 同时对解引用后的 real_ancestor 校验首段：防止目录内软链（如 alias -> .trash）绕过保留目录拦截
        if real_ancestor and real_ancestor != real_root:
            real_rel = os.path.relpath(real_ancestor, real_root)
            real_first = "" if real_rel in ("", os.curdir) else real_rel.split(os.sep, 1)[0]
            if real_first and real_first.casefold() in blocked:
                return None
    return target


def _ensure_dir(path: str, created: List[str]) -> None:
    """逐层建目录并记录新建的层级，供失败时回滚。"""
    if not path or path == os.path.dirname(path):
        return
    missing: List[str] = []
    current = path
    while current and current != os.path.dirname(current):
        if os.path.isdir(current):
            break
        missing.append(current)
        current = os.path.dirname(current)
    for item in reversed(missing):
        os.makedirs(item, exist_ok=True)
        created.append(item)


def _rollback(state: _ExtractState, created_final_dir: bool) -> None:
    if created_final_dir:
        shutil.rmtree(state.final_dir, ignore_errors=True)
        return
    # 直接解到既有目录时只删本次写出的文件，再尽力删掉本次新建的空目录。
    for path in reversed(state.written_paths):
        try:
            os.remove(path)
        except OSError:
            pass
    for directory in reversed(state.created_dirs):
        try:
            os.rmdir(directory)
        except OSError:
            pass


def _copy_limited(source, target: str, state: _ExtractState) -> int:
    """边写边计数：成员声明大小可以伪造，实际写出量才算数。"""
    written = 0
    created_file = False
    try:
        with open(target, "xb") as handle:
            created_file = True
            # 建文件后立即登记：一旦中途超限(413)或解压流损坏，外层 _rollback 能立刻删掉半截文件
            state.written_paths.append(target)
            while True:
                chunk = source.read(_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > state.remaining_bytes:
                    handle.close()
                    raise ArchiveExtractError(
                        "解压后体积超过上限，已中止并回滚。", 413
                    )
                handle.write(chunk)
    except FileExistsError as exc:
        raise ArchiveExtractError("目标位置存在同名文件。", 409) from exc
    except Exception:
        if created_file and os.path.lexists(target):
            try:
                os.remove(target)
            except OSError:
                pass
        raise
    return written


#: 成员名解码的尝试顺序。UTF-8 必须排在 GBK 前面：UTF-8 的多字节序列有结构约束
#: （续字节必须是 10xxxxxx），随机 GBK 字节很难碰巧构成合法 UTF-8；反之 GBK 几乎
#: 任意字节对都能解出汉字，排在前面就会把「UTF-8 编码但没设 UTF-8 flag」的包解成
#: 乱码而且不报错。GB18030 作为 GBK 的超集兜底生僻字。
_NAME_ENCODINGS = ("utf-8", "gb18030", "gbk")


def _decode_member_name(raw: bytes) -> str | None:
    """按 ``_NAME_ENCODINGS`` 顺序严格解码，全失败返回 ``None``。"""
    for encoding in _NAME_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _zip_member_filename(info: zipfile.ZipInfo) -> str:
    """zip 文件名字节流解码。

    ZIP 规范里只有设了 UTF-8 flag（0x800）才是 UTF-8；否则 zipfile 按 cp437 解码。
    实际场景两头都有：国内打包工具常写 GBK 却不设 flag，也有工具写 UTF-8 却不设
    flag（实测「中文文件名.txt」会被解成「Σ╕¡µûçµûçΣ╗╢σÉì.txt」）。所以无 flag 时
    把 cp437 的结果还原成原始字节，再按 UTF-8 → GB18030 → GBK 逐个严试。
    """
    name = info.filename
    if not name or (info.flag_bits & 0x800):
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    return _decode_member_name(raw) or name


def _tar_member_filename(name: str) -> str:
    r"""tar 成员名修复。

    ``tarfile`` 默认按 UTF-8 + ``surrogateescape`` 解码：PAX/GNU 里正常写 UTF-8 的包
    没问题，但 GBK 打包的 tar 会留下一串 ``\udcXX`` 代理字符，直接用这个字符串建文件
    会抛 ``OSError: Operation not permitted``（实测如此，表现为「解压失败」而不是乱码）。
    这里只在确实存在代理字符时才重新解码，正常名字原样返回。
    """
    if not name or not any("\udc80" <= ch <= "\udcff" for ch in name):
        return name
    try:
        raw = name.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return name
    return _decode_member_name(raw) or name


def _extract_zip(archive: str, state: _ExtractState) -> None:
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        # 必须先解码成员名再判断目录：GBK 中有 118 个汉字（如 `淺`/`塡`/`奬`）第二字节为 0x5C（`\`），
        # 在 cp437 解码前用 `info.filename.endswith("\\")` 会把合法无后缀文件误判成空目录并丢内容。
        decoded_names = [_zip_member_filename(info) for info in infos]
        is_dir_flags = [
            info.is_dir() or decoded.endswith("/") or decoded.endswith("\\")
            for info, decoded in zip(infos, decoded_names)
        ]
        # 文件数按累计口径校验；目录数同步受上限约束防空目录炸弹耗尽 inode
        state.ensure_entry_headroom(sum(1 for is_d in is_dir_flags if not is_d))
        state.ensure_dir_headroom(sum(1 for is_d in is_dir_flags if is_d))
        declared = sum(
            max(info.file_size, 0)
            for info, is_d in zip(infos, is_dir_flags)
            if not is_d
        )
        if declared > state.max_total_bytes:
            raise ArchiveExtractError("解压后体积超过上限，已中止并回滚。", 413)

        for info, name, is_dir_entry in zip(infos, decoded_names, is_dir_flags):
            if not name:
                continue
            # 符号链接：高 16 位是 unix mode，S_IFLNK 标记
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                state.skip(name, "not_regular_file")
                continue
            target = _member_target(
                state.final_dir, name, state.blocked_first_segments
            )
            if target is None:
                state.skip(name, "reserved")
                continue
            if is_dir_entry:
                state.assert_writable(target, name)
                state.dir_count += 1
                state.ensure_dir_headroom(state.dir_count)
                _ensure_dir(target, state.created_dirs)
                state.record_created_dirs()
                continue
            state.assert_allowed_extension(target, name)
            state.assert_writable(target, name)
            if os.path.lexists(target):
                state.skip(name, "exists")
                continue
            _ensure_dir(os.path.dirname(target), state.created_dirs)
            state.record_created_dirs()
            with zf.open(info) as source:
                written = _copy_limited(source, target, state)
            state.file_count += 1
            state.total_bytes += written


def _extract_tar(archive: str, state: _ExtractState) -> None:
    # 迭代读取 tar 成员（tf.next()），绝不先 tf.getmembers() 把全量 header 载入内存：
    # 防止恶意 .tar.gz 炸弹在触发任何配额前就把内存/CPU 吃光。
    declared_bytes = 0
    seen_files = 0
    seen_dirs = 0
    seen_total = 0
    # 总成员迭代上限（含 symlink/FIFO 等跳过项）：防止恶意 .tar.gz 内塞数百万非文件 header 空转打满 CPU
    max_total_members = max(state.max_entries * 4, 20000)
    with tarfile.open(archive, "r:*") as tf:
        while True:
            member = tf.next()
            if member is None:
                break
            seen_total += 1
            if seen_total > max_total_members:
                raise ArchiveExtractError(
                    f"压缩包总成员数超过上限（{max_total_members} 个），已中止并回滚。",
                    413,
                )
            # 成员名先归一：GBK 打包的 tar 会带 surrogate 代理字符，见 _tar_member_filename
            member_name = _tar_member_filename(member.name)
            if member.isdir():
                seen_dirs += 1
                state.ensure_dir_headroom(seen_dirs)
                target = _member_target(
                    state.final_dir, member_name, state.blocked_first_segments
                )
                if target is None:
                    state.skip(member_name, "reserved")
                    continue
                state.assert_writable(target, member_name)
                state.dir_count += 1
                _ensure_dir(target, state.created_dirs)
                state.record_created_dirs()
                continue
            # 符号链接 / 硬链接 / 设备文件一律不解：它们能把写入引到包外。
            if not member.isfile():
                state.skip(member_name, "not_regular_file")
                continue
            seen_files += 1
            state.ensure_entry_headroom(seen_files)
            declared_bytes += max(member.size, 0)
            if declared_bytes > state.max_total_bytes:
                raise ArchiveExtractError("解压后体积超过上限，已中止并回滚。", 413)
            target = _member_target(
                state.final_dir, member_name, state.blocked_first_segments
            )
            if target is None:
                state.skip(member_name, "reserved")
                continue
            state.assert_allowed_extension(target, member_name)
            state.assert_writable(target, member_name)
            if os.path.lexists(target):
                state.skip(member_name, "exists")
                continue
            _ensure_dir(os.path.dirname(target), state.created_dirs)
            state.record_created_dirs()
            source = tf.extractfile(member)
            if source is None:
                state.skip(member_name, "unreadable")
                continue
            with source:
                written = _copy_limited(source, target, state)
            state.file_count += 1
            state.total_bytes += written


def extract_limits_from_settings() -> tuple[int, int]:
    """从平台配置读取解压配额；配置缺失或非法时回退默认值。"""
    try:
        from app.core.config import settings

        megabytes = int(getattr(settings, "WORKSPACE_EXTRACT_MAX_MB", 0) or 0)
        entries = int(getattr(settings, "WORKSPACE_EXTRACT_MAX_ENTRIES", 0) or 0)
    except Exception:  # pragma: no cover - 配置不可用时保持接口可用
        return DEFAULT_MAX_TOTAL_BYTES, DEFAULT_MAX_ENTRIES
    max_bytes = megabytes * 1024 * 1024 if megabytes > 0 else DEFAULT_MAX_TOTAL_BYTES
    max_entries = entries if entries > 0 else DEFAULT_MAX_ENTRIES
    return max_bytes, max_entries


def skipped_to_payload(result: ArchiveExtractResult) -> List[Dict[str, Any]]:
    """给响应层用的浅拷贝，避免调用方改动模块内部结构。"""
    return [dict(item) for item in result.skipped]
