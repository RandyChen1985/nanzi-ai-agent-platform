"""前端契约：Schema 漂移忽略规则（所有已知差异类型均可忽略）+ 已忽略筛选 / 批量 / 取消忽略。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DRAWER = "frontend/src/components/metadata/MetadataDriftAlertsDrawer.vue"
API = "frontend/src/api/metadata.ts"

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _button_block_by_handler(source: str, handler_attr: str) -> str:
    """取包含指定 @click 事件绑定的 <button>...</button> 片段。"""
    anchor = source.find(handler_attr)
    assert anchor != -1, f"未找到按钮事件绑定: {handler_attr}"
    start = source.rfind("<button", 0, anchor)
    end = source.find("</button>", anchor)
    assert start != -1 and end != -1, f"无法定位按钮片段: {handler_attr}"
    return source[start:end]


def test_ignore_rule_allows_all_known_drift_types():
    drawer = _source(DRAWER)

    # 全部已知漂移类型均可忽略（是否忽略由管理员决定），不再有删除类例外
    assert (
        "const IGNORABLE_DRIFT_TYPES = new Set(['new_in_db', 'type_mismatch', 'missing_comment', 'missing_in_db', 'table_missing_in_db'])"
        in drawer
    )
    assert "isDeletionType" not in drawer
    assert "必须处理 · 不可忽略" not in drawer
    assert "不可忽略" not in drawer
    assert "删除类差异" not in drawer
    assert "历史遗留的删除类忽略记录" not in drawer
    assert "if (activeTab.value === 'pending') return alert.status === 0 && isIgnorableType(alert.drift_type)" in drawer
    # 待处理卡片统一展示「忽略」按钮，不再有「必须处理 · 不可忽略」说明
    assert 'v-if="isIgnorableType(alert.drift_type)"' in drawer
    assert 'v-if="!isIgnorableType(alert.drift_type)"' not in drawer
    # 规则说明条同步口径：所有已知差异类型均可忽略
    assert "全部差异类型（物理新增字段、类型不匹配、备注缺失、字段缺失、整表缺失）均可忽略" in drawer


def test_ignored_tab_supports_filter_restore_and_batch_ops():
    drawer = _source(DRAWER)

    # 三个 Tab：待处理 / 已忽略 / 全部历史，且均为全部状态客户端筛选后的计数
    assert "const activeTab = ref<'pending' | 'ignored' | 'all'>('pending')" in drawer
    assert "{{ pendingCount }}" in drawer
    assert "{{ ignoredCount }}" in drawer
    assert "{{ totalAlertsCount }}" in drawer
    assert "@click=\"switchTab('ignored')\"" in drawer
    assert "if (activeTab.value === 'ignored') return alerts.value.filter(a => a.status === 2)" in drawer

    # 已忽略卡片显示忽略时间/操作人，并提供单条「取消忽略」
    assert "已忽略于" in drawer
    assert "alert.ignored_by" in drawer
    assert "@click=\"handleUnignore(alert)\"" in drawer
    assert "取消忽略" in drawer

    # 勾选与批量操作（待处理：忽略所选；已忽略：取消忽略所选）
    assert "全选可忽略" in drawer
    ignore_btn = _button_block_by_handler(drawer, '@click="handleBatchIgnoreSelected"')
    assert "忽略所选" in ignore_btn
    assert "{{ selectedAlerts.length }}" in ignore_btn
    unignore_btn = _button_block_by_handler(drawer, '@click="handleBatchUnignoreSelected"')
    assert "取消忽略所选" in unignore_btn
    assert "{{ selectedAlerts.length }}" in unignore_btn
    # 待处理 / 已忽略两个 Tab 各有一个「全选」复选框
    assert drawer.count('@change="toggleSelectAll"') == 2
    # 待处理卡片均可勾选（selectable 仅限可忽略类型 / 已忽略状态）
    assert ":checked=\"isAlertSelected(alert.id)\"" in drawer
    assert 'v-if="isSelectableAlert(alert)"' in drawer
    assert ':indeterminate.prop="selectAllIndeterminate"' in drawer

    # 批量操作实际调用契约：忽略走 batch-resolve + action ignore + alert_ids；取消忽略走 batch-unignore
    assert "const items = selectedAlerts.value" in drawer
    assert "action: 'ignore'" in drawer
    assert "alert_ids: alertIds" in drawer
    assert "metadataApi.batchUnignoreDriftAlerts({ alert_ids: items.map(a => a.id) })" in drawer


def test_fetch_and_state_lifecycle_do_not_reintroduce_stale_status_filtering():
    drawer = _source(DRAWER)

    # 全状态一次拉取：不再使用旧的 statusParam 过滤；切 Tab 不再重复全量请求
    assert "statusParam" not in drawer
    assert "getDatasetDriftAlerts(dId)" in drawer
    assert "getDatasetDriftAlerts(dId, statusParam)" not in drawer
    assert "() => [isVisible.value, targetDatasetId.value, selectedDatasetFilter.value, isGlobalMode.value]" in drawer
    assert "isVisible.value, activeTab.value, targetDatasetId.value" not in drawer
    fetch_watch_anchor = drawer.find("() => [isVisible.value, targetDatasetId.value, selectedDatasetFilter.value, isGlobalMode.value]")
    assert "{ immediate: true }" in drawer[fetch_watch_anchor:fetch_watch_anchor + 400]
    # 请求序号守卫 + 抽屉隐藏态不回写旧数据 + 关闭/切换上下文时清理选中与 Tab 状态
    assert "let fetchAlertsSeq = 0" in drawer
    assert drawer.count("if (seq !== fetchAlertsSeq || !isVisible.value) return") == 3
    fetch_idx = drawer.find("const fetchAlerts = async () => {")
    fetch_block = drawer[fetch_idx:drawer.find("let batchActionToken = 0", fetch_idx)]
    assert "fetchError.value = apiErrorText(err, '读取 Schema 差异列表失败')" in fetch_block
    assert "alerts.value = []" in fetch_block
    assert "watch([activeTab, selectedTypeFilter, searchKeyword, selectedDatasetFilter]" in drawer
    assert "if (!visible || contextChanged)" in drawer
    reset_idx = drawer.find("if (!visible || contextChanged)")
    reset_block = drawer[reset_idx:reset_idx + 900]
    assert "activeTab.value = 'pending'" in reset_block
    assert "selectedDatasetFilter.value = 'all'" in reset_block
    assert "alerts.value = []" in reset_block
    assert "if (!visible) {" in reset_block
    assert "loading.value = false" in reset_block
    assert "fetchError.value = ''" in reset_block
    assert "batchActionToken += 1" in reset_block
    assert "showRulePanel.value = false" in reset_block
    assert "batchMenuOpen.value = false" in reset_block
    # 错误态模板与重试入口，避免请求失败被渲染成「无告警」空态
    assert 'v-else-if="fetchError"' in drawer
    assert '@click="fetchAlerts()"' in drawer
    # 动作完成后仅在抽屉可见时刷新，避免隐藏态发多余请求
    assert drawer.count("if (isVisible.value) await fetchAlerts()") == 7
    # 旧动作 finally 带归属守卫，避免上下文切换后覆盖新动作的「处理中」状态
    assert drawer.count("if (processingId.value === alert.id) processingId.value = null") == 2
    assert drawer.count("if (processingId.value === alertId) processingId.value = null") == 2
    assert drawer.count("beginBatchAction()") == 3
    assert drawer.count("endBatchAction(token)") == 3
    # 单条取消忽略在途时：批量栏按钮 / 快捷批量按钮 / 卡片处置按钮 / 取消忽略按钮全部禁用
    for handler_attr in (
        '@click="handleBatchIgnoreSelected"',
        '@click="handleBatchUnignoreSelected"',
        '@click="handleResolve(alert, \'drop_table\')"',
        '@click="handleResolve(alert, \'drop_column\')"',
        '@click="handleResolve(alert, \'add_column\')"',
        '@click="handleResolve(alert, \'sync_type\')"',
        '@click="handleResolve(alert, \'update_comment\')"',
        '@click="handleResolve(alert, \'ignore\')"',
        '@click="handleUnignore(alert)"',
        '@click="handleBatchResolve(\'drop_table\', \'table_missing_in_db\')"',
        '@click="handleBatchResolve(\'sync_type\', \'type_mismatch\')"',
        '@click="handleBatchResolve(\'add_column\', \'new_in_db\')"',
        '@click="handleBatchResolve(\'drop_column\', \'missing_in_db\')"',
    ):
        assert "processingId !== null" in _button_block_by_handler(drawer, handler_attr), handler_attr
    # 两个 Tab 的全选框禁用条件一致（含单条请求在途）
    assert drawer.count(
        ':disabled="selectableAlerts.length === 0 || !canEdit || isBatchProcessing || processingId !== null"'
    ) == 2
    # 错误提示优先透出后端 detail（含 FastAPI 422 数组 detail）
    assert "Array.isArray(detail)" in drawer
    assert "showToast(apiErrorText(e, '收录失败'), 'error')" in drawer
    assert "showToast(apiErrorText(e, '补充备注失败'), 'error')" in drawer
    # 批量结果 toast 按 processed/failed/skipped 区分
    assert "const notifyBatchResult = (body: any, fallbackSuccess: string)" in drawer
    assert "payload?.failed_count" in drawer and "payload?.skipped_count" in drawer


def test_ignore_confirmation_and_status_copy():
    drawer = _source(DRAWER)

    # 单条 / 批量忽略确认文案必须说明「持续存在期间不再提示 + 差异消失后自动失效 + 可取消忽略」
    assert "差异持续存在期间巡检遇到同一差异不再提示，差异消失后忽略自动失效" in drawer
    assert "差异持续存在期间巡检命中这些差异将不再提示，差异消失后忽略自动失效" in drawer
    assert "可随时在「已忽略」中取消忽略" in drawer
    assert "可在「已忽略」中随时单条或批量取消忽略" in drawer
    # 已处置状态按差异类型展示，避免把新增收录/类型同步误写成「已从元数据下线」
    assert "new_in_db: '已收录到元数据'" in drawer
    assert "type_mismatch: '已同步物理类型'" in drawer
    assert "missing_comment: '已补充备注'" in drawer
    assert "resolvedNote(alert.drift_type)" in drawer
    # 全部历史用淡色状态标签区分待处理 / 已忽略 / 已处置，不再整行压暗
    assert "statusBadgeClass(alert.status)" in drawer
    assert "statusLabel(alert.status)" in drawer
    assert "opacity-70': alert.status !== 0" not in drawer
    # 空态按 Tab 区分
    assert "当前没有已忽略的差异" in drawer
    assert "暂无 Schema 漂移告警记录" in drawer


def test_scheme_a_restyle_semantic_colors_and_quiet_chrome():
    """方案 A 视觉契约：低饱和语义色、操作分级、规则折叠、批量下拉、去除旧 emoji。"""
    drawer = _source(DRAWER)

    # 类型标签采用低饱和淡色（新增蓝 / 类型琥珀 / 备注青 / 字段缺失红 / 整表缺失玫红）
    assert "const DRIFT_BADGE_CLASS" in drawer
    for tint in (
        "border-sky-200/70 bg-sky-50 text-sky-700",
        "border-amber-200/70 bg-amber-50 text-amber-700",
        "border-teal-200/70 bg-teal-50 text-teal-700",
        "border-red-200/70 bg-red-50 text-red-700",
        "border-rose-200/80 bg-rose-50 text-rose-700",
    ):
        assert tint in drawer
    assert "const statusBadgeClass" in drawer
    # 主操作统一品牌蓝、忽略淡琥珀、删除类红描边
    assert "rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-white" in drawer
    assert "border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-700" in drawer
    assert "border-rose-200 bg-white px-2.5 py-1 text-xs font-medium text-rose-700" in drawer

    # 头部操作区 + 规则折叠 + 批量处理下拉 + 数据集 chip
    assert "<template #header-extra>" in drawer
    assert 'title="结构漂移治理"' in drawer
    assert "重新巡检" in drawer
    assert "showRulePanel = !showRulePanel" in drawer
    assert "忽略规则" in drawer
    assert "batchMenuOpen = !batchMenuOpen" in drawer
    assert "批量处理" in drawer
    assert "handleBatchMenuOutsideClick" in drawer
    assert "handleBatchMenuKeydown" in drawer
    assert "document.addEventListener('keydown', handleBatchMenuKeydown)" in drawer
    assert "document.removeEventListener('keydown', handleBatchMenuKeydown)" in drawer
    assert "watch(hasQuickBatchActions" in drawer
    # 窄屏下菜单相对整条批量条定位，避免换行后从右侧裁切
    assert "sm:left-auto sm:right-0 sm:w-60" in drawer
    assert "inspectionMessage || '等待巡检任务输出...'" in drawer
    assert "alertDatasetName(alert)" in drawer
    for emoji in ("🔒", "🔕", "⚡", "🔍", "ⓘ", "✏️", "📭", "⚠️", "✅"):
        assert emoji not in drawer


def test_auto_expired_and_auto_closed_status_contract():
    """巡检对账后的终态：忽略自动失效（3）与待处理自动关闭（4）只在全部历史展示。"""
    drawer = _source(DRAWER)

    # 状态标签映射与中性终态样式
    assert "status === 3 ? '已失效' : status === 4 ? '已消失'" in drawer
    assert "if (status === 3 || status === 4)" in drawer
    # 历史详情按状态说明自动收口原因与时间
    assert "alert.status === 2 || alert.status === 3" in drawer
    assert "自动失效（差异已消失）" in drawer
    assert "自动关闭（巡检确认差异已消失）" in drawer
    assert "formatAlertTime(alert.updated_at)" in drawer
    # 已忽略 / 全部历史只展示生效中的 ignored；终态不提供取消忽略入口
    assert "if (activeTab.value === 'ignored') return alerts.value.filter(a => a.status === 2)" in drawer
    assert "if (activeTab.value === 'pending') return alerts.value.filter(a => a.status === 0)" in drawer
    assert "alert.status === 2 && activeTab === 'ignored'" in drawer
    # 规则说明明确自动收口语义（持续存在才忽略，消失后失效，复发重新提示）
    assert "已忽略的差异持续存在期间不再提示；差异消失后忽略自动失效，再次出现将重新提示。" in drawer
    assert (
        "物理新增字段、类型不匹配、备注缺失、字段缺失、整表缺失均可忽略；"
        "差异持续存在期间不再提示，差异消失后忽略自动失效。"
    ) in drawer
    assert "待处理、已忽略、已处置与自动失效/关闭的全部漂移记录。" in drawer
    assert "巡检确认差异消失后记录自动失效（转为「已失效」，保留在全部历史）" in drawer
    assert "会自动关闭（转为「已消失」）" in drawer
    assert "差异消失后，忽略记录与待处理告警会在成功巡检时自动收口。" in drawer


def test_inspection_console_auto_collapses_on_completed_only():
    """巡检成功完成后日志面板自动收起；失败/中止路径不自动收起，保留错误现场。"""
    drawer = _source(DRAWER)

    completed_idx = drawer.find("if (item.event === 'completed') {")
    assert completed_idx != -1
    completed_block = drawer[completed_idx:completed_idx + 500]
    assert "showInspectionConsole.value = false" in completed_block

    # 失败/异常处理分支不应关闭日志面板
    failed_event_idx = drawer.find("if (item.event === 'completed' || item.event === 'failed') {")
    failed_range = drawer[failed_event_idx:drawer.find("scrollInspectionToBottom()", failed_event_idx)]
    assert failed_range.count("showInspectionConsole.value = false") == 1
    abort_block = drawer[drawer.find("const abortInspection = () => {"):drawer.find("onUnmounted(", drawer.find("const abortInspection = () => {"))]
    assert "showInspectionConsole.value" not in abort_block
    error_block = drawer[drawer.find("} catch (err: any) {"):drawer.find("const abortInspection = () => {")]
    assert "showInspectionConsole.value" not in error_block


def test_dataset_filter_select_uses_inset_custom_chevron():
    """数据集筛选下拉框使用自绘箭头与右侧安全内边距，避免原生箭头贴边/遮住文字。"""
    drawer = _source(DRAWER)

    assert "class=\"relative inline-flex shrink-0 items-center\"" in drawer
    assert "appearance-none truncate" in drawer
    assert "w-[180px]" in drawer and "pr-8" in drawer
    assert "pointer-events-none absolute right-2.5 h-3.5 w-3.5 text-slate-400" in drawer
    # 筛选控件之间保留明确间距
    assert 'class="flex min-w-0 flex-wrap items-center gap-2.5 pb-2"' in drawer


def test_drift_api_exposes_unignore_endpoints_and_ignore_metadata():
    api = _source(API)

    assert "unignoreDriftAlert" in api
    assert "/drift-alerts/${alertId}/unignore" in api
    assert "batchUnignoreDriftAlerts" in api
    assert "/drift-alerts/batch-unignore" in api
    assert "ignored_at" in api
    assert "ignored_by" in api
