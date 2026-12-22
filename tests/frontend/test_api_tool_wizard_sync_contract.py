"""API 工具表单 ↔ 向导同步与解析覆盖确认的回归契约。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WIZARD = ROOT / "frontend/src/components/system/ToolWizard.vue"
REGISTRY = ROOT / "frontend/src/components/system/ToolRegistry.vue"
PROBE = ROOT / "tests/frontend/tool_wizard_sync_probe.mjs"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _body(source: str, marker: str) -> str:
    start = source.index(marker)
    brace = source.index("{", start)
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[brace : index + 1]
    raise AssertionError(f"未找到平衡块：{marker}")


def test_wizard_hydrates_from_shared_form_when_entered():
    """编辑已有工具切到向导时，必须从已填的 toolForm 回填，而不是只认粘贴框。"""
    wizard = _source(WIZARD)
    registry = _source(REGISTRY)
    assert "hydrateWizardFromForm" in wizard
    assert "watch(() => props.active" in wizard
    assert "hydratedOnce" in wizard and "lastSyncedRequest" in wizard
    assert ':active="editorMode === \'wizard\'"' in registry
    assert "hydratedPasteText" in wizard


def test_wizard_asks_before_first_parse_overwrites_existing_config():
    """第一次解析也不能静默覆盖已有 Header 和普通参数；确认要在写回 toolForm 之前。"""
    wizard = _source(WIZARD)
    assert "useConfirm" in wizard
    parse_body = _body(wizard, "const parsePasted")
    assert "parseOverwriteWarning" in parse_body
    assert "await confirm" in parse_body
    assert parse_body.index("await confirm") < parse_body.index("applyParsed(result)")
    assert "覆盖当前配置" in parse_body or "覆盖当前配置" in wizard


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行回填探针")
def test_wizard_sync_behaviour_via_node():
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(PROBE)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "工具向导回填与覆盖提示探针通过" in proc.stdout
