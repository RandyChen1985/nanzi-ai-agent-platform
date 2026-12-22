"""API 工具列表「待补凭据」必须结合真实绑定判断，不能只看占位符。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "frontend/src/components/system/ToolRegistry.vue"
PROBE = ROOT / "tests/frontend/tool_credential_badge_probe.mjs"


def test_registry_loads_bindings_before_showing_pending_badge():
    source = REGISTRY.read_text(encoding="utf-8")
    assert "/api/portal/secrets/bindings" not in source
    assert "boundHeaderNames" not in source
    assert "pendingCredentialHeaders(tool.headers, tool.bound_header_names || [])" in source
    assert "bound_header_names" in (REGISTRY.parents[3] / "src/api/tool.ts").read_text(encoding="utf-8")


def test_registry_refreshes_binding_state_when_modal_closes_without_save():
    """钥匙按钮绑定是即时落库的；取消/关闭弹窗也要重拉，否则列表仍显示旧徽标。"""
    source = REGISTRY.read_text(encoding="utf-8")
    assert "watch(showModal" in source
    assert "if (!open) void fetchTools()" in source
    # 并发刷新时旧响应不能覆盖新状态
    assert "fetchToolsSeq" in source


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行徽标探针")
def test_badge_behaviour_via_node():
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(PROBE)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "API 工具凭据徽标探针通过" in proc.stdout
