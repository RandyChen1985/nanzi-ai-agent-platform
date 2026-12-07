import { createRouter, createWebHistory } from 'vue-router'
import { getSnapshotLandingPath } from '../composables/useNavigation'
import { getCachedUiMode, getCachedUiModeBlocked, resolveInitialUiMode } from '../composables/useUiMode'
import { isUserModeReachable } from '../constants/userModeMenu'
import { clearUserSession } from '../utils/userSession'
import {
  clearChunkRecoveryFallback,
  isDynamicImportChunkError,
  notifyChunkRecoveryFallback,
  recoverFromChunkError,
} from '../utils/chunkLoadRecovery'

// 这四个页面此前是**静态** import，等于把整套管理后台（Dashboard 及其依赖）打进
// 首屏主包——第三方站点嵌入的 `/embed/*` 挂件也得先下载它。改成路由级懒加载后，
// 首屏只保留路由表本身；管理后台在进入时再按需加载。
const Login = () => import('../views/Login.vue')
const Dashboard = () => import('../views/Dashboard.vue')
const Overview = () => import('../views/Overview.vue')
const NoPermission = () => import('../views/NoPermission.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'Login',
      component: Login,
      meta: { title: '登录' }
    },
    {
      path: '/reset-password',
      name: 'ResetPassword',
      component: () => import('../views/ResetPassword.vue'),
      // public: 重置链接来自邮件，用户此刻必然处于未登录状态；若不加 public，
      // 守卫会把他重定向到登录页，链接就永远无法使用。
      meta: { public: true, title: '重置密码' }
    },
    {
      // 公开分享页：访客无需登录，凭链接里的 shareId 走裸 axios 访客接口。
      // 设密分享由页面自己渲染密码卡片，不涉及门户登录态。
      path: '/share/:shareId',
      name: 'shared-conversation',
      component: () => import('../views/SharedConversation.vue'),
      meta: { public: true, title: '会话分享' }
    },
    {
      // 公开的文件分享页：路径更短（`/s/xxx`），因为文件链接经常被贴进聊天软件与工单，
      // 越短越不容易被换行截断。下载接口是 `FileResponse`，页面只负责「验密码 → 触发下载」。
      path: '/s/:shareId',
      name: 'shared-file',
      component: () => import('../views/SharedFile.vue'),
      meta: { public: true, title: '文件分享' }
    },
    {
      path: '/no-permission',
      name: 'NoPermission',
      component: NoPermission,
      meta: { title: '无权限' }
    },
    {
      path: '/embed',
      component: () => import('../layouts/EmbedLayout.vue'),
      children: [
        {
          path: 'chat',
          name: 'EmbedChat',
          component: () => import('../views/EmbedChat.vue'),
          meta: { public: true, title: '嵌入式对话' } 
        },
        {
          // 供第三方 iframe 嵌入的个人中心，内容与 /dashboard/personal 一致，
          // 仅去掉 Dashboard 的顶部 header（面包屑）与左侧边栏。
          // public: 与 /embed/chat 同口径——凭据由 iframe 自行携带
          //（先走 /embed/chat 兑换 ticket 拿到 embed_session Cookie，再打开本页），
          // 因此不能依赖门户 localStorage 快照，否则第三方场景会被守卫弹到登录页。
          path: 'personal',
          name: 'EmbedPersonal',
          component: () => import('../views/EmbedPersonal.vue'),
          meta: { public: true, title: '嵌入式个人中心' }
        }
      ]
    },
    {
      path: '/dashboard',
      component: Dashboard,
      children: [
        {
          path: '',
          name: 'Overview',
          component: Overview,
          meta: { title: '概览', perm: 'menu:dashboard' }
        },
        {
          path: 'users',
          name: 'Users',
          component: () => import('../views/Users.vue'),
          meta: { perm: 'menu:system:users', title: '用户管理' }
        },
        {
          path: 'roles',
          name: 'Roles',
          component: () => import('../views/Roles.vue'),
          meta: { perm: 'menu:system:roles', title: '角色管理' }
        },
        {
          path: 'departments',
          name: 'DepartmentManagement',
          component: () => import('../views/DepartmentManagement.vue'),
          meta: { perm: 'menu:system:departments', title: '部门管理' }
        },
        {
          path: 'system',
          name: 'System',
          component: () => import('../views/SystemConfig.vue'),
          meta: { perm: 'menu:system:config', title: '系统配置' }
        },
        {
          path: 'secrets',
          name: 'AdminSecretCenter',
          component: () => import('../views/AdminSecretCenter.vue'),
          meta: { perm: 'menu:system:credentials', title: '凭据中心' }
        },
        {
          path: 'menus',
          name: 'MenuManagement',
          component: () => import('../views/MenuManagement.vue'),
          meta: { perm: 'menu:system:menus', title: '菜单管理' }
        },
        {
          // 外链菜单的内嵌容器。URL 由菜单表决定，因此这里不设静态 meta.perm：
          // 可见性已由 GET /menus/nav 过滤，页面再从导航树里反查地址（查不到就不渲染 iframe）。
          path: 'external/:code',
          name: 'ExternalMenu',
          component: () => import('../views/ExternalMenuView.vue'),
          meta: { title: '外链菜单' }
        },
        {
          path: 'audit',
          name: 'Audit',
          component: () => import('../views/AuditLogs.vue'),
          meta: { perm: 'menu:system:audit', title: '审计日志' }
        },
        {
          path: 'token-stats',
          name: 'TokenStats',
          component: () => import('../views/TokenStats.vue'),
          meta: { perm: 'menu:token_stats', title: 'Token 统计' }
        },
        {
          path: 'chat-logs',
          name: 'ChatLogs',
          component: () => import('../views/ChatLogs.vue'),
          meta: { perm: 'menu:chat_logs', title: '聊天日志' }
        },
        {
          path: 'playground',
          name: 'Playground',
          component: () => import('../views/Playground.vue'),
          meta: { perm: 'menu:playground', title: '接口调试台' }
        },
        {
          path: 'agent-debug',
          name: 'AgentDebug',
          component: () => import('../views/AgentDebug.vue'),
          meta: { perm: 'menu:agent_debug', title: '智能体调试' }
        },
        {
          path: 'widget-debug',
          name: 'WidgetDebugger',
          component: () => import('../views/WidgetDebugger.vue'),
          meta: { perm: 'menu:widget_debug', title: '组件调试台' }
        },
        {
          path: 'workbench',
          name: 'PersonalWorkbench',
          component: () => import('../views/PersonalWorkbench.vue'),
          meta: { title: '我的工作台' }
        },
        {
          // 应用中心：与工作台同口径——不挂 meta.perm，登录即可进（原型目录）。
          path: 'app-center',
          name: 'AppCenter',
          component: () => import('../views/AppCenter.vue'),
          meta: { title: '应用中心' }
        },
        {
          path: 'app-center-admin',
          name: 'AppCenterAdmin',
          component: () => import('../views/AppCenterAdmin.vue'),
          meta: { perm: 'menu:app_center_admin', title: '应用管理' }
        },
        {
          path: 'app-center-admin/:appId',
          name: 'AppCenterAdminDetail',
          component: () => import('../views/AppCenterAdminDetail.vue'),
          meta: { perm: 'menu:app_center_admin', title: '应用配置' },
        },
        {
          path: 'app-center-onboard',
          name: 'AppCenterOnboard',
          component: () => import('../views/AppCenterOnboard.vue'),
          meta: { title: '开发者入驻' },
        },
        {
          path: 'app-center-publish',
          name: 'AppCenterPublish',
          component: () => import('../views/AppCenterPublish.vue'),
          meta: { title: '发布应用' },
        },
        {
          path: 'apps/approval',
          name: 'AppApproval',
          component: () => import('../views/apps/ApprovalApp.vue'),
          meta: { title: '审批中心' }
        },
        {
          // 只读样板（ADR P0-0 / D2）：通道②接线前专用壳，须在 :slug 之前注册
          path: 'apps/expense',
          name: 'AppExpenseAnalysis',
          component: () => import('../views/apps/ExpenseAnalysisApp.vue'),
          meta: { title: '费用分析' }
        },
        {
          path: 'apps/:slug',
          name: 'AppStub',
          component: () => import('../views/apps/AppStub.vue'),
          meta: { title: '场景应用' }
        },
        {
          // 只读概览刻意不挂 meta.perm：被授权访问单个知识库的普通用户
          // 没有知识库/元数据管理菜单权限，挂上就会被路由守卫弹回去。
          path: 'resource-square/knowledge/:datasetId',
          name: 'ResourceSquareKnowledge',
          component: () => import('../views/ResourceSquareKnowledge.vue'),
          meta: { title: '知识库概览' }
        },
        {
          path: 'resource-square/datasets/:id',
          name: 'ResourceSquareDataset',
          component: () => import('../views/ResourceSquareDataset.vue'),
          meta: { title: '数据集概览' }
        },
        {
          path: 'personal',
          name: 'PersonalCenter',
          component: () => import('../views/PersonalCenter.vue'),
          meta: { title: '个人中心' }
        },
        {
          path: 'metadata',
          name: 'Metadata',
          component: () => import('../views/MetadataDatasets.vue'),
          meta: { perm: 'menu:metadata', title: '元数据管理' }
        },
        {
          path: 'metadata/:id',
          name: 'MetadataTables',
          component: () => import('../views/MetadataTables.vue'),
          meta: { perm: 'menu:metadata', title: '表详情' }
        },
        {
          path: 'metadata-permissions',
          name: 'MetadataPermissionOverview',
          component: () => import('../views/MetadataPermissionOverview.vue'),
          meta: { perm: 'menu:metadata', title: '权限总览' }
        },
        {
          path: 'data-sources',
          name: 'DataSourceManagement',
          component: () => import('../views/DataSourceManagement.vue'),
          meta: { perm: 'menu:data_sources', title: '数据源管理' }
        },
        {
          path: 'agent-management',
          name: 'AgentManagement',
          component: () => import('../views/AgentManagement.vue'),
          // userModeAllowed：用户模式下跳过这个 perm（三项是浏览性质，数据边界在页面内）；
          // 专业模式仍按 menu:* 控制。见守卫里的注释。
          meta: { perm: 'menu:agent_management', userModeAllowed: true, title: '智能体中心' }
        },
        {
          path: 'scenario-templates',
          name: 'ScenarioTemplates',
          component: () => import('../views/ScenarioTemplates.vue'),
          meta: { perm: 'menu:ai_chat', title: '场景模板' }
        },
        {
          path: 'scenario-templates/:templateId',
          name: 'ScenarioTemplateDetail',
          component: () => import('../views/ScenarioTemplateDetail.vue'),
          meta: { perm: 'menu:ai_chat', title: '模板详情' }
        },
        {
          path: 'scenario-templates/:templateId/install',
          name: 'ScenarioTemplateInstall',
          component: () => import('../views/ScenarioTemplateInstall.vue'),
          meta: { perm: 'menu:agent_management', title: '交付向导' }
        },
        {
          path: 'examples',
          name: 'ExampleManagement',
          component: () => import('../views/ExampleManagement.vue'),
          meta: { perm: 'menu:chatbi_examples', title: '案例集管理' }
        },
        {
          path: 'knowledge-bases',
          name: 'KnowledgeBaseManagement',
          component: () => import('../views/KnowledgeBaseManagement.vue'),
          meta: { perm: 'menu:knowledge_management', title: '知识库管理' }
        },
        {
          // 用户模式「工作空间」：读写的是当前用户自己的 AI 工作目录，
          // 不需要知识库或任务中心的菜单权限。挂载到会话的能力只在聊天抽屉里，这里没有。
          path: 'workspace',
          name: 'WorkspaceManage',
          component: () => import('../views/WorkspaceManage.vue'),
          meta: { title: '工作空间' }
        },
        {
          path: 'knowledge-retrieval-test',
          name: 'KnowledgeRetrievalTest',
          component: () => import('../views/KnowledgeRetrievalTest.vue'),
          meta: { perm: 'menu:knowledge_retrieval_test', title: '检索测试' }
        },
        {
          path: 'knowledge-metrics',
          name: 'KnowledgeMetrics',
          component: () => import('../views/KnowledgeMetrics.vue'),
          meta: { perm: 'menu:knowledge_metrics', title: '运营分析' }
        },
        {
          path: 'prompts',
          name: 'PromptStudio',
          component: () => import('../views/PromptStudio.vue'),
          meta: { perm: 'menu:prompts', title: '提示词工坊' }
        },
        {
          path: 'skills',
          name: 'SkillsManagement',
          component: () => import('../views/SkillsManagement.vue'),
          meta: { perm: 'menu:skills_management', userModeAllowed: true, title: '技能工作台' }
        },
        {
          path: 'mcp',
          name: 'McpManagement',
          component: () => import('../views/McpManagement.vue'),
          meta: { perm: 'menu:mcp_management', userModeAllowed: true, title: 'MCP 工具集' }
        },
        {
          path: 'plugins',
          name: 'PluginManagement',
          component: () => import('../views/PluginManagement.vue'),
          meta: { perm: 'menu:plugin_management', title: '插件管理' }
        },
        {
          path: 'plugins/:key',
          name: 'PluginManagementDetail',
          component: () => import('../views/PluginManagement.vue'),
          meta: { perm: 'menu:plugin_management', title: '插件详情' }
        },
        {
          path: 'mcp-service',
          name: 'McpServiceDesk',
          component: () => import('../views/McpServiceDesk.vue'),
          meta: { perm: 'menu:mcp_service', title: 'MCP 服务台' }
        },
        {
          path: 'memory',
          name: 'MemoryManagement',
          component: () => import('../views/MemoryManagement.vue'),
          meta: { perm: 'menu:memory_management', title: '记忆工作台' }
        },

        {
          path: 'tasks',
          name: 'TaskCenter',
          component: () => import('../views/TaskCenter.vue'),
          meta: { perm: 'menu:task_center', title: '任务调度台' }
        },
        {
          path: 'event-sources',
          name: 'EventSources',
          component: () => import('../views/EventSources.vue'),
          meta: { perm: 'menu:event_center', title: '事件中心' }
        },
        {
          path: 'event-sources/:id',
          name: 'EventSourceDetail',
          component: () => import('../views/EventSourceDetail.vue'),
          meta: { perm: 'menu:event_center', title: '事件来源详情' }
        },
        {
          path: 'inbound-events',
          name: 'InboundEvents',
          component: () => import('../views/InboundEvents.vue'),
          meta: { perm: 'menu:event_center', title: '入站事件' }
        },
        {
          // 用户模式「定时任务」入口：只列自己的任务，所以刻意不挂 perm。
          // 后端 /api/v1/tasks/ 对非管理员已按 user_id 过滤，切这个入口不会放大可见范围。
          path: 'my-tasks',
          name: 'MyTasks',
          component: () => import('../views/MyTasks.vue'),
          meta: { title: '我的定时任务' }
        },
        {
          path: 'chat',
          name: 'AIChat',
          component: () => import('../views/Chat.vue'),
          meta: { perm: 'menu:ai_chat', title: '智能助手' }
        }
      ]
    },
    {
      path: '/',
      // 用户模式的落地就是「新建任务」：直接进可以开聊的页面，
      // 不绕一层概览再找入口。专业模式保持原有的 /dashboard。
      redirect: () => (getCachedUiMode() === 'user' ? '/dashboard/chat' : '/dashboard')
    }
  ]
})

