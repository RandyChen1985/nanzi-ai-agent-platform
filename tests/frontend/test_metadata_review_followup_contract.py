"""元数据重构复核中发现的剩余缺陷回归契约。

这批断言锁住 2026-12-21 第二轮 Review 后的修复：
- RAG 状态轮询必须走静默刷新（不切 loading、不清已渲染数据），请求失败可继续；
- 轮询在组件卸载 / SSE abort 后不得复活，长同步不能因固定次数上限永久卡在同步中；
- 列表页轮询刷新带请求序号，慢响应不得覆盖新数据；
- 字段过滤不把正在编辑的行卸载；目录树操作按钮键盘可达；⌘K 跳到截断项时树内可见；
- 搜索态分区折叠不再无效；AI 直存从当前 tables 取最新表，避免写回旧快照。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
DATASETS_VUE = ROOT / "frontend/src/views/MetadataDatasets.vue"
TABLES_VUE = ROOT / "frontend/src/views/MetadataTables.vue"
OUTLINE_TREE_VUE = ROOT / "frontend/src/components/metadata/MetadataOutlineTree.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_datasets_polling_is_silent_and_can_retry_after_failure() -> None:
    text = _read(DATASETS_VUE)
    assert "const fetchDatasets = async (options: { silent?: boolean } = {})" in text
    assert "if (!silent) loading.value = true" in text
    assert "let fetchDatasetsSeq = 0" in text
    assert text.count("seq !== fetchDatasetsSeq") >= 2

    # 后台轮询走 silent：失败时保留旧数据（清空与 toast 只留给显式加载）
    fetch_block = text[text.index("const fetchDatasets = async"):text.index("// 卡片上的授权摘要")]
    assert "await fetchDatasets({ silent: true })" in text
    catch_block = fetch_block[fetch_block.index("} catch"):fetch_block.index("} finally")]
    assert "if (!silent) {" in catch_block
    assert "datasets.value = []" in catch_block

    schedule = text[text.index("const scheduleSyncStatusRefresh"):text.index("const closeSyncLog")]
    assert "if (datasetsPageDisposed) return" in schedule
    assert "if (datasetsPageDisposed) return" in text[text.index("setTimeout(async () =>", text.index("const scheduleSyncStatusRefresh")):][:800]
    close_block = text[text.index("const closeSyncLog ="):text.index("const readSyncLog")]
    assert "void fetchDatasets({ silent: true })" in close_block

    # 达到旧上限后不停止，而是降频继续，页面不会永远停留在「同步中」
    assert "if (syncStatusPollAttempts >= 60) return" not in text
    assert "const delay = syncStatusPollAttempts < 60 ? 5000 : 30000" in text
    assert "syncStatusPollAttempts += 1" in schedule

    # 卸载先置 disposed 再 abort/停表，in-flight 回调不会再排期
    assert "let datasetsPageDisposed = false" in text
    teardown = text[text.index("onUnmounted(() => {"):]
    assert teardown.index("datasetsPageDisposed = true") < teardown.index("syncLogAbortController?.abort()")


def test_tables_polling_is_silent_and_unmount_safe() -> None:
    text = _read(TABLES_VUE)
    assert "const fetchDatasetInfo = async (options: { silent?: boolean } = {})" in text
    assert "if (!silent) loading.value = true" in text
    assert "const fetchDatasetPermissions = async (options: { silent?: boolean } = {})" in text
    assert "if (!silent) datasetPermissions.value = { users: [], roles: [] }" in text
    assert "fetchDatasetPermissions(options)" in text

    schedule = text[text.index("const scheduleRagStatusRefresh"):text.index("const readSyncLog")]
    assert "await fetchDatasetInfo({ silent: true })" in schedule
    assert "let ragStatusPollDisposed = false" in text
    assert "if (ragStatusPollDisposed) return" in schedule
    assert "if (ragStatusPollDisposed) return" in text[text.index("await fetchDatasetInfo({ silent: true })", text.index("const scheduleRagStatusRefresh")):][:300]

    assert "if (ragStatusPollAttempts >= 20) return" not in text
    assert "const delay = ragStatusPollAttempts < 20 ? 3000 : 15000" in text

    teardown = text[text.index("onUnmounted(() => {"):]
    assert teardown.index("ragStatusPollDisposed = true") < teardown.index("syncLogAbortController?.abort()")


def test_field_filters_keep_the_row_being_edited() -> None:
    text = _read(TABLES_VUE)
    assert "const editFilterPinned = ref<Set<number>>(new Set())" in text
    assert "const createFilterPinned = ref<Set<number>>(new Set())" in text
    assert "editFilterPinned.value.has(originalIndex)" in text
    assert "createFilterPinned.value.has(originalIndex)" in text
    assert '@focusin="pinEditColumnRow(originalIndex)"' in text
    assert '@focusin="pinCreateColumnRow(originalIndex)"' in text
    # 过滤词变化时重置 pinned，避免换过滤词后旧行一直挂着
    assert "watch(editColumnFilter" in text
    assert "watch(createColumnFilter" in text


def test_outline_tree_actions_are_keyboard_reachable_and_selection_auto_expands() -> None:
    text = _read(OUTLINE_TREE_VUE)
    # 桌面端不再用 display:none 隐藏操作按钮（display:none 会移出 Tab 顺序，focus-within 永远不触发）
    assert "hidden group-hover:inline-flex group-focus-within:inline-flex max-lg:inline-flex" not in text
    assert "lg:opacity-0" in text
    assert "lg:group-focus-within:opacity-100" in text
    assert "lg:pointer-events-none" in text
    assert "lg:group-focus-within:pointer-events-auto" in text

    # 选中被前 15 条截断的指标 / 关系时，自动展开全量并滚动到选中项
    assert "showAllMetrics.value = true" in text
    assert "showAllRels.value = true" in text
    select_watch = text[text.index("// 选中项变化后自动展开对应分区"):text.index("defineExpose")]
    assert "showAllMetrics.value = true" in select_watch
    assert "showAllRels.value = true" in select_watch


def test_outline_tree_section_toggle_matches_search_state() -> None:
    text = _read(OUTLINE_TREE_VUE)
    assert "const toggleSection = (key: OutlineSectionKey) =>" in text
    assert "if (q.value) return" in text
    assert "toggleSection('tables')" in text
    assert "toggleSection('metrics')" in text
    assert "toggleSection('relationships')" in text
    assert "toggleSection('governance')" in text
    assert "@click=\"openSections.tables = !openSections.tables\"" not in text
    assert "@click=\"openSections.metrics = !openSections.metrics\"" not in text
    assert text.count(':disabled="Boolean(q)"') >= 4


def test_ai_direct_save_reads_latest_table_snapshot() -> None:
    text = _read(TABLES_VUE)
    assert "const latestTable = tables.value.find((t) => t.physical_name === columnAiTargetTableName.value)" in text
    assert "const tableClone: Table = JSON.parse(JSON.stringify(latestTable))" in text
    assert "const target = (tableClone.columns || []).find((c) => c.physical_name === currentColName)" in text
    # 旧快照不能继续直接作为写入 body
    assert "const tableClone: Table = JSON.parse(JSON.stringify(columnAiTargetTable.value))" not in text
