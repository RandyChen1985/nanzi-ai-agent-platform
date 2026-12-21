"""元数据管理 UI 重构（方案 A）深度 Review 回归前端契约测试。

锁住本轮重构与多轮 Code Review 中修复的关键结构、层级、竞态、权限与交互不变量：
1. 顶层列表页：
   - 层级相对关系：工具栏(30) < 引擎 Tooltip 容器(32) < 卡片更多菜单(33) < Dashboard 顶栏(35)；
   - 同步日志抽屉 Teleport 到 body 且相对层级：顶栏(35) < 日志抽屉 < 漂移抽屉(60) < 业务弹窗(100)；
   - 「治理 ▾」恢复原权限门禁、卡片保留低干扰「已同步」确认态且禁用态不显示 RAG 徽标、菜单互斥、空白新建物理名校验；
2. 明细页：
   - AI 语义推荐带 requestSeq + AbortController + 目标表名/字段名校验，且允许清空 description/synonyms；
   - 所有 RAG 同步触发点（待同步横幅、页眉双态、概览、handleSyncNow）均阻止禁用/同步中数据集触发同步；
   - 权限口径与后端一致（hasEditPermission 统一控启停/表编辑/删除/AI 推荐）；多路 fetch 均带请求序号防旧响应覆盖；
   - 手写弹窗（AI 字段/编辑/创建/YAML/简介/AI 增强/批量删除/删除确认）支持 Esc 按最上层关闭且保存中保持禁止关闭；
   - 移动端默认折叠目录树，选择节点后自动收起；树内选中项自动滚动到可视区、分区头/表行支持键盘与 aria；
   - Header Card 展开态采用上下两层布局（不与右侧 7 控件硬挤）；
   - 移动端（<lg / <sm）窄屏排版：头部标题与状态操作上下分层、面包屑标题截断、树不粘滞占屏、概览卡片与维度条适配；
   - ⌘K 与「搜一搜」统一走 openCommandPalette（模态遮罩拦截、非模态日志抽屉先 closeSyncLog）；new 表过滤框在有过滤词时不消失；
   - MetadataOutlineTree 与 MetadataCommandPalette 的父子 props/emits 完整绑定；
3. Modal 浮层栈 & 漂移抽屉：
   - Modal 维护模块级浮层栈，仅最顶层消费 Esc（带 IME/defaultPrevented 守卫）；
   - DriftDrawer 启用 drawer，两个嵌套子弹窗显式 :z-index="80" + close-on-esc，关闭抽屉清理子弹窗状态，
     批量菜单在 document 冒泡阶段消费 Esc 并 preventDefault 避免误关底层抽屉；
4. 左树大纲 & 命令面板：
   - 异步首表展开、搜索态切换、syncExpandedForTable 清空过滤确保展开、只读态保留列计数且隐藏权限计数；
   - 命令面板统一单处 Esc + ↑/↓/Enter 键盘导航 + IME 守卫 + 关闭清 query + 焦点陷阱/焦点恢复/背景滚动锁 + 搜索预索引。
"""

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
DATASETS_VUE = ROOT / "frontend/src/views/MetadataDatasets.vue"
TABLES_VUE = ROOT / "frontend/src/views/MetadataTables.vue"
DRIFT_DRAWER_VUE = ROOT / "frontend/src/components/metadata/MetadataDriftAlertsDrawer.vue"
OUTLINE_TREE_VUE = ROOT / "frontend/src/components/metadata/MetadataOutlineTree.vue"
CMD_PALETTE_VUE = ROOT / "frontend/src/components/metadata/MetadataCommandPalette.vue"
MODAL_VUE = ROOT / "frontend/src/components/Modal.vue"
CONFIRM_MODAL_VUE = ROOT / "frontend/src/components/ConfirmModal.vue"
METADATA_API_TS = ROOT / "frontend/src/api/metadata.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _extract_z_value(snippet: str) -> int:
    m = re.search(r"\bz-(?:\[(\d+)\]|(\d+))(?!\w)", snippet)
    assert m is not None, f"未能提取 z-index: {snippet!r}"
    return int(m.group(1) or m.group(2))


