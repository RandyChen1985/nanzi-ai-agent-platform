"""团队文件历史版本：列举 / 预览 / 回滚。

覆盖写前会把旧内容留在 `<space>/.versions/`，但**没有读取入口等于没做**——出事时
只能让运维进机器捞文件。本文件覆盖两层：

1. `app/utils/fs_versions.py` 的行为（列举、读取、回滚、防穿越、清理上限）；
2. `/fs/versions*` 三个端点的权限口径（读放行 / 写才可回滚 / 非团队路径拒绝）。

权限口径：
- 列出 / 预览：能读这个文件就行（read 或 write）；
- 回滚：需要写权限（回滚就是一次覆盖写）；
- 非团队路径：400（私有工作区没有版本机制，不能让前端以为「没历史」是 bug）。
"""
import os
import shutil
import uuid

import pytest

from app.utils.fs_access import get_team_root

pytestmark = pytest.mark.no_infrastructure


def _make_space() -> tuple[str, str]:
    """造一个空间 + 一份有 2 个历史版本的文本文件，返回 (slug, 文件绝对路径)。"""
    from app.utils.fs_versions import backup_team_file_before_overwrite

    slug = f"pytest-team-ver-{uuid.uuid4().hex[:6]}"
    reports = os.path.join(get_team_root(), slug, "reports")
    os.makedirs(reports, exist_ok=True)
    target = os.path.join(reports, "纪要.txt")
    for text in ("第一版", "第二版"):
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(text)
        backup_team_file_before_overwrite(target)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("当前版")
    return slug, target


@pytest.fixture
def space():
    created: list[str] = []

    def _make():
        slug, target = _make_space()
        created.append(slug)
        return slug, target

    yield _make
    for slug in created:
        shutil.rmtree(os.path.join(get_team_root(), slug), ignore_errors=True)


# --------------------------------------------------------------------------- #
# service 行为
# --------------------------------------------------------------------------- #


def test_list_versions_newest_first(space):
    from app.utils.fs_versions import list_file_versions

    _slug, target = space()
    versions = list_file_versions(target)
    assert len(versions) == 2, versions
    # 新 → 旧：最新那份存的是「第二版」之前的内容，也就是「第一版」的后一版
    stamps = [v["stamp"] for v in versions]
    assert stamps == sorted(stamps, reverse=True), stamps
    for item in versions:
        assert item["version_id"].startswith("纪要.txt.")
        assert item["size"] > 0


def test_read_version_returns_old_content(space):
    from app.utils.fs_versions import list_file_versions, read_file_version

    _slug, target = space()
    versions = list_file_versions(target)
    # 最新的历史版本 = 最近一次覆盖前的内容 = 「第二版」
    assert read_file_version(target, versions[0]["version_id"]).decode() == "第二版"
    # 更早的那份 = 「第一版」
    assert read_file_version(target, versions[1]["version_id"]).decode() == "第一版"


def test_restore_rolls_back_and_backs_up_current(space):
    """回滚前必须把当前内容再备份一份——点错了还能退回来。"""
    from app.utils.fs_versions import (
        list_file_versions,
        read_file_version,
        restore_file_version,
    )

    _slug, target = space()
    oldest = list_file_versions(target)[-1]
    before_count = len(list_file_versions(target))

    result = restore_file_version(target, oldest["version_id"])

    with open(target, encoding="utf-8") as handle:
        assert handle.read() == "第一版"
    # 回滚前的「当前版」被另存成新版本，可再回滚回去
    assert result["backup_of_previous"], result
    versions = list_file_versions(target)
    assert len(versions) == before_count + 1, versions
    assert read_file_version(target, str(result["backup_of_previous"])).decode() == "当前版"


def test_version_id_cannot_traverse(space):
    """版本标识绝不能拿用户输入拼路径。"""
    from app.utils.fs_versions import VersionsPathError, read_file_version

    _slug, target = space()
    for evil in ("../../../etc/passwd", "reports/纪要.txt.20260101-000000", "..", "", "  "):
        with pytest.raises(VersionsPathError):
            read_file_version(target, evil)


def test_unknown_version_is_rejected(space):
    from app.utils.fs_versions import VersionsPathError, read_file_version

    _slug, target = space()
    with pytest.raises(VersionsPathError):
        read_file_version(target, "纪要.txt.19990101-000000")


def test_no_history_returns_empty(space):
    from app.utils.fs_versions import list_file_versions

    slug, _target = space()
    fresh = os.path.join(get_team_root(), slug, "reports", "从未改过.txt")
    with open(fresh, "w", encoding="utf-8") as handle:
        handle.write("x")
    assert list_file_versions(fresh) == []


def test_non_team_path_has_no_versions(tmp_path):
    from app.utils.fs_versions import list_file_versions

    target = tmp_path / "普通.txt"
    target.write_text("x", encoding="utf-8")
    assert list_file_versions(str(target)) == []


def test_retention_caps_version_count(space):
    """默认只留 20 份：界面看到的历史数与磁盘上的一致。"""
    from app.utils.fs_versions import (
        DEFAULT_MAX_VERSIONS_PER_FILE,
        backup_team_file_before_overwrite,
        list_file_versions,
    )

    _slug, target = space()
    for index in range(DEFAULT_MAX_VERSIONS_PER_FILE + 5):
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(f"v{index}")
        backup_team_file_before_overwrite(target, max_versions=DEFAULT_MAX_VERSIONS_PER_FILE)

    versions = list_file_versions(target)
    assert len(versions) == DEFAULT_MAX_VERSIONS_PER_FILE, len(versions)


