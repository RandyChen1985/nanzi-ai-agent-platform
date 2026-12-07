"""工作空间压缩包解压的纯函数行为。

安全边界是本模块的重点：zip slip、绝对路径、符号链接、压缩炸弹、失败回滚。
这些都必须用真实压缩包跑出来，源码字符串断言看不出来。
"""

from __future__ import annotations

import io
import tarfile
import zipfile

import pytest


pytestmark = pytest.mark.no_infrastructure


def _make_zip(path, members: dict[str, bytes]):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def _make_tar_gz(path, files: dict[str, bytes], *, symlinks: dict[str, str] | None = None):
    with tarfile.open(path, "w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        for name, link_target in (symlinks or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = link_target
            tf.addfile(info)
    return path


def test_supported_archive_suffix_matrix():
    from app.services.workspace_archive import is_supported_archive

    assert is_supported_archive("a.zip")
    assert is_supported_archive("a.tar")
    assert is_supported_archive("a.tar.gz")
    assert is_supported_archive("a.tgz")
    assert is_supported_archive("A.ZIP")  # 大小写不敏感：用户上传的大写后缀也要能解
    assert not is_supported_archive("a.rar")
    assert not is_supported_archive("a.7z")
    assert not is_supported_archive("a.txt")


def test_extract_zip_into_named_subdir(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_zip(tmp_path / "pkg.zip", {"docs/a.md": b"hello", "b.txt": b"world"})
    target = tmp_path / "out"
    target.mkdir()

    result = extract_archive(str(archive), str(target), subdir="pkg")

    assert result.path == str(target / "pkg")
    assert (target / "pkg" / "docs" / "a.md").read_bytes() == b"hello"
    assert (target / "pkg" / "b.txt").read_bytes() == b"world"
    assert result.file_count == 2
    assert result.total_bytes == 10
    assert result.skipped == []


def test_extract_defaults_subdir_to_archive_stem(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_tar_gz(tmp_path / "report.tar.gz", {"a.md": b"x"})
    # 注意 .tar.gz 的 stem 必须去掉两层后缀
    target = tmp_path / "out"
    target.mkdir()

    result = extract_archive(str(archive), str(target))

    assert result.path == str(target / "report")


def test_extract_into_target_when_subdir_blank(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_zip(tmp_path / "pkg.zip", {"a.md": b"x"})
    target = tmp_path / "out"
    target.mkdir()

    result = extract_archive(str(archive), str(target), subdir="")

    assert result.path == str(target)
    assert (target / "a.md").read_bytes() == b"x"


def test_extract_rejects_path_traversal_member(tmp_path):
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = _make_zip(tmp_path / "evil.zip", {"../evil.txt": b"pwned"})
    target = tmp_path / "out"
    target.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(target), subdir="evil")

    assert exc.value.status_code == 400
    assert not (tmp_path / "evil.txt").exists()
    assert not (target / "evil.txt").exists()


def test_extract_rejects_absolute_member_path(tmp_path):
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = _make_zip(tmp_path / "abs.zip", {"/tmp/pwned.txt": b"x"})
    target = tmp_path / "out"
    target.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(target), subdir="abs")

    assert exc.value.status_code == 400
    assert not (target / "abs").exists()


def test_extract_tar_gz(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_tar_gz(tmp_path / "bundle.tar.gz", {"dir/x.txt": b"tarball"})
    target = tmp_path / "out"
    target.mkdir()

    result = extract_archive(str(archive), str(target), subdir="bundle")

    assert (target / "bundle" / "dir" / "x.txt").read_bytes() == b"tarball"
    assert result.file_count == 1


def test_extract_rejects_unsupported_format(tmp_path):
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = tmp_path / "a.rar"
    archive.write_bytes(b"Rar!")
    target = tmp_path / "out"
    target.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(target))

    assert exc.value.status_code == 400
    assert "rar" in str(exc.value).lower()


def test_extract_renames_when_target_subdir_exists(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_zip(tmp_path / "pkg.zip", {"a.md": b"x"})
    target = tmp_path / "out"
    (target / "pkg").mkdir(parents=True)  # 已存在

    result = extract_archive(str(archive), str(target), subdir="pkg")

    assert result.path == str(target / "pkg_1")
    assert (target / "pkg_1" / "a.md").exists()


def test_extract_skips_existing_member_when_extracting_into_target(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_zip(tmp_path / "pkg.zip", {"a.md": b"new"})
    target = tmp_path / "out"
    target.mkdir()
    (target / "a.md").write_text("old", encoding="utf-8")

    result = extract_archive(str(archive), str(target), subdir="")

    assert (target / "a.md").read_text(encoding="utf-8") == "old"
    assert result.skipped == [{"name": "a.md", "reason": "exists"}]


def test_extract_rolls_back_when_total_size_exceeded(tmp_path):
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = _make_zip(tmp_path / "bomb.zip", {"big.bin": b"x" * 4096})
    target = tmp_path / "out"
    target.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(target), subdir="bomb", max_total_bytes=1024)

    assert exc.value.status_code == 413
    # 回滚：不留半成品目录
    assert not (target / "bomb").exists()


def test_extract_rolls_back_when_entry_count_exceeded(tmp_path):
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = _make_zip(tmp_path / "many.zip", {f"f{i}.txt": b"x" for i in range(5)})
    target = tmp_path / "out"
    target.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(target), subdir="many", max_entries=2)

    assert exc.value.status_code == 413
    assert not (target / "many").exists()


def test_extract_skips_symlink_tar_member(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_tar_gz(
        tmp_path / "links.tar.gz",
        {"ok.txt": b"fine"},
        symlinks={"evil-link": "/etc/passwd"},
    )
    target = tmp_path / "out"
    target.mkdir()

    result = extract_archive(str(archive), str(target), subdir="links")

    assert (target / "links" / "ok.txt").read_bytes() == b"fine"
    assert not (target / "links" / "evil-link").exists()
    assert result.skipped == [{"name": "evil-link", "reason": "not_regular_file"}]


def test_zip_member_name_falls_back_to_gbk_without_utf8_flag(tmp_path):
    from app.services.workspace_archive import _zip_member_filename

    info = zipfile.ZipInfo("placeholder")
    info.flag_bits = 0
    info.filename = "中文目录/说明.txt".encode("gbk").decode("cp437")

    assert _zip_member_filename(info) == "中文目录/说明.txt"


def test_zip_member_name_keeps_utf8_flag_names(tmp_path):
    from app.services.workspace_archive import _zip_member_filename

    info = zipfile.ZipInfo("中文.txt")
    info.flag_bits = 0x800

    assert _zip_member_filename(info) == "中文.txt"


def test_extract_zip_keeps_chinese_names(tmp_path):
    from app.services.workspace_archive import extract_archive

    archive = _make_zip(tmp_path / "cn.zip", {"中文.txt": b"hi"})
    target = tmp_path / "out"
    target.mkdir()

    extract_archive(str(archive), str(target), subdir="cn")

    assert (target / "cn" / "中文.txt").read_bytes() == b"hi"


# --- 路由层：错误映射与权限语义 -------------------------------------------------


@pytest.mark.asyncio
async def test_extract_route_returns_result_and_maps_archive_errors(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs

    archive = _make_zip(tmp_path / "pkg.zip", {"a.md": b"hi"})
    out = tmp_path / "out"
    out.mkdir()

    monkeypatch.setattr(fs, "assert_path_allowed", lambda path, user: str(archive))
    monkeypatch.setattr(fs, "_resolve_writable_dir_path", lambda path, user: str(out))
    monkeypatch.setattr(fs, "is_fs_admin", lambda user: True)
    monkeypatch.setattr(
        "app.services.workspace_archive.extract_limits_from_settings",
        lambda: (1024 * 1024, 100),
    )

    body = fs.FileArchiveExtractRequest(
        archive_path=str(archive), target_dir=str(out), subdir="pkg"
    )
    response = await fs.extract_fs_archive(body, {"user_id": 1})

    assert response.data.file_count == 1
    assert (out / "pkg" / "a.md").read_bytes() == b"hi"

    # 不支持的格式：ArchiveExtractError → HTTPException(400)，而不是 500
    bad = tmp_path / "bad.rar"
    bad.write_bytes(b"Rar!")
    monkeypatch.setattr(fs, "assert_path_allowed", lambda path, user: str(bad))
    with pytest.raises(HTTPException) as exc:
        await fs.extract_fs_archive(
            fs.FileArchiveExtractRequest(archive_path=str(bad), target_dir=str(out)),
            {"user_id": 1},
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_extract_route_propagates_writable_target_denial(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs

    archive = _make_zip(tmp_path / "pkg.zip", {"a.md": b"x"})
    monkeypatch.setattr(fs, "assert_path_allowed", lambda path, user: str(archive))

    def _deny(path, user):
        raise HTTPException(status_code=403, detail="仅允许写入本人 AI 工作目录内的文件。")

    monkeypatch.setattr(fs, "_resolve_writable_dir_path", _deny)

    with pytest.raises(HTTPException) as exc:
        await fs.extract_fs_archive(
            fs.FileArchiveExtractRequest(
                archive_path=str(archive), target_dir=str(tmp_path)
            ),
            {"user_id": 1},
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_extract_route_rejects_missing_archive(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs

    missing = tmp_path / "nope.zip"
    monkeypatch.setattr(fs, "assert_path_allowed", lambda path, user: str(missing))

    with pytest.raises(HTTPException) as exc:
        await fs.extract_fs_archive(
            fs.FileArchiveExtractRequest(
                archive_path=str(missing), target_dir=str(tmp_path)
            ),
            {"user_id": 1},
        )
    assert exc.value.status_code == 404


def test_extract_refuses_to_write_through_symlinked_subdir(tmp_path):
    """目标目录里已存在的符号链接不能把解压结果引到包外。

    包里构造链接会被跳过，但用户可能早就在工作区里建过 `link -> 别处`；
    这时 `link/x.txt` 的字符串路径仍然「在最终目录内」，必须用 realpath 再校验。
    """
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    outside = tmp_path / "outside"
    outside.mkdir()
    target = tmp_path / "out"
    target.mkdir()
    (target / "link").symlink_to(outside, target_is_directory=True)

    archive = _make_zip(tmp_path / "pkg.zip", {"link/pwned.txt": b"x"})

    with pytest.raises(ArchiveExtractError):
        extract_archive(str(archive), str(target), subdir="")

    assert not (outside / "pwned.txt").exists()


def test_extract_endpoint_over_http_keeps_request_contract(tmp_path, monkeypatch):
    """真实 HTTP 层再走一遍：锁住前端用的 snake_case 请求字段与响应结构。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import fs
    from app.core.dependencies import require_api_key

    archive = _make_zip(tmp_path / "pkg.zip", {"a.md": b"hi"})
    out = tmp_path / "out"
    out.mkdir()

    app = FastAPI()
    app.include_router(fs.router, prefix="/api/v1/chat/fs")
    app.dependency_overrides[require_api_key] = lambda: {"user_id": 1}
    app.dependency_overrides[fs._prime_forbidden_skill_cache] = lambda: None

    monkeypatch.setattr(fs, "assert_path_allowed", lambda path, user: str(archive))
    monkeypatch.setattr(fs, "_resolve_writable_dir_path", lambda path, user: str(out))
    monkeypatch.setattr(fs, "is_fs_admin", lambda user: True)
    monkeypatch.setattr(
        "app.services.workspace_archive.extract_limits_from_settings",
        lambda: (1024 * 1024, 100),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/chat/fs/extract",
            json={
                "archive_path": str(archive),
                "target_dir": str(out),
                "subdir": "pkg",
            },
        )

    assert response.status_code == 200, response.text
    payload = response.json()["data"]
    assert payload["file_count"] == 1
    assert payload["path"] == str(out / "pkg")
    assert payload["skipped"] == []
    assert (out / "pkg" / "a.md").read_bytes() == b"hi"


def test_file_count_limit_is_normalized_to_200000():
    """文件数上限只有一份口径：工作空间解压与技能目录共用 200000。"""
    from app.core import upload_limits
    from app.services import workspace_archive as wa

    assert upload_limits.MAX_FILES_PER_DIRECTORY == 200_000
    assert upload_limits.SKILL_DIR_MAX_FILES == upload_limits.MAX_FILES_PER_DIRECTORY
    assert wa.DEFAULT_MAX_ENTRIES == upload_limits.MAX_FILES_PER_DIRECTORY


def test_extract_counts_files_already_in_target_dir(tmp_path):
    """累计口径：目标目录**已有**的文件也要计入上限。

    此前只数本次归档的条目数，于是「解一次 4000 个、再解一次 4000 个」可以无限累计，
    上限形同虚设。这里目标目录先放一个文件，再解一个 2 文件归档、上限 2：
    1 + 2 > 2 必须中止，且**既有文件不能被回滚删掉**。
    """
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = _make_zip(tmp_path / "two.zip", {"a.txt": b"1", "b.txt": b"2"})
    out = tmp_path / "out"
    out.mkdir()
    (out / "existing.txt").write_bytes(b"keep")

    with pytest.raises(ArchiveExtractError) as exc:
        # subdir="" = 直接解到目标目录本身，既有文件参与累计
        extract_archive(str(archive), str(out), subdir="", max_entries=2)

    assert exc.value.status_code == 413
    assert (out / "existing.txt").read_bytes() == b"keep"
    assert sorted(p.name for p in out.iterdir()) == ["existing.txt"]


def test_extract_reports_truncated_existing_count_when_early_stop_hits(tmp_path):
    """早停时既有文件数只是哨兵值，消息里不能说成精确数。

    目标目录放 5 个文件、上限 2：count_files_under 数到 3 就早停返回；若把 3 当精确值
    拼进消息，用户会看到「已有 3 个」，而真实是 5 个。文案必须是「已有超过 2 个」。
    """
    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = _make_zip(tmp_path / "one.zip", {"a.txt": b"1"})
    out = tmp_path / "out"
    out.mkdir()
    for i in range(5):
        (out / f"keep{i}.txt").write_bytes(b"k")

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(out), subdir="", max_entries=2)

    assert exc.value.status_code == 413
    assert "已有超过 2 个" in exc.value.message
    # 既有文件一个都不能少（回滚只清本次写入）
    assert sorted(p.name for p in out.iterdir()) == [f"keep{i}.txt" for i in range(5)]


def test_extract_allows_when_existing_plus_incoming_within_limit(tmp_path):
    """边界：已有 1 + 本次 2 = 3，上限 3 应当放行（不能把 ``<=`` 写成 ``<``）。"""
    from app.services.workspace_archive import extract_archive

    archive = _make_zip(tmp_path / "two.zip", {"a.txt": b"1", "b.txt": b"2"})
    out = tmp_path / "out"
    out.mkdir()
    (out / "existing.txt").write_bytes(b"keep")

    result = extract_archive(str(archive), str(out), subdir="", max_entries=3)

    assert result.file_count == 2
    assert (out / "a.txt").read_bytes() == b"1"


def test_count_files_under_skips_symlinks_and_stops_above_limit(tmp_path):
    """scandir 统计按目录项计非目录条目：软链（文件/目录）跳过且不跟随，支持早停。

    口径是「目录项」不是「普通文件」：FIFO 这类非目录条目同样占一个名额。
    """
    import os
    from app.core.upload_limits import count_files_under

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("x", encoding="utf-8")

    root = tmp_path / "root"
    sub = root / "sub"
    sub.mkdir(parents=True)
    (root / "a.txt").write_text("a", encoding="utf-8")
    (sub / "b.txt").write_text("b", encoding="utf-8")
    (sub / "c.txt").write_text("c", encoding="utf-8")
    os.symlink(str(outside / "secret.txt"), str(root / "link_file.txt"))
    os.symlink(str(outside), str(root / "link_dir"))

    assert count_files_under(str(root)) == 3
    # 早停只承诺「> stop_above」，精确值由上面那条全量断言保证；
    # 这里写成 > 而不是 ==，换遍历顺序（BFS/排序）时不会假失败。
    assert count_files_under(str(root), stop_above=2) > 2
    assert count_files_under(str(root), stop_above=1) > 1
    assert count_files_under(str(tmp_path / "not-exists")) == 0

    # 非普通文件（FIFO）也是目录项，要计入——与 affd6cf6 的「目录项累计」口径一致
    if hasattr(os, "mkfifo"):
        os.mkfifo(str(root / "pipe"))
        assert count_files_under(str(root)) == 4


# ─────────────────────────────────────────────────────────────────────────────
# 中文文件名的编码还原（2026-11-30 实机排查后补）
# ─────────────────────────────────────────────────────────────────────────────

def _make_raw_zip(path, name: str, data: bytes, encoding: str):
    """手工构造一个「指定编码但没有 UTF-8 flag」的 zip。

    ``zipfile`` 写包时对非 ASCII 名字一律按 UTF-8 编码并置 0x800 flag，造不出这类包，
    所以退到字节层拼 local file header + central directory + EOCD。
    """
    import struct
    import zlib

    name_bytes = name.encode(encoding)
    crc = zlib.crc32(data)
    local = struct.pack(
        "<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc,
        len(data), len(data), len(name_bytes), 0,
    ) + name_bytes + data
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0, crc,
        len(data), len(data), len(name_bytes), 0, 0, 0, 0, 0, 0,
    ) + name_bytes
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local), 0)
    path.write_bytes(local + central + eocd)
    return path


@pytest.mark.parametrize(
    "encoding",
    ["utf-8", "gbk"],
    ids=["utf8_without_flag", "gbk_without_flag"],
)
def test_zip_chinese_name_without_utf8_flag(tmp_path, encoding):
    """没设 UTF-8 flag 的中文名要能还原，两种主流编码都要对。

    只试 GBK 的实现会把「UTF-8 字节但没设 flag」的包解成乱码且**不报错**
    （实测「中文文件名.txt」→「Σ╕¡µûçµûçΣ╗╢σÉì.txt」），所以解码顺序必须是
    UTF-8 → GB18030 → GBK：UTF-8 的续字节有结构约束，随机 GBK 字节很难碰巧合法。
    """
    from app.services.workspace_archive import extract_archive

    archive = _make_raw_zip(tmp_path / "a.zip", "中文文件名.txt", b"hi", encoding)
    target = tmp_path / "out"
    target.mkdir()

    extract_archive(archive_path=str(archive), target_dir=str(target), subdir="x")

    assert sorted(p.name for p in (target / "x").iterdir()) == ["中文文件名.txt"]


@pytest.mark.parametrize(
    "encoding,fmt",
    [("utf-8", tarfile.PAX_FORMAT), ("utf-8", tarfile.GNU_FORMAT),
     ("gbk", tarfile.GNU_FORMAT), ("gbk", tarfile.PAX_FORMAT)],
    ids=["utf8_pax", "utf8_gnu", "gbk_gnu", "gbk_pax"],
)
def test_tar_chinese_name_any_encoding(tmp_path, encoding, fmt):
    """tar 成员名的中文还原。

    ``tarfile`` 默认按 UTF-8 + surrogateescape 解：GBK 打包的 tar 会留下 ``\\udcXX``
    代理字符，直接拿去建文件会抛 ``OSError: Operation not permitted``，表现为
    「解压失败」而不是乱码（实测如此）。
    """
    from app.services.workspace_archive import extract_archive

    archive = tmp_path / "a.tar"
    with tarfile.open(archive, "w", format=fmt, encoding=encoding) as tf:
        data = b"hi"
        info = tarfile.TarInfo("中文文件名.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    target = tmp_path / "out"
    target.mkdir()
    extract_archive(archive_path=str(archive), target_dir=str(target), subdir="x")

    assert sorted(p.name for p in (target / "x").iterdir()) == ["中文文件名.txt"]


def test_tar_gbk_chinese_directory_name(tmp_path):
    """目录名同样要还原——不然文件会落到一串代理字符目录里。"""
    from app.services.workspace_archive import extract_archive

    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz", format=tarfile.GNU_FORMAT, encoding="gbk") as tf:
        data = b"x"
        info = tarfile.TarInfo("季度报告/一月份.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    target = tmp_path / "out"
    target.mkdir()
    extract_archive(archive_path=str(archive), target_dir=str(target), subdir="x")

    assert (target / "x" / "季度报告" / "一月份.txt").read_bytes() == b"x"


def test_member_name_decoding_tries_utf8_before_gbk():
    """解码顺序的单元级锁：UTF-8 字节不能被 GBK 抢先解成乱码。"""
    from app.services.workspace_archive import _decode_member_name

    for text in ("中文文件名.txt", "报告.txt", "テスト資料.txt", "年度 总结.docx"):
        assert _decode_member_name(text.encode("utf-8")) == text
        assert _decode_member_name(text.encode("gbk")) == text


def test_zip_gbk_chinese_directory_and_file(tmp_path):
    """GBK 无 flag 的「中文目录 + 中文文件」也要整体还原。

    目录条目和文件条目都得走解码，否则文件会落进一串乱码目录里。
    """
    import struct
    import zlib
    from app.services.workspace_archive import extract_archive

    entries = [("季度报告/一月份.txt", b"x")]
    local_parts, central_parts = [], []
    offset = 0
    for name, data in entries:
        nb = name.encode("gbk")
        crc = zlib.crc32(data)
        local = struct.pack(
            "<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc,
            len(data), len(data), len(nb), 0,
        ) + nb + data
        central_parts.append(struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0, crc,
            len(data), len(data), len(nb), 0, 0, 0, 0, 0, offset,
        ) + nb)
        local_parts.append(local)
        offset += len(local)
    body = b"".join(local_parts)
    central = b"".join(central_parts)
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(body), 0)
    archive = tmp_path / "a.zip"
    archive.write_bytes(body + central + eocd)

    target = tmp_path / "out"
    target.mkdir()
    extract_archive(archive_path=str(archive), target_dir=str(target), subdir="x")

    assert (target / "x" / "季度报告" / "一月份.txt").read_bytes() == b"x"


def test_skipped_member_reports_decoded_name(tmp_path):
    """跳过原因里要显示解码后的名字，不能把 surrogate 代理字符抛给用户。"""
    import io
    import tarfile as _tarfile
    from app.services.workspace_archive import extract_archive

    archive = tmp_path / "a.tar"
    with _tarfile.open(archive, "w", format=_tarfile.GNU_FORMAT, encoding="gbk") as tf:
        data = b"x"
        info = _tarfile.TarInfo("中文.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    # 解到已存在同名文件的目录 → 触发 "exists" 跳过分支。
    # 注意 subdir 要留空：给了子目录名而该目录已存在时会走「自动改名」分支，
    # 新目录里没有同名文件，就测不到 skip 了。
    target = tmp_path / "out"
    target.mkdir()
    (target / "中文.txt").write_bytes(b"old")

    result = extract_archive(archive_path=str(archive), target_dir=str(target), subdir="")

    skipped_names = [s.get("name") for s in getattr(result, "skipped", [])]
    assert "中文.txt" in skipped_names, f"跳过原因里是 {skipped_names}，应为解码后的名字"


def test_extract_rejects_implicit_parent_dir_bomb(tmp_path):
    """隐式父目录也计入目录配额（review P0 复核）。

    历史缺陷：`ensure_dir_headroom` 只统计 tar/zip 的**显式目录条目**，而成员路径
    `t00000/a/b/c/d/e/f/g/f.txt` 逐级 `os.makedirs` 出来的父目录既不计数也不受约束 ——
    几百个文件的极小包就能建出上万个目录，把 data 卷 inode 吃光。
    """
    import io
    import os
    import tarfile

    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = tmp_path / "dirs.tar"
    with tarfile.open(archive, "w") as tf:
        for i in range(300):
            payload = b"x"
            info = tarfile.TarInfo(name=f"t{i:05d}/a/b/c/d/e/f/g/f.txt")
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))

    out = tmp_path / "out"
    out.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(out), "pkg", max_entries=1000)

    assert exc.value.status_code == 413
    assert "目录数超过上限" in str(exc.value)
    # 回滚必须干净：不能留下一堆空目录
    assert sum(len(dirs) for _, dirs, _ in os.walk(out)) == 0


def test_extract_rejects_over_deep_member_path(tmp_path):
    """成员路径层级上限：`a/a/a/.../f` 在 PATH_MAX 内也能堆出上千层。"""
    import io
    import tarfile

    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = tmp_path / "deep.tar"
    with tarfile.open(archive, "w") as tf:
        info = tarfile.TarInfo(name="/".join(["a"] * 40) + "/f.txt")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))

    out = tmp_path / "out"
    out.mkdir()

    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(out), "pkg", max_entries=1000)

    assert exc.value.status_code == 400
    assert "层级过深" in str(exc.value)


def test_extract_tar_caps_excessive_non_regular_members(tmp_path):
    """海量 symlink/非普通成员的 tar 包必须触发总迭代上限（413），防止 CPU/skipped DoS。"""
    import tarfile

    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    archive = tmp_path / "many_links.tar"
    with tarfile.open(archive, "w") as tf:
        for i in range(20050):
            info = tarfile.TarInfo(name=f"l{i}")
            info.type = tarfile.SYMTYPE
            info.linkname = "target"
            tf.addfile(info)

    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ArchiveExtractError) as exc:
        extract_archive(str(archive), str(out), "pkg", max_entries=10)
    assert exc.value.status_code == 413


def test_extract_blocks_symlink_alias_pointing_into_blocked_first_segment(tmp_path):
    """目标目录根内若存在指向 .versions 的软链，解压成员走软链也必须被拦截。"""
    import os
    import zipfile

    from app.services.workspace_archive import ArchiveExtractError, extract_archive

    target = tmp_path / "space"
    target.mkdir()
    (target / ".versions").mkdir()
    os.symlink(str(target / ".versions"), str(target / "alias_ver"))

    archive = tmp_path / "sneaky.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("alias_ver/fake.txt.20991231-235959", "forged")

    result = extract_archive(
        str(archive),
        str(target),
        subdir="",
        blocked_first_segments=(".versions", ".trash"),
    )
    assert result.file_count == 0
    assert result.skipped, "命中软链指向的保留目录应被记录为跳过"
    assert not (target / ".versions" / "fake.txt.20991231-235959").exists()