def test_datasets_layering_permissions_and_sync_drawer_contract() -> None:
    text = _read(DATASETS_VUE)

    # 1. 层级相对关系：工具栏(30) < 引擎圆点容器 < 卡片更多菜单 < Dashboard 顶栏(35)
    toolbar_m = re.search(r'<div class="relative (z-(?:\[\d+\]|\d+)) flex w-full flex-col gap-2\.5', text)
    assert toolbar_m is not None
    toolbar_z = _extract_z_value(toolbar_m.group(1))

    engine_m = re.search(r'<div\s+class="group relative (z-(?:\[\d+\]|\d+)) flex shrink-0 items-center gap-1\.5"', text)
    assert engine_m is not None
    engine_z = _extract_z_value(engine_m.group(1))

    card_menu_m = re.search(r'v-if="openCardMenuId === ds\.id"\s+class="[^"]*bottom-full (z-(?:\[\d+\]|\d+))', text)
    assert card_menu_m is not None
    card_menu_z = _extract_z_value(card_menu_m.group(1))

    assert toolbar_z < engine_z < card_menu_z < 35

    # 2. 同步日志抽屉 Teleport 到 body 且层级严格低于漂移抽屉(60)与业务弹窗(100)，高于顶栏(35)
    drawer_m = re.search(
        r'<Teleport to="body">\s*<Transition name="sync-log-drawer">\s*<aside\s+v-if="syncLogOpen"\s+class="([^"]+)"',
        text,
        re.S,
    )
    assert drawer_m is not None
    drawer_cls = drawer_m.group(1)
    assert "m-0" in drawer_cls
    drawer_z = _extract_z_value(drawer_cls)
    assert 35 < drawer_z < 60 < 100

    # 3. 治理下拉保留原权限门禁，只读用户不可看到/触发全局巡检
    gov_m = re.search(
        r'<div\s+v-if="isAdmin \|\| hasPermission\(\'element:metadata:edit\'\) \|\| hasPermission\(\'element:metadata:import\'\)"[^>]*>\s*<button[^>]*>.*?<span>治理</span>',
        text,
        re.S,
    )
    assert gov_m is not None

    # 4. 字段规则徽标受 canSeePermissionSummary 守卫；卡片保留已同步确认态
    assert 'v-if="canSeePermissionSummary && permissionItem(ds)?.column_rules"' in text
    grid_start = text.index("v-else-if=\"viewMode === 'grid'\"")
    list_start = text.index("<!-- List View", grid_start)
    grid_section = text[grid_start:list_start]
    assert "ds.rag_sync_status !== 0" in grid_section
    assert "ds.rag_sync_status !== 0 && ds.status === 1" in grid_section
    assert "ds.rag_sync_status === 2 ? '已同步'" in grid_section
    list_section = text[list_start:]
    assert "ds.rag_sync_status !== 0 && ds.status === 1" in list_section

    # 5. 空白新建校验物理名且捕获错误提示；菜单互斥；列表「…」向上展开走 bottom 锚定贴近按钮
    assert "请填写数据集物理名称" in text
    assert "创建数据集失败" in text
    assert "bottom: window.innerHeight - rect.top + 6" in text
    card_toggle = text[text.index("const toggleCardMenu") : text.index("const closeCardMenus")]
    assert "showGovernanceMenu.value = false" in card_toggle
    assert "showCreateMenu.value = false" in card_toggle
    # 启停开关权限对齐后端 edit；列表行菜单同步按钮也拦同步中；confirmSync 每次重置 taskId 防 syncingId 残留
    assert text.count("isAdmin || hasPermission('element:metadata:edit') ? 'cursor-pointer' : 'cursor-default opacity-80'") >= 2
    assert "hasPermission('element:metadata:sync') ? 'cursor-pointer'" not in text
    assert "rowMenuDataset.rag_sync_status === 1" in text
    assert "ds.rag_sync_status === 1) return" in text
    assert "syncLogTaskId.value = null" in text
    assert "if (!isAdmin.value && !hasPermission('element:metadata:edit')) return" in text


