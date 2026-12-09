"""扩展字段映射的交互状态机（node 直跑）。

为什么单独做行为测试：这块的 bug 是「输入即 emit → 父组件回填 → watch 重建」
互相打架，读源码的字符串契约完全抓不到 —— 曾经出现过「点 + 添加映射，
在 JSON 键名里敲一个字母，整行消失」这种必现交互缺陷，而当时 4 条文本契约全绿。

`extra_mapping_flow.mjs` 复刻 emitExtra / loadExtraRows / watch 三条路径，
把用户的实际操作序列跑一遍。
"""

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).resolve().parent / "extra_mapping_flow.mjs"
COMPONENT = ROOT / "frontend/src/components/system/LdapFieldMapping.vue"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行交互状态机测试")
def test_extra_mapping_flow_behaviour():
    result = subprocess.run(
        ["node", str(RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "7/7 passed" in result.stdout


def test_component_guards_against_self_emitted_rebuild():
    """组件本身必须有「自触发重建」的护栏，否则修好行为也守不住。"""
    src = COMPONENT.read_text(encoding="utf-8")
    assert "lastEmitted" in src
    assert "if (next === lastEmitted) return" in src


def test_extra_rows_use_stable_uid_as_key():
    """v-for 用 index 作 key 时，删中间行会让 input 被原地 patch、光标跳末尾。"""
    src = COMPONENT.read_text(encoding="utf-8")
    assert ":key=\"row.uid\"" in src
    assert 'uid: number' in src


def test_duplicate_json_keys_are_flagged():
    """两行同 key 时后者覆盖前者，界面上却两行都在 —— 必须提示。"""
    src = COMPONENT.read_text(encoding="utf-8")
    assert "duplicateKeys" in src
    assert "重复，只有最后一行会生效" in src
