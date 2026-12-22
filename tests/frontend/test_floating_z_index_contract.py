"""Teleport 下拉浮层动态 z-index 契约。

背景：脚本工具向导（`ScriptToolWizard.vue`）主弹窗为 `z-index: 12000`、绑定环境变量
弹窗为 `z-index: 12500`，而 `CredentialPicker` 等 4 个公共 `Teleport to="body"`
选择器原先写死 `zIndex: '10100'`，导致下拉菜单被弹窗与遮罩完全压住、无法选择。

本契约锁定：
1. 纯函数 `resolveFloatingZIndex` 经 Node 实跑验证全部层级与边界场景；
2. 4 个公共 `Teleport` 选择器全部接入 `resolveFloatingZIndex`，不再写死 `'10100'`；
3. `ScriptToolWizard` 绑定环境变量弹窗（`12500`）内的 `CredentialPicker` 动态层级
   严格高于弹窗本身且低于全局 Toast（`100000`）。
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
UTIL = ROOT / "frontend/src/utils/floatingZIndex.ts"
WIZARD = ROOT / "frontend/src/components/system/ScriptToolWizard.vue"
TOAST = ROOT / "frontend/src/components/ToastContainer.vue"

PICKERS = [
    ROOT / "frontend/src/components/secrets/CredentialPicker.vue",
    ROOT / "frontend/src/components/common/ModelSelect.vue",
    ROOT / "frontend/src/components/agent/ScopeGateSelect.vue",
    ROOT / "frontend/src/components/common/SearchableSelect.vue",
]


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_floating_z_index_behaviour_runs_in_node():
    output = _run_node("tests/frontend/floating_z_index.mjs")
    assert "floating_z_index: all assertions passed" in output


@pytest.mark.parametrize("picker_path", PICKERS, ids=[p.name for p in PICKERS])
def test_all_teleported_pickers_resolve_z_index_dynamically(picker_path: Path):
    source = picker_path.read_text(encoding="utf-8")

    assert 'Teleport to="body"' in source, f"{picker_path.name} 必须 Teleport 到 body"
    assert "from '../../utils/floatingZIndex'" in source, f"{picker_path.name} 必须引入相对路径工具（兼顾 SSR esbuild）"
    assert "zIndex: String(resolveFloatingZIndex(el))" in source, f"{picker_path.name} 必须按触发器祖先链动态计算 zIndex"
    assert "zIndex: '10100'" not in source, f"{picker_path.name} 不得再写死 10100"


def test_cap_stays_strictly_below_toast_container():
    util_src = UTIL.read_text(encoding="utf-8")
    toast_src = TOAST.read_text(encoding="utf-8")

    cap_match = re.search(r"MAX_FLOATING_Z_INDEX\s*=\s*(\d+)", util_src)
    toast_match = re.search(r"z-\[(\d+)\]", toast_src)
    assert cap_match and toast_match
    assert int(cap_match.group(1)) < int(toast_match.group(1)), "浮层封顶必须严格低于 ToastContainer"


def test_script_tool_wizard_env_dialog_uses_dynamic_credential_picker():
    wizard_src = WIZARD.read_text(encoding="utf-8")
    env_modal_start = wizard_src.index(":title=\"'绑定环境变量'\"")
    env_modal = wizard_src[env_modal_start : wizard_src.index("</Modal>", env_modal_start)]

    assert ":z-index=\"12500\"" in env_modal
    assert "<CredentialPicker" in env_modal