router.beforeEach((to: any, _from: any, next: any) => {
  // 公开页面（分享页 / 重置密码 / 嵌入页）与登录态无关，必须在读取登录快照前直接放行：
  // 一旦先落到下面的未登录判断，访客会被重定向到登录页，公开链接就永远打不开。
  if (to.meta.public) {
    next()
    return
  }

  const userInfoStr = localStorage.getItem('user_info')
  const isAuthenticated = !!userInfoStr

  if (to.name !== 'Login' && !isAuthenticated) {
    next({ name: 'Login' })
    return
  }

  if (isAuthenticated && to.name !== 'NoPermission' && to.name !== 'Login') {
    try {
      const userInfo = JSON.parse(userInfoStr!)
      
      // Admin bypass
      if (userInfo.role === 'admin') {
        next()
        return
      }

      // 界面模式黑名单：被角色禁用「专业模式」的账号，只能走用户模式能到的页面。
      // 放在权限判断之前——否则手敲地址栏会先按 menu:* 放行、渲染出页面，
      // 再被下面的模式判断踢走，看起来像「页面坏了又好了」。
      //
      // 只拦「禁用专业模式」：禁用用户模式不改变可达页面集合（两种模式复用同一批
      // 页面，用户模式只是简化排布），只需要换侧栏。
      if (
        getCachedUiModeBlocked().includes('pro') &&
        !isUserModeReachable(to.path)
      ) {
        // 这里是强制换到用户模式的落地页，同样不能写死 /dashboard/chat：
        // 缺 menu:ai_chat 的账号会被兜到无权限页（原因见 resolveUserModeHomePath）。
        next(resolveUserModeHomePath(userInfo.permissions?.menus || []))
        return
      }

      const userMenus = userInfo.permissions?.menus || []
      const isPublicWorkbench = to.name === 'PersonalWorkbench'
      // 只读概览是给「被授权但没有对应管理菜单」的账号用的：
      // 它们本来就该由后端按数据权限放行，不能因为没有系统菜单就被挡在守卫外
      const isReadonlySquarePage =
        to.name === 'ResourceSquareDataset' || to.name === 'ResourceSquareKnowledge'
      
      // 1. 本地会话没有任何菜单权限 → 无权限页（「尝试刷新」会重新拉取 /me）
      // 只拦「需要权限码」的页面：个人中心 / 工作空间 / 我的任务等路由没有 meta.perm，
      // 本来就不该用菜单权限把关，否则无菜单账号连改密码的入口都进不去。
      if (userMenus.length === 0 && Boolean(to.meta.perm) && !isPublicWorkbench && !isReadonlySquarePage) {
        next({ name: 'NoPermission' })
        return
      }

      // 2. 缺目标页权限时落到当前用户实际可见的落地页，避免误送无权限页
      const requiredPerm = to.meta.perm
      // 用户模式下，标注 userModeAllowed 的页面（专家 / 技能 / 连接器）不再要求菜单权限：
      // 这三个入口是浏览性质，能列哪些数据由各自接口的资源级过滤决定。
      // 专业模式维持原有口径——没权限就是进不去。
      const userModePass = Boolean(to.meta.userModeAllowed) && resolveInitialUiMode() === 'user'
      if (requiredPerm && !userMenus.includes(requiredPerm) && !userModePass) {
        console.warn(`[Guard] Access denied to ${to.path}. Missing ${requiredPerm}`)
        const fallbackPath = resolveFallbackPath(userMenus)
        if (fallbackPath === to.path) {
          next({ name: 'NoPermission' })
        } else {
          next(fallbackPath)
        }
        return
      }
    } catch (e) {
      // 快照解析失败 = 本地会话已失效，不能只打日志后穿透到末尾的 next()：
      // 那样会跳过上面所有角色 / 模式 / menu:* 检查，把读不出权限的账号直接放行。
      // 这里清掉属于该身份的本地副本（user_info、导航快照等）并回登录页，
      // 让用户重新登录拿一份完好的快照。
      console.error("Router guard parse error", e)
      clearUserSession()
      next({ name: 'Login' })
      return
    }
  }

  next()
})

