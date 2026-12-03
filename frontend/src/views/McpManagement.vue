<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import axios from '../utils/axios'
import McpServerRegistry from '../components/system/McpServerRegistry.vue'
import McpFlowGuideBanner from '../components/mcp/McpFlowGuideBanner.vue'
import McpAuditLogTab from '../components/mcp/McpAuditLogTab.vue'
import McpDefinitionChangesTab from '../components/mcp/McpDefinitionChangesTab.vue'
import McpCallSummary from '../components/mcp/McpCallSummary.vue'
import McpPersonalMenu from '../components/mcp/McpPersonalMenu.vue'
import McpShareDialog from '../components/mcp/McpShareDialog.vue'
import ReceivedMcpSharesPanel from '../components/mcp/ReceivedMcpSharesPanel.vue'
import SentMcpSharesPanel from '../components/mcp/SentMcpSharesPanel.vue'
import PlatformMcpCredentialPanel from '../components/mcp/PlatformMcpCredentialPanel.vue'
import { useUser } from '../composables/useUser'
import { useToast } from '../composables/useToast'
import type { McpPersonalMenuKey } from '../utils/mcpShare'

const props = withDefaults(defineProps<{
  /** 仅展示「我的 MCP」，用于个人中心（无需 menu:mcp_management） */
  personalOnly?: boolean
  /** 深链落点：收到分享的通知会带 mcp_tab=received 直接落到对应二级页 */
  initialPersonalMenu?: McpPersonalMenuKey
}>(), {
  personalOnly: false,
  initialPersonalMenu: 'mine',
})

const router = useRouter()
const route = useRoute()
const { isAdmin, hasPermission } = useUser()
const { showToast } = useToast()

// 「我的 MCP」里的二级菜单：我的 MCP / 收到的分享 / 我的分享
const normalizePersonalMenu = (value?: string): McpPersonalMenuKey =>
  value === 'received' || value === 'sent' || value === 'platform' ? value : 'mine'
const resolvePersonalMenu = (): McpPersonalMenuKey =>
  normalizePersonalMenu(String(route.query.mcp_tab || '') || props.initialPersonalMenu)
const mcpMenu = ref<McpPersonalMenuKey>(resolvePersonalMenu())

/**
 * 「个人 MCP」左侧栏是否收起。
 *
 * 与「我的技能」一致：默认收起成 64px 图标条，把空间让给右侧的调用概览 + 服务列表。
 * 存过 '0'（展开）的老用户保持展开，不强行改掉已有选择。
 */
const MCP_PERSONAL_MENU_COLLAPSED_KEY = 'mcp.personalMenu.collapsed'
const readPersonalMenuCollapsed = (): boolean => {
  try {
    const raw = localStorage.getItem(MCP_PERSONAL_MENU_COLLAPSED_KEY)
    // 读不到（首次进入 / 隐私模式 / 禁用 storage）时按默认收起处理
    return raw === null ? true : raw === '1'
  } catch {
    return true
  }
}
const personalMenuCollapsed = ref(readPersonalMenuCollapsed())
watch(personalMenuCollapsed, (collapsed) => {
  try {
    localStorage.setItem(MCP_PERSONAL_MENU_COLLAPSED_KEY, collapsed ? '1' : '0')
  } catch {
    /* 存不了就算了，不影响当前会话 */
  }
})
const shareDialogServer = ref<{ id: string; server_name: string; sse_url: string } | null>(null)
const mcpShareCounts = ref({ received_pending: 0, sent_pending: 0, sent_total: 0 })
// 默认落点仍是「我的 MCP」：平台 MCP 页签对所有登录用户开放，但只读。
// 非管理员进页面先看到自己的服务，想去浏览平台服务再点页签。
const activeScope = ref<'global' | 'personal' | 'audit' | 'changes'>(
  props.personalOnly || !isAdmin.value ? 'personal' : 'global',
)
const registryRef = ref<InstanceType<typeof McpServerRegistry> | null>(null)

/**
 * 兜底：非管理员不能停在「审计日志」「定义变更」上。
 *
 * 这两个页签本来就是 admin-only（面板里也带 isAdmin 守卫）；用户信息是异步注入的，
 * 角色也可能在别的标签页被改掉，少了这道兜底，页面会停在一个既不渲染面板、
 * 也不渲染服务列表的空白区域上。
 */
