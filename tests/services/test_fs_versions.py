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