# --------------------------------------------------------------------------- #
# 端点权限口径
# --------------------------------------------------------------------------- #


def _user_info(slug: str, permission: str) -> dict:
    return {
        "user_id": "123",
        "fs_acl": {
            "spaces": {
                "sp-ver": {
                    "slug": slug,
                    "name": "版本空间",
                    "owner": False,
                    "prefixes": {"reports": permission},
                }
            }
        },
    }


def test_read_permission_can_list_and_preview(space):
    from app.api.v1.endpoints.fs import _require_team_version_target

    slug, target = space()
    info = _user_info(slug, "read")
    assert _require_team_version_target(target, info, need_write=False) == target


def test_read_permission_cannot_restore(space):
    """回滚是一次覆盖写：只读成员必须被拒。"""
    from fastapi import HTTPException

    from app.api.v1.endpoints.fs import _require_team_version_target

    slug, target = space()
    info = _user_info(slug, "read")
    with pytest.raises(HTTPException) as excinfo:
        _require_team_version_target(target, info, need_write=True)
    assert excinfo.value.status_code == 403
    assert "可编辑" in str(excinfo.value.detail)


def test_ungranted_space_cannot_list(space):
    from fastapi import HTTPException

    from app.api.v1.endpoints.fs import _require_team_version_target

    _slug, target = space()
    with pytest.raises(HTTPException) as excinfo:
        _require_team_version_target(target, {"user_id": "1", "fs_acl": {"spaces": {}}}, need_write=False)
    assert excinfo.value.status_code in (400, 403)


def test_non_team_path_is_400(space):
    """data 根内、但不在团队空间的路径：应明确 400「只有团队空间有历史版本」。

    刻意用 data 根内的路径：data 根**外**会先被 `assert_path_allowed` 以 403
    「安全越权」拦下，那是另一条规则，不该混在这个用例里验证。
    """
    from fastapi import HTTPException

    from app.api.v1.endpoints.fs import _require_team_version_target
    from app.utils.fs_paths import get_data_base_dir

    uploads = os.path.join(get_data_base_dir(), "uploads")
    os.makedirs(uploads, exist_ok=True)
    plain = os.path.join(uploads, f"pytest-ver-plain-{uuid.uuid4().hex[:6]}.txt")
    with open(plain, "w", encoding="utf-8") as handle:
        handle.write("x")
    # 用管理员身份：普通用户连 `data/uploads/` 都过不了 `assert_path_allowed`，
    # 那是另一条规则；管理员能读到任意 data 路径，才能验证「非团队 → 400」这一条。
    slug, _target = space()
    admin_info = {"user_id": "1", "role": "admin", "fs_acl": {"spaces": {}}}
    try:
        with pytest.raises(HTTPException) as excinfo:
            _require_team_version_target(plain, admin_info, need_write=False)
        assert excinfo.value.status_code == 400, excinfo.value.detail
        assert "团队空间" in str(excinfo.value.detail)
    finally:
        os.remove(plain)


def test_missing_path_is_400(space):
    from fastapi import HTTPException

    from app.api.v1.endpoints.fs import _require_team_version_target

    slug, _target = space()
    with pytest.raises(HTTPException):
        _require_team_version_target(None, _user_info(slug, "write"), need_write=False)


# --------------------------------------------------------------------------- #
# 历史副本的边界：同名前缀、同秒高频、满额回滚、并发分配
# --------------------------------------------------------------------------- #


def _versions_dir(target: str) -> str:
    """该文件历史副本所在的目录（测试直接用磁盘内容核对，不经服务端）。"""
    from app.utils.fs_versions import versions_root_for

    space_versions = versions_root_for(target)
    assert space_versions
    rel = os.path.relpath(os.path.dirname(target), os.path.dirname(space_versions))
    return os.path.join(space_versions, rel) if rel != "." else space_versions


def _seq_of(version_id: str) -> int:
    """版本名后缀里的序号（无序号 = 0）。排序断言用它，别比字符串。"""
    suffix = version_id.rsplit(".", 1)[-1]
    parts = suffix.split("-")
    return int(parts[2]) if len(parts) > 2 else 0


def _content_of(target: str, version_id: str) -> str:
    with open(os.path.join(_versions_dir(target), version_id), "rb") as handle:
        return handle.read().decode("utf-8")


