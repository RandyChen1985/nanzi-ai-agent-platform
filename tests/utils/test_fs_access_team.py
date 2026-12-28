"""团队空间分支的同步判定：`fs_access` 只读快照，不查库。

快照形状见 `app/services/fs_share_access.py`：`{"spaces": {id: {slug, name, owner, prefixes}}}`，
**只存 prefixes 一份**（不拆 read/write），因此这里必须验证「深层 read 能在根上 write 之下收窄」。
"""
import os

import pytest

from app.utils import fs_access
from app.utils.fs_access import (
    get_team_root,
    is_path_allowed,
    is_path_writable,
    is_runtime_path_allowed,
    is_team_fs_path,
    is_team_path_allowed,
    is_team_path_writable,
)

pytestmark = pytest.mark.no_infrastructure


def _user(acl: dict) -> dict:
    return {"id": 42, "role": "user", "fs_acl": acl}


@pytest.fixture()
def team_env(tmp_path, monkeypatch):
    # macOS 上 tmp_path 常带 /var 前缀，而 canonical_fs_path() 会 realpath 成 /private/var；
    # 统一用 resolve() 后的路径，避免断言两侧口径不一致（不是放宽断言）。
    base = tmp_path.resolve()
    data_root = base / "data"
    team = data_root / "team" / "finance"
    (team / "2026预算").mkdir(parents=True)
    (team / "财务部资料").mkdir(parents=True)
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(fs_access, "get_user_private_workspace_root", lambda user_info: str(base / "ws"))
    return str(team)


def test_team_path_detection(team_env):
    assert is_team_fs_path(os.path.join(team_env, "2026预算")) is True
    assert is_team_fs_path(fs_access.get_data_base_dir()) is False


def test_read_prefix_allows_read_but_not_write(team_env):
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "read"}}}})
    target = os.path.join(team_env, "2026预算", "Q4.xlsx")
    assert is_team_path_allowed(target, user) is True
    assert is_team_path_writable(target, user) is False
    assert is_path_allowed(target, user) is True
    assert is_path_writable(target, user) is False


def test_write_prefix_allows_both(team_env):
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "write"}}}})
    target = os.path.join(team_env, "2026预算", "Q4.xlsx")
    assert is_path_writable(target, user) is True


def test_deep_read_narrows_shallow_write(team_env):
    """根上可写、更深目录只读 → 深目录里必须不可写（深层覆盖浅层）。"""
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"": "write", "2026预算/历史版本": "read"}}}})
    inside = os.path.join(team_env, "2026预算", "历史版本", "a.txt")
    other = os.path.join(team_env, "2026预算", "Q4.xlsx")
    assert is_path_writable(inside, user) is False
    assert is_path_allowed(inside, user) is True
    assert is_path_writable(other, user) is True


def test_no_grant_means_403_even_if_path_exists(team_env):
    user = _user({"spaces": {}})
    assert is_path_allowed(os.path.join(team_env, "财务部资料"), user) is False


def test_admin_always_allowed(team_env):
    admin = {"id": 1, "role": "admin"}
    assert is_path_writable(os.path.join(team_env, "财务部资料"), admin) is True


def test_team_root_listable_when_user_has_any_space(team_env):
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"": "read"}}}})
    assert is_path_allowed(get_team_root(), user) is True


def test_owner_is_never_downgraded_by_a_deep_read_grant(team_env):
    """所有者恒可写：把子目录授权给「含所有者的部门只读」也不能把他的空间锁成只读。

    这是一次真实误配能踩出来的坑：`/归档` 授权给财务部只读、而所有者恰好在财务部，
    按「最深前缀说了算」他会在自己的空间里被降级成只读，只能进数据库救。
    """
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": True,
                                      "prefixes": {"": "write", "2026预算/归档": "read"}}}})
    target = os.path.join(team_env, "2026预算", "归档", "a.txt")
    assert is_path_writable(target, user) is True
    assert is_team_path_writable(target, user) is True


# --------------------------------------------------------------------------- #
# I2：目录级授权主流程 —— 只授权子目录的成员必须能进空间根（遍历放行）
# --------------------------------------------------------------------------- #