watch(isAdmin, (admin) => {
  if (admin) return
  if (activeScope.value === 'audit' || activeScope.value === 'changes') {
    activeScope.value = 'global'
  }
}, { immediate: true })

// 平台 MCP 与我的 MCP 数量计数
const serverCounts = ref<{
  global: number
  personal: number
}>({
  global: 0,
  personal: 0,
})

const fetchServerCounts = async () => {
  try {
    // 平台 MCP 列表对登录用户开放（后端按登录身份脱敏），两个页签的角标都直接取真实数量。
    const [globalRes, personalRes] = await Promise.allSettled([
      axios.get('/api/portal/mcp/servers', { params: { scope: 'global' } }),
      axios.get('/api/portal/mcp/servers', { params: { scope: 'personal' } }),
    ])
    if (globalRes.status === 'fulfilled' && Array.isArray(globalRes.value.data)) {
      serverCounts.value.global = globalRes.value.data.length
    }
    if (personalRes.status === 'fulfilled' && Array.isArray(personalRes.value.data)) {
      serverCounts.value.personal = personalRes.value.data.length
    }
  } catch (err) {
    console.error('获取 MCP 计数失败', err)
  }
}

const handleServerCountChanged = (payload: { scope: 'global' | 'personal'; count: number }) => {
  if (payload.scope === 'global' || payload.scope === 'personal') {
    serverCounts.value[payload.scope] = payload.count
  }
}

const fetchMcpShareCounts = async () => {
  try {
    const response = await axios.get('/api/portal/mcp/shares/summary')
    const data = response.data?.data || {}
    mcpShareCounts.value = {
      received_pending: Number(data.received_pending || 0),
      sent_pending: Number(data.sent_pending || 0),
      sent_total: Number(data.sent_total || 0),
    }
  } catch (err) {
    console.warn('获取 MCP 分享计数失败', err)
  }
}

/** 分享 / 接受 / 拒绝后统一刷新：角标 + 顶部「我的 MCP」数量 */
const handleShareUpdated = async () => {
  await Promise.all([fetchMcpShareCounts(), fetchServerCounts()])
}

/** 弹窗刚发完：只刷计数，弹窗留着展示「已分享给 N 人」 */
const handleShareSent = async () => {
  await Promise.all([fetchMcpShareCounts(), fetchServerCounts()])
}

/** 从「收到的分享」跳回「我的 MCP」，并选中刚安装的那条 */
const openInstalledServer = async (serverId: string) => {
  mcpMenu.value = 'mine'
  await nextTick()
  const focused = await registryRef.value?.focusServer(serverId)
  if (focused === false) {
    showToast('这条 MCP 已经不在了，可能你之前把它删掉了', 'warning')
  }
  void fetchServerCounts()
}

watch(
  () => [String(route.query.mcp_tab || ''), props.initialPersonalMenu],
  () => {
    mcpMenu.value = resolvePersonalMenu()
  },
)

onMounted(() => {
  void fetchServerCounts()
  void fetchMcpShareCounts()
})

// 流程指引横幅状态与持久化
const MCP_FLOW_GUIDE_KEY = 'nanzi_mcp_flow_guide_dismissed'
const showMcpFlowGuide = ref(localStorage.getItem(MCP_FLOW_GUIDE_KEY) !== 'true')

const handleCloseFlowGuide = () => {
  showMcpFlowGuide.value = false
}

const handleDismissFlowGuide = () => {
  showMcpFlowGuide.value = false
  localStorage.setItem(MCP_FLOW_GUIDE_KEY, 'true')
}

const restoreMcpFlowGuide = () => {
  localStorage.removeItem(MCP_FLOW_GUIDE_KEY)
  showMcpFlowGuide.value = true
}

// 规范与全流程指引大弹窗
const showHelp = ref(false)
const activeHelpTab = ref<'flow' | 'protocols' | 'security'>('flow')

