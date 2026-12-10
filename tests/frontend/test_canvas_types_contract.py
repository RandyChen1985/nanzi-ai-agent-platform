from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_canvas_types_are_defined_in_single_source():
    source = _source("frontend/src/types/canvas.ts")

    assert "export type WorkspaceCanvasType" in source
    assert "'document'" in source
    assert "export interface CanvasDocumentMeta" in source
    assert "export interface CanvasPanelData" in source
    assert "sourcePath?: string" in source
    assert "documentMeta?: CanvasDocumentMeta" in source
    assert "downloadPath?: string" in source


def test_canvas_consumers_import_types_instead_of_redeclaring():
    consumers = {
        "ChatCanvas.vue": "frontend/src/components/embed/ChatCanvas.vue",
        "useWorkspaceCanvas.ts": "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        "workspaceFilePreview.ts": "frontend/src/utils/workspaceFilePreview.ts",
        "MessageRenderer.vue": "frontend/src/components/MessageRenderer.vue",
    }

    for label, path in consumers.items():
        source = _source(path)
        assert (
            "from '@/types/canvas'" in source or 'from "@/types/canvas"' in source
        ), label


def test_office_preview_set_is_the_single_source_for_document_viewer_formats():
    """`DOCUMENT_VIEWER_EXTENSIONS`（56 种）必须由 6 种 Office 派生，不得内联重复。"""
    formats = _source("frontend/src/utils/documentPreviewFormats.ts")

    assert "export const OFFICE_PREVIEW_EXTENSIONS = new Set([" in formats
    viewer_block = formats.split(
        "export const DOCUMENT_VIEWER_EXTENSIONS = new Set(["
    )[1].split("])")[0]
    assert "...OFFICE_PREVIEW_EXTENSIONS," in viewer_block