def test_traversal_allows_ancestors_of_granted_prefix(team_env):
    """只授权 `2026预算` 的成员：空间根可进（列目录）、兄弟目录不可见、授权目录可读。"""
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "read"}}}})
    granted_dir = os.path.join(team_env, "2026预算")
    granted_file = os.path.join(granted_dir, "Q4.xlsx")
    sibling = os.path.join(team_env, "财务部资料")

    # 空间根：路径本身没有权限，但它是授权前缀的祖先 → 放行（不然点进去 403）
    assert is_team_path_allowed(team_env, user) is True
    assert is_path_allowed(team_env, user) is True
    # 授权目录及其下文件：正常按 `_team_permission`
    assert is_team_path_allowed(granted_dir, user) is True
    assert is_team_path_allowed(granted_file, user) is True
    # 兄弟目录：既没权限也不是祖先 → 拒绝
    assert is_team_path_allowed(sibling, user) is False
    assert is_path_allowed(sibling, user) is False
    # 遍历放行 **不等于** 可写
    assert is_team_path_writable(team_env, user) is False
    assert is_path_writable(granted_file, user) is False


def test_traversal_allows_intermediate_ancestor_of_deep_prefix(team_env):
    """授权在更深的 `2026预算/历史版本`：中间层 `2026预算` 也可进，兄弟仍不可见。"""
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算/历史版本": "read"}}}})
    assert is_team_path_allowed(os.path.join(team_env, "2026预算"), user) is True
    assert is_team_path_allowed(os.path.join(team_env, "2026预算", "历史版本"), user) is True
    assert is_team_path_allowed(os.path.join(team_env, "财务部资料"), user) is False


def test_traversal_does_not_leak_sibling_files(team_env):
    """空间根下的文件（未被任何前缀覆盖）仍严格拒绝：遍历放行只针对目录层级。"""
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "read"}}}})
    root_file = os.path.join(team_env, "README.md")
    assert is_team_path_allowed(root_file, user) is False


# --------------------------------------------------------------------------- #
# C1：原生文件工具（Read/Glob/Grep）不得复用「可列出」口径
# --------------------------------------------------------------------------- #


def test_runtime_read_denied_for_team_root_and_space_root(team_env):
    """`is_runtime_path_allowed` 只认「本路径被授权覆盖」，团队根 / 空间根一律拒绝。

    这是 C1 的核心：Glob/Grep 只校验一次根路径，之后由原生实现整片递归；只要团队根
    或空间根被判 True，任意用户建一个自己的空间就能 grep 出别人的空间内容。
    """
    user = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                      "prefixes": {"2026预算": "read"}}}})
    allowed_file = os.path.join(team_env, "2026预算", "Q4.xlsx")

    # 可列出（UI 下钻用）……
    assert is_team_path_allowed(get_team_root(), user) is True
    assert is_team_path_allowed(team_env, user) is True
    # ……但原生工具读不了团队根、空间根、也读不到未授权兄弟目录
    assert is_runtime_path_allowed(get_team_root(), user) is False
    assert is_runtime_path_allowed(team_env, user) is False
    assert is_runtime_path_allowed(os.path.join(team_env, "财务部资料"), user) is False
    # 真正被授权覆盖的路径才放行
    assert is_runtime_path_allowed(allowed_file, user) is True


def test_runtime_read_denied_when_user_has_some_other_space(team_env):
    """「有任一空间」不等于「可读团队根」：这正是越权面所在。"""
    user = _user({"spaces": {"sp-9": {"slug": "sales", "owner": True,
                                      "prefixes": {"": "write"}}}})
    assert is_runtime_path_allowed(get_team_root(), user) is False
    assert is_runtime_path_allowed(team_env, user) is False


# --------------------------------------------------------------------------- #
# `.versions`（覆盖写历史副本）：谁都不能直接写，管理员也不行
# --------------------------------------------------------------------------- #


def test_versions_dir_is_never_writable(team_env):
    """`.versions` 只由备份模块生成：判定层必须对所有人关上写入口。

    这里刻意同时覆盖三条：
    - 普通成员（根上 write）——不然 upload / create-entry / extract / 移动目标都能往里塞文件，
      塞进去的「未来时间戳副本」会被 `/fs/versions` 当成可回滚版本，还会挤占 20 份保留配额；
    - 所有者（恒 write）——同一条不变量不该因为身份而放松；
    - 平台管理员——`is_path_writable` 原本对 data 下全盘放行，必须在 `.versions` 前收口。
    """
    owner = _user({"spaces": {"sp-1": {"slug": "finance", "owner": True,
                                      "prefixes": {"": "write"}}}})
    member = _user({"spaces": {"sp-1": {"slug": "finance", "owner": False,
                                       "prefixes": {"": "write"}}}})
    admin = {"id": 1, "role": "admin"}
    target = os.path.join(team_env, ".versions", "2026预算", "a.xlsx.20991231-235959")

    for user in (owner, member, admin):
        assert is_path_writable(target, user) is False, user
        assert fs_access.is_runtime_path_writable(target, user) is False, user

    # 同目录下的正常文件不受影响（防止上面那条收口顺手把整个空间写成只读）
    live = os.path.join(team_env, "2026预算", "a.xlsx")
    assert is_path_writable(live, owner) is True
    assert is_path_writable(live, member) is True


