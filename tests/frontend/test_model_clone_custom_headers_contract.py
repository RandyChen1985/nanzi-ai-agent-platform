"""克隆模型不得把原模型自定义请求头的手填固定值带到新模型；上下文表达式/凭据引用保留。"""

from pathlib import Path

pytestmark = __import__("pytest").mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"


def test_clone_clears_fixed_custom_header_values_after_opening_copy():
    source = REGISTRY.read_text(encoding="utf-8")
    start = source.index("const cloneModel = (model: AIModel) => {")
    end = source.index("const saveModel =", start)
    block = source[start:end]

    assert "customHeaderRows.value = customHeaderRows.value.map" in block
    assert "customHeaderSource(row) !== 'manual'" in block
    assert "row.credential_id" not in block, "只判断 credential_id 会把 {user.*} 上下文行也清空"
    assert "value: ''" in block
    assert "stashValue: ''" in block
    assert "固定值" in block or "固定请求头" in block
    assert "customHeaderSource," in source