def test_sibling_with_same_prefix_does_not_cross_contaminate(space):
    """`a.md` 与 `a.md.bak` 的历史必须互不串门。

    匹配只做 `name.startswith(basename + ".")` 时：`a.md` 的列表里会出现
    `a.md.bak.<stamp>`，回滚那条就会把 `a.md.bak` 的内容写进 `a.md`。
    """
    from app.utils.fs_versions import (
        backup_team_file_before_overwrite,
        list_file_versions,
        read_file_version,
        restore_file_version,
    )

    slug, target = space()  # 已有 reports/纪要.txt 与两份历史
    sibling = os.path.join(os.path.dirname(target), "纪要.txt.bak")
    with open(sibling, "w", encoding="utf-8") as handle:
        handle.write("这是另一份文件的旧内容")
    backup_team_file_before_overwrite(sibling)
    with open(sibling, "w", encoding="utf-8") as handle:
        handle.write("bak 当前内容")
    backup_team_file_before_overwrite(target)

    names = [item["version_id"] for item in list_file_versions(target)]
    assert names, names
    assert all(name.startswith("纪要.txt.") for name in names), names
    assert not any(name.startswith("纪要.txt.bak.") for name in names), names
    # stamp 也必须干净：不能出现 "bak.20261204-..." 这种按位置硬切出来的垃圾
    assert all(item["stamp"][:8].isdigit() and "-" in item["stamp"] for item in list_file_versions(target))
    # 另一份文件的历史仍然可见
    assert [item["version_id"] for item in list_file_versions(sibling)] == [
        "纪要.txt.bak." + list_file_versions(sibling)[0]["stamp"]
    ]
    assert read_file_version(sibling, list_file_versions(sibling)[0]["version_id"]).decode() == "这是另一份文件的旧内容"

    # 回滚「自己」的历史只会写回自己的内容
    restore_file_version(target, list_file_versions(target)[0]["version_id"])
    with open(target, encoding="utf-8") as handle:
        assert handle.read() == "当前版"


def test_same_second_high_frequency_keeps_newest_and_never_loses_backup(space):
    """同一秒内连续覆盖 > 保留上限：每次备份都必须真实存在，且「最新」确实是最近的。

    曾经的写法只在「无序号名存在」时找序号：满额后无序号名已被 prune 删掉，
    新副本复用了那个名字（排序最旧）又在同一次调用里被删掉，函数却照样返回该路径，
    `write_file` 于是向用户汇报「已保留历史副本：xxx」——而那个文件并不存在。
    """
    from app.utils.fs_versions import (
        DEFAULT_MAX_VERSIONS_PER_FILE,
        backup_team_file_before_overwrite,
        list_file_versions,
    )

    _slug, target = space()
    current = None
    for index in range(DEFAULT_MAX_VERSIONS_PER_FILE + 6):
        current = f"v{index}"
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(current)
        created = backup_team_file_before_overwrite(target)
        assert created, index
        assert os.path.exists(created), f"第 {index} 次备份返回了不存在的路径: {created}"

    versions = list_file_versions(target)
    assert len(versions) == DEFAULT_MAX_VERSIONS_PER_FILE
    # 最新那份 = 本次覆盖前的内容（上面最后一次回写的就是 current 之前的那个值）
    assert _content_of(target, versions[0]["version_id"]) == current
    # 序号单调：第 11 份之后不能因为字符串序把 -9 排到 -11 前面
    assert [item["stamp"] for item in versions] == sorted(
        (item["stamp"] for item in versions), reverse=True
    )


def test_same_second_more_than_ten_versions_sort_numerically(space):
    """> 10 份同秒历史：`-10` 必须排在新的一侧，不能按字符串序插到 `-9` 前面。"""
    from app.utils.fs_versions import (
        backup_team_file_before_overwrite,
        list_file_versions,
    )

    _slug, target = space()
    for index in range(12):
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(f"n{index}")
        backup_team_file_before_overwrite(target)

    versions = list_file_versions(target)
    assert len(versions) >= 12
    newest = versions[0]["version_id"]
    # 序号必须是「数值最大」的那个（fixture 已占用 0/1，本次写到 13）
    seqs = [_seq_of(item["version_id"]) for item in versions]
    assert seqs == sorted(seqs, reverse=True), seqs
    assert seqs[0] == max(seqs)
    assert _content_of(target, newest) == "n11"


def test_restore_oldest_version_when_quota_full(space):
    """满额（20 份）时回滚**最旧**那版必须成功。

    回滚前会先备份当前内容，备份会触发保留上限清理；若清理把「正要回滚的那份」删掉，
    再读它就是 FileNotFoundError——而这恰恰是最需要回滚的场景。
    """
    from app.utils.fs_versions import (
        DEFAULT_MAX_VERSIONS_PER_FILE,
        backup_team_file_before_overwrite,
        list_file_versions,
        restore_file_version,
    )

    _slug, target = space()
    for index in range(DEFAULT_MAX_VERSIONS_PER_FILE):
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(f"q{index}")
        backup_team_file_before_overwrite(target)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("最终版")

    versions = list_file_versions(target)
    oldest = versions[-1]
    result = restore_file_version(target, oldest["version_id"])

    assert result["backup_of_previous"], result
    with open(target, encoding="utf-8") as handle:
        restored = handle.read()
    assert restored == _content_of(target, oldest["version_id"])
    # 回滚前的「最终版」也被留下来了，能再退回去
    assert _content_of(target, str(result["backup_of_previous"])) == "最终版"
    # 不能留下临时文件
    assert not [name for name in os.listdir(os.path.dirname(target)) if name.startswith(".restore-")]


def test_concurrent_backups_get_unique_names(space):
    """并发覆盖同一文件：每次备份都必须拿到唯一名字，且都真实存在。"""
    from concurrent.futures import ThreadPoolExecutor

    from app.utils.fs_versions import (
        backup_team_file_before_overwrite,
        list_file_versions,
    )

    _slug, target = space()
    with ThreadPoolExecutor(max_workers=8) as pool:
        created = list(pool.map(lambda _i: backup_team_file_before_overwrite(target), range(12)))

    assert all(created)
    assert len(set(created)) == len(created), created
    assert all(os.path.exists(path) for path in created), created
    # fixture 自己先留了 2 份历史，总数 = 2 + 本次并发数
    assert len(list_file_versions(target)) == len(created) + 2


def test_preview_rejects_oversized_version_before_reading(space):
    """预览上限在**读之前**判：历史副本是原文件的完整拷贝，整读进内存再比大小没意义。"""
    from app.utils.fs_versions import (
        VersionTooLargeError,
        list_file_versions,
        read_file_version,
    )

    _slug, target = space()
    newest = list_file_versions(target)[0]["version_id"]
    with pytest.raises(VersionTooLargeError):
        read_file_version(target, newest, max_bytes=1)


def test_unknown_and_illegal_version_ids_are_distinguished(space):
    """「版本不存在」与「版本标识非法」要分开：前者 404，后者 400（不能都报 404）。"""
    from app.utils.fs_versions import (
        VersionNotFoundError,
        VersionsPathError,
        read_file_version,
    )

    _slug, target = space()
    with pytest.raises(VersionNotFoundError):
        read_file_version(target, "纪要.txt.19990101-000000")
    # 非法标识是基类的普通错误，不是「找不到」
    with pytest.raises(VersionsPathError) as excinfo:
        read_file_version(target, "../evil")
    assert not isinstance(excinfo.value, VersionNotFoundError)


# --------------------------------------------------------------------------- #
# C5：历史副本的生命周期联动（删除进回收站 / 改名移动 / 还原 / 清空）
#
# 这组用例锁的是「删了、改名了以后历史会去哪」——原始威胁是：把带历史的文件删掉，
# 同目录有写权限的成员新建一个同名空文件，就能预览/回滚到被删文件的正文。
# 纯文件系统函数，直接在真实 `data/team/pytest-team-ver-*` 命名空间里造数据。
# --------------------------------------------------------------------------- #


def _trash_dir_for(slug: str) -> str:
    trash = os.path.join(get_team_root(), slug, ".trash")
    os.makedirs(trash, exist_ok=True)
    return trash


def test_trash_archiving_cuts_history_from_a_new_same_name_file(space):
    """删除时历史随条目隔离：原路径清零，新建同名文件读不到旧历史。"""
    from app.utils.fs_versions import (
        archive_versions_for_trash,
        list_file_versions,
        restore_versions_from_trash,
    )

    slug, target = space()
    before = list_file_versions(target)
    assert before, "前置条件：应已有历史副本"

    trash_dir = _trash_dir_for(slug)
    trashed_name = "1700000000_abcdef12_纪要.txt"
    slot = archive_versions_for_trash(target, trash_dir, trashed_name, is_dir=False)
    assert slot and os.path.isdir(slot), "历史副本应被隔离到回收站归档区"

    assert list_file_versions(target) == [], "删除后原路径不得残留任何历史"

    # 同一目录里新建同名文件：不得继承/读到被删文件的历史
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("新建的同名文件")
    assert list_file_versions(target) == []

    # 还原（模拟 restore-entry）：历史完整回迁
    restore_versions_from_trash(
        trash_dir, trashed_name, target, is_dir=False, original_name="纪要.txt"
    )
    assert len(list_file_versions(target)) == len(before)


def test_trash_archiving_moves_whole_versions_subtree_for_directories(space):
    """目录级删除：整棵 `.versions/<目录>` 一起隔离，还原后整棵回来。"""
    from app.utils.fs_versions import (
        archive_versions_for_trash,
        list_file_versions,
        restore_versions_from_trash,
    )

    slug, target = space()
    directory = os.path.dirname(target)
    before = list_file_versions(target)
    assert before

    trash_dir = _trash_dir_for(slug)
    trashed_name = "1700000000_abcdef12_reports"
    slot = archive_versions_for_trash(directory, trash_dir, trashed_name, is_dir=True)
    assert slot and os.path.isdir(slot)
    assert list_file_versions(target) == []

    restore_versions_from_trash(
        trash_dir, trashed_name, directory, is_dir=True
    )
    assert len(list_file_versions(target)) == len(before)


def test_purge_archived_versions_drops_the_archive(space):
    """彻底删除 / 清空回收站：归档区里的副本必须一起销毁。"""
    from app.utils.fs_versions import archive_versions_for_trash, purge_archived_versions

    slug, target = space()
    trash_dir = _trash_dir_for(slug)
    trashed_name = "1700000000_abcdef12_纪要.txt"
    slot = archive_versions_for_trash(target, trash_dir, trashed_name, is_dir=False)
    assert slot and os.path.isdir(slot)

    purge_archived_versions(trash_dir, trashed_name)
    assert not os.path.exists(slot)

    # 整站清空：归档根目录一起消失（先重新产生一份历史，第一次已把副本搬走了）
    from app.utils.fs_versions import backup_team_file_before_overwrite

    backup_team_file_before_overwrite(target)
    second = archive_versions_for_trash(
        target, trash_dir, "1700000001_abcdef12_纪要.txt", is_dir=False
    )
    assert second and os.path.isdir(second)
    purge_archived_versions(trash_dir)
    assert not os.path.exists(os.path.join(trash_dir, ".versions_archive"))


