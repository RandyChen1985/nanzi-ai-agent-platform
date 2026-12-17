"""团队空间的保留名（`.versions` / `.trash`）防护。

背景（真实可复现的坑）：上传时 `file.filename` 可能带路径前缀，最终落盘用的却是
`basename`。保留名检查若拿整串去比，`file.filename="a/.versions"` 就能绕过检查，
在团队目录里落成一个叫 `.versions` 的**普通文件**：

- 该空间此后每次覆盖写都会在 `os.makedirs(versions_root)` 上抛 `FileExistsError`，
  fail-closed 成整片 500；
- 这个文件被 `_is_protected_root_entry` 保护、又被列表按「点开头」隐藏，
  用户在管理页根本删不掉，只能进机器 `rm`。

所以「比对用的名字」必须和「落盘用的名字」是同一个 basename。
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import fs as fs_module
from app.utils import fs_access


@pytest.fixture
def team_parent(monkeypatch):
    """把 `is_team_fs_path` 钉成 True：本用例只测命名规则，不搭真实团队空间。

    保留名判定已下沉到 `app/utils/fs_access.py`（HTTP 上传/复制与 AI 工具共用），
    所以补丁要打在 `fs_access` 上；endpoint 里的 `_assert_not_reserved_team_entry_name`
    只是同一个函数的别名。
    """
    monkeypatch.setattr(fs_access, "is_team_fs_path", lambda _path: True)
    return "/tmp/team-space/docs"


@pytest.mark.parametrize(
    "name",
    [
        ".versions",
        ".trash",
        # 带路径前缀：最终 basename 仍是保留名，必须一起拦
        "a/.versions",
        "a/b/.trash",
        "a\\.versions",
        ".VERSIONS",
        ".Trash",
    ],
)
def test_reserved_name_rejected_even_with_directory_prefix(team_parent, name):
    with pytest.raises(HTTPException) as excinfo:
        fs_access.assert_not_reserved_team_entry_name(team_parent, name)
    assert excinfo.value.status_code == 400


@pytest.mark.parametrize("name", ["versions", "trash", ".versions.zip", "a.md", "历史.versions.md", ""])
def test_normal_names_pass(team_parent, name):
    fs_access.assert_not_reserved_team_entry_name(team_parent, name)


def test_reserved_name_check_is_scoped_to_team_parents(monkeypatch):
    """私有工作区里叫 `.versions` 的文件只是个被列表隐藏的普通文件，不该被拦。"""
    monkeypatch.setattr(fs_access, "is_team_fs_path", lambda _path: False)
    fs_access.assert_not_reserved_team_entry_name("/tmp/private-workspace", ".versions")


def test_upload_passes_basename_to_reserved_check():
    """上传端点必须把 basename 传进去——这是上面那条绕过的入口。

    只断言「调用了检查」不够：原始实现传的是带前缀的 `file.filename`，
    调用点看起来完全正常，却永远拦不住 `a/.versions`。
    """
    import inspect

    source = inspect.getsource(fs_module.upload_to_workspace)
    assert "_assert_not_reserved_team_entry_name(" in source
    call_arg = source.split("_assert_not_reserved_team_entry_name(", 1)[1].split("\n", 1)[0]
    assert "os.path.basename(" in call_arg, (
        "保留名检查必须基于 basename，不能拿未处理的 file.filename 直接比"
    )
    # H3：文件名必须先经清洗再参与扩展名黑名单与保留名判定，
    # 否则 `"shell.php "`（尾随空格）会以 `.php ` 绕过黑名单、落盘时又被 strip 成真正的 `.php`。
    assert "_strip_matching_relative_prefix(file.filename, relative_path)" in source
    assert "sanitize_upload_storage_name(raw_filename)" in source
    assert source.index("_strip_matching_relative_prefix(file.filename, relative_path)") < source.index(
        "sanitize_upload_storage_name(raw_filename)"
    ), "剥离匹配的目录前缀必须早于文件名清洗"
    assert source.index("sanitize_upload_storage_name(raw_filename)") < source.index(
        "FORBIDDEN_UPLOAD_EXTENSIONS"
    ), "清洗必须早于扩展名黑名单判定"