def test_tables_expanded_header_and_sync_drawer_layering() -> None:
    text = _read(TABLES_VUE)
    # 头部卡片：折叠/展开共用主标识行，5 项操作统一收进「…」更多菜单，外层不加 overflow-hidden 防菜单被裁切
    header_start = text.index("<!-- Header Card")
    workspace_start = text.index("<MetadataOutlineTree", header_start)
    header = re.sub(r"<!--.*?-->", "", text[header_start:workspace_start], flags=re.S)
    assert "overflow-hidden" not in header
    assert "showHeaderActionMenu" in header
    assert 'aria-label="更多数据集操作"' in header
    assert 'v-if="!isHeaderCollapsed"' in header
    assert "lg:flex-row" not in header

    # 明细页同步日志抽屉 Teleport 到 body 且层级低于漂移抽屉(60)和业务弹窗(100)
    drawer_m = re.search(
        r'<Teleport to="body">\s*<Transition name="sync-log-drawer">\s*<aside\s+v-if="syncLogOpen"\s+class="([^"]+)"',
        text,
        re.S,
    )
    assert drawer_m is not None
    assert "m-0" in drawer_m.group(1)
    assert 35 < _extract_z_value(drawer_m.group(1)) < 60 < 100


def test_tables_mobile_layout_contract() -> None:
    """移动端详情页排版：窄屏下头部标题不再被控件压成单字符，面包屑/概览/目录树适配小屏。"""
    text = _read(TABLES_VUE)
    tree_text = _read(OUTLINE_TREE_VUE)

    # 1. 头部卡片（<lg）：标题独占一行、状态操作另起一行，标题与物理名均可截断
    assert "flex w-full min-w-0 items-center gap-3 lg:w-auto lg:flex-1" in text
    assert "flex w-full shrink-0 flex-wrap items-center gap-2 lg:w-auto" in text
    assert "min-w-0 flex-1 lg:flex lg:flex-wrap lg:items-center lg:gap-2" in text
    assert "max-w-full lg:max-w-[320px] xl:max-w-[520px]" in text
    assert "min-w-0 max-w-full truncate px-2 py-0.5 bg-gray-100" in text
    assert '<div class="relative ml-auto lg:ml-0" @click.stop>' in text

    # 2. 面包屑：标题可截断，顶部窄屏隐藏首页文字/⌘K 并缩短目录树按钮文案，右侧按钮不挤掉标题
    assert '<ol class="flex min-w-0 flex-1 items-center gap-2">' in text
    assert '<span class="truncate text-gray-900 font-bold">' in text
    assert '<span class="max-sm:hidden">元数据管理</span>' in text
    assert 'sm:inline">⌘K</kbd>' in text
    assert "<span class=\"max-sm:hidden\">{{ isTreeCollapsed ? '展开目录树' : '收起目录树' }}</span>" in text
    assert "<span class=\"sm:hidden\">{{ isTreeCollapsed ? '展开目录' : '收起目录' }}</span>" in text

    # 3. 概览视图：移动端描述限两行、操作按钮等宽、更紧凑的 KPI/维度条
    assert "max-sm:line-clamp-2" in text
    assert "flex w-full flex-wrap items-center gap-2 sm:w-auto" in text
    assert "max-sm:flex-1 sm:py-1.5" in text
    assert "w-24 shrink-0 text-gray-600 truncate sm:w-36" in text
    assert "w-10 shrink-0 text-right font-bold text-gray-800 tabular-nums whitespace-nowrap sm:w-12" in text

    # 4. 目录树：移动端取消 sticky、限制 60vh 高度，分区/表行触控区域放大
    assert "max-h-[60vh] lg:sticky lg:top-4 lg:max-h-[calc(100vh-140px)]" in tree_text
    assert "gap-1.5 px-1.5 py-1.5 text-[11px] font-bold uppercase tracking-wider text-gray-400 lg:py-1" in tree_text
    assert "w-5 h-5 flex items-center justify-center rounded hover:bg-gray-200/70 text-gray-400 shrink-0 lg:w-4 lg:h-4" in tree_text
    assert "group relative flex items-center gap-1 px-1.5 py-1.5 rounded-lg transition-colors lg:py-1" in tree_text


