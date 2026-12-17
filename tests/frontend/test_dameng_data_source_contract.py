"""数据源管理页：达梦 DM 选项置顶与「添加数据源」弹窗滚动条可见性契约。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).parents[2]
VIEW = ROOT / "frontend/src/views/DataSourceManagement.vue"
ICONS = ROOT / "frontend/src/components/common/dbBrandIcons.ts"
IMPORT_MODAL = ROOT / "frontend/src/components/metadata/DatabaseImportModal.vue"
EXPLORER_MODAL = ROOT / "frontend/src/components/metadata/DbTableProfileExplorerModal.vue"


def test_dameng_is_first_db_type_option():
    source = VIEW.read_text(encoding="utf-8")
    dameng_index = source.index("{ id: 'dameng', name: '达梦 DM', defaultPort: 5236 }")
    mysql_index = source.index("{ id: 'mysql', name: 'MySQL', defaultPort: 3306 }")
    assert dameng_index < mysql_index


def test_dameng_default_form_type_and_port():
    source = VIEW.read_text(encoding="utf-8")
    assert "port: 5236" in source
    # 新建表单的初始值与 resetForm 都以达梦为首选类型
    assert "type: 'dameng'," in source
    assert source.count("form.type = 'dameng'") >= 1


def test_dameng_icon_and_alias_support():
    source = VIEW.read_text(encoding="utf-8")
    icons = ICONS.read_text(encoding="utf-8")
    assert "dameng: 'bg-sky-50'" in source
    assert "if (type === 'dameng' || type === 'dm' || type === 'dm8')" in source
    assert "rawType === 'dm' || rawType === 'dm8' ? 'dameng' : rawType" in source
    assert "dameng: {" in icons
    assert "达梦 DM（示意）" in icons


def test_import_modal_exposes_dameng_option():
    source = IMPORT_MODAL.read_text(encoding="utf-8")
    assert "{ id: 'dameng', name: '达梦 DM', icon: ServerIcon, defaultPort: 5236, disabled: false }" in source
    assert source.index("id: 'dameng'") < source.index("id: 'mysql'")
    assert "if (type === 'dameng' || type === 'dm' || type === 'dm8')" in source


def test_add_datasource_modal_scrollbar_is_always_visible():
    source = VIEW.read_text(encoding="utf-8")
    # 弹窗主体与类型横条换用始终可见的滚动条样式，而不是默认透明的 custom-scrollbar
    assert 'max-h-[70vh] overflow-y-auto ds-form-scroll' in source
    assert '-mx-1 overflow-x-auto pb-1 ds-form-scroll' in source
    # 滑块给出明确颜色，悬停加深，并带浅色轨道
    assert ".ds-form-scroll::-webkit-scrollbar-thumb" in source
    assert "background-color: rgba(100, 116, 139, 0.6);" in source
    assert ".ds-form-scroll::-webkit-scrollbar-thumb:hover" in source
    assert ".ds-form-scroll::-webkit-scrollbar-track" in source
    assert "width: 10px;" in source


def test_dameng_table_preview_uses_double_quoted_identifier():
    for path in (IMPORT_MODAL, EXPLORER_MODAL):
        source = path.read_text(encoding="utf-8")
        assert "import { normalizeDbType } from '../common/dbBrandIcons'" in source
        start = source.index("const quoteTableName")
        body = source[start : source.index("\n}\n", start)]
        assert "normalizeDbType(" in body
        assert "dbType === 'dameng'" in body
        assert "return `\"${tableName.replace" in body