def test_canvas_document_dispatch_uses_office_only_preview_set():
    """画布语义 = 只有 Office 走 'document'，文本格式必须留在 'code'。

    回归背景：`DOCUMENT_VIEWER_EXTENSIONS` 扩到 56 种（RAG/知识库语义）后，
    画布分派复用了同一常量，把 .md/.ts/.vue 一并判成 'document'，于是画布
    丢失 markdown 渲染、编辑/预览切换、mermaid/ECharts 集成与代码编辑，
    徽章也从 Markdown 掉成 Office。画布必须用只含 Office 的常量。
    """
    preview = _source("frontend/src/utils/workspaceFilePreview.ts")
    dispatch = preview.split("export function resolveWorkspaceCanvasType(")[1].split("\n}")[0]

    assert "OFFICE_PREVIEW_EXTENSIONS.has(getWorkspaceFileExtension(name))" in dispatch
    assert "return 'document'" in dispatch
    # 不得再用 56 种（RAG/知识库语义）的集合做画布类型分派
    assert "DOCUMENT_VIEWER_EXTENSIONS" not in dispatch

    composable = _source("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    assert "DOCUMENT_VIEWER_EXTENSIONS" not in composable
    assert "OFFICE_PREVIEW_EXTENSIONS.has(getWorkspaceFileExtension(filename))" in composable
    # .ppt 仍必须落到共享下载分支（该分支不得改动）
    assert "shouldDownloadInsteadOfPreview(filename)" in composable


def test_chat_canvas_hides_duplicate_download_button_for_document_viewer():
    """Office/PDF 由 file-viewer 渲染，其工具栏自带下载，画布下载按钮须隐藏以免重复。

    判据用 `!isFileViewerRendered`（= isDocumentPreview 或「文本格式 + 预览标签页」），
    而不是内联的 `data?.type !== 'document' && data?.type !== 'pdf'`：
    后者会让 TS 对本按钮子节点收窄 `data.type`，使按钮内「下载文件/下载数据」
    那行的 pdf/document 比较变成不可达分支，新增 2 条 TS2367
    （vue-tsc 62 → 64 条且落在本文件）。内联 `data?.type` 比较仍然禁止。
    """
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    # isDocumentPreview 的定义保持 document || pdf
    assert "() => props.data?.type === 'document' || props.data?.type === 'pdf'" in canvas
    # 判据升级为 isFileViewerRendered：除 Office/PDF 外，文本格式在「预览」标签页下也由
    # file-viewer 渲染，同样要隐藏画布下载图标；切到「源代码」后图标恢复。
    assert "v-if=\"!isFileViewerRendered\"" in canvas
    assert "isDocumentPreview.value ||" in canvas
    assert "isFileViewerTextPreview.value && activeTab.value === 'preview'" in canvas
    # 该 v-if 必须恰好挂在 header 中 @click="downloadFile" 的按钮上（.ppt 仍走此按钮）
    download_button = canvas.split("v-if=\"!isFileViewerRendered\"")[1].split("</button>")[0]
    assert '@click="downloadFile"' in download_button
    # 「复制链接」保留：file-viewer 没有对应功能
    assert "isDocumentPreview ? '复制链接' : '复制代码'" in canvas


def test_chat_canvas_action_footer_is_removed_but_save_dialog_stays():
    """底部操作栏整块删除，纵向空间还给内容区；保存目录对话框必须保留。

    底栏（`<!-- Action Footer -->`）原占一整行，三个横向按钮已改为 header 图标按钮，
    因此底栏标记、其容器 class 与横向按钮样式都不得残留。
    """
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "<!-- Action Footer -->" not in canvas
    assert (
        "p-3 border-t border-gray-100 dark:border-gray-700 bg-white dark:bg-gray-800/80"
        not in canvas
    )
    # 横向整行按钮样式不得残留（三个操作已改为 header 图标按钮）
    assert "flex-1 py-2 text-xs font-bold" not in canvas
    # 防误删：保存目录对话框是独立组件，不随底栏一起删
    assert "<WorkspaceDirectorySaveDialog" in canvas


def test_chat_canvas_file_actions_live_in_the_more_menu():
    """保存/复制/下载/分享改为「⋯」菜单项。

    上一版它们是指针图标平铺在顶栏（p-1.5 + svg + title + aria-label），加分享后就是 7 个，
    窄屏挤成一片小点。现在统一进 ⋯ 菜单——**可发现性与无障碍要求不变**：
    每项仍要有文案、图标与 title，且点击锚点各只出现一次（防止菜单外又冒出一份）。
    """
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    menu = canvas.split('<div class="relative" data-canvas-more>')[1]
    menu = menu.split("</Transition>")[0]

    # 菜单项文案齐全
    for label in ("分享文件", "下载数据", "保存到目录"):
        assert label in menu, label
    assert "复制链接" in menu and "复制代码" in menu
    assert "saving ? '保存中…' : '保存到目录'" in menu
    assert (
        "copied ? '已复制' : (data?.type === 'image' || isDocumentPreview ? '复制链接' : '复制代码')"
        in menu
    )

    # 每项都有图标与无障碍属性
    for anchor in (
        '@click="openShare"',
        '@click="downloadFile"',
        '@click="requestSaveToDirectory"',
        '@click="copyContent"',
    ):
        assert canvas.count(anchor) == 1, anchor
        assert "<svg" in menu, "菜单项需要图标"
        assert "title=" in menu, "菜单项需要 title 说明"

    # 菜单整体要有 role 语义，键盘/读屏用户能识别成一组操作
    assert 'role="menu"' in menu
    assert menu.count('role="menuitem"') >= 4

    # file-viewer 渲染时隐藏下载项（其工具栏自带下载）：判据 = isFileViewerRendered
    download_item = menu.split('v-if="!isFileViewerRendered"')[1].split("</button>")[0]
    assert '@click="downloadFile"' in download_item


def test_chat_canvas_more_menu_precedes_pin_button():
    """「⋯」必须排在钉住之前（header 右侧、窗口控制组之首）。

    上一版断言的是「保存 < 复制 < 下载 < 钉住」的图标顺序；收敛成菜单后，等价意图是：
    这组文件操作整体位于钉住 / 全屏 / 关闭之前，而不是散落在窗口控制中间。
    """
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    more_at = canvas.index('<div class="relative" data-canvas-more>')
    pin_at = canvas.index('@click="pinned = !pinned"')
    fullscreen_at = canvas.index('@click="toggleFullscreen"')
    close_at = canvas.index('@click="handleClose"')

    assert more_at < pin_at < fullscreen_at < close_at

    # 窗口控制组内不再夹带文件操作
    window_controls = canvas[pin_at:close_at]
    for action in ('@click="copyContent"', '@click="downloadFile"', '@click="openShare"'):
        assert action not in window_controls, action
    # 钉住按钮本身保持原样
    assert ":title=\"pinned ? '取消钉住' : '钉住画布（固定在侧边不遮挡对话）'\"" in canvas


def test_every_canvas_dispatch_site_uses_office_preview_set_only():
    """画布 / 工作空间的**所有**分派点必须用 OFFICE_PREVIEW_EXTENSIONS。

    DOCUMENT_VIEWER_EXTENSIONS 有 56 种（含 50 种文本格式），那是 RAG 引用抽屉与
    知识库预览弹窗的语义。一旦被画布分派点使用，.md/.ts/.txt 会被判成 'document'：
    徽章显示 OFFICE，且丢掉代码视图与可运行脚本能力。

    这条断言刻意覆盖**全部三个入口**——此前只断言了其中两个，导致工作空间那条
    （workspaceFilePreview 的打开路径）漏网，同一回归连续出现两次。
    """
    dispatch_sites = {
        "canvas 类型分派 + 工作空间打开路径": "frontend/src/utils/workspaceFilePreview.ts",
        "canvas://file 分支": "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        "画布面板": "frontend/src/components/embed/ChatCanvas.vue",
    }

    for label, path in dispatch_sites.items():
        source = _source(path)
        # 允许出现在注释里（解释为什么不能用），但不允许作为判定使用
        assert "DOCUMENT_VIEWER_EXTENSIONS.has(" not in source, label
        assert "DOCUMENT_VIEWER_EXTENSIONS.size" not in source, label

    # 三个入口都必须真的用 Office 集合：workspaceFilePreview 有两处（类型分派 + 打开路径）
    preview = _source("frontend/src/utils/workspaceFilePreview.ts")
    assert preview.count("OFFICE_PREVIEW_EXTENSIONS.has(") >= 2, "类型分派与工作空间打开路径"
    composable = _source("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    assert "OFFICE_PREVIEW_EXTENSIONS.has(" in composable


def test_workspace_text_files_fall_through_to_text_branch():
    """文本格式必须落到取 resText 的分支，而不是在 Office 判定处被拦走。"""
    preview = _source("frontend/src/utils/workspaceFilePreview.ts")

    office_at = preview.index("if (OFFICE_PREVIEW_EXTENSIONS.has(ext))")
    text_at = preview.index("const decoded = await axios")
    assert office_at < text_at
    # C11：文本分支必须显式关掉 axios 默认的 JSON.parse，否则 `.json` 或纯数字/布尔内容的
    # 文件会被解析成对象/数字，画布 `.trim()`/`.split()` 直接抛 TypeError（编辑态还会清空原文件）
    assert "transformResponse: [(data) => data]" in preview
    # 必须取原始字节自行探测编码：`responseType: 'text'` 会按 UTF-8 硬解，GBK 的中文变成
    # 不可逆的 U+FFFD，保存时会把原文写坏（见 text_encoding.mjs 与工作区编码契约）
    assert "responseType: 'arraybuffer'" in preview
    assert "decodeAxiosTextData(res.data)" in preview
    # 只在**代码行**里查旧写法：解释「为什么不能用 text」的注释本身必然包含这个子串，
    # 不去掉注释会让这条断言永远通过（等于没测）
    code_lines = "\n".join(
        line for line in preview.splitlines()
        if not line.lstrip().startswith(("//", "*", "/*"))
    )
    assert "responseType: 'text'" not in code_lines
    # 该分支具备代码视图与可运行脚本能力（正是文本格式需要的）
    assert "resolveWorkspaceScriptLanguage(name)" in preview
    assert "runnable: !!scriptLanguage" in preview


def test_csv_canvas_offers_source_editing_when_file_is_saved():
    """CSV 在画布里默认是表格预览，但已落盘且有写权限时必须能改。

    用户问「canvas 面板打开的文档无法编辑吗」时核出来的缺口：CSV 走独立表格分支，
    既不显示「效果预览 / 源代码」切换条，也没有任何编辑入口——只能看和下载。
    这里锁住补上的三件事：
    1. `isCsvContent` / `isCsvEditable` / `showViewSwitcher` 的判定；
    2. CSV 打开时停在预览态（不是一进来就编辑），且分支内按 `activeTab` 分流；
    3. 编辑态复用代码分支的行号 + textarea，保存仍走 `saveWorkspaceFile`。
    """
    src = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "const isCsvContent = computed(() => props.data?.type === 'csv');" in src
    csv_editable = src.split("const isCsvEditable = computed(", 1)[1].split(");", 1)[0]
    assert "canSaveWorkspaceFile.value" in csv_editable, (
        "AI 生成、尚未落盘的内容不能给编辑入口：改了也存不下去"
    )
    assert "isCsvContent.value" in csv_editable

    switcher = src.split("const showViewSwitcher = computed(", 1)[1].split(");", 1)[0]
    assert "isCsvEditable.value" in switcher, "CSV 可编辑时也要出现切换条"
    assert 'v-if="showViewSwitcher"' in src

    # 初始停在预览：CSV 用户多半先看表格
    watch_block = src.split("watch(() => props.data, () => {", 1)[1].split("}, { immediate: true });", 1)[0]
    assert "isCsvContent.value" in watch_block
    assert "activeTab.value = 'preview';" in watch_block

    # CSV 分支按 activeTab 分流，编辑态复用 textarea
    csv_branch = src.split("""<template v-else-if="data?.type === 'csv'">""", 1)[1].split(
        "<!-- Image Viewer (with Drag & Zoom) -->", 1
    )[0]
    assert "<template v-if=\"activeTab === 'preview'\">" in csv_branch
    assert 'v-model="editorContent"' in csv_branch
    assert 'spellcheck="false"' in csv_branch


def test_canvas_shows_explicit_edit_button_in_preview_mode():
    """「源代码」页签不够直白：预览态右侧要给一个「编辑」按钮。

    刻意不改页签文案：对 .txt/.json 来说那是「看源码」，对 .md/.csv 才是「改内容」，
    统一改叫「编辑」会误导看源码的人。按钮只负责把人送到编辑态，保存按钮仍只在
    编辑态出现（避免「看起来能存其实没改动」）。
    """
    src = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert 'data-testid="canvas-edit-button"' in src
    button = src.split('data-testid="canvas-edit-button"', 1)[1].split("</button>", 1)[0]
    # 按钮自身在 v-if 之前声明，这里回看它所在的那段判断
    head = src[max(0, src.index('data-testid="canvas-edit-button"') - 600): src.index('data-testid="canvas-edit-button"')]
    assert "activeTab === 'preview'" in head
    assert "canSaveWorkspaceFile" in head, "没有可写文件时不该出现编辑入口"
    assert "@click=\"activeTab = 'code'\"" in head + button
    assert "编辑" in button
