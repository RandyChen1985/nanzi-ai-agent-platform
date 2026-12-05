"""团队空间浮层与画布编辑的两个「看起来无害、实际会伤人」的交互缺陷。

1. `FileVersionDrawer` 的「预览」按钮用 `previewingId === version.version_id` 做
   `:disabled`，同时又用它切换文案成「收起」——按钮在点开的那一刻把自己锁死，
   用户永远收不起来，只能关掉整个抽屉。
2. `WorkspaceManage` 的全局快捷键守卫只列了老的几个对话框，团队空间新增的
   （授权抽屉 / 属性详情 / 历史版本 / 复制目标选择）没进去，于是 `Delete`、`F2`、
   `Ctrl+A` 会穿透浮层打到被盖住的列表上——用户在授权抽屉里按一下 Delete，
   删掉的是后台勾选的文件。
"""

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_version_preview_button_is_not_self_locked():
    """`:disabled` 不能跟着「当前正在预览」一起为真，否则点了就收不回去。"""
    source = _source("frontend/src/components/workspace/FileVersionDrawer.vue")

    assert ':disabled="previewingId === version.version_id"' not in source, (
        "预览按钮被自己的展开态锁死：应当只在内容加载中才禁用"
    )
    assert ':disabled="previewLoading && previewingId === version.version_id"' in source
    # 文案切换必须留着——「收起」是用户唯一的收起入口
    assert "'收起' : '预览'" in source


def test_collapsing_preview_resets_loading_flag():
    """加载中途收起时，finally 里的比对会失配，必须顺手把 loading 复位。"""
    source = _source("frontend/src/components/workspace/FileVersionDrawer.vue")
    block = source.split("async function togglePreview(", 1)[1].split("async function askRestore(", 1)[0]
    collapse = block.split("if (previewingId.value === version.version_id) {", 1)[1].split("}", 1)[0]
    assert "previewingId.value = ''" in collapse
    assert "previewLoading.value = false" in collapse


def test_global_shortcuts_yield_to_team_space_overlays():
    """团队空间的浮层必须纳入快捷键守卫，否则按键穿透到后台列表。"""
    source = _source("frontend/src/views/WorkspaceManage.vue")

    assert "const hasBlockingOverlay = computed(" in source
    guard = source.split("const hasBlockingOverlay = computed(", 1)[1].split("\n))", 1)[0]
    for flag in (
        "grantDrawerOpen",
        "versionDrawerOpen",
        "infoSpaceTarget",
        "teamCopyPicker",
        # InputModal 只拦 Escape/Enter，新建/改名空间时 Delete 照样会冒泡下来
        "createSpaceDialog",
        "renameSpaceTarget",
    ):
        assert flag in guard, f"快捷键守卫漏了新浮层 {flag}"

    # 两个分支（Escape 清空勾选 / Delete·F2·Ctrl+A）都必须走同一个守卫
    assert source.count("hasBlockingOverlay.value") >= 2
    assert "if (!hasBlockingOverlay.value) {" in source
    assert "if (hasBlockingOverlay.value) {\n    return\n  }" in source


def test_escape_closes_overlays_that_do_not_handle_it_themselves():
    """历史版本抽屉与属性详情自己没监听 Escape，必须由页面兜住。

    否则按下 Escape 既不关浮层、也不该去清底层勾选，用户会觉得「键盘失灵」。
    授权抽屉自带 Escape 监听（`TeamSpaceGrantDrawer`），这里不重复处理。
    """
    source = _source("frontend/src/views/WorkspaceManage.vue")
    escape_branch = source.split('if (event.key === "Escape") {', 1)[1].split('if (isTypingTarget', 1)[0]

    assert "if (versionDrawerOpen.value) {" in escape_branch
    assert "closeVersionDrawer()" in escape_branch
    assert "if (infoSpaceTarget.value) {" in escape_branch
    assert "closeSpaceInfo()" in escape_branch


def test_csv_source_edit_loads_real_text():
    """CSV「编辑」必须把取到的源码回填给编辑器。

    工作区 CSV 的 `data.content` 是 `blob:` URL，`syncEditorFromData` 会把它当成
    「没有源码」置空。`loadCSVData` 若不回填，用户点「编辑」看到的是空白框，
    敲一个字保存就把原文件覆盖成那一行（私有工作区没有 `.versions`，覆写不可恢复）。
    """
    source = _source("frontend/src/components/embed/ChatCanvas.vue")
    block = source.split("const loadCSVData = async () => {", 1)[1].split("const parseCSV", 1)[0]

    assert "editorContent.value = text" in block, "CSV 源码编辑必须回填 editorContent"
    assert "savedContent.value = text" in block, "回填后同时视为已保存，否则一打开就是脏的"
    # 回填必须在用户尚未改动时进行，避免冲掉正在输入的内容
    assert "if (!isDirty.value) {" in block


def test_csv_preview_table_refreshes_after_save():
    """保存后必须重新解析，否则切回「预览」看到的还是保存前的表格。"""
    source = _source("frontend/src/components/embed/ChatCanvas.vue")
    save_block = source.split("const saveWorkspaceFile = async () => {", 1)[1].split("const confirmOverwrite", 1)[0]

    assert "if (isCsvContent.value) parseCSV(editorContent.value)" in save_block
