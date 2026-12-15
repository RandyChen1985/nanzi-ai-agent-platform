"""init_users_from_e10 纯函数契约（与部门脚本同命名风格：_flatten / _page_payload）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "init_users_from_e10.py"


def _load_script():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("init_users_from_e10", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def mod():
    return _load_script()


def test_flatten_prefers_loginid(mod):
    items = mod._flatten(
        [
            {
                "id": "1001",
                "username": "张三",
                "loginid": "zhangsan",
                "account": "zs",
                "loginEmail": "a@b.com",
                "department": "88",
                "job_num": "J01",
            }
        ]
    )
    assert len(items) == 1
    flat = items[0]
    assert flat["user_name"] == "zhangsan"
    assert flat["real_name"] == "张三"
    assert flat["email"] == "a@b.com"
    assert flat["dept_code"] == "e10_88"
    assert "1001" in flat["extra_data"]


def test_flatten_falls_back_to_account(mod):
    items = mod._flatten(
        [{"username": "李四", "account": "lisi", "department": "1"}]
    )
    assert len(items) == 1
    assert items[0]["user_name"] == "lisi"
    assert items[0]["real_name"] == "李四"


def test_flatten_skips_when_no_login(mod):
    assert mod._flatten([{"username": "无名", "department": "1"}]) == []


def test_page_payload_nested(mod):
    rows, total = mod._page_payload(
        {"current": 2, "total": 35, "data": [{"id": "1"}, {"id": "2"}]}
    )
    assert len(rows) == 2
    assert total == 35


def test_page_payload_list(mod):
    rows, total = mod._page_payload([{"id": "a"}])
    assert len(rows) == 1
    assert total == 1


def test_naming_aligned_with_departments_script():
    users = SCRIPT.read_text(encoding="utf-8")
    depts = (ROOT / "scripts" / "init_departments_from_e10.py").read_text(
        encoding="utf-8"
    )
    assert "def _flatten(" in users
    assert "def _flatten(" in depts
    assert "CODE_PREFIX = \"e10_\"" in users
    assert "CODE_PREFIX = \"e10_\"" in depts
    assert "e10_<部门ID>" in users or "e10_<" in users
    assert "invalidate_user_acl_snapshots" in users
    assert "python scripts/init_users_from_e10.py" in users
    # 纯函数在 app 懒加载之前，单测 import 不连库
    assert users.index("def _flatten") < users.index(
        "from app.plugins.ecology10.pojo.user.params.UserVo import UserVo"
    )