def test_tables_ai_semantic_race_and_clear_contract() -> None:
    text = _read(TABLES_VUE)
    api_text = _read(METADATA_API_TS)

    # API 支持 AbortSignal
    assert "config?: { signal?: AbortSignal }" in api_text

    # AI 字段语义推荐竞态守卫（seq + AbortController + 保存前校验目标一致）
    assert "let columnAiRequestSeq = 0" in text
    assert "let columnAiAbortController: AbortController | null = null" in text
    assert "const reqSeq = ++columnAiRequestSeq" in text
    assert "{ signal: controller.signal }" in text
    assert "if (reqSeq !== columnAiRequestSeq) return" in text
    assert "currentColName !== columnAiTargetColName.value" in text
    assert "currentTableName !== columnAiTargetTableName.value" in text
    # 允许清空已有 description 与 synonyms
    assert "target.description = nextDesc" in text
    assert "target.synonyms = nextSynonyms" in text
    assert "columnAiTargetCol.value.description = nextDesc" in text
    assert "columnAiTargetCol.value.synonyms = nextSynonyms" in text
    # 详情直改调用 saveTable 持久化并带保存序号校验 + 保存中禁止关闭弹窗
    assert "const columnAiDirectSave = ref(false)" in text
    assert "const saveSeq = columnAiRequestSeq" in text
    assert "if (saveSeq === columnAiRequestSeq)" in text
    assert "await metadataApi.saveTable(dsId, tableClone)" in text
    assert "closeColumnAiModal()" in text
    assert '@click.self="!columnAiSaving && closeColumnAiModal()"' in text
    assert "v-else-if=\"columnAiError\"" in text