def test_rename_relocates_history_and_rollback_is_symmetric(space):
    """改名/移动后历史跟随；事务失败时 `rollback_relocated_versions` 能原样退回。"""
    from app.utils.fs_versions import (
        list_file_versions,
        relocate_team_versions,
        rollback_relocated_versions,
    )

    _slug, target = space()
    before = list_file_versions(target)
    assert before

    renamed = os.path.join(os.path.dirname(target), "纪要-新版.txt")
    os.rename(target, renamed)

    moved = relocate_team_versions(target, renamed, is_dir=False)
    assert moved, "改名后应迁移历史副本"
    assert list_file_versions(target) == [], "旧路径不得残留历史（否则新建同名文件可回滚旧正文）"
    assert len(list_file_versions(renamed)) == len(before)

    rollback_relocated_versions(moved)
    assert len(list_file_versions(target)) == len(before)
    assert list_file_versions(renamed) == []


def test_restore_keeps_history_when_target_already_has_versions(space):
    """还原时落点已有同名历史：改名保留而不是直接丢掉（review P1 复核）。"""
    from app.utils.fs_versions import (
        archive_versions_for_trash,
        list_file_versions,
        restore_versions_from_trash,
    )

    slug, target = space()
    before = list_file_versions(target)
    trash_dir = _trash_dir_for(slug)
    trashed_name = "1700000000_abcdef12_纪要.txt"
    slot = archive_versions_for_trash(target, trash_dir, trashed_name, is_dir=False)
    assert slot

    # 删除后同名文件又被覆盖了几次，落点已产生新的历史副本（会与回迁的副本撞名）
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("重建后第一版")
    from app.utils.fs_versions import backup_team_file_before_overwrite

    backup_team_file_before_overwrite(target)
    new_versions = list_file_versions(target)
    assert new_versions

    restore_versions_from_trash(
        trash_dir, trashed_name, target, is_dir=False, original_name="纪要.txt"
    )
    after = list_file_versions(target)
    assert len(after) == len(new_versions) + len(before), (
        "撞名的历史副本必须改名保留，不能静默丢弃"
    )


def test_backup_handles_long_utf8_filename_without_enametoolong(space):
    """超过 239 UTF-8 字节的合法文件名拼时间戳不会触发 ENAMETOOLONG，且能正常列出与读取。"""
    from app.utils.fs_versions import (
        backup_team_file_before_overwrite,
        list_file_versions,
        read_file_version,
    )

    slug, sample_target = space()
    long_name = ("很长的文件名" * 13) + ".txt"  # 13*18 + 4 = 238 字节，再加 6 字节凑 244 字节
    long_name = "中" * 80 + ".txt"  # 244 UTF-8 字节 <= 255
    assert len(long_name.encode("utf-8")) == 244
    long_path = os.path.join(os.path.dirname(sample_target), long_name)
    with open(long_path, "w", encoding="utf-8") as handle:
        handle.write("长文件名历史正文")

    saved = backup_team_file_before_overwrite(long_path)
    assert saved is not None and os.path.isfile(saved)
    versions = list_file_versions(long_path)
    assert len(versions) == 1
    assert (
        read_file_version(long_path, versions[0]["version_id"]).decode("utf-8")
        == "长文件名历史正文"
    )


def test_relocate_versions_conflict_preserves_original_timestamp_and_both_files(space):
    """改名/迁移发生同时间戳撞名时，必须保留原 stamp 且不得覆盖目标已有历史副本。"""
    from app.utils.fs_versions import (
        TEAM_VERSIONS_DIR_NAME,
        _version_dir_and_basename,
        list_file_versions,
        relocate_team_versions,
    )

    slug, target = space()
    space_root = os.path.join(get_team_root(), slug)
    versions_root = os.path.join(space_root, TEAM_VERSIONS_DIR_NAME)
    parent = os.path.dirname(target)
    other = os.path.join(parent, "目标.txt")
    with open(other, "w", encoding="utf-8") as handle:
        handle.write("target")

    # 人工在两个文件的历史目录里放入完全相同的 stamp，模拟高并发/同秒改名碰撞
    vdir_src, base_src = _version_dir_and_basename(versions_root, target, space_root)
    vdir_dst, base_dst = _version_dir_and_basename(versions_root, other, space_root)
    os.makedirs(vdir_src, exist_ok=True)
    os.makedirs(vdir_dst, exist_ok=True)
    stamp = "20261207-101010"
    src_copy = os.path.join(vdir_src, f"{base_src}.{stamp}")
    dst_copy = os.path.join(vdir_dst, f"{base_dst}.{stamp}")
    with open(src_copy, "w", encoding="utf-8") as handle:
        handle.write("from-src")
    with open(dst_copy, "w", encoding="utf-8") as handle:
        handle.write("from-dst")

    moved = relocate_team_versions(target, other, is_dir=False)
    assert moved
    versions = list_file_versions(other)
    contents = set()
    for item in versions:
        with open(os.path.join(vdir_dst, item["version_id"]), "r", encoding="utf-8") as handle:
            contents.add(handle.read())
    assert "from-src" in contents and "from-dst" in contents
    # 冲突重命名后的版本 id 仍保留原始时间戳前缀 20261207-101010
    conflict_ids = [item["version_id"] for item in versions if "20261207-101010" in item["version_id"]]
    assert len(conflict_ids) >= 2