/**
 * 用户模式的默认落地页。
 *
 * 「智能助手」(/dashboard/chat) 挂着 `menu:ai_chat`：把缺这个权限的账号兜到这里，
 * 下一次进守卫仍会因缺权限被弹走，最终停在无权限页。所以先看快照里到底有没有
 * 该权限，没有就退到「我的工作台」——它在路由表里只有 title、不带任何权限码，
 * 任何登录用户都能进。
 */
const resolveUserModeHomePath = (menus: readonly string[]): string =>
  menus.includes('menu:ai_chat') ? '/dashboard/chat' : '/dashboard/workbench'

/**
 * 兜底落地页。
 *
 * 改造前是一份写死的落地页优先级清单；现在由菜单表的 `is_landing` 决定，
 * 后端随导航树一起下发并缓存在本机快照里。守卫必须同步返回，因此只读快照不请求接口。
 * 快照还没有时退回「我的工作台」——它不带权限码，任何登录用户都可进入。
 */
const resolveFallbackPath = (menus: readonly string[]): string => {
  // 用户模式优先：菜单快照里的 landing 是给专业模式配的（通常是概览或工作台），
  // 普通用户被弹到那一页再自己找入口，等于白绕一圈。
  if (getCachedUiMode() === 'user') return resolveUserModeHomePath(menus)
  const landing = getSnapshotLandingPath()
  if (landing) return landing
  return '/dashboard/workbench'
}

// 发版后旧页面切路由触发动态 chunk 404 时，自动重载跳转目标路由拿到最新资源清单；
// 冷却期内不再自动刷新时通知界面层展示降级提示卡片，避免点击无响应。
router.onError((error, to) => {
  if (isDynamicImportChunkError(error) && !recoverFromChunkError(to?.fullPath)) {
    notifyChunkRecoveryFallback(to?.fullPath)
  }
})

router.afterEach(() => {
  clearChunkRecoveryFallback()
})

export default router
