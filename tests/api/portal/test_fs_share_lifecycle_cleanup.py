"""删用户 / 删部门 / 删角色的接口必须顺手清团队空间授权。

`ai_fs_share_grants` 无物理外键（与 `ai_agent_departments` 同一惯例），所以「删掉主体
之后谁清授权」只能靠调用点自己记住。漏掉不报错、不违反任何约束，只会悄悄留下悬挂行
——直到某天自增 id 被复用，新部门/新用户凭空继承旧授权（对团队文件可能是写权限）。

本文件是源码级契约：断言三个删除入口都调用了 `fs_share_access.detach_*`，并且调用
位置在**删主体之前、同一次 commit 之内**（否则会删一半或留下指向已删行的授权）。
行为本身由 `tests/services/test_fs_share_orphans.py` 覆盖。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
MANAGEMENT = ROOT / "app/api/portal/endpoints/management.py"
ROLES = ROOT / "app/api/portal/endpoints/roles.py"
DEPARTMENT_SERVICE = ROOT / "app/services/department_service.py"


def _body(path: Path, anchor: str, stop: str) -> str:
    source = path.read_text(encoding="utf-8")
    body = source.split(anchor, 1)[1]
    return body.split(stop, 1)[0]


def _delete_user_body() -> str:
    return _body(MANAGEMENT, "async def delete_user(", "\n@router.")


def _delete_role_body() -> str:
    return _body(ROLES, "async def delete_role(", "\n# ---")


def _department_delete_body() -> str:
    # 返回类型不写死在锚点里（`-> bool` / `-> None` 都不该让契约失效）
    return _body(
        DEPARTMENT_SERVICE,
        "    async def delete(self, dept_id: int) ->",
        "\n    async def reorder(",
    )


def test_delete_user_detaches_team_space_shares():
    body = _delete_user_body()
    assert "detach_user_from_fs_shares(db, user_id)" in body
    # 必须早于删用户行：反过来的话中间没有任何约束会拦，只是留下悬挂数据
    assert body.index("detach_user_from_fs_shares") < body.index("await db.delete(user)")
    # 与删用户同一次 commit（中间不得插 commit，否则可能删一半）
    between = body[
        body.index("detach_user_from_fs_shares") : body.index("await db.delete(user)")
    ]
    assert "db.commit()" not in between


def test_delete_role_detaches_team_space_grants():
    body = _delete_role_body()
    assert "detach_role_from_fs_shares(db, int(role_id))" in body
    assert body.index("detach_role_from_fs_shares") < body.index("await db.delete(role)")
    between = body[
        body.index("detach_role_from_fs_shares") : body.index("await db.delete(role)")
    ]
    assert "db.commit()" not in between


def test_delete_department_detaches_team_space_grants():
    body = _department_delete_body()
    assert "detach_dept_from_fs_shares(self.db, int(dept.id))" in body
    assert body.index("detach_dept_from_fs_shares") < body.index("await self.db.delete(dept)")
    # 部门删除只允许删空部门（无子部门、无成员），这道校验必须在清理之前，
    # 否则会先删授权再报 400，用户重试时授权已经没了。
    assert body.index("子部门") < body.index("detach_dept_from_fs_shares")
    assert body.index("名成员") < body.index("detach_dept_from_fs_shares")


def test_detach_helpers_never_truncate_tables():
    """三个 helper 都必须带 target_type/target_id 限定，不能退化成整表清理。"""
    source = (ROOT / "app/services/fs_share_access.py").read_text(encoding="utf-8")
    for helper in (
        "detach_user_from_fs_shares",
        "detach_dept_from_fs_shares",
        "detach_role_from_fs_shares",
    ):
        body = source.split(f"async def {helper}(", 1)[1]
        body = body.split("\nasync def ", 1)[0].split("\n# ---", 1)[0]
        # 全表 delete 的形态是 delete(FsShareGrant) 后面直接跟右括号
        assert not re.search(r"delete\(FsShareGrant\)\s*(?=[\n)])", body), helper
        assert "target_id" in body, helper


def test_user_detach_keeps_space_enabled_and_clears_owner():
    """所有者被删时不能顺手停用/删除空间，只置无主等管理员接管。"""
    source = (ROOT / "app/services/fs_share_access.py").read_text(encoding="utf-8")
    body = source.split("async def detach_user_from_fs_shares(", 1)[1]
    body = body.split("\nasync def ", 1)[0]
    assert "owner_user_id=0" in body
    assert "SPACE_STATUS_DISABLED" not in body