def test_restore_versions_from_trash_returns_bool_and_handles_long_original_name(space):
    """restore_versions_from_trash 有回迁返回 True、无归档返回 False，且长文件名匹配截断基名。"""
    from app.utils.fs_versions import (
        archive_versions_for_trash,
        backup_team_file_before_overwrite,
        list_file_versions,
        restore_versions_from_trash,
    )

    slug, sample_target = space()
    trash_dir = _trash_dir_for(slug)

    # 无归档返回 False
    assert (
        restore_versions_from_trash(
            trash_dir, "nonexistent_slot", sample_target, is_dir=False
        )
        is False
    )

    long_name = "案" * 80 + ".txt"  # 244 UTF-8 字节 > 230
    long_path = os.path.join(os.path.dirname(sample_target), long_name)
    with open(long_path, "w", encoding="utf-8") as handle:
        handle.write("长名归档还原测试")
    assert backup_team_file_before_overwrite(long_path) is not None

    trashed_name = "1700000000_abcd1234_long.txt"
    assert archive_versions_for_trash(long_path, trash_dir, trashed_name, is_dir=False)
    assert list_file_versions(long_path) == []

    restored = restore_versions_from_trash(
        trash_dir, trashed_name, long_path, is_dir=False, original_name=long_name
    )
    assert restored is True
    assert len(list_file_versions(long_path)) == 1


def test_deferred_prune_keeps_history_beyond_limit_until_called(space):
    """`prune=False` 留给批量写入：成功后再统一清理，失败路径不提前丢历史。"""
    from app.utils.fs_versions import (
        DEFAULT_MAX_VERSIONS_PER_FILE,
        backup_team_file_before_overwrite,
        list_file_versions,
        prune_team_file_versions,
    )

    _slug, target = space()
    for index in range(DEFAULT_MAX_VERSIONS_PER_FILE + 3):
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(f"v{index}")
        backup_team_file_before_overwrite(target)

    before = list_file_versions(target)
    assert len(before) == DEFAULT_MAX_VERSIONS_PER_FILE

    with open(target, "w", encoding="utf-8") as handle:
        handle.write("准备覆盖")
    backup_path = backup_team_file_before_overwrite(target, prune=False)
    assert backup_path is not None

    # 列举接口默认按 20 截断；验证延迟清理要看磁盘上的完整历史，显式放开 limit。
    after_backup = list_file_versions(target, limit=100)
    assert len(after_backup) == DEFAULT_MAX_VERSIONS_PER_FILE + 1
    assert {item["version_id"] for item in before}.issubset(
        {item["version_id"] for item in after_backup}
    ), "延迟清理期间旧历史不能消失"

    removed = prune_team_file_versions(
        target, protect={os.path.basename(backup_path)}
    )
    assert removed == 1
    after_prune = list_file_versions(target)
    assert len(after_prune) == DEFAULT_MAX_VERSIONS_PER_FILE
    assert os.path.basename(backup_path) in {
        item["version_id"] for item in after_prune
    }


def test_backup_rejects_symlink_by_default_with_nofollow(space, tmp_path):
    """默认 nofollow=True：团队路径末段为符号链接时必须拒绝跟随，不能把外部文件拷进 .versions。"""
    from app.utils.fs_versions import (
        VersionSourceChangedError,
        backup_team_file_before_overwrite,
        list_file_versions,
    )

    slug, sample_target = space()
    external_secret = tmp_path / "external_secret.txt"
    external_secret.write_text("SECRET-CONTENT", encoding="utf-8")
    symlink_path = os.path.join(os.path.dirname(sample_target), "leak.txt")
    os.symlink(str(external_secret), symlink_path)

    with pytest.raises(VersionSourceChangedError, match="符号链接"):
        backup_team_file_before_overwrite(symlink_path)
    assert list_file_versions(symlink_path) == []

    # 指向同空间内普通文件的软链同样必须被 nofollow 拦截（既不给 alias 建副本，也不给原文件加副本）
    before_count = len(list_file_versions(sample_target, limit=100))
    internal_link = os.path.join(os.path.dirname(sample_target), "alias.txt")
    os.symlink(sample_target, internal_link)
    with pytest.raises(VersionSourceChangedError, match="符号链接"):
        backup_team_file_before_overwrite(internal_link)
    assert len(list_file_versions(sample_target, limit=100)) == before_count
    assert not any(
        name.startswith("alias.txt.")
        for name in os.listdir(_versions_dir(sample_target))
    )


def test_backup_validates_expected_stat_and_rejects_modified_or_missing_source(space):
    """传入 expected_stat 时：匹配则正常备份，文件被改写或被删除则抛 VersionSourceChangedError。"""
    from app.utils.fs_versions import (
        VersionSourceChangedError,
        backup_team_file_before_overwrite,
        list_file_versions,
    )

    _slug, target = space()
    st_before = os.lstat(target)
    versions_before = len(list_file_versions(target, limit=100))

    # stat 匹配：正常备份
    created = backup_team_file_before_overwrite(target, expected_stat=st_before)
    assert created is not None and os.path.isfile(created)
    assert len(list_file_versions(target, limit=100)) == versions_before + 1

    # 内容被修改（size 改变）：抛 VersionSourceChangedError，不新增备份
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("修改后的更长正文内容")
    with pytest.raises(VersionSourceChangedError, match="发生变化"):
        backup_team_file_before_overwrite(target, expected_stat=st_before)
    assert len(list_file_versions(target, limit=100)) == versions_before + 1

    # 文件被删除：抛 VersionSourceChangedError
    os.unlink(target)
    with pytest.raises(VersionSourceChangedError, match="已不存在"):
        backup_team_file_before_overwrite(target, expected_stat=st_before)