def test_tables_sync_disabled_permissions_and_overlay_guards() -> None:
    text = _read(TABLES_VUE)

    # 1. 所有同步触发点均阻止禁用/同步中数据集：横幅 + 页眉「…」菜单 + 概览 + handleSyncNow 兜底
    banner_start = text.index("dataset?.rag_sync_status === 3")
    banner_end = text.index("</div>", text.index("</button>", banner_start))
    banner = text[banner_start:banner_end]
    assert "dataset?.status !== 1" in banner
    assert "dataset?.status === 1 && handleSyncNow()" in banner
    assert "const isRagSyncing = (ds?: Dataset | null) => ds?.rag_sync_status === 1" in text
    assert ":disabled=\"syncingId === dataset?.id || !hasPermission('element:metadata:sync') || dataset?.status !== 1 || isRagSyncing(dataset)\"" in text
    assert text.count('syncingId === dataset?.id || dataset?.status !== 1 || isRagSyncing(dataset)') >= 1
    assert text.count('syncingId === dataset.id || dataset.status !== 1 || isRagSyncing(dataset)') >= 3
    sync_fn_start = text.index("const handleSyncNow = async () =>")
    sync_fn = text[sync_fn_start : sync_fn_start + 420]
    assert "if (dataset.value.status !== 1)" in sync_fn
    assert "if (dataset.value.rag_sync_status === 1)" in sync_fn

    # 2. 概览页精确区分 rag_sync_status === 2 与 0
    assert "dataset.rag_sync_status === 2" in text
    assert "尚未同步到 RAGFlow 知识库" in text

    # 3. 权限口径与后端一致：启停/表编辑/删除统一走 hasEditPermission，不再按 edit_table/delete_table 展示导致 403
    toggle_fn_start = text.index("const toggleDatasetStatus = async () =>")
    toggle_fn = text[toggle_fn_start : toggle_fn_start + 260]
    assert "if (!hasEditPermission.value) return" in toggle_fn
    assert "const canEditTable = computed(() => hasEditPermission.value)" in text
    assert "const canDeleteTable = computed(() => hasEditPermission.value)" in text
    assert "hasPermission('element:metadata:edit_table')" not in text
    assert "hasPermission('element:metadata:delete_table')" not in text

    # 3.1 多路 fetch 请求序号：慢响应不能覆盖较新的数据
    assert "let datasetInfoSeq = 0" in text
    assert "let datasetMetricsSeq = 0" in text
    assert "let datasetPermissionsSeq = 0" in text
    assert "let datasetDriftSeq = 0" in text
    assert "if (seq !== datasetInfoSeq || id !== datasetId.value) return" in text
    assert "if (seq !== datasetMetricsSeq || id !== datasetId.value) return" in text
    assert "if (seq !== datasetPermissionsSeq || id !== datasetId.value) return" in text
    assert "if (seq !== datasetDriftSeq || id !== datasetId.value) return" in text

    # 3.2 移动端默认折叠树（<1024px），选择节点后自动收起；顶部折叠按钮移动端可见
    assert "const isTreeCollapsed = ref(typeof window !== 'undefined' && window.innerWidth < 1024)" in text
    assert "hidden lg:inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1" not in text

    # 4. ⌘K 与「搜一搜」统一走 openCommandPalette（有模态遮罩时拦截，非模态日志抽屉先 closeSyncLog()）
    overlay_start = text.index("const hasBlockingOverlay = () =>")
    open_start = text.index("const openCommandPalette", overlay_start)
    keydown_start = text.index("const handleGlobalKeydown", open_start)
    has_blocking_block = text[overlay_start:open_start]
    open_block = text[open_start:keydown_start]
    # 日志抽屉为非模态：不得回到 blocking 列表，否则 openCommandPalette 内的 closeSyncLog 会变死代码
    assert "syncLogOpen" not in has_blocking_block
    assert "if (hasBlockingOverlay()) return" in open_block
    assert "if (syncLogOpen.value) closeSyncLog()" in open_block
    assert open_block.index("if (hasBlockingOverlay()) return") < open_block.index("if (syncLogOpen.value) closeSyncLog()")
    keydown_end = text.index("// 权限管理下的子视图", keydown_start)
    keydown_block = text[keydown_start:keydown_end]
    assert "e.isComposing || e.keyCode === 229 || e.repeat" in keydown_block
    assert "showHeaderActionMenu.value = false" in keydown_block
    assert "openCommandPalette()" in keydown_block
    # 4.1 Esc 按最上层关闭手写弹窗，保存/确认中的弹窗保持禁止关闭
    for needle in (
        "if (showColumnAiModal.value)",
        "if (!columnAiSaving.value) closeColumnAiModal()",
        "showYamlModal.value = false",
        "showFullDescription.value = false",
        "if (showAiEnhanceModal.value)",
        "if (!savingAiEnhance.value) showAiEnhanceModal.value = false",
        "if (!batchDeletingTables.value) showBatchDeleteTableModal.value = false",
        "if (!deletingTable.value) deleteTableId.value = null",
        "if (!tableSaving.value) showEditModal.value = false",
        "if (!tableSaving.value) showCreateTableModal.value = false",
    ):
        assert needle in keydown_block

    # 4.2 同步状态恢复与删除/AI 弹窗守卫
    assert "let ragStatusPollTimer: ReturnType<typeof setTimeout> | null = null" in text
    assert "const scheduleRagStatusRefresh = () =>" in text
    # 截断/切库后不能清掉新数据集的 syncing 状态，也不能续旧数据集的轮询
    assert "requestDatasetId === datasetId.value &&" in text
    assert "if (requestDatasetId === datasetId.value) syncingId.value = null" in text
    assert "if (!taskId) {" in text
    assert "const deletingTable = ref(false)" in text
    assert "const name = deleteTableId.value" in text
    assert "if (!name || deletingTable.value) return" in text
    assert "if (deleteTableId.value === name) deleteTableId.value = null" in text
    assert '@click.self="!batchDeletingTables && (showBatchDeleteTableModal = false)"' in text
    assert '@click.self="!savingAiEnhance && (showAiEnhanceModal = false)"' in text
    assert "const toggleTreeCollapsed = () =>" in text
    assert "window.matchMedia('(max-width: 1023px)')" in text
    assert "mobileMediaQuery?.addEventListener?.('change', onMobileMediaChange)" in text
    assert "const handleTreeSelect = (sel: OutlineSelection) =>" in text

    # 5. datasetId 响应式切换 + 选中态自愈 + SmartMetricModal 刷新 + 只读不拉权限 + 拖拽卸载清理
    assert "const datasetId = computed(() => Number(route.params.id))" in text
    assert "watch(datasetId," in text
    assert "const reconcileOutlineSelection = () =>" in text
    assert "watch([tables, datasetMetrics, datasetRelationships, loading]" in text
    assert '@saved="handleSmartMetricsSaved"' in text
    perm_fn_start = text.index("const fetchDatasetPermissions = async (options: { silent?: boolean } = {}) =>")
    perm_fn_end = text.index("const rowFilterEnabled", perm_fn_start)
    assert "if (!hasEditPermission.value)" in text[perm_fn_start:perm_fn_end]
    assert "cleanupTreeResize?.()" in text

    # 6. 父子组件 props / emits 完整绑定契约
    outline_start = text.index("<MetadataOutlineTree")
    outline_end = text.index("/>", outline_start)
    outline_str = text[outline_start:outline_end]
    for attr in (
        ':key="datasetId"',
        ':tables="tables"',
        ':can-edit-table="canEditTable"',
        ':can-delete-table="canDeleteTable"',
        ':can-edit="hasEditPermission"',
        ':loading="loading"',
        '@select="handleTreeSelect"',
        '@create-table="openCreateTableModal"',
        '@edit-table="openEditModal"',
        '@delete-table="handleDeleteTable"',
    ):
        assert attr in outline_str

    palette_start = text.index("<MetadataCommandPalette")
    palette_end = text.index("/>", palette_start)
    palette_str = text[palette_start:palette_end]
    for attr in (':show="showCmdPalette"', '@close="showCmdPalette = false"', '@jump="handleOutlineSelect"'):
        assert attr in palette_str