const openAddFromGuide = async (mode: 'manual' | 'json') => {
  // 只读用户被引导进新建向导只会白填一遍表单，最后在 POST /servers 上撞 403：
  // 直接在入口把权限缺口说清楚，与注册表里 canCreateMcp 收敛「添加」按钮同一口径。
  if (!hasPermission('element:mcp_management:create')) {
    showToast('没有创建 MCP 服务的权限', 'warning')
    return
  }
  // 处于只读「平台 MCP」、或停留在审计/变更/分享等非「我的 MCP」子视图时，
  // 自动切回「我的 MCP」再打开新建向导（与技能工作台保持同一口径，避免点按钮无反应或提交撞 403）。
  const needSwitchToPersonal =
    (!isAdmin.value && activeScope.value === 'global')
    || activeScope.value === 'audit'
    || activeScope.value === 'changes'
    || (activeScope.value === 'personal' && mcpMenu.value !== 'mine')
  if (needSwitchToPersonal) {
    activeScope.value = 'personal'
    mcpMenu.value = 'mine'
    await nextTick()
  }
  registryRef.value?.openAddModal(mode)
}

const handleBannerAction = (action: 'add' | 'marketplace') => {
  if (action === 'add') {
    void openAddFromGuide('manual')
  } else if (action === 'marketplace') {
    void openAddFromGuide('json')
  }
}
</script>