def test_backup_raises_when_parent_escaped_team_space_with_expected_stat(space, tmp_path):
    """父目录被替换为指向团队空间外部的软链且传了 expected_stat 时，必须抛 VersionSourceChangedError 而非静默 None。"""
    from app.utils.fs_versions import (
        VersionSourceChangedError,
        backup_team_file_before_overwrite,
    )

    _slug, target = space()
    st_before = os.lstat(target)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / os.path.basename(target)
    outside_file.write_text("outside", encoding="utf-8")

    parent_dir = os.path.dirname(target)
    moved_parent = parent_dir + "-moved"
    os.rename(parent_dir, moved_parent)
    os.symlink(str(outside_dir), parent_dir, target_is_directory=True)
    try:
        with pytest.raises(VersionSourceChangedError, match="不在当前团队空间内"):
            backup_team_file_before_overwrite(target, expected_stat=st_before)
    finally:
        os.unlink(parent_dir)
        os.rename(moved_parent, parent_dir)


def test_restore_file_version_maps_source_changed_to_versions_io_error(space, monkeypatch):
    """restore_file_version 遇到 VersionSourceChangedError 时必须映射为 VersionsIOError。"""
    from app.utils import fs_versions

    _slug, target = space()
    oldest = fs_versions.list_file_versions(target)[-1]

    def raise_changed(*args, **kwargs):
        raise fs_versions.VersionSourceChangedError("源文件变为符号链接")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", raise_changed)
    with pytest.raises(fs_versions.VersionsIOError) as excinfo:
        fs_versions.restore_file_version(target, oldest["version_id"])
    assert isinstance(excinfo.value.__cause__, fs_versions.VersionSourceChangedError)


@pytest.mark.asyncio
async def test_fs_endpoints_map_version_source_changed_to_409(space, monkeypatch):
    """/fs/write 与 /fs/versions/restore 遇到 VersionSourceChangedError 时均返回 HTTP 409。"""
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs as fs_endpoint
    from app.utils import fs_versions

    slug, target = space()
    writer = _user_info(slug, "write")
    oldest = fs_versions.list_file_versions(target)[-1]

    def raise_changed(*args, **kwargs):
        raise fs_versions.VersionSourceChangedError("目标文件已变为符号链接")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", raise_changed)

    with pytest.raises(HTTPException) as write_exc:
        await fs_endpoint.write_file(
            fs_endpoint.FileWriteRequest(path=target, content="新内容"),
            user_info=writer,
            db=None,  # type: ignore[arg-type]
        )
    assert write_exc.value.status_code == 409

    with pytest.raises(HTTPException) as restore_exc:
        await fs_endpoint.restore_file_version(
            fs_endpoint.VersionRestoreRequest(
                path=target, version_id=str(oldest["version_id"])
            ),
            user_info=writer,
        )
    assert restore_exc.value.status_code == 409


def test_team_write_lock_hardening_uid_dir_reentrant_and_symlink_fail_closed(
    tmp_path, monkeypatch
):
    """验证锁目录 UID 隔离、同线程 RLock 可重入不死锁、多文件排序锁及软链锁目录 fail-closed。"""
    from app.utils import team_write_guard

    lock_dir = team_write_guard._team_write_lock_dir()
    if hasattr(os, "getuid"):
        assert lock_dir.endswith(f"nanzi-team-write-locks-{os.getuid()}")

    file_a = str(tmp_path / "a.txt")
    file_b = str(tmp_path / "b.txt")

    # 同线程嵌套加锁不自死锁
    with team_write_guard.team_file_write_lock(file_a):
        with team_write_guard.team_file_write_lock(file_a):
            with team_write_guard.team_files_write_lock([file_b, file_a]):
                pass
    assert team_write_guard._TEAM_WRITE_LOCKS == {}

    # 锁目录被预置成符号链接时拒绝跟随，并且必须 fail-closed 抛错（不能再静默降级）。
    real_dir = tmp_path / "real-lock-target"
    real_dir.mkdir()
    symlink_lock_dir = tmp_path / "evil-lock-dir"
    symlink_lock_dir.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setattr(
        team_write_guard, "_team_write_lock_dir", lambda: str(symlink_lock_dir)
    )
    with pytest.raises(team_write_guard.TeamWriteLockError):
        with team_write_guard.team_file_write_lock(file_a):
            pass
    assert list(real_dir.iterdir()) == [], "严禁跟随锁目录软链在目标目录创建锁文件"
    assert team_write_guard._TEAM_WRITE_LOCKS == {}