def test_modal_stack_and_drift_drawer_nested_escape_contract() -> None:
    drawer_text = _read(DRIFT_DRAWER_VUE)
    modal_text = _read(MODAL_VUE)

    # Modal 维护模块级浮层栈，仅最顶层消费 Esc 且带 IME/defaultPrevented 守卫
    assert "const openModalStack: OpenModalEntry[] = []" in modal_text
    assert "const isTopmostModal = (id: number): boolean =>" in modal_text
    assert "if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return" in modal_text
    assert "if (!isTopmostModal(modalId)) return" in modal_text
    assert "closeOnEsc?: boolean" in modal_text

    # 漂移抽屉启用 drawer 模式
    main_modal = re.search(r'<Modal\b[^>]*title="结构漂移治理"[^>]*>', drawer_text, re.S)
    assert main_modal is not None
    assert re.search(r"\sdrawer(?=\s|>)", main_modal.group(0)) is not None

    # 两个嵌套子弹窗显式 :z-index="80" 且 close-on-esc
    for sub_attr in ('v-if="addColumnCurrent"', 'v-if="updateCommentCurrent"'):
        m = re.search(rf"<Modal\b[^>]*{re.escape(sub_attr)}[^>]*>", drawer_text, re.S)
        assert m is not None
        assert ':z-index="80"' in m.group(0)
        assert "close-on-esc" in m.group(0)

    # 批量菜单在 document 消费 Esc 并 preventDefault，Modal 在 window 冒泡阶段跳过已消费事件；关闭抽屉清理子弹窗
    assert "window.addEventListener('keydown', handleEscapeKeydown)" in modal_text
    assert "window.removeEventListener('keydown', handleEscapeKeydown)" in modal_text
    # Drawer 滚动锁复用公共引用计数 composable + 无障碍语义
    assert "useBodyScrollLock(() => Boolean(props.show && props.drawer), { lockMain: true })" in modal_text
    assert 'aria-modal="true"' in modal_text
    assert "document.addEventListener('keydown', handleBatchMenuKeydown)" in drawer_text
    batch_kd = drawer_text[drawer_text.index("const handleBatchMenuKeydown") : drawer_text.index("onMounted(")]
    assert "event.key !== 'Escape'" in batch_kd
    assert "event.isComposing" in batch_kd
    assert "event.preventDefault()" in batch_kd
    assert "batchMenuOpen.value = false" in batch_kd
    reset_watch = drawer_text[drawer_text.index("if (!visible || contextChanged)") :]
    assert "resetAddColumnState()" in reset_watch
    assert "resetUpdateCommentState()" in reset_watch
    # 子弹窗 AI 分析/提交竞态保护
    assert "let addColumnPreviewSeq = 0" in drawer_text
    assert "let updateCommentPreviewSeq = 0" in drawer_text
    assert "if (seq !== addColumnPreviewSeq" in drawer_text
    assert "if (seq !== updateCommentPreviewSeq" in drawer_text
    assert "if (addColumnCurrent.value && processingId.value === addColumnCurrent.value.alert.id) return" in drawer_text
    assert "if (updateCommentCurrent.value && processingId.value === updateCommentCurrent.value.alert.id) return" in drawer_text
    reset_filters = drawer_text[drawer_text.index("const resetFilters = () =>") : drawer_text.index("const getFilterTypeName")]
    assert "selectedDatasetFilter.value = 'all'" in reset_filters

    # ConfirmModal 即使在 loading=true 时也必须在 capture 阶段拦截并消费 Enter/Esc，防止穿透到底层抽屉
    confirm_text = _read(CONFIRM_MODAL_VUE)
    kd_start = confirm_text.index("const handleKeydown = (e: KeyboardEvent) =>")
    kd_end = confirm_text.index("onMounted(", kd_start)
    kd_block = confirm_text[kd_start:kd_end]
    assert kd_block.index("e.preventDefault()") < kd_block.index("if (props.loading) return")
    assert kd_block.index("e.stopPropagation()") < kd_block.index("if (props.loading) return")
    assert "document.addEventListener('keydown', handleKeydown, true)" in confirm_text