<template>
  <div
    class="flex flex-col space-y-4"
    :class="[
      personalOnly ? 'min-h-0' : 'h-full overflow-hidden px-3 pt-2.5 sm:px-0 sm:pt-0',
      'max-md:space-y-2.5',
    ]"
  >
    <!-- Header：标题 + 徽章一行。
         独立页在移动端整块隐藏（页面名已在手机顶栏，重复大标题纯占高度）。产品口径：
         手机端不提供「设计规范」与「显示指引」入口——流程指引横幅关掉后要恢复，
         请在桌面端操作；个人中心复用（personalOnly）时 header 始终显示。 -->
    <div
      class="flex-shrink-0 flex-col gap-1"
      :class="personalOnly ? 'flex' : 'hidden md:flex'"
    >
      <div class="flex min-w-0 flex-wrap items-center gap-2 sm:gap-3">
        <h1
          class="font-bold tracking-tight text-gray-900 dark:text-white"
          :class="personalOnly ? 'text-lg sm:text-xl' : 'text-xl sm:text-2xl'"
        >
          {{ personalOnly ? '我的 MCP' : 'MCP 工具集' }}
        </h1>

        <!-- ? 规范与指引大弹窗按钮 -->
        <button
          type="button"
          class="hidden sm:flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-800 dark:hover:text-gray-300 cursor-pointer"
          title="MCP 设计规范与全流程指引"
          @click="showHelp = true"
        >
          <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093M12 17h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
        </button>

        <!-- 恢复顶部指引常驻按钮 -->
        <button
          v-if="!showMcpFlowGuide && !personalOnly"
          type="button"
          class="hidden sm:inline shrink-0 whitespace-nowrap text-xs font-medium text-gray-500 underline-offset-2 transition-colors hover:text-primary hover:underline cursor-pointer dark:text-gray-400"
          title="重新展开 MCP 全流程指引"
          @click="restoreMcpFlowGuide"
        >
          <span class="whitespace-nowrap">显示指引</span>
        </button>

        <span
          v-if="!personalOnly"
          class="inline-flex items-center rounded-full bg-primary/5 px-2.5 py-0.5 text-xs font-semibold text-primary-dark dark:bg-primary-dark/30 dark:text-primary-hover"
        >
          Model Context Protocol
        </span>
        <span
          v-else
          class="inline-flex items-center rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300"
        >
          个人私有
        </span>
      </div>
    </div>

    <!-- MCP 5 步全生命周期指引横幅 -->
    <div v-if="showMcpFlowGuide && !personalOnly" class="flex-shrink-0">
      <McpFlowGuideBanner
        @action="handleBannerAction"
        @close="handleCloseFlowGuide"
        @dismiss="handleDismissFlowGuide"
      />
    </div>

    <!-- Scope Tab：个人中心模式下隐藏平台/个人切换；平台页签对登录用户开放（无写权限时只读） -->
    <div
      v-if="!personalOnly"
      class="flex flex-shrink-0 items-center overflow-x-auto border-b border-gray-200 [scrollbar-width:none] dark:border-gray-800 [&::-webkit-scrollbar]:hidden"
    >
      <button
        id="tab-global-mcp"
        type="button"
        @click="activeScope = 'global'"
        class="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-xs font-medium transition-colors md:gap-2 md:px-4 md:py-2.5 md:text-sm"
        :class="activeScope === 'global' ? 'border-primary font-semibold text-primary dark:border-primary dark:text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'"
      >
        <svg class="h-3.5 w-3.5 md:h-4 md:w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7.5 21 3 16.5m0 0L7.5 12M3 16.5h13.5m0-13.5L21 7.5m0 0L16.5 12M21 7.5H7.5" />
        </svg>
        <span>平台 MCP</span>
        <span
          class="inline-flex items-center justify-center rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums transition-colors md:px-2 md:text-xs"
          :class="activeScope === 'global' ? 'bg-primary/10 text-primary dark:bg-primary-dark/50 dark:text-primary-hover' : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400'"
        >
          {{ serverCounts.global }}
        </span>
      </button>
      <button
        id="tab-personal-mcp"
        type="button"
        @click="activeScope = 'personal'"
        class="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-xs font-medium transition-colors md:gap-2 md:px-4 md:py-2.5 md:text-sm"
        :class="activeScope === 'personal' ? 'border-primary font-semibold text-primary dark:border-primary dark:text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'"
      >
        <svg class="h-3.5 w-3.5 md:h-4 md:w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
        </svg>
        <span>我的 MCP</span>
        <span
          class="inline-flex items-center justify-center rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums transition-colors md:px-2 md:text-xs"
          :class="activeScope === 'personal' ? 'bg-primary/10 text-primary dark:bg-primary-dark/50 dark:text-primary-hover' : 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400'"
        >
          {{ serverCounts.personal }}
        </span>
      </button>
      <button
        v-if="isAdmin"
        id="tab-audit-logs"
        type="button"
        @click="activeScope = 'audit'"
        class="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-xs font-medium transition-colors md:gap-2 md:px-4 md:py-2.5 md:text-sm"
        :class="activeScope === 'audit' ? 'border-primary font-semibold text-primary dark:border-primary dark:text-primary' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'"
      >
        <svg class="h-3.5 w-3.5 md:h-4 md:w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
        </svg>
        审计日志
      </button>
      <!-- 定义变更：跨服务看「这周远端改了什么」，与单个服务抽屉互补 -->
      <button
        v-if="isAdmin"
        id="tab-definition-changes"
        type="button"
        @click="activeScope = 'changes'"
        class="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-xs font-medium transition-colors md:gap-2 md:px-4 md:py-2.5 md:text-sm"
        :class="activeScope === 'changes' ? 'border-violet-600 font-semibold text-violet-600 dark:border-violet-400 dark:text-violet-400' : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'"
      >
        <svg class="h-3.5 w-3.5 md:h-4 md:w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 2m6-2a9 9 0 11-18 0 9 9 0 0118 0z" />
        </svg>
        <span>定义变更</span>
      </button>
    </div>

    <!-- 只读提示条：非管理员能看平台 MCP 但不能改（维护平台服务需要管理员角色） -->
    <div
      v-if="!personalOnly && !isAdmin && activeScope === 'global'"
      class="flex flex-shrink-0 items-center gap-2 rounded-xl border border-amber-200/70 bg-amber-50/70 px-3 py-2 dark:border-amber-500/30 dark:bg-amber-500/10"
    >
      <span
        class="inline-flex shrink-0 items-center rounded border border-amber-300/70 bg-white/70 px-1.5 py-0.5 text-[10px] font-bold text-amber-700 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300"
      >
        只读
      </span>
      <p class="min-w-0 text-[11px] leading-snug text-amber-800 dark:text-amber-200">
        平台 MCP 为只读，维护请联系管理员。可以浏览服务与工具清单，新建 / 编辑 / 启停 / 同步 / 发布等入口已隐藏。
      </p>
    </div>

    <!-- 普通用户在「我的 MCP」（含个人中心 / 嵌入弹窗 personalOnly）下把二级视图提到顶部，内容区全宽 -->
    <McpPersonalMenu
      v-if="!isAdmin && activeScope === 'personal'"
      variant="tabs"
      class="mb-2 flex-shrink-0"
      :active="mcpMenu"
      :counts="mcpShareCounts"
      @select="mcpMenu = $event"
    />

    <!-- 主体区域：个人中心随页面滚动；控制台保留定高裁剪 -->
    <div
      class="flex flex-col"
      :class="personalOnly ? 'min-h-[28rem]' : 'min-h-0 flex-1 overflow-hidden'"
    >
      <McpAuditLogTab v-if="activeScope === 'audit' && isAdmin" />

      <!-- 定义变更：只对管理员开放（探测与应用都需要 sync 权限，且影响全平台智能体） -->
      <McpDefinitionChangesTab
        v-else-if="activeScope === 'changes' && isAdmin"
        class="min-h-0 flex-1"
      />

      <!-- 我的 MCP：与「我的技能」同构，左侧二级菜单 + 三块内容 -->
      <div v-else-if="activeScope === 'personal'" class="flex min-h-0 flex-1 flex-col gap-2 md:flex-row md:gap-4">
        <McpPersonalMenu
          v-if="isAdmin"
          variant="aside"
          :active="mcpMenu"
          :counts="mcpShareCounts"
          :collapsed="personalMenuCollapsed"
          @select="mcpMenu = $event"
          @toggle-collapsed="personalMenuCollapsed = !personalMenuCollapsed"
        />
        <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
          <McpPersonalMenu
            v-if="isAdmin"
            variant="chips"
            class="shrink-0"
            :active="mcpMenu"
            :counts="mcpShareCounts"
            @select="mcpMenu = $event"
          />
          <McpCallSummary v-if="mcpMenu === 'mine'" class="shrink-0" />
          <McpServerRegistry
            v-if="mcpMenu === 'mine'"
            ref="registryRef"
            scope="personal"
            class="min-h-0 flex-1"
            @server-count-changed="handleServerCountChanged"
            @share-server="shareDialogServer = $event"
          />
          <ReceivedMcpSharesPanel
            v-else-if="mcpMenu === 'received'"
            class="min-h-0 flex-1"
            @updated="handleShareUpdated"
            @go-mine="openInstalledServer"
          />
          <SentMcpSharesPanel
            v-else-if="mcpMenu === 'sent'"
            class="min-h-0 flex-1"
            @updated="handleShareUpdated"
            @open-mine="mcpMenu = 'mine'"
          />
          <!-- 平台服务：普通用户在别处看不到它们，这里给他们绑自己凭据的地方 -->
          <PlatformMcpCredentialPanel v-else-if="mcpMenu === 'platform'" />
        </div>
      </div>

      <!-- 平台 MCP：登录即可查看；写权限由注册表内部 canSave（平台服务需 admin）继续收口 -->
      <McpServerRegistry
        v-else
        ref="registryRef"
        :key="activeScope"
        scope="global"
        @server-count-changed="handleServerCountChanged"
      />
    </div>

    <!-- 分享个人 MCP：选接收人 + 是否携带凭证 + 附言 -->
    <McpShareDialog
      :visible="!!shareDialogServer"
      :server="shareDialogServer"
      @close="shareDialogServer = null"
      @sent="handleShareSent"
    />

    <!-- MCP 设计规范与全流程指引 Modal -->
    <Teleport to="body">
      <div v-if="showHelp" class="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" @click.self="showHelp = false">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-5xl h-[85vh] flex flex-col overflow-hidden border border-gray-100 animate-fade-in-up">
          <!-- Header -->
          <div class="p-6 border-b border-gray-100 flex justify-between items-center bg-primary/5">
            <div class="flex items-center gap-3">
               <div class="w-10 h-10 rounded-xl bg-primary text-white flex items-center justify-center shadow-md shadow-primary/30" style="background-color: #4f46e5; color: #ffffff;">
                  <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M11 4a2 2 0 114 0v1a1 1 0 001 1h3a1 1 0 011 1v3a1 1 0 01-1 1h-1a2 2 0 100 4h1a1 1 0 011 1v3a1 1 0 01-1 1h-3a1 1 0 01-1-1v-1a2 2 0 10-4 0v1a1 1 0 01-1 1H7a1 1 0 01-1-1v-3a1 1 0 00-1-1H4a2 2 0 110-4h1a1 1 0 001-1V7a1 1 0 011-1h3a1 1 0 001-1V4z"/></svg>
               </div>
               <div>
                 <h2 class="text-xl font-bold text-gray-900">MCP 工具集设计规范与全流程指引</h2>
                 <p class="text-xs text-gray-500 font-medium mt-0.5">Model Context Protocol 开放生态集成，从服务接入、自发现探活到多智能体装配调用。</p>
               </div>
            </div>
            <div class="flex items-center gap-3">
              <button
                v-if="!showMcpFlowGuide"
                type="button"
                @click="restoreMcpFlowGuide"
                class="inline-flex items-center gap-1 text-xs font-medium text-primary-dark bg-primary/10 hover:bg-primary/20 px-3 py-1.5 rounded-lg transition-colors cursor-pointer"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/></svg>
                <span>恢复顶部流程提示</span>
              </button>
              <button @click="showHelp = false" class="text-gray-400 hover:text-gray-600 transition-colors cursor-pointer">
                <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
              </button>
            </div>
          </div>

          <!-- Tabs -->
          <div class="flex overflow-x-auto border-b border-gray-200 bg-white px-4 [scrollbar-width:none] md:px-6 [&::-webkit-scrollbar]:hidden">
             <button 
               v-for="tab in ['flow', 'protocols', 'security']" 
               :key="tab"
               @click="activeHelpTab = tab as any"
               class="shrink-0 whitespace-nowrap px-3 py-2.5 text-xs font-medium border-b-2 transition-colors cursor-pointer md:px-4 md:py-3 md:text-sm"
               :class="activeHelpTab === tab ? 'border-primary text-primary-dark' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'"
             >
               {{ tab === 'flow' ? '全流程指引 (Workflow)' :
                  tab === 'protocols' ? '连接协议与生态规范 (Protocols)' : '安全隔离与作用域 (Scope & Security)' }}
             </button>
          </div>

          <!-- Content -->
          <div class="flex-1 overflow-y-auto p-6 sm:p-8 bg-gray-50/50">
             <!-- Tab 1: Workflow Flow -->
             <div v-if="activeHelpTab === 'flow'" class="space-y-6 max-w-4xl mx-auto">
                <div class="bg-gradient-to-r from-primary/5 to-primary/5 border-l-4 border-primary p-4 rounded-r-xl shadow-2xs">
                   <h3 class="font-bold text-primary-dark mb-1">MCP 5 步全生命周期接入体系</h3>
                   <p class="text-xs text-primary-dark leading-relaxed">
                      Model Context Protocol (MCP) 是标准化的外部工具开放协议。接入服务后平台自动发起 tools/list 自发现，可在线沙箱调试并在智能体中心一键挂载。
                   </p>
                </div>

                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                   <!-- Step 1 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">1</span>
                            <h4 class="font-bold text-gray-900 text-sm">服务登记与生态安装</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            支持接入 SSE 或 Streamable HTTP 远程服务，或粘贴包含 URL 的 JSON 配置；可直接从生态市场一键安装官方精选服务。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex items-center justify-end gap-2">
                         <button
                            type="button"
                            @click="showHelp = false; openAddFromGuide('manual')"
                            class="text-xs text-primary hover:text-primary-dark font-bold cursor-pointer"
                         >
                            新增服务 &rarr;
                         </button>
                      </div>
                   </div>

                   <!-- Step 2 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">2</span>
                            <h4 class="font-bold text-gray-900 text-sm">探活发现与工具同步</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            系统自动发起 tools/list 协议握手，提取工具名称、描述与 JSON Schema 入参定义；支持随时点击刷新保持最新。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end text-xs text-gray-400">
                         服务列表中点击「刷新工具」
                      </div>
                   </div>

                   <!-- Step 3 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">3</span>
                            <h4 class="font-bold text-gray-900 text-sm">在线测试与参数调试</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            在服务卡片中点击工具「测试」按钮进入内置调试台，输入实参实时触发 MCP 执行并观测原始报文返回。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end text-xs text-gray-400">
                         服务卡片中点击「测试」按钮
                      </div>
                   </div>

                   <!-- Step 4 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-primary text-white flex items-center justify-center text-xs font-bold">4</span>
                            <h4 class="font-bold text-gray-900 text-sm">范围隔离与权限分配</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            区分「平台公开 MCP」（全员共享，管理员维护）与「我的 MCP」（个人私有专属）；在角色管理中细粒度下发维护权限。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end">
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/roles')"
                            class="text-xs text-primary hover:text-primary-dark font-medium cursor-pointer"
                         >
                            前往角色管理 &rarr;
                         </button>
                      </div>
                   </div>

                   <!-- Step 5 -->
                   <div class="bg-white p-5 rounded-xl border border-gray-200 shadow-sm flex flex-col justify-between md:col-span-2">
                      <div>
                         <div class="flex items-center gap-2 mb-2">
                            <span class="w-6 h-6 rounded-full bg-amber-600 text-white flex items-center justify-center text-xs font-bold">5</span>
                            <h4 class="font-bold text-gray-900 text-sm">智能体挂载与协同调用</h4>
                         </div>
                         <p class="text-xs text-gray-500 leading-relaxed">
                            前往「智能体中心」在目标智能体版本装配中勾选已启用的 MCP 服务；智能体在对话中自主调度 MCP 完成复杂操作。
                         </p>
                      </div>
                      <div class="mt-4 pt-3 border-t border-gray-100 flex justify-end">
                         <button
                            type="button"
                            @click="showHelp = false; router.push('/dashboard/agent-management')"
                            class="text-xs text-amber-600 hover:text-amber-800 font-medium cursor-pointer"
                         >
                            前往智能体中心挂载 &rarr;
                         </button>
                      </div>
                   </div>
                </div>
             </div>

             <!-- Tab 2: Protocols -->
             <div v-else-if="activeHelpTab === 'protocols'" class="space-y-4 max-w-4xl mx-auto">
                <div class="bg-white p-6 rounded-2xl border border-gray-200 shadow-sm space-y-4 text-sm text-gray-600 leading-relaxed">
                   <h4 class="font-bold text-gray-900 text-base">MCP 协议连接模式与生态规范</h4>
                   <div class="space-y-3 text-xs">
                      <div class="p-3.5 bg-primary/5 rounded-xl border border-primary/10 space-y-1">
                         <span class="font-bold text-primary-dark text-sm">1. SSE 远程服务传输（Server-Sent Events）</span>
                         <p class="text-gray-600 leading-relaxed">适用于部署在独立 Docker 容器或云服务上的 MCP Server（例如 <code>http://mcp-server:8000/sse</code>）。支持自定义 Header 鉴权与长连接流式响应。</p>
                      </div>
                      <div class="p-3.5 bg-primary/5 rounded-xl border border-primary/10 space-y-1">
                         <span class="font-bold text-primary-dark text-sm">2. Streamable HTTP 远程服务传输</span>
                         <p class="text-gray-600 leading-relaxed">适用于提供 MCP HTTP 端点的云服务或网关（例如 <code>https://example.com/mcp</code>）。系统会自动探测协议，并通过 HTTP 请求完成初始化、工具发现和调用；支持自定义 Header 鉴权。</p>
                      </div>
                      <div class="p-3.5 bg-primary/5 rounded-xl border border-primary/10 space-y-1">
                         <span class="font-bold text-primary-dark text-sm">3. JSON 配置粘贴</span>
                         <p class="text-gray-600 leading-relaxed">支持粘贴 Claude Desktop / VSCode 的标准 <code>mcpServers</code> JSON 配置，提取其中第一个包含 URL 的服务地址与请求头；纯 Stdio 配置（仅 command/args）暂不支持。</p>
                      </div>
                   </div>
                </div>
             </div>

             <!-- Tab 3: Security & Scope -->
             <div v-else-if="activeHelpTab === 'security'" class="space-y-4 max-w-4xl mx-auto">
                <div class="bg-white p-6 rounded-2xl border border-gray-200 shadow-sm space-y-4 text-sm text-gray-600 leading-relaxed">
                   <h4 class="font-bold text-gray-900 text-base">安全隔离与作用域（Scope）规则</h4>
                   <div class="space-y-3 text-xs">
                      <div class="p-3.5 bg-gray-50 rounded-xl border border-gray-200 space-y-1">
                         <span class="font-bold text-gray-900">平台 MCP（Global Scope）</span>
                         <p class="text-gray-600">全局公共服务，由系统管理员统一维护。所有获得智能体使用权限的用户均可基于智能体调用该服务中的已发布工具。</p>
                      </div>
                      <div class="p-3.5 bg-gray-50 rounded-xl border border-gray-200 space-y-1">
                         <span class="font-bold text-gray-900">我的 MCP（Personal Scope）</span>
                         <p class="text-gray-600">个人私有专属服务，服务名称带专属前缀隔离，仅限本人在个人会话与私有智能体中挂载，确保私密密钥不外泄。</p>
                      </div>
                      <div class="p-3.5 bg-gray-50 rounded-xl border border-gray-200 space-y-1">
                         <span class="font-bold text-gray-900">工具级发布状态（Publish Status）</span>
                         <p class="text-gray-600">服务端探测到的工具默认需处于「已发布」状态方可在对话中被大模型检索和调用；支持一键下线特定高危工具。</p>
                      </div>
                   </div>
                </div>
             </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