def test_team_write_lock_batch_is_bounded_by_stripe_count(tmp_path):
    """大批量目标文件只占固定数量的锁条带，不按文件数打开 fd。"""
    from app.utils import team_write_guard

    paths = [str(tmp_path / f"file-{index}.txt") for index in range(2000)]
    expected_stripes = {
        team_write_guard._team_stripe_for_path(path) for path in paths
    }
    with team_write_guard.team_files_write_lock(paths):
        assert set(team_write_guard._TEAM_WRITE_LOCKS) == expected_stripes
        assert (
            len(team_write_guard._TEAM_WRITE_LOCKS)
            <= team_write_guard._TEAM_WRITE_LOCK_STRIPE_COUNT
        )
    assert team_write_guard._TEAM_WRITE_LOCKS == {}


@pytest.mark.asyncio
async def test_async_team_write_lock_serializes_different_tasks(tmp_path):
    """同一事件循环里的两个协程不能因为共享线程而被误判为重入。"""
    import asyncio

    from app.utils.team_write_guard import team_file_write_lock_async

    target = str(tmp_path / "doc.md")
    events: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()

    async def holder() -> None:
        async with team_file_write_lock_async(target):
            events.append("holder-enter")
            entered.set()
            await release.wait()
            events.append("holder-exit")

    async def waiter() -> None:
        async with team_file_write_lock_async(target):
            events.append("waiter-enter")

    holder_task = asyncio.create_task(holder())
    await asyncio.wait_for(entered.wait(), timeout=2)
    waiter_task = asyncio.create_task(waiter())
    await asyncio.sleep(0.05)
    assert events == ["holder-enter"], "持锁期间另一个协程不得进入"

    release.set()
    await asyncio.wait_for(
        asyncio.gather(holder_task, waiter_task), timeout=2
    )
    assert events == ["holder-enter", "holder-exit", "waiter-enter"]


@pytest.mark.asyncio
async def test_fs_write_rechecks_under_lock_and_does_not_resurrect_deleted_file(
    space, monkeypatch
):
    """/fs/write 在锁内重新核对目标；文件已被删除时返回 409，不能重新创建。"""
    import contextlib

    from fastapi import HTTPException

    from app.api.v1.endpoints import fs as fs_endpoint
    from app.utils import team_write_guard

    slug, target = space()
    writer = _user_info(slug, "write")
    real_lock = team_write_guard.team_file_write_lock

    @contextlib.contextmanager
    def delete_then_lock(path: str):
        # 模拟「预检读取之后、真正拿锁之前」目标被另一个请求删除。
        os.unlink(path)
        with real_lock(path):
            yield

    monkeypatch.setattr(team_write_guard, "team_file_write_lock", delete_then_lock)
    with pytest.raises(HTTPException) as excinfo:
        await fs_endpoint.write_file(
            fs_endpoint.FileWriteRequest(path=target, content="新内容"),
            user_info=writer,
            db=None,  # type: ignore[arg-type]
        )
    assert excinfo.value.status_code == 409
    assert not os.path.lexists(target), "已删除的文件不能被写入请求复活"


def test_restore_preserves_target_permission_mode(space):
    """回滚替换目标时必须保留当前目标的权限位，不能沿用版本副本的 mode。"""
    import stat

    from app.utils.fs_versions import list_file_versions, restore_file_version

    _slug, target = space()
    os.chmod(target, 0o640)
    oldest = list_file_versions(target)[-1]

    restore_file_version(target, oldest["version_id"])

    assert stat.S_IMODE(os.stat(target).st_mode) == 0o640


def test_version_like_user_file_is_not_listed_or_pruned(space):
    """真实目录里的「历史命名」普通文件不属于 .versions，绝不能列出或清理。"""
    from app.utils.fs_versions import list_file_versions, prune_team_file_versions

    _slug, target = space()
    suspicious = os.path.join(
        os.path.dirname(target),
        f"{os.path.basename(target)}.20991231-235959",
    )
    with open(suspicious, "w", encoding="utf-8") as handle:
        handle.write("用户自己的文件")

    version_ids = {
        str(item["version_id"]) for item in list_file_versions(target)
    }
    assert os.path.basename(suspicious) not in version_ids
    prune_team_file_versions(target)
    assert os.path.isfile(suspicious)


@pytest.mark.asyncio
async def test_fs_write_rejects_in_place_change_during_original_read(
    space, monkeypatch
):
    """读取期间被原地改写时，前后 fstat 不一致必须返回 409，不能把混合内容写回去。"""
    from fastapi import HTTPException

    from app.api.v1.endpoints import fs as fs_endpoint
    from app.utils.fs_versions import list_file_versions

    slug, target = space()
    writer = _user_info(slug, "write")
    versions_before = len(list_file_versions(target))
    real_fdopen = os.fdopen

    class MutatingReadHandle:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

        def fileno(self):
            return self._inner.fileno()

        def read(self, size=-1):
            data = self._inner.read(size)
            with open(target, "ab") as handle:
                handle.write(b"X")
            return data

    def mutating_fdopen(fd, mode="r", *args, **kwargs):
        return MutatingReadHandle(real_fdopen(fd, mode, *args, **kwargs))

    monkeypatch.setattr(fs_endpoint.os, "fdopen", mutating_fdopen)
    with pytest.raises(HTTPException) as excinfo:
        await fs_endpoint.write_file(
            fs_endpoint.FileWriteRequest(path=target, content="新内容"),
            user_info=writer,
            db=None,  # type: ignore[arg-type]
        )

    assert excinfo.value.status_code == 409
    assert open(target, encoding="utf-8").read() == "当前版X"
    assert len(list_file_versions(target)) == versions_before