def test_outline_tree_and_command_palette_interaction_guards() -> None:
    tree_text = _read(OUTLINE_TREE_VUE)
    palette_text = _read(CMD_PALETTE_VUE)

    # 左树异步首表展开、搜索覆盖、跳转清过滤且超 20 字段自动展开全部、加载期不闪空态、只读态保留列计数且隐藏权限计数
    assert "const userToggledTable = ref(false)" in tree_text
    assert "const searchExpandedOverrides = ref<Record<string, boolean>>({})" in tree_text
    assert "props.canEdit ? props.permissionCount : undefined" in tree_text
    assert ":class=\"(canEditTable || canDeleteTable) ? 'group-hover:hidden group-focus-within:hidden max-lg:hidden' : ''\"" in tree_text
    assert "loading ? '加载中...'" in tree_text
    clear_fn = tree_text[tree_text.index("const clearTreeQuery") : tree_text.index("defineExpose")]
    assert "treeQuery.value = ''" in clear_fn
    assert "clearTreeQuery()" in clear_fn
    assert "if (colIdx >= FIELD_TRUNCATE_LIMIT)" in clear_fn
    assert "expandedAllFields.value[tableName] = true" in clear_fn
    # 树内选中滚动定位与键盘/ARIA
    assert "const scrollRef = ref<HTMLElement | null>(null)" in tree_text
    assert "[data-outline-selected=\"true\"]" in tree_text
    assert "scrollIntoView({ block: 'nearest' })" in tree_text
    assert "const scrollSelectedIntoView = async () => {" in tree_text
    assert "defineExpose({ syncExpandedForTable, clearTreeQuery, scrollSelectedIntoView })" in tree_text
    assert 'role="button"' not in tree_text
    assert "aria-expanded" in tree_text
    assert "lg:group-focus-within:opacity-100" in tree_text
    assert "lg:opacity-0" in tree_text
    assert ":aria-label=\"isTableExpanded(table) ? '收起字段列表' : '展开字段列表'\"" in tree_text
    assert '@click="toggleSection(\'tables\')"' in tree_text
    assert "openSections.value.governance = true" in tree_text

    # 命令面板统一单处 Esc、IME 守卫、↑/↓/Enter 导航 + scrollIntoView、分组显示真实总数、关闭清 query、防拖选误关
    assert "@keydown.escape" not in palette_text
    assert "if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return" in palette_text
    assert "e.key === 'ArrowDown'" in palette_text
    assert "e.key === 'ArrowUp'" in palette_text
    assert "e.key === 'Enter'" in palette_text
    assert "scrollIntoView({ block: 'nearest' })" in palette_text
    assert "tableHitsAll.length" in palette_text
    assert "fieldHitsAll.length" in palette_text
    assert '@mousedown.self="emit(\'close\')"' in palette_text
    assert "query.value = ''" in palette_text
    # 焦点陷阱/焦点恢复/背景滚动锁（复用全局引用计数）/搜索预索引
    assert "const fieldSearchIndex = computed<FieldSearchRow[]>" in palette_text
    assert "useBodyScrollLock(() => props.show, { lockMain: true })" in palette_text
    assert "const restoreTriggerFocus = () =>" in palette_text
    assert "e.key === 'Tab'" in palette_text
    assert 'ref="panelRef"' in palette_text
    assert "!root.contains(active)" in palette_text
    assert "if (document.activeElement !== inputRef.value) return" in palette_text
    assert '@focus="activeIndex = idx"' in palette_text


