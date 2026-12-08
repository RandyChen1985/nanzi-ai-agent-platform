"""契约：知识库管理（/dashboard/knowledge-bases）移动端方案 A 响应式优化。

对应原型：`prototypes/2026-11-30-knowledge-bases-mobile.html`（方案 A）。
锁定「≥768px 桌面端零回归 + <768px 一屏一件事」这条主线：

1. 手机视口统一按 768px 切分（matchMedia 767），跨断点要复位移动端浮层；
2. 顶部：手机端只有一条工具条（当前库 + 切换 / 刷新 / 更多 / 新建），Hero 与概览头不渲染；
3. 左导航：手机上变 Bottom Sheet（遮罩 + 抽屉头 + 44px 行高 + 行末 ⋯），
   触屏没有右键也能新建文件夹 / 编辑元数据 / 删除库，选中库即收起；
4. 库列表：11 列宽表在手机上横溢，强制卡片流，卡片补 ⋯ 操作入口；
5. 文档工作区（DocWorkspace）：工具条分层、手机文档卡片流 + 行尾抽屉、
   「移动到」变成可点的文件夹列表（替代只能拖拽）、分页精简；
6. 弹窗：`Modal` 新增 opt-in 的 `mobile-sheet`，手机上贴底 + 安全区，桌面端不变；
7. 守卫：桌面端的 228px 左栏、11 列 grid、640px 文档表、402px 详情抽屉全部保留；
8. 勾选后的批量条在手机端吸底浮起（fixed + iOS 安全区），桌面端仍在工具条下方原位；
9. 抽屉模式下 Modal 自动抬到页面 Bottom Sheet 之上（否则从左栏抽屉打开的弹窗会被遮罩压住）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
KB_PAGE = ROOT / "frontend/src/views/KnowledgeBaseManagement.vue"
DOC_WORKSPACE = ROOT / "frontend/src/components/knowledge/DocWorkspace.vue"
MODAL = ROOT / "frontend/src/components/Modal.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_phone_viewport_switch_and_reset():
    """手机视口开关统一 768px；跨断点要把移动端抽屉收掉。"""
    src = _read(KB_PAGE)
    assert "window.matchMedia('(max-width: 767px)')" in src
    assert "const isPhone = ref(phoneMediaQuery?.matches ?? false)" in src
    assert "phoneMediaQuery?.addEventListener('change', syncPhoneViewport)" in src
    assert "phoneMediaQuery?.removeEventListener('change', syncPhoneViewport)" in src
    # 跨断点两个方向都要复位：拉宽到桌面清浮层，拖窄到手机收起左栏
    # （否则桌面展开的左栏会立刻以全屏抽屉＋遮罩的姿态弹出来）。
    # 断言锁在 syncPhoneViewport 函数体内——全文件搜索 navCollapsed 会误判成通过。
    block = src[src.index("const syncPhoneViewport = () => {"):]
    block = block[: block.index("onMounted(")]
    assert "if (next) {" in block
    assert "navCollapsed.value = true" in block
    assert "mobileDatasetMenu.value = null" in block

    doc = _read(DOC_WORKSPACE)
    assert "const phoneMq = typeof window !== 'undefined' ? window.matchMedia('(max-width: 767px)') : null" in doc
    assert "phoneMq?.addEventListener('change', syncPhone)" in doc


def test_compact_toolbar_is_the_only_phone_entry():
    """顶部只剩一条工具条：切换入口 + 刷新 / 更多 / 新建，Hero 在手机上整块不渲染。

    2026-12-06 起手机端不再「折叠 Hero + 独立选择条」：
    三块头部（Hero / 选择条 / 概览头）加起来 232px，承载的是同一份 overviewStats
    与同一组动作的重复陈列。现在合成一条工具条，切换入口仍是唯一的导航入口。
    """
    src = _read(KB_PAGE)
    # Hero 只在 ≥768px 渲染；折叠态不再需要 max-md 的横排特例（手机不画这张卡）
    assert 'v-if="!isPhone"' in src
    assert (
        "hero-surface flex flex-col justify-between gap-4 rounded-2xl border border-gray-200/80 bg-white p-4 "
        "shadow-sm lg:flex-row lg:items-center lg:gap-4 md:p-5" in src
    )
    # 折叠按钮与副标题已删除，卡片高度固定，不再有 heroCollapsed 分支
    assert "heroCollapsed" not in src
    assert "max-md:flex-row max-md:items-center max-md:gap-2" not in src

    # 工具条：一条 50px 的卡，左边切换、右边三个图标按钮
    assert 'class="relative flex items-center gap-2 rounded-2xl border border-gray-200/80 bg-white p-1.5 shadow-sm md:hidden"' in src
    assert "aria-label=\"切换知识库\"" in src
    assert "@click=\"navCollapsed = false\"" in src
    assert "const mobileNavLabel = computed" in src
    assert "const mobileNavSub = computed" in src

    # 反向断言：旧的选择条必须整块消失，不允许两份切换入口并排存在
    assert 'class="flex w-full items-center gap-2.5 rounded-xl border border-gray-200 bg-white px-3 py-2.5 text-left shadow-sm transition-colors active:bg-gray-50 md:hidden"' not in src
    assert "· 点此切换" not in src


def test_nav_becomes_bottom_sheet_with_reachable_dataset_actions():
    """左导航在手机上变 Bottom Sheet；节点操作不再只靠右键。"""
    src = _read(KB_PAGE)
    # 遮罩 + 抽屉形态（桌面分支仍是 228px 常驻左栏）
    assert "v-if=\"isPhone && !navCollapsed\"" in src
    assert "fixed inset-x-0 bottom-0 z-[110] flex max-h-[86dvh] w-full rounded-t-2xl" in src
    assert "flex w-full border-b border-gray-100 lg:w-[228px] lg:border-b-0 lg:border-r" in src
    # 抽屉头与关闭入口
    assert "选择知识库</span>" in src
    # 触控行高 44px，桌面回到 28px
    assert "group relative flex h-11 items-center justify-between gap-1.5 rounded-md px-1.5 cursor-pointer transition-colors md:h-7" in src
    # 行末 ⋯ → 底部抽屉（触屏没有右键时的唯一出口）
    assert "@click.stop=\"openMobileDatasetMenu(dataset)\"" in src
    assert "const openMobileDatasetMenu = " in src
    assert "const runMobileDatasetAction = " in src
    assert "data-kb-dataset-menu" in src
    # 选中即收起，一屏一件事
    assert "if (isPhone.value) navCollapsed.value = true" in src


def test_library_list_forces_card_flow_on_phone():
    """11 列 670px 宽表在手机上横溢，强制卡片流并补操作入口。"""
    src = _read(KB_PAGE)
    assert "const effectiveLibraryView = computed(() => (isPhone.value ? 'card' : libraryView.value))" in src
    assert "v-else-if=\"effectiveLibraryView === 'list'\"" in src
    # 视图切换按钮只在桌面出现
    assert 'class="hidden shrink-0 items-center rounded-lg bg-gray-100 p-0.5 md:flex" role="tablist" aria-label="视图切换"' in src
    # 卡片里的 ⋯ 必须是并列的第二个 button：嵌在 button 里的可点元素既不合 HTML 规范，
    # 键盘 Space 也不触发，屏幕阅读器还会读出嵌套按钮
    assert "@click.stop=\"openMobileDatasetMenu(ds)\"" in src
    assert 'role="button"' not in src.split('v-else class="mt-3 grid flex-1 content-start')[1].split('<!--')[0]
    assert 'class="group relative flex flex-col rounded-xl border border-gray-200 bg-white transition-all hover:border-primary/40 hover:shadow-sm"' in src


def test_doc_workspace_phone_cards_and_move_drawer():
    """文档工作区：手机卡片流 + 行尾抽屉；「移动到」不再依赖拖拽。"""
    doc = _read(DOC_WORKSPACE)
    assert 'v-else-if="isPhone"' in doc
    assert "@click.stop=\"openMobileRowMenu(doc)\"" in doc
    assert "const mobileRowDoc = ref<WorkspaceDoc | null>(null)" in doc
    assert "const mobileRowPane = ref<'actions' | 'move'>('actions')" in doc
    assert "const mobileMoveTo = " in doc
    # 工具条：视图切换收起，状态 chips 与文件夹 chips 手机端横滑单行
    assert 'class="hidden shrink-0 items-center rounded-lg bg-gray-100 p-0.5 md:flex" role="tablist" aria-label="视图切换"' in doc
    assert "no-scrollbar flex w-full shrink-0 items-center gap-1 overflow-x-auto max-md:order-last md:w-auto" in doc
    # 勾选后批量条升级为吸底浮条（拇指可达），并给分页条让出 84px（8 + 40 + 安全区 34）
    assert "max-md:fixed max-md:inset-x-2.5" in doc
    assert "max-md:bottom-[calc(0.5rem+env(safe-area-inset-bottom))]" in doc
    assert "isPhone && selectedIds.length ? 'pb-[84px]'" in doc
    # 分页在手机上只留上一页 / 页码 / 下一页
    assert ':hide-jump="isPhone"' in doc
    assert ':hide-size="isPhone"' in doc
    # 空态不再指向触屏做不到的「拖进来」
    assert "isPhone ? '上传之后，解析完成的文档会被智能体检索到。'" in doc


def test_modals_become_bottom_sheets_only_when_opted_in():
    """Modal 新增 opt-in 的 mobile-sheet，默认关闭 → 其他 32 处弹框零回归。"""
    modal = _read(MODAL)
    assert "mobileSheet?: boolean" in modal
    assert "mobileSheet: false" in modal
    assert ":class=\"mobileSheet ? 'items-end p-0 md:items-center md:p-4' : 'items-center p-3 sm:p-4'\"" in modal
    assert "'rounded-b-none pb-[env(safe-area-inset-bottom)] max-md:max-w-none max-md:max-h-[92dvh] md:rounded-2xl md:pb-0 md:max-h-[calc(100vh-2rem)]'" in modal

    src = _read(KB_PAGE)
    # 知识库页 11 个弹窗全部启用
    assert src.count("<Modal") == 11
    assert src.count("mobile-sheet") == 11
    # 双列表单在手机上单列
    assert '<div class="grid grid-cols-1 gap-3 md:grid-cols-2">' in src
    # 审计表手机改卡片流，桌面保留 6 列表格
    assert "m-audit-${item.id}" in src
    assert 'class="hidden max-h-[60vh] overflow-x-auto overflow-y-auto rounded-xl border border-gray-200 md:block"' in src


def test_desktop_layout_guards_untouched():
    """≥768px 的结构一律保留：228px 左栏、11 列 grid、640px 文档表、402px 详情抽屉。"""
    src = _read(KB_PAGE)
    # 桌面分支整串锁定（只验「字符串还在」挡不住把桌面分支改坏）
    assert "'flex w-full border-b border-gray-100 lg:w-[228px] lg:border-b-0 lg:border-r'" in src
    assert "mt-3 flex-1 overflow-x-auto overflow-y-auto" in src
    assert "grid-cols-[18px_24px_minmax(0,1fr)_88px_48px_52px_62px_78px_72px_88px_16px]" in src
    assert "lg:w-[402px]" in src
    assert "hidden max-h-[60vh] overflow-x-auto overflow-y-auto rounded-xl border border-gray-200 md:block" in src
    # 桌面左栏折叠按钮与 pl-14 让位逻辑仍在（只在手机端让位给选择条）
    assert "v-if=\"navCollapsed && !isPhone\"" in src
    assert ":class=\"isPhone ? 'p-3' : (navCollapsed ? 'p-6 pl-14' : 'p-6')\"" in src

    doc = _read(DOC_WORKSPACE)
    assert "min-w-[640px]" in doc
    assert "GRID_COLS" in doc


def test_mobile_drawer_actions_read_target_before_closing():
    """抽屉动作必须先取目标再关抽屉，否则会把 null 传给下游（emit / 打开弹窗）。"""
    src = _read(KB_PAGE)
    assert "const openMobileDatasetReferences = " in src
    assert "closeMobileDatasetMenu(); openDatasetReferencesFor(" not in src
    # 三个动作统一走 runMobileDatasetAction（内部先取 target 再置空）
    assert src.count("runMobileDatasetAction('") >= 3

    doc = _read(DOC_WORKSPACE)
    assert "const runMobileRowAction = " in doc
    assert "closeMobileRowMenu(); emit(" not in doc
    assert doc.count("runMobileRowAction('") >= 5


def test_mobile_sheet_modal_sits_above_page_drawers():
    """从左栏抽屉里打开弹窗时不能被抽屉遮罩压住（Modal 默认 zIndex 只有 60）。"""
    modal = _read(MODAL)
    assert "const resolvedZIndex = computed" in modal
    assert "base > 115 ? props.zIndex : 120" in modal
    assert ':style="{ zIndex: resolvedZIndex }"' in modal
    assert "import { computed, nextTick, ref, watch } from 'vue'" in modal


def test_phone_nav_entries_collapse_the_drawer():
    """抽屉里的快捷视图/概览点完必须收起抽屉，否则主区已切换但用户只看到抽屉。"""
    src = _read(KB_PAGE)
    for fn in ("const openLibraryList = async", "const showOverview = () =>"):
        block = src[src.index(fn):]
        block = block[: block.index("\n}")]
        assert "if (isPhone.value) navCollapsed.value = true" in block, fn


def test_phone_top_capsule_label_matches_overview():
    """概览态（listScope 为 null）胶囊不能错写成「全部知识库」。"""
    src = _read(KB_PAGE)
    block = src[src.index("const mobileNavLabel = computed"):]
    block = block[: block.index("const mobileNavSub")]
    assert "if (listScope.value === 'all') return '全部知识库'" in block
    assert "return '知识库概览'" in block


def test_phone_doc_list_never_loses_pagination():
    """桌面选了「解析看板」再拖窄到手机：手机走卡片流，分页条不能跟着看板一起消失。"""
    doc = _read(DOC_WORKSPACE)
    assert 'v-if="isPhone || viewMode !== \'kanban\'"' in doc


def test_phone_detail_has_explicit_back_entry():
    """详情区给手机补显式返回入口（面包屑 12px 灰字单手够不着）。"""
    src = _read(KB_PAGE)
    assert ">‹ 返回列表</button>" in src


def test_bulk_delete_only_visible_where_selection_is_visible():
    """勾选入口只在列表视图，批量删除也只能在列表视图出现，否则卡片/手机上会误删。"""
    src = _read(KB_PAGE)
    block = src[src.index("批量删除（{{ librarySelectedCount }}）") - 600: src.index("批量删除（{{ librarySelectedCount }}）")]
    assert "v-if=\"librarySelectedCount && canDelete && effectiveLibraryView === 'list'\"" in block