def test_assert_path_writable_explains_versions(team_env):
    """403 文案要指向「历史版本」入口，而不是笼统的「只能写本人工作区」。"""
    from fastapi import HTTPException

    owner = _user({"spaces": {"sp-1": {"slug": "finance", "owner": True,
                                      "prefixes": {"": "write"}}}})
    with pytest.raises(HTTPException) as excinfo:
        fs_access.assert_path_writable(os.path.join(team_env, ".versions", "x.md"), owner)
    assert excinfo.value.status_code == 403
    assert ".versions" in str(excinfo.value.detail)
    assert "历史版本" in str(excinfo.value.detail)


# --------------------------------------------------------------------------- #
# 平台管理员：AI 侧（strict runtime 口径）必须与 HTTP 侧同口径
# --------------------------------------------------------------------------- #


def test_admin_runtime_access_matches_http_for_team_paths(team_env):
    """管理员在别人的空间里：HTTP 能读写，原生 Read/Write 也必须能。

    反过来的症状是「网页里改得动、让 Agent 去改就被拒」——而 `list_accessible_directories`
    已经把管理员能看到的空间标成可读写，模型会照着去写，然后一头撞上拒绝。
    """
    admin = {"id": 1, "role": "admin"}  # 没有 fs_acl 快照 = 不是所有者也没有授权
    target = os.path.join(team_env, "2026预算", "Q4.xlsx")

    assert is_path_allowed(target, admin) is True
    assert is_path_writable(target, admin) is True
    assert is_runtime_path_allowed(target, admin) is True
    assert fs_access.is_runtime_path_writable(target, admin) is True
    # 但 `.versions` 对管理员同样不可写
    assert fs_access.is_runtime_path_writable(
        os.path.join(team_env, ".versions", "x.md"), admin
    ) is False


@pytest.mark.asyncio
async def test_admin_can_write_office_doc_into_team_space_root_but_not_team_global_root(
    team_env, monkeypatch
):
    """管理员向已存在的具体团队空间根目录写 Office 文档必须放行；团队总根下直建文件仍拒绝。"""
    from app.services.ai.tools import document_paths
    from app.utils import fs_versions

    admin = {"id": 1, "user_id": 1, "role": "admin"}
    monkeypatch.setattr(
        document_paths, "get_data_base_dir", lambda: fs_access.get_data_base_dir()
    )

    # 已存在的团队空间根目录 data/team/finance 放行
    assert fs_access.is_runtime_path_writable(team_env, admin) is True
    # 团队总根 data/team 本身拒绝
    assert fs_access.is_runtime_path_writable(get_team_root(), admin) is False
    # 团队总根下直建普通文件（不存在或已存在）均拒绝
    evil_new = os.path.join(get_team_root(), "evil.txt")
    assert fs_access.is_runtime_path_writable(evil_new, admin) is False
    with open(evil_new, "w", encoding="utf-8") as handle:
        handle.write("x")
    assert fs_access.is_runtime_path_writable(evil_new, admin) is False

    out_path = await document_paths.resolve_document_output_path(
        "汇报.docx",
        user_id=1,
        conversation_id="conv-admin-root",
        allowed_extensions=(".docx",),
        target_dir=team_env,
        user_info=admin,
    )
    assert out_path == (document_paths.Path(team_env) / "汇报.docx").resolve()

    # 备份阶段抛 VersionSourceChangedError 时必须映射为 DocumentPathError
    def raise_changed(*args, **kwargs):
        raise fs_versions.VersionSourceChangedError("源文件变为软链")

    monkeypatch.setattr(fs_versions, "backup_team_file_before_overwrite", raise_changed)
    with pytest.raises(document_paths.DocumentPathError, match="符号链接|发生变化"):
        await document_paths.resolve_document_output_path(
            "汇报.docx",
            user_id=1,
            conversation_id="conv-admin-root",
            allowed_extensions=(".docx",),
            target_dir=team_env,
            user_info=admin,
        )