def test_table_edit_and_create_modal_alignment_contract() -> None:
    text = _read(TABLES_VUE)
    # 过滤态删除按 originalIndex 精准删除，防止过滤列表时删错行
    assert "const filteredEditColumns = computed(" in text
    assert "const filteredCreateColumns = computed(" in text
    assert '@click="removeColumn(originalIndex)"' in text
    assert '@click="removeCreateColumn(originalIndex)"' in text
    # 新建表过滤框在存在过滤词时不因条数 ≤ 5 而隐藏
    assert 'v-if="newTable.columns.length > 5 || createColumnFilter.trim()"' in text
    # 分区/索引优化折叠释放字段编辑高度
    assert "showEditOptimization" in text
    assert "showCreateOptimization" in text
    # 描述改用多行 textarea，不再单行截断
    assert 'v-model="editingTable.description"' in text
    assert 'v-model="newTable.description"' in text
    # 字段行主编辑控件统一高度、显式 py-0 覆盖全局 base padding，且保留非预设源库列类型
    assert "w-full h-8 py-0 bg-white border border-gray-200 rounded-md" in text
    assert "h-7 min-w-[86px] py-0 pl-2 pr-6 rounded-md" in text
    assert "!['String', 'Int64', 'Float64', 'DateTime', 'Boolean', 'JSON'].includes(col.type)" in text


def test_dataset_switch_guards_unguarded_metadata_requests() -> None:
    """切数据集后，AI 补全/同步启动/YAML 的旧响应不能写回新的 dataset 页面状态。"""
    text = _read(TABLES_VUE)
    assert "if (requestSeq !== aiEnhanceSeq || targetDatasetId !== datasetId.value) return" in text
    assert "if (requestSeq !== syncStartSeq || targetDatasetId !== datasetId.value) return" in text
    assert "if (requestSeq !== yamlRequestSeq || targetDatasetId !== datasetId.value) return" in text
    # 切库时也要清掉卡住按钮的 syncing / enhancing 状态
    assert "enhancingDataset.value = false" in text
    assert "syncingId.value = null" in text
