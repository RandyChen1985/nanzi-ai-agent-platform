"""宿主机向工作区落盘的防软链约束（review C10）。

工作区对沙箱内用户可写：容器里 `ln -s /app/data/skills .script_tools` 之后，
宿主机下一次写脚本/凭据就顺着软链落进公共目录或别人的工作区。这组用例锁住三条约束：
逐级非软链、解引用仍在根内、目标文件本身用 `O_NOFOLLOW` 写。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.utils.safe_workdir_io import (
    UnsafeWorkdirPathError,
    assert_dir_within,
    write_private_file,
)


def _make_workdir(tmp_path: Path) -> Path:
    workdir = tmp_path / "work"
    workdir.mkdir()
    return workdir


def test_creates_missing_dirs_and_writes_private_file(tmp_path):
    workdir = _make_workdir(tmp_path)
    target = write_private_file(workdir, workdir / ".script_tools" / "a.py", "print(1)")
    assert target.read_text(encoding="utf-8") == "print(1)"
    assert target.stat().st_mode & 0o777 == 0o600


def test_rejects_symlinked_directory(tmp_path):
    workdir = _make_workdir(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    # 模拟容器内把宿主机的工作区子目录换成指向公共技能目录的软链
    os.symlink(str(outside), str(workdir / ".script_tools"))

    with pytest.raises(UnsafeWorkdirPathError):
        assert_dir_within(workdir, ".script_tools", create=True)
    with pytest.raises(UnsafeWorkdirPathError):
        write_private_file(workdir, workdir / ".script_tools" / "a.py", "x")
    assert not (outside / "a.py").exists(), "软链目录里绝不能出现宿主机写入的文件"


def test_rejects_symlinked_file_target(tmp_path):
    workdir = _make_workdir(tmp_path)
    directory = workdir / ".nanzi"
    directory.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("original", encoding="utf-8")
    os.symlink(str(victim), str(directory / "ticket"))

    with pytest.raises(UnsafeWorkdirPathError):
        write_private_file(workdir, directory / "ticket", "overwritten")
    assert victim.read_text(encoding="utf-8") == "original", "不得沿软链覆写工作区外的文件"


def test_rejects_paths_outside_workdir(tmp_path):
    workdir = _make_workdir(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(UnsafeWorkdirPathError):
        assert_dir_within(workdir, outside, create=True)
    with pytest.raises(UnsafeWorkdirPathError):
        assert_dir_within(workdir, "../outside", create=True)


def test_rejects_parent_escape_segment(tmp_path):
    workdir = _make_workdir(tmp_path)
    with pytest.raises(UnsafeWorkdirPathError):
        assert_dir_within(workdir, ".script_tools/../../outside", create=True)


def test_rejects_symlink_in_middle_segment(tmp_path):
    """中间层（不是最后一级）被换成软链同样要拒绝。

    容器里可以只把 `workdir/a/b` 换成软链，`.script_tools` 本身还是真目录 ——
    只查最后一层的实现会照写不误。
    """
    workdir = _make_workdir(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (workdir / "a").mkdir()
    os.symlink(str(outside), str(workdir / "a" / "b"))

    with pytest.raises(UnsafeWorkdirPathError):
        assert_dir_within(workdir, "a/b/c", create=True)
    with pytest.raises(UnsafeWorkdirPathError):
        write_private_file(workdir, workdir / "a" / "b" / "x.py", "x")
    assert not (outside / "x.py").exists()


def test_fd_chain_ignores_directory_swapped_after_validation(tmp_path, monkeypatch):
    """校验与写入是同一条 fd 链：校验后把父目录换成软链，写入也不得被重定向。

    这是 review P1-7 的回归用例。旧实现「先 assert_dir_within(父目录)，再按**绝对路径**
    open」在两步之间被换链时会把内容写进软链目标；现在父目录先被 fd 打开，后续
    `open(..., dir_fd=)` 相对该 fd 解析，落在原 inode 上。
    """
    from app.utils import safe_workdir_io as mod

    workdir = _make_workdir(tmp_path)
    secret_dir = workdir / ".nanzi"
    secret_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    real_open_chain = mod._open_dir_chain

    def _swap_after_open(base_real, parts, *, create, mode):
        fd = real_open_chain(base_real, parts, create=create, mode=mode)
        # 模拟容器内在这个窗口里把 `.nanzi` 换成指向外部目录的软链
        os.rename(str(secret_dir), str(workdir / ".nanzi_real"))
        os.symlink(str(outside), str(secret_dir))
        return fd

    monkeypatch.setattr(mod, "_open_dir_chain", _swap_after_open)

    target = mod.write_private_file(workdir, secret_dir / "ticket", "secret")

    assert not (outside / "ticket").exists(), "写入被软链重定向到了工作区外"
    assert (workdir / ".nanzi_real" / "ticket").read_text(encoding="utf-8") == "secret"
    # 返回值只是逻辑落点（目录已换链，字符串会指向软链），不得用于安全判定；
    # 这里只断言它仍是 base 下的路径，真正落盘位置由上面两条断言锁住。
    assert workdir in target.parents


def test_o_nofollow_blocks_target_even_when_precheck_is_bypassed(tmp_path, monkeypatch):
    """`O_NOFOLLOW` 必须真的生效：预检被绕过时内核仍要拒绝软链目标。

    旧用例只证明了 `Path.is_symlink()` 预检有效；把预检换成「谎报不是软链」之后，
    只有 `O_NOFOLLOW` 能兜住这一层（review P1-7 的测试缺口）。
    """
    workdir = _make_workdir(tmp_path)
    directory = workdir / ".nanzi"
    directory.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("original", encoding="utf-8")
    os.symlink(str(victim), str(directory / "ticket"))

    real_stat = os.stat

    def _lying_stat(path, *args, **kwargs):
        if path == "ticket" and kwargs.get("dir_fd") is not None:
            return real_stat(victim)  # 谎报成普通文件，绕过 SYMLINK 判断
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", _lying_stat)

    with pytest.raises(UnsafeWorkdirPathError):
        write_private_file(workdir, directory / "ticket", "overwritten")
    assert victim.read_text(encoding="utf-8") == "original", "O_NOFOLLOW 未生效，沿软链覆写了目标"


def test_mode_is_honoured_for_container_written_dirs(tmp_path):
    """`.script_tools` / `.pylibs` 显式传 0o770：它们由**容器内**非宿主 uid 写入。

    默认 0700 会让 rootless 沙箱在 `uv pip install --target` 或输出重定向时 EACCES。
    """
    workdir = _make_workdir(tmp_path)
    previous_umask = os.umask(0)
    try:
        created = assert_dir_within(workdir, ".script_tools", create=True, mode=0o770)
    finally:
        os.umask(previous_umask)

    assert created.stat().st_mode & 0o777 == 0o770
    # 凭据目录默认仍是最小权限
    previous_umask = os.umask(0)
    try:
        private = assert_dir_within(workdir, ".nanzi", create=True)
    finally:
        os.umask(previous_umask)
    assert private.stat().st_mode & 0o777 == 0o700


def test_mode_0770_survives_strict_process_umask(tmp_path):
    """即便进程 umask=0o022，新创建的 0o770 目录实际权限仍必须为 0o770（fchmod 显式落地）。"""
    workdir = _make_workdir(tmp_path)
    previous_umask = os.umask(0o022)
    try:
        created = assert_dir_within(workdir, ".pylibs", create=True, mode=0o770)
    finally:
        os.umask(previous_umask)
    assert created.stat().st_mode & 0o777 == 0o770


def test_write_private_file_rejects_fifo_without_blocking(tmp_path):
    """容器内预先布置命名管道（FIFO）时，write_private_file 必须非阻塞拒绝而不是挂死。"""
    if not hasattr(os, "mkfifo"):
        pytest.skip("当前平台不支持 mkfifo")
    workdir = _make_workdir(tmp_path)
    secret_dir = workdir / ".nanzi"
    secret_dir.mkdir()
    fifo_path = secret_dir / "ticket"
    os.mkfifo(str(fifo_path))

    with pytest.raises(UnsafeWorkdirPathError):
        write_private_file(workdir, fifo_path, "secret")


def test_safe_unlink_file_deletes_regular_file_and_blocks_symlink_parent(tmp_path):
    """safe_unlink_file 只在 fd 链校验通过时删除，绝不穿透软链父目录删外部文件。"""
    from app.utils.safe_workdir_io import safe_unlink_file

    workdir = _make_workdir(tmp_path)
    normal = workdir / ".nanzi" / "a.txt"
    write_private_file(workdir, normal, "hello")
    assert safe_unlink_file(workdir, normal) is True
    assert not normal.exists()
    assert safe_unlink_file(workdir, normal) is False

    outside = tmp_path / "outside_dir"
    outside.mkdir()
    victim = outside / "keep.txt"
    victim.write_text("keep", encoding="utf-8")
    os.symlink(str(outside), str(workdir / "escape"))

    with pytest.raises(UnsafeWorkdirPathError):
        safe_unlink_file(workdir, workdir / "escape" / "keep.txt")
    assert victim.exists()


def test_assert_dir_within_repairs_existing_dir_mode_and_unlink_rejects_dir(tmp_path):
    """已有 0o700 目录传入 create=True, mode=0o770 应补齐组权限；safe_unlink_file 遇目录抛 UnsafeWorkdirPathError。"""
    from app.utils.safe_workdir_io import safe_unlink_file

    workdir = _make_workdir(tmp_path)
    existing = workdir / ".script_tools"
    existing.mkdir(mode=0o700)
    os.chmod(str(existing), 0o700)

    assert_dir_within(workdir, ".script_tools", create=True, mode=0o770)
    assert (existing.stat().st_mode & 0o770) == 0o770

    subdir = workdir / ".nanzi" / "fake_file_as_dir"
    subdir.mkdir(parents=True)
    with pytest.raises(UnsafeWorkdirPathError):
        safe_unlink_file(workdir, subdir)
