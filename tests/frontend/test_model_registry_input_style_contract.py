from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_model_registry_modal_marks_editable_controls_with_visible_form_style():
    source = (ROOT / "frontend/src/components/system/ModelRegistry.vue").read_text(encoding="utf-8")

    # 方案 A：全表单控件统一使用 34px / 13px / 1px 细边白底精密规范（含高级设置数字/下拉）
    assert 'class="provider-select-trigger model-form-control"' in source
    assert 'class="model-form-control model-form-control-mono font-mono"' in source
    assert 'class="model-form-control model-form-control-mono model-form-control-has-suffix font-mono"' in source
    assert 'class="model-form-control"' in source
    assert 'class="model-form-control default-reasoning-effort-select"' in source
    assert 'class="model-id-combo"' in source
    assert 'class="model-id-combo-input font-mono"' in source
    assert 'class="model-type-seg"' in source
    assert 'class="model-seg-inline"' in source
    for field in ("api_base_url", "api_key", "model_id", "type", "name"):
        assert f'v-model="modelForm.{field}"' in source
    assert "model-form-control-invalid" in source
    assert '.model-form-control {' in source
    assert 'height: 34px;' in source
    assert 'border: 1px solid #d5dce5;' in source
    assert 'font-size: 0.8125rem;' in source
    assert 'background: white;' in source
    assert '.model-form-control:focus {' in source
    assert 'box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.14);' in source
    # Scoped 修饰类与焦点可访问性回归守卫（避免 Tailwind 单类被 scoped 属性选择器覆盖）
    assert '.model-form-control-has-suffix {' in source
    assert 'padding-right: 2.125rem;' in source
    assert '.model-field-hint-warn {' in source
    assert '.model-field-hint-error {' in source
    assert 'model-field-hint model-field-hint-warn' in source
    assert 'model-field-hint model-field-hint-error' in source
    assert '.model-type-pill:focus-within {' in source
    assert 'input:focus-visible + .model-form-switch {' in source
    # 冲突红框必须定义在 .model-id-combo 之后，防止同权重层叠顺序把红框盖成灰/蓝框
    assert source.index('.model-id-combo:focus-within {') < source.index('.model-form-control-invalid,')
    assert '.model-form-control-attention:hover {' in source
    assert 'model-drawer-cred-picker-attention' in source
    # 含 sr-only input 的 label 必须 position: relative，防止聚焦引发抽屉滚动跳回顶部
    assert 'name="model-registry-type"' in source
    assert 'label for="is_active" class="relative ' in source
    assert 'if (showModelPicker.value || showProviderMenu.value)' in source
