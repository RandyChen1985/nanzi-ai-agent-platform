"""Mermaid 渲染器 XSS 硬化：strict 安全级别 + 错误分支禁用未转义 innerHTML。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source() -> str:
    return (ROOT / "frontend/src/components/MermaidRenderer.vue").read_text(encoding="utf-8")


def test_mermaid_uses_strict_or_sandbox_security_level():
    source = _source()
    assert "securityLevel: 'loose'" not in source
    assert ("securityLevel: 'strict'" in source) or ("securityLevel: 'sandbox'" in source)


def test_mermaid_error_branch_does_not_interpolate_into_innerhtml():
    """catch 分支不得把 error / content 拼进 innerHTML 模板字符串。"""
    source = _source()
    catch_idx = source.find("catch (error)")
    assert catch_idx != -1
    catch_block = source[catch_idx : catch_idx + 900]
    assert "innerHTML = `" not in catch_block
    assert '${error' not in catch_block
    assert "${props.content" not in catch_block


def test_mermaid_error_branch_uses_safe_dom_assignment():
    source = _source()
    script_end = source.find("</script>")
    script = source[:script_end] if script_end != -1 else source
    assert "renderMermaidError" in script
    assert "textContent" in script or "createTextNode" in script or "escapeHtml" in script
    catch_idx = script.find("catch (error)")
    assert catch_idx != -1
    catch_block = script[catch_idx : catch_idx + 400]
    assert "renderMermaidError" in catch_block