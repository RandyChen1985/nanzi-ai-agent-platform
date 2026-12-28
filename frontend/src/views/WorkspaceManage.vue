<!--
  工作空间（独立页）。

  与聊天页右侧「浏览工作空间」抽屉共用同一套文件接口（`/api/v1/chat/fs/*`）与工具函数
  （`utils/workspaceFilePreview`、`utils/workspaceBatchSelection`）。能力对齐清单：

  请求层刻意**没有**复用 `utils/workspaceFilePreview` 里的动作函数：那些函数的签名是
  `(path) => { path }`，只能发 `path` 字段，而本页要发 `ref`。共享工具由抽屉与画布复用，
  改签名会波及本任务范围之外的三处调用方，所以本页在内部实现了同一批请求（见「动作请求层」小节），
  上传队列也直接用零依赖引擎 `utils/workspaceUploadQueue` 自建实例（`parent_ref`）。

  - 浏览：面包屑 / 返回上级 / 快捷导航 / 最近文件（读写同步） / 列表-卡片切换 / 排序 / 类型筛选
  - 落点：默认直接进入本人的「我的目录」（后端 `ref=mine`，老部署回退 `prefer=user_root`），
    公共目录走「公共资源」入口（`ref=pub`，回退 `prefer=public_root`）
  - 寻址：**一律 ref 优先**（`mine` / `mine/<rel>` / `pub/<root>/<rel>` / `team/<space_id>`），
    只有 ref 为 null（管理员浏览任意 data 子目录，`build_ref` 表达不出来）时才回退 path；
    地址栏写 `?ref=`，旧链接的 `?path=` 仍可读，加载成功后改写为 `?ref=`
  - 搜索：默认过滤当前目录，输入 ≥2 字可切「全目录」走服务端 `/fs/search`
  - 文件：画布浮层预览（复用 `ChatCanvas`）/ 下载 / 分享（公共文件支持复制并分享）/ 重命名 / 复制路径 / 解压到指定目录 / 删除（移入回收站）
  - 目录：打开 / 新建文件夹 / 新建文件 / 上传（点选 + 拖拽，支持取消/重试与进度展示）
  - 回收站：还原 / 永久删除 / 清空
  - 批量：多选 / 半选与全选 / 批量删除（支持当前目录与全目录搜索结果）

  刻意不提供（与抽屉的差异）：
  1. 「挂载到会话」——需要目标会话，只属于聊天；
  2. 「本会话目录」快捷入口——同上；
  3. 钉住 / 拖拽宽度——独立页以浮层预览，避免与主工作区争抢宽度。

  也没有直接复用抽屉组件：它是 teleport 到 body 的抽屉，带拖拽宽度与 pinned 停靠，
  和聊天布局强耦合，强行页面化会破坏现有功能（抽屉文件保持零改动）。
-->
<template>
  <!-- 宽度口径与知识库一致：两边都只由 Dashboard 的 main 给内外边距，页面自身铺满。
       之前这里带着 `max-w-[1200px]`，在 1440+ 的宽屏上右侧会空出一大片，
       和知识库页并排看就是「一个铺满一个缩着」。 -->
  <div
    class="relative flex h-full w-full flex-col gap-2.5 overflow-x-hidden px-3 pt-2.5 sm:gap-3 sm:px-0 sm:pt-0"
    @dragenter.prevent="onDragEnter"
    @dragover.prevent="onDragOver"
    @dragleave.prevent="onDragLeave"
    @drop.prevent="onDrop"
  >
    <!-- 拖拽上传高亮 -->
    <div
      v-if="dragging"
      class="pointer-events-none absolute inset-2 z-20 flex items-center justify-center rounded-2xl border-2 border-dashed border-primary bg-primary/5"
    >
      <p class="text-sm font-semibold text-primary">松开即可上传到「{{ currentLabel }}」</p>
    </div>

    <!-- 移动端（<768px）方案 A 精简双行顶栏：隐藏重复 Hero 大卡，顶部瘦身 ~60% 释放首屏列表视口 -->
    <div class="flex flex-col gap-2 rounded-xl border border-gray-200/80 bg-white p-2.5 shadow-2xs dark:border-gray-800 dark:bg-gray-900 md:hidden">
      <!-- 行 1：两个下拉入口（我的 / 团队）+ 新建/上传/最近入口。
           六颗横排胶囊换成两个入口的原因：375px 下六颗必然横向滚动，而滚动条被隐藏，
           「回收站 / 公共资源」常被挤出首屏且用户不知道后面还有；团队空间又只有一个
           胶囊代表"某一个"空间，多空间时切空间要绕「+操作 → 目录树 → 展开 → 选空间」四步。 -->
      <div class="flex items-center gap-1.5">
        <button
          type="button"
          class="inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-xs font-semibold transition-colors"
          :class="mobileNavGroup === 'mine'
            ? 'border-primary bg-primary text-white shadow-2xs'
            : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
          :aria-expanded="mobileMySheetOpen"
          @click.stop="mobileMySheetOpen = true"
        >
          <span>我的</span>
          <span class="text-[9px] opacity-75">▾</span>
        </button>
        <button
          v-if="teamSpaces.length || mobileNavGroup === 'team'"
          type="button"
          class="inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-xs font-semibold transition-colors"
          :class="mobileNavGroup === 'team'
            ? 'border-primary bg-primary text-white shadow-2xs'
            : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
          :aria-expanded="mobileTeamSheetOpen"
          @click.stop="mobileTeamSheetOpen = true"
        >
          <span class="max-w-[92px] truncate">{{ mobileNavGroup === 'team' && activeTeamSpace ? activeTeamSpace.name : '团队' }}</span>
          <span
            v-if="teamSpaces.length"
            class="rounded-full border px-1 text-[9.5px] font-bold leading-4"
            :class="mobileNavGroup === 'team'
              ? 'border-white/55 text-white/95'
              : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
          >{{ teamSpaces.length }}</span>
          <span class="text-[9px] opacity-75">▾</span>
        </button>
        <span class="flex-1"></span>
        <!-- 「已分享」不是目录，是跨目录清单入口：桌面那颗在 `hidden md:flex` 那一排里，
             移动端在这里补一颗。只在确实有分享时出现——375px 横向空间本来就紧，
             没分享还占一颗胶囊等于白挤掉搜索框。 -->
        <button
          v-if="sharedFileCount > 0"
          type="button"
          class="inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-xs font-semibold transition-colors"
          :class="shareDrawer.open && shareDrawer.grouped
            ? 'border-primary bg-primary text-white shadow-2xs'
            : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
          :aria-expanded="shareDrawer.open && shareDrawer.grouped"
          :title="`跨目录查看已分享的 ${sharedFileCount} 个文件`"
          @click.stop="openAllSharesDrawer()"
        >
          <span>已分享</span>
          <span
            class="rounded-full border px-1 text-[9.5px] font-bold leading-4"
            :class="shareDrawer.open && shareDrawer.grouped
              ? 'border-white/55 text-white/95'
              : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
          >{{ sharedFileCount }}</span>
        </button>
        <button
          type="button"
          class="inline-flex h-7 shrink-0 items-center gap-1 rounded-lg bg-primary px-2.5 text-xs font-semibold text-white shadow-2xs hover:bg-primary-hover"
          @click.stop="openMobileAddSheet"
        >
          <span>+ 操作</span>
        </button>
      </div>

      <!-- 行 2：搜索框（内嵌「含子目录」小切换）+ 筛选排序抽屉 + 列表/卡片一键切换 -->
      <div class="flex items-center gap-1.5">
        <div class="relative flex min-w-0 flex-1 items-center">
          <svg class="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
            <circle cx="11" cy="11" r="7" />
            <path d="M16.5 16.5L21 21" stroke-linecap="round" />
          </svg>
          <input
            v-model="keyword"
            type="search"
            placeholder="搜索文件名…"
            class="h-8 w-full rounded-lg border border-gray-200 bg-gray-50/70 pl-8 pr-16 text-xs text-gray-800 outline-none transition-colors focus:border-primary focus:bg-white dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            @input="onKeywordInput"
          />
          <button
            type="button"
            class="absolute right-1 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold transition-colors"
            :class="searchAll
              ? 'border-primary/40 bg-primary/10 text-primary'
              : 'border-gray-200 bg-white text-gray-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-400'"
            title="切换是否搜索当前目录及全部子目录"
            @click="searchAll = !searchAll; onKeywordInput()"
          >含子目录</button>
        </div>
        <button
          type="button"
          class="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium transition-colors"
          :class="hasMobileFilterOrSort
            ? 'border-primary/40 bg-primary/5 text-primary'
            : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
          @click.stop="mobileFilterSheetOpen = true"
        >
          筛选
          <span v-if="typeFilter !== 'all' || (!inTrash && !isVirtualRoot && (showHidden || onlyShared))" class="h-1.5 w-1.5 rounded-full bg-primary"></span>
        </button>
        <button
          type="button"
          class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
          :title="viewMode === 'list' ? '切换为卡片视图' : '切换为列表视图'"
          @click="viewMode = viewMode === 'list' ? 'grid' : 'list'"
        >
          <Squares2X2Icon v-if="viewMode === 'list'" class="h-4 w-4" aria-hidden="true" />
          <Bars3Icon v-else class="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <!-- 按需轻面包屑条：仅进入子目录或回收站时显示，根目录不占高度 -->
      <div
        v-if="(!isRoot && parentPath && searchMode !== 'all') || inTrash || (scope === 'admin_all' && !isInsideOwnWorkspace)"
        class="flex flex-wrap items-center gap-1.5 border-t border-gray-100 pt-2 text-xs dark:border-gray-800"
      >
        <button
          v-if="!isRoot && parentPath && searchMode !== 'all'"
          type="button"
          class="inline-flex shrink-0 items-center gap-0.5 rounded-md border border-gray-200 bg-gray-50 px-2 py-0.5 text-[11px] font-semibold text-gray-700 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
          @click="navigateParent()"
        >← 上一级</button>
        <!-- 团队空间内的面包屑首段可点：直接弹出空间选择面板。
             移动端没有左栏，不放这个入口就只能「返回根目录再进另一个空间」。 -->
        <button
          v-if="mobileNavGroup === 'team' && activeTeamSpace && parentPath && searchMode !== 'all'"
          type="button"
          class="inline-flex shrink-0 items-center gap-0.5 rounded-md border border-primary/30 bg-primary/5 px-1.5 py-0.5 text-[11px] font-bold text-primary-dark dark:text-primary-bright"
          @click.stop="openTeamSpacePicker"
        >{{ activeTeamSpace.name }} <span class="text-[9px] opacity-70">▾</span></button>
        <nav
          v-if="!isRoot && parentPath && searchMode !== 'all'"
          class="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto no-scrollbar text-[11px] text-gray-400"
        >
          <span v-for="(seg, index) in pathSegments" :key="`m-seg-${index}:${segmentKey(seg)}`" class="flex shrink-0 items-center gap-1">
            <span v-if="index > 0" class="text-gray-300 dark:text-gray-600">/</span>
            <button
              type="button"
              class="max-w-[140px] truncate rounded px-0.5"
              :class="index === pathSegments.length - 1 ? 'font-semibold text-gray-800 dark:text-gray-100' : ''"
              @click="navigateSegment(seg)"
            >{{ seg.label }}</button>
          </span>
        </nav>
        <span
          v-if="scope === 'admin_all' && !isInsideOwnWorkspace"
          class="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
        >管理员视图</span>
        <button
          v-if="inTrash"
          type="button"
          class="ml-auto shrink-0 rounded-md border border-red-200 bg-red-50 px-2 py-0.5 text-[11px] font-medium text-red-600 dark:border-red-800/60 dark:bg-red-950/40 dark:text-red-400"
          @click="askEmptyTrash"
        >清空回收站</button>
      </div>
    </div>

    <!-- 公共资源只读标识（移动端）：平台统一维护，普通用户只能看和下载 -->
    <div
      v-if="showPublicReadonlyBadge"
      class="flex items-start gap-1.5 rounded-xl border border-sky-200/80 bg-sky-50/80 px-2.5 py-2 text-[11px] leading-snug text-sky-900 dark:border-sky-900/50 dark:bg-sky-950/40 dark:text-sky-200 md:hidden"
    >
      <span class="inline-flex shrink-0 items-center gap-1 rounded-full bg-sky-600/10 px-1.5 py-0.5 text-[10px] font-bold text-sky-700 dark:bg-sky-400/10 dark:text-sky-300">
        <LockClosedIcon class="h-3 w-3" aria-hidden="true" />只读
      </span>
      <span class="min-w-0 flex-1">
        {{ scope === "admin_all" ? "平台统一维护，管理员可在目录内维护内容。" : "平台统一维护，只能查看与下载；需要修改请先「复制到我的目录」。" }}
      </span>
      <button
        v-if="adminWorkspacesRoot"
        type="button"
        class="shrink-0 rounded-md border border-sky-300/70 bg-white/70 px-1.5 py-0.5 text-[10px] font-semibold text-sky-800 dark:border-sky-800 dark:bg-sky-900/40 dark:text-sky-200"
        title="浏览全部用户的私有工作区（管理员）"
        @click="navigate(adminWorkspacesRoot)"
      >全部用户 →</button>
    </div>

    <!-- 桌面端（md 及以上）标题卡：沿用知识库/数据源的 hero 配方（右上淡蓝光晕 + 底部剪影 + 两端渐隐） -->
    <!-- 不写 overflow-hidden：HeroSilhouette 自己处理底部圆角裁切，
         父级一裁就会切断「最近 / 新建」这两个下拉（面板看起来像被削平）。
         知识库、数据源的同类卡片也都没有这层裁切。 -->
      <div class="hero-surface relative z-20 hidden rounded-2xl border border-gray-200/80 p-4 shadow-sm sm:p-5 md:block">
      <HeroSilhouette variant="cards" :height="44" />
      <div class="relative z-10 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="text-xl font-bold tracking-tight text-gray-900 dark:text-gray-100 sm:text-2xl">工作空间</h1>
            <button
              v-if="usageStats && !isPublicDir"
              type="button"
              class="inline-flex items-center gap-1 rounded-full border border-gray-200/80 bg-white/80 px-2.5 py-0.5 text-[11px] text-gray-500 transition-colors hover:border-primary/40 hover:text-primary dark:border-gray-700 dark:bg-gray-800/80 dark:text-gray-400"
              :title="`已用 ${formatSize(usageStats.total_bytes)}（${usageStats.file_count} 个文件），回收站 ${formatSize(usageStats.trash_bytes)} · 点击刷新统计`"
              @click="refreshUsage(true)"
            >
              <span>已用 {{ usageStats.total_bytes > 0 ? formatSize(usageStats.total_bytes) : "0 B" }}</span>
              <span class="text-gray-300 dark:text-gray-600">·</span>
              <span>{{ usageStats.file_count }} 文件</span>
            </button>
            <span
              v-if="isPublicDir"
              class="inline-flex items-center gap-1 rounded-full border border-sky-200/80 bg-sky-50/80 px-2.5 py-0.5 text-[11px] font-semibold text-sky-700 dark:border-sky-900/50 dark:bg-sky-950/40 dark:text-sky-300"
            >
              <LockClosedIcon class="h-3 w-3" aria-hidden="true" />{{ scope === "admin_all" ? "公共目录" : "只读" }}
            </span>
          </div>
          <p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
            <template v-if="isPublicDir">
              <template v-if="scope === 'admin_all'">平台统一维护的公共资料：普通用户只读，管理员可进入子目录维护内容。</template>
              <template v-else>平台统一维护的公共资料：所有人只读，可查看、下载或复制到我的目录。</template>
            </template>
            <template v-else>AI 干活时的文件都放这里：上传的资料、生成的报告、会话中间产物，都能直接打开看。</template>
          </p>
        </div>

        <div class="flex flex-shrink-0 items-center gap-2">
          <!-- 空间管理入口不放在这里：左栏团队空间行的右键 / ⋯ 菜单才是主入口（见
               `TeamSpaceTree` 的 `space-action`）。Hero 上再放一个「授权」按钮既挤，
               又只对「当前正停在的空间」生效，用户在别的目录里根本看不见它。 -->

          <!-- 手动刷新 -->
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm text-gray-700 transition-colors hover:border-gray-300 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            :disabled="loading || searching"
            title="刷新当前目录"
            @click="refreshCurrentView(true)"
          >
            <ArrowPathIcon class="h-4 w-4" :class="loading || searching ? 'animate-spin' : ''" aria-hidden="true" />
            <span class="hidden sm:inline">刷新</span>
          </button>

          <!-- 最近文件 -->
          <div ref="recentMenuRef" class="relative">
            <button
              type="button"
              class="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm text-gray-700 transition-colors hover:border-gray-300 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              title="最近打开的文件"
              @click="toggleRecentMenu"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <circle cx="12" cy="12" r="8.5" />
                <path stroke-linecap="round" d="M12 7.4V12l3.1 1.9" />
              </svg>
              最近
            </button>
            <div
              v-if="recentOpen"
              class="absolute right-0 z-30 mt-1 w-64 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800"
            >
              <p v-if="!recentFiles.length" class="px-3 py-3 text-xs text-gray-400">还没有打开过文件</p>
              <button
                v-for="recent in recentFiles.slice(0, 8)"
                :key="recent.path"
                type="button"
                class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60"
                :title="recent.path"
                @click="openRecent(recent)"
              >
                <component :is="fileIcon(recent.name)" class="h-3.5 w-3.5 shrink-0" :class="fileIconTone(recent.name)" aria-hidden="true" />
                <span class="min-w-0 flex-1 truncate">{{ displayFileName(recent.name) }}</span>
              </button>
            </div>
          </div>

          <!-- 新建：文件夹 / 文件 -->
          <div ref="createMenuRef" class="relative">
            <button
              type="button"
              class="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm font-medium text-gray-700 transition-colors hover:border-gray-300 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              :disabled="!canCreateHere"
              @click="toggleCreateMenu"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" d="M12 5v14M5 12h14" />
              </svg>
              新建
            </button>
            <div
              v-if="createOpen"
              class="absolute right-0 z-30 mt-1 w-40 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800"
            >
              <button type="button" class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60" @click="openCreate('dir')">
                <FolderPlusIcon class="h-3.5 w-3.5 shrink-0 text-amber-500" aria-hidden="true" />
                新建文件夹
              </button>
              <button type="button" class="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60" @click="openCreate('file')">
                <DocumentPlusIcon class="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                新建文件
              </button>
            </div>
          </div>

          <!-- 上传：主按钮直接开文件选择器（老习惯不变），下拉里多出「上传文件夹」 -->
          <div ref="uploadMenuRef" class="relative flex">
            <button
              type="button"
              class="inline-flex items-center gap-1.5 rounded-l-lg bg-primary px-3 py-1.5 text-sm font-semibold text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
              :disabled="!canCreateHere"
              @click="uploadMenuOpen = false; fileInputRef?.click()"
            >
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 16V4M7.5 8.5 12 4l4.5 4.5" />
                <path stroke-linecap="round" stroke-linejoin="round" d="M4.5 16v3.5h15V16" />
              </svg>
              {{ uploading ? "继续上传" : "上传文件" }}
            </button>
            <button
              type="button"
              class="inline-flex items-center justify-center rounded-r-lg border-l border-white/30 bg-primary px-1.5 text-white transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canCreateHere"
              :aria-expanded="uploadMenuOpen ? 'true' : 'false'"
              aria-haspopup="menu"
              title="更多上传方式：可上传整个文件夹"
              @click.stop="toggleUploadMenu"
            >
              <ChevronDownIcon class="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            <div
              v-if="uploadMenuOpen"
              role="menu"
              class="absolute right-0 top-full z-30 mt-1 w-60 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800"
            >
              <button
                type="button"
                role="menuitem"
                class="flex w-full items-start gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60"
                @click="pickUploadFiles"
              >
                <span class="mt-0.5" aria-hidden="true">📄</span>
                <span class="min-w-0">
                  <span class="block font-semibold">上传文件</span>
                  <span class="block text-[11px] text-gray-400">可多选；也可直接把文件拖进页面</span>
                </span>
              </button>
              <button
                type="button"
                role="menuitem"
                class="flex w-full items-start gap-2 px-3 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-200 dark:hover:bg-gray-700/60"
                :disabled="!supportsFolderUpload"
                :title="supportsFolderUpload ? '' : '当前浏览器不支持选择文件夹，请压缩为 ZIP 后上传'"
                @click="pickUploadFolder"
              >
                <span class="mt-0.5" aria-hidden="true">📁</span>
                <span class="min-w-0">
                  <span class="block font-semibold">上传文件夹</span>
                  <span class="block text-[11px] text-gray-400">保留内部目录层级；也可直接把文件夹拖进来（无确认框）</span>
                </span>
              </button>
            </div>
          </div>

        </div>
      </div>
    </div>

    <!-- 桌面端与移动端共用文件选择器（独立于 hidden md:block 区块之外，避免 iOS Safari 触发失效） -->
    <input ref="fileInputRef" type="file" multiple class="hidden" @change="onPickFiles" />
    <!-- 文件夹选择器：webkitdirectory 让浏览器把整个目录树按「相对路径」交回来 -->
    <input ref="folderInputRef" type="file" webkitdirectory directory multiple class="hidden" @change="onPickFolder" />

    <!-- 路径 + 搜索（桌面端 md 及以上显示；移动端已收进双行精简顶栏） -->
    <div class="hidden flex-wrap items-center gap-2 md:flex">
      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs text-gray-500 transition-colors hover:bg-gray-100 hover:text-gray-800 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-gray-800"
        :disabled="!parentPath || isRoot || searchMode === 'all'"
        title="返回上级目录"
        @click="navigateParent()"
      >
        <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path stroke-linecap="round" stroke-linejoin="round" d="M9 6l-6 6 6 6" />
        </svg>
        上一级
      </button>

      <nav class="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto text-xs text-gray-400">
        <span v-for="(seg, index) in pathSegments" :key="`${index}:${segmentKey(seg)}`" class="flex flex-shrink-0 items-center gap-1">
          <span v-if="index > 0" class="text-gray-300 dark:text-gray-600">/</span>
          <button
            type="button"
            class="max-w-[160px] truncate rounded px-1 py-0.5 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-800 dark:hover:text-gray-200"
            :class="index === pathSegments.length - 1 ? 'font-semibold text-gray-700 dark:text-gray-200' : ''"
            :title="segmentKey(seg)"
            @click="navigateSegment(seg)"
          >{{ seg.label }}</button>
        </span>
      </nav>

      <label class="relative flex w-52 flex-shrink-0 items-center">
        <svg class="pointer-events-none absolute left-2.5 h-4 w-4 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <circle cx="11" cy="11" r="7" />
          <path d="M16.5 16.5L21 21" stroke-linecap="round" />
        </svg>
        <input
          v-model="keyword"
          type="search"
          placeholder="搜索文件"
          class="w-full rounded-lg border border-gray-200 py-1.5 pl-8 pr-2 text-xs outline-none transition-colors focus:border-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
          @input="onKeywordInput"
        />
      </label>
      <label class="flex flex-shrink-0 cursor-pointer items-center gap-1 text-[11px] text-gray-500 dark:text-gray-400" title="勾选后搜索当前目录及全部子目录（至少输入 2 个字符）">
        <input v-model="searchAll" type="checkbox" class="rounded border-gray-300 text-primary focus:ring-primary/30" @change="onKeywordInput" />
        含子目录
      </label>
    </div>

    <!-- 搜索辅助提示：单字提示 / 截断提示 -->
    <div
      v-if="searchTooShortHint || (searchMode === 'all' && searchTruncated)"
      class="flex flex-wrap items-center gap-2 text-[11px]"
    >
      <span v-if="searchTooShortHint" class="text-amber-600 dark:text-amber-400">
        提示：输入至少 2 个字符才能搜索子目录，当前仅过滤本级列表。
      </span>
      <span v-if="searchMode === 'all' && searchTruncated" class="text-amber-600 dark:text-amber-400">
        搜索结果已达上限被截断，请输入更精确的关键词或缩小目录范围。
      </span>
    </div>

    <!-- 快捷导航 + 排序/筛选/视图（桌面端 md 及以上显示；移动端已收进双行精简顶栏） -->
    <div class="hidden flex-wrap items-center gap-2 md:flex">
      <button
        v-for="link in desktopQuickNavLinks"
        :key="link.key"
        type="button"
        class="inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs transition-colors"
        :class="link.active
          ? 'border-primary bg-primary text-white'
          : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 hover:text-gray-900 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
        @click="onQuickNavClick(link)"
      >
        <span>{{ link.label }}</span>
        <span
          v-if="link.preferPublic"
          class="rounded-full border px-1 text-[10px] font-semibold leading-4"
          :class="link.active ? 'border-white/50 text-white/90' : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
        >只读</span>
        <span
          v-else-if="link.count"
          class="rounded-full border px-1 text-[10px] font-semibold leading-4"
          :class="link.active ? 'border-white/50 text-white/90' : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
          :title="`共 ${link.count} 个团队空间`"
        >{{ link.count }}</span>
      </button>

      <!-- 「已分享」不是目录，是跨目录的清单入口：点开抽屉按文件聚合看全部已分享文件。
           与右侧「只看已分享」开关分工不同——那个只筛当前目录。 -->
      <button
        v-if="!inTrash"
        type="button"
        class="inline-flex items-center gap-1 rounded-full border px-3 py-1 text-xs transition-colors"
        :class="shareDrawer.open && shareDrawer.grouped
          ? 'border-primary bg-primary text-white'
          : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 hover:text-gray-900 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
        :title="sharedFileCount ? `跨目录查看已分享的 ${sharedFileCount} 个文件` : '还没有分享出去的文件'"
        @click="openAllSharesDrawer"
      >
        <span>已分享</span>
        <span
          class="rounded-full border px-1 text-[10px] font-semibold leading-4"
          :class="shareDrawer.open && shareDrawer.grouped
            ? 'border-white/50 text-white/90'
            : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
        >{{ sharedFileCount }}</span>
      </button>

      <button
        v-if="inTrash"
        type="button"
        class="rounded-full border border-red-200 bg-red-50 px-3 py-1 text-xs font-medium text-red-600 hover:bg-red-100 dark:border-red-800/60 dark:bg-red-950/40 dark:text-red-400 dark:hover:bg-red-950/60"
        @click="askEmptyTrash"
      >清空回收站</button>

      <span
        v-if="scope === 'admin_all' && !isInsideOwnWorkspace"
        class="rounded-full bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
      >
        管理员视图 · 全部用户
      </span>

      <div class="ml-auto flex items-center gap-1.5">
        <label
          v-if="!inTrash && !isVirtualRoot"
          class="inline-flex h-7 cursor-pointer select-none items-center gap-1.5 rounded-lg border px-2 text-xs transition-colors"
          :class="showHidden
            ? 'border-primary/40 bg-primary/5 font-medium text-primary dark:border-primary/50 dark:bg-primary/15'
            : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:border-gray-600'"
          title="显示以 . 开头的隐藏文件与目录（.trash_meta.json / .versions 等系统保留项始终屏蔽）"
        >
          <input
            v-model="showHidden"
            type="checkbox"
            class="rounded border-gray-300 text-primary focus:ring-primary/30"
          />
          <span>隐藏文件</span>
          <span
            v-if="hiddenCount > 0"
            class="inline-flex min-w-[18px] items-center justify-center rounded-full px-1 text-[10px] font-semibold leading-4"
            :class="showHidden
              ? 'bg-primary/15 text-primary'
              : 'bg-gray-100 text-gray-500 dark:bg-gray-700 dark:text-gray-300'"
          >{{ showHidden ? `+${hiddenCount}` : hiddenCount }}</span>
        </label>
        <!-- 「只看已分享」：与上面的类型筛选正交，所以做成独立开关而不是塞进类型下拉 -->
        <button
          v-if="!inTrash && !isVirtualRoot"
          type="button"
          class="inline-flex h-7 items-center gap-1.5 rounded-lg border px-2 text-xs transition-colors"
          :class="onlyShared
            ? 'border-primary/40 bg-primary/5 font-medium text-primary dark:border-primary/50 dark:bg-primary/15'
            : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:border-gray-600'"
          :title="sharedFileCount ? `只看当前目录里已分享的文件（全文共 ${sharedFileCount} 个）` : '当前还没有分享出去的文件'"
          :aria-pressed="onlyShared ? 'true' : 'false'"
          @click="onlyShared = !onlyShared"
        >
          <span>已分享</span>
        </button>
        <div ref="typeFilterRef" class="relative">
          <button
            type="button"
            class="inline-flex h-7 items-center gap-1.5 rounded-lg border border-gray-200 bg-white px-2 text-xs text-gray-600 transition-colors hover:border-gray-300 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:border-gray-600"
            :aria-expanded="typeFilterOpen ? 'true' : 'false'"
            aria-haspopup="listbox"
            title="按文件类型筛选"
            @click="typeFilterOpen = !typeFilterOpen"
          >
            <component :is="activeTypeFilter.icon" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{{ activeTypeFilter.label }}</span>
            <ChevronDownIcon class="h-3 w-3 shrink-0 text-gray-400" aria-hidden="true" />
          </button>
          <div
            v-if="typeFilterOpen"
            role="listbox"
            class="absolute left-0 z-30 mt-1 w-32 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800"
          >
            <button
              v-for="opt in TYPE_FILTER_OPTIONS"
              :key="opt.key"
              type="button"
              role="option"
              :aria-selected="typeFilter === opt.key ? 'true' : 'false'"
              class="flex w-full items-center gap-2 px-2.5 py-1.5 text-left text-xs transition-colors"
              :class="typeFilter === opt.key
                ? 'bg-primary/5 font-bold text-primary dark:bg-primary/10'
                : 'text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60'"
              @click="selectTypeFilter(opt.key)"
            >
              <component :is="opt.icon" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span class="flex-1 truncate">{{ opt.label }}</span>
              <CheckIcon v-if="typeFilter === opt.key" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            </button>
          </div>
        </div>
        <select
          v-model="sortBy"
          class="h-7 rounded-lg border border-gray-200 bg-white px-2 py-0 text-xs text-gray-600 outline-none dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
        >
          <option value="mtime">按时间</option>
          <option value="name">按名称</option>
          <option value="size">按大小</option>
        </select>
        <button
          type="button"
          class="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-gray-200 bg-white text-xs text-gray-600 transition-colors hover:border-gray-300 hover:text-gray-900 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
          :title="sortDir === 'asc' ? '当前升序，点击切换降序' : '当前降序，点击切换升序'"
          :aria-label="sortDir === 'asc' ? '切换为降序' : '切换为升序'"
          @click="toggleSortDir"
        >
          {{ sortDir === "asc" ? "↑" : "↓" }}
        </button>
        <div class="flex overflow-hidden rounded-lg border border-gray-200 dark:border-gray-700">
          <button
            type="button"
            class="px-2 py-1 text-xs"
            :class="viewMode === 'list' ? 'bg-gray-100 text-gray-900 dark:bg-gray-700 dark:text-white' : 'text-gray-500'"
            title="列表视图"
            @click="viewMode = 'list'"
          >
            <Bars3Icon class="h-4 w-4" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="px-2 py-1 text-xs"
            :class="viewMode === 'grid' ? 'bg-gray-100 text-gray-900 dark:bg-gray-700 dark:text-white' : 'text-gray-500'"
            title="卡片视图"
            @click="viewMode = 'grid'"
          >
            <Squares2X2Icon class="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>

    <!-- 公共资源只读标识（桌面端）：只读区，避免用户误以为能改公共内容 -->
    <div
      v-if="showPublicReadonlyBadge"
      class="hidden flex-wrap items-center gap-2 rounded-xl border border-sky-200/80 bg-sky-50/80 px-3 py-2 text-xs text-sky-900 dark:border-sky-900/50 dark:bg-sky-950/40 dark:text-sky-200 md:flex"
    >
      <span class="inline-flex shrink-0 items-center gap-1 rounded-full bg-sky-600/10 px-2 py-0.5 text-[11px] font-bold text-sky-700 dark:bg-sky-400/10 dark:text-sky-300">
        <LockClosedIcon class="h-3.5 w-3.5" aria-hidden="true" />只读
      </span>
      <span class="min-w-0 flex-1">
        <template v-if="scope === 'admin_all'">公共资源由平台统一维护，管理员可在公共目录内维护内容。</template>
        <template v-else>公共资源由平台统一维护，所有人只能查看与下载；需要修改请先「复制到我的目录」。</template>
      </span>
      <button
        v-if="adminWorkspacesRoot"
        type="button"
        class="shrink-0 rounded-lg border border-sky-300/70 bg-white/70 px-2 py-1 text-[11px] font-semibold text-sky-800 transition-colors hover:border-sky-400 hover:text-sky-900 dark:border-sky-800 dark:bg-sky-900/40 dark:text-sky-200"
        title="浏览全部用户的私有工作区（管理员）"
        @click="navigate(adminWorkspacesRoot)"
      >全部用户工作区 →</button>
    </div>

    <!-- 批量操作条（常规目录：桌面端显示在顶部，移动端升级为吸底操作栏） -->
    <div
      v-if="selectedPaths.size && !inTrash"
      class="hidden flex-wrap items-center gap-3 rounded-xl border border-primary/10 bg-primary/5 px-3 py-2 text-xs text-primary-dark dark:border-primary-dark/50 dark:bg-primary-dark/30 dark:text-primary-hover md:flex"
    >
      <span>已选 {{ selectedPaths.size }} 项</span>
      <button type="button" class="font-semibold hover:underline" :disabled="batchDownloading" @click="handleBatchDownload">
        {{ batchDownloading ? "打包中…" : "打包下载" }}
      </button>
      <button v-if="canBatchMove" type="button" class="font-semibold hover:underline" @click="askBatchMove">移动到…</button>
      <button type="button" class="font-semibold text-red-600 hover:underline dark:text-red-400" @click="askBatchDelete">批量删除</button>
      <button type="button" class="text-primary hover:underline dark:text-primary" @click="clearSelection">取消选择</button>
    </div>

    <!-- 批量操作条（回收站专用：桌面端顶部显示，移动端吸底显示） -->
    <div
      v-if="selectedTrashPaths.size && inTrash"
      class="hidden flex-wrap items-center gap-3 rounded-xl border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs text-amber-800 dark:border-amber-800/50 dark:bg-amber-950/30 dark:text-amber-300 md:flex"
    >
      <span>回收站已选 {{ selectedTrashPaths.size }} 项</span>
      <button type="button" class="font-semibold text-primary hover:underline" @click="askBatchRestore">批量还原</button>
      <button type="button" class="font-semibold text-red-600 hover:underline dark:text-red-400" @click="askBatchPurge">批量彻底删除</button>
      <button type="button" class="hover:underline" @click="clearTrashSelection">取消选择</button>
    </div>

    <!-- 上传进度：固定右下角浮层（收起为胶囊）。位置恒定比位置理想更重要——曾经做过
         「在落点目录时吸到列表上方」的内联宿主，两套切换反而让人找不到进度。
         展示与动作全在组件里，队列、刷新、上限仍由本页持有。 -->
    <WorkspaceUploadPanel
      v-if="uploadPanelVisible"
      :snapshot="snapshot"
      :label-of="uploadTargetLabel"
      :lifted="uploadSelectionActive"
      @cancel="cancelUpload"
      @retry="retryUpload"
      @retry-failed="retryFailedUploads"
      @cancel-all="cancelAllUploads"
      @clear-finished="clearFinishedUploads"
      @dismiss="onUploadPanelDismiss"
    />

    <!-- 桌面端（md 及以上）左栏目录树 + 右侧列表/卡片：左栏与内容并列，才叫「左侧一栏」 -->
    <div class="flex min-h-0 flex-1 gap-2.5">
      <!-- md 以下整栏隐藏：移动端在「+ 操作」Bottom Sheet 里开同一个组件（不另造导航） -->
      <aside
        class="hidden shrink-0 overflow-y-auto rounded-xl border border-gray-200 bg-gray-50/60 py-3 dark:border-gray-800 dark:bg-gray-900/40 md:block"
        :class="railCollapsed ? 'w-11 px-1' : 'w-[232px] px-2'"
        aria-label="工作空间目录树"
      >
        <div
          class="mb-2 flex items-center"
          :class="railCollapsed ? 'justify-center' : 'justify-between px-1'"
        >
          <span
            v-if="!railCollapsed"
            class="select-none text-[11px] font-bold uppercase tracking-wide text-gray-400"
          >目录</span>
          <button
            type="button"
            class="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-200 hover:text-gray-700 dark:hover:bg-gray-700 dark:hover:text-gray-200"
            :title="railCollapsed ? '展开目录栏' : '收起目录栏'"
            :aria-label="railCollapsed ? '展开目录栏' : '收起目录栏'"
            :aria-expanded="!railCollapsed"
            aria-controls="workspace-tree-rail"
            @click="toggleRail"
          >
            <svg
              class="h-3.5 w-3.5 transition-transform duration-150"
              :class="railCollapsed ? '' : 'rotate-180'"
              viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"
            ><path stroke-linecap="round" stroke-linejoin="round" d="m9 6 6 6-6 6" /></svg>
          </button>
        </div>
        <div v-if="railCollapsed" class="flex flex-col items-center gap-1">
          <button
            v-for="shortcut in railShortcuts"
            :key="shortcut.key"
            type="button"
            class="inline-flex h-8 w-8 items-center justify-center rounded-lg text-base text-gray-500 transition-colors hover:bg-gray-200 dark:text-gray-300 dark:hover:bg-gray-700"
            :title="shortcut.label"
            :aria-label="shortcut.label"
            @click="goFromCollapsedRail(shortcut)"
          >
            <WorkspaceTreeIcon :name="shortcut.icon" />
          </button>
        </div>
        <TeamSpaceTree
          v-if="!railCollapsed"
          id="workspace-tree-rail"
          ref="teamSpaceTreeRef"
          :user-root="userWorkspaceRoot"
          :public-entries="publicEntries"
          :current-path="currentPath"
          :spaces="teamSpaces"
          :active-space-id="activeSpaceId"
          :active-space-root-path="activeSpaceRootPath"
          :load-space-children="loadTeamSpaceChildren"
          @navigate="navigateFromTree"
          @open-space="enterTeamSpace"
          @create-space="openCreateSpace"
          @space-action="handleSpaceAction"
        />
      </aside>

      <!-- 列表视图 -->
      <div
        v-if="viewMode === 'list'"
        class="min-h-0 flex-1 overflow-y-auto overflow-x-hidden rounded-xl border border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-900 md:overflow-auto"
        @contextmenu.prevent="openEmptyContextMenu($event)"
      >
      <!-- 移动端（<768px）触屏双行文件流：告别 5 列表格压扁文件名，单击直达目录/文件预览 -->
      <div class="md:hidden">
        <div
          v-if="!loading && !searching && (inTrash ? selectableTrashItems.length : selectableItems.length)"
          class="sticky top-0 z-10 flex items-center justify-between border-b border-gray-100 bg-gray-50/95 px-3 py-2 text-xs text-gray-500 backdrop-blur dark:border-gray-800 dark:bg-gray-800/90 dark:text-gray-400"
        >
          <label class="inline-flex items-center gap-2 font-medium">
            <input
              v-if="!inTrash"
              type="checkbox"
              class="rounded border-gray-300 text-primary focus:ring-primary/30"
              :checked="selectionState === 'all'"
              :indeterminate="selectionState === 'partial'"
              @change="toggleSelectAll"
            />
            <input
              v-else
              type="checkbox"
              class="rounded border-gray-300 text-primary focus:ring-primary/30"
              :checked="trashSelectionState === 'all'"
              :indeterminate="trashSelectionState === 'partial'"
              @change="toggleSelectAllTrash"
            />
            <span>全选本页</span>
          </label>
          <span class="text-[11px] text-gray-400">单击打开 · 点右侧 ⋮ 更多</span>
        </div>

        <div v-if="loading || searching" class="px-3 py-12 text-center text-xs text-gray-400">
          {{ searching ? "正在搜索…" : "正在加载…" }}
        </div>
        <div v-else-if="!visibleItems.length" class="flex flex-col items-center gap-2 px-4 py-12 text-center text-xs text-gray-400">
          <span>
            {{ loadFailed ? "目录读取失败，请重试" : keyword ? "没有匹配的文件" : typeFilter !== "all" ? `当前目录没有「${activeTypeFilter.label}」类型的文件` : inTrash ? "回收站是空的" : onlyShared ? "这个目录没有分享过的文件，可用顶部「已分享」跨目录查看" : isPublicDir ? "公共资源里还没有可展示的内容" : "这个目录还是空的，点右上角「+ 操作」上传试试" }}
          </span>
          <button
            v-if="loadFailed"
            type="button"
            class="rounded-lg border border-gray-200 bg-white px-3 py-1 text-xs font-medium text-gray-700 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            @click="refreshCurrentView(true)"
          >重试</button>
          <button
            v-else-if="!keyword && typeFilter !== 'all'"
            type="button"
            class="rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary"
            @click="selectTypeFilter('all')"
          >显示全部类型</button>
        </div>
        <div
          v-else
          class="divide-y divide-gray-100 dark:divide-gray-800"
          :class="(selectedPaths.size && !inTrash) || (selectedTrashPaths.size && inTrash) ? 'pb-24' : ''"
        >
          <div
            v-for="item in visibleItems"
            :key="`m-row-${item.path}`"
            class="flex items-center gap-2.5 px-3 py-2.5 transition-colors active:bg-gray-100 dark:active:bg-gray-800"
            :class="(inTrash ? selectedTrashPaths.has(item.path) : selectedPaths.has(item.path))
              ? 'bg-primary/10 dark:bg-primary/20'
              : 'bg-white dark:bg-gray-900'"
            @click="onMobileListItemTap(item)"
          >
            <div v-if="canSelect(item) || canSelectTrash(item)" class="shrink-0" @click.stop>
              <input
                v-if="canSelect(item)"
                type="checkbox"
                class="h-4 w-4 rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="selectedPaths.has(item.path)"
                @change="toggleSelect(item.path)"
              />
              <input
                v-else-if="canSelectTrash(item)"
                type="checkbox"
                class="h-4 w-4 rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="selectedTrashPaths.has(item.path)"
                @change="toggleSelectTrash(item.path)"
              />
            </div>

            <div class="flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-gray-50 border border-gray-100 dark:border-gray-800 dark:bg-gray-800" :class="isHiddenEntry(item) ? 'opacity-65' : ''">
              <img
                v-if="shouldAutoLoadThumb(item)"
                :src="itemPreviewUrl(item)"
                :alt="displayFileName(item.name)"
                loading="lazy"
                decoding="async"
                class="h-full w-full object-cover"
                @error="onThumbError(item.path)"
              />
              <!-- 大图先给占位：点一下才拉这张（原图 5~7MB，自动加载会把目录拖慢） -->
              <button
                v-else-if="isHeavyImage(item)"
                type="button"
                class="grid h-full w-full place-items-center text-gray-400 transition-colors hover:text-primary"
                :title="`${formatSize(Number(item.size || 0))} 的图片：点击加载缩略图`"
                @click.stop="forceLoadThumb(item)"
              >
                <component :is="fileIcon(item.name)" class="h-4 w-4" aria-hidden="true" />
              </button>
              <component
                v-else-if="item.is_dir"
                :is="FolderIcon"
                class="h-5 w-5 text-amber-500"
                aria-hidden="true"
              />
              <component
                v-else
                :is="fileIcon(item.name)"
                class="h-5 w-5"
                :class="fileIconTone(item.name)"
                aria-hidden="true"
              />
            </div>

            <div class="min-w-0 flex-1">
              <div class="flex min-w-0 items-center gap-1.5 text-[13px] font-medium text-gray-900 dark:text-gray-100">
                <span class="truncate" :class="isHiddenEntry(item) ? 'font-mono text-[12.5px] text-gray-600 dark:text-gray-300' : ''">
                  <template v-if="inTrash">{{ parseTrashedFileName(item.name).displayName }}</template>
                  <template v-else-if="isTrashRootItem(item)">回收站</template>
                  <template v-else>{{ displayFileName(item.name) }}</template>
                </span>
                <span
                  v-if="isHiddenEntry(item)"
                  class="shrink-0 rounded-full border border-dashed border-gray-300 bg-gray-50 px-1.5 py-0.5 text-[10px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400"
                >隐藏</span>
                <button
                  v-if="!inTrash && sharesFor(item).some((row) => row.status === 'active')"
                  type="button"
                  class="shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700 hover:bg-emerald-100 dark:border-emerald-800/60 dark:bg-emerald-950/40 dark:text-emerald-300"
                  :title="shareChipTitle(item)"
                  @click.stop="openFileShareDrawer(item)"
                >{{ shareChipLabel(item) }}</button>
                <!-- 团队行权限徽标：只认后端下发的 my_permission；祖先目录（按目录授权）不显示，
                     避免把「能进但读不到」标成只读。 -->
                <span
                  v-if="item.team_space_id && item.my_permission"
                  class="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold"
                  :class="item.my_permission === 'write'
                    ? 'border-primary/40 bg-primary/5 text-primary dark:border-primary/50 dark:bg-primary/10 dark:text-primary-bright'
                    : 'border-gray-300 bg-white text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400'"
                  :title="item.my_permission === 'write' ? '我在该团队目录可编辑' : '我在该团队目录只读'"
                >{{ item.my_permission === 'write' ? '可编辑' : '只读' }}</span>
              </div>
              <div class="mt-0.5 flex items-center gap-1.5 truncate text-[11px] text-gray-400">
                <template v-if="searchMode === 'all'">
                  <span class="truncate">{{ relativeParentLabel(item.path) }}</span>
                </template>
                <template v-else>
                  <span v-if="sysDirHint(item)" class="truncate" :title="sysDirHint(item)">{{ sysDirHint(item) }}</span>
                  <span v-else>{{ item.is_dir ? "文件夹" : formatSize(item.size) }}</span>
                  <WorkspaceEmptyDirBadge v-if="!inTrash && item.is_dir && item.is_empty === true" />
                  <span>·</span>
                  <span class="shrink-0">{{ formatItemTime(item) }}</span>
                </template>
              </div>
            </div>

            <div class="shrink-0" @click.stop>
              <WorkspaceRowActions
                v-if="!isVirtualRoot || searchMode === 'all'"
                :item="item"
                :in-trash="inTrash"
                :is-trash-root="isTrashRootItem(item)"
                :is-admin-scope="scope === 'admin_all'"
                :is-system-protected="isSystemProtectedItem(item)"
                :can-manage="canManageItem(item)"
                :user-workspace-root="userWorkspaceRoot"
                :allow-copy-to-workspace="isTeamItem(item)"
                :team-share-disabled="isTeamShareDisabled(item)"
                @open-dir="handleOpenDir"
                @preview="handlePreview"
                @download="handleDownload"
                @download-zip="handleDownloadZip"
                @share="openShare"
                @copy-and-share="handleCopyAndShare"
                :allow-grant-directory="canGrantDirectory(item)"
                :has-writable-team-space="writableTeamSpaces.length > 0"
                @grant-directory="askGrantDirectory"
                @file-versions="openVersionDrawer"
                @copy-to-team-space="askCopyToTeamSpace"
                @copy-to-workspace="askCopyToWorkspace"
                @ask-ai="handleAskAi"
                @move="askMove"
                @rename="openRename"
                @copy-path="handleCopyPath"
                @extract="askExtract"
                @delete="askDelete"
                @restore="handleRestore"
                @purge="askPurge"
                @empty-trash="askEmptyTrash(item)"
              />
            </div>
          </div>
        </div>
      </div>

      <!-- 桌面端（md 及以上）保持原 5 列表格 -->
      <table class="hidden w-full border-collapse text-sm md:table">
        <thead class="sticky top-0 z-10 bg-gray-50/90 backdrop-blur dark:bg-gray-800/90">
          <tr class="text-left text-xs text-gray-500 dark:text-gray-400">
            <th class="w-9 px-2 py-2">
              <input
                v-if="!inTrash"
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="selectionState === 'all'"
                :indeterminate="selectionState === 'partial'"
                :disabled="!selectableItems.length"
                @change="toggleSelectAll"
              />
              <input
                v-else
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="trashSelectionState === 'all'"
                :indeterminate="trashSelectionState === 'partial'"
                :disabled="!selectableTrashItems.length"
                @change="toggleSelectAllTrash"
              />
            </th>
            <th class="px-3 py-2 font-medium">
              <button type="button" class="inline-flex items-center gap-1 hover:text-gray-800 dark:hover:text-gray-200" @click="toggleHeaderSort('name')">
                <span>名称</span>
                <span v-if="sortBy === 'name'" class="text-[10px] text-primary">{{ sortDir === "asc" ? "↑" : "↓" }}</span>
              </button>
            </th>
            <th class="w-24 px-3 py-2 font-medium">
              <button type="button" class="inline-flex items-center gap-1 hover:text-gray-800 dark:hover:text-gray-200" @click="toggleHeaderSort('size')">
                <span>大小</span>
                <span v-if="sortBy === 'size'" class="text-[10px] text-primary">{{ sortDir === "asc" ? "↑" : "↓" }}</span>
              </button>
            </th>
            <th class="w-40 px-3 py-2 font-medium">
              <button type="button" class="inline-flex items-center gap-1 hover:text-gray-800 dark:hover:text-gray-200" @click="toggleHeaderSort('mtime')">
                <span>{{ inTrash ? "删除时间" : "修改时间" }}</span>
                <span v-if="sortBy === 'mtime'" class="text-[10px] text-primary">{{ sortDir === "asc" ? "↑" : "↓" }}</span>
              </button>
            </th>
            <th class="w-20 px-3 py-2 text-right font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading || searching">
            <td colspan="5" class="px-3 py-10 text-center text-xs text-gray-400">
              {{ searching ? "正在搜索…" : "正在加载…" }}
            </td>
          </tr>
          <tr v-else-if="!visibleItems.length">
            <td colspan="5" class="px-3 py-10 text-center text-xs text-gray-400">
              <div class="flex flex-col items-center gap-2">
                <span>
                  {{ loadFailed ? "目录读取失败，请重试" : keyword ? "没有匹配的文件" : typeFilter !== "all" ? `当前目录没有「${activeTypeFilter.label}」类型的文件` : inTrash ? "回收站是空的" : onlyShared ? "这个目录没有分享过的文件，可用顶部「已分享」跨目录查看" : isPublicDir ? "公共资源里还没有可展示的内容" : "这个目录还是空的，上传一个文件试试" }}
                </span>
                <button
                  v-if="loadFailed"
                  type="button"
                  class="rounded-lg border border-gray-200 bg-white px-3 py-1 text-xs font-medium text-gray-700 hover:border-primary hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
                  @click="refreshCurrentView(true)"
                >重试</button>
                <button
                  v-else-if="!keyword && typeFilter !== 'all'"
                  type="button"
                  class="rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary hover:bg-primary/10"
                  @click="selectTypeFilter('all')"
                >显示全部类型</button>
                <button
                  v-else-if="!inTrash && !isVirtualRoot && !showHidden && hiddenCount > 0"
                  type="button"
                  class="rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary hover:bg-primary/10"
                  @click="showHidden = true"
                >显示本目录的 {{ hiddenCount }} 个隐藏文件</button>
              </div>
            </td>
          </tr>
          <tr
            v-for="item in visibleItems"
            v-else
            :key="item.path"
            class="cursor-default select-none border-t border-gray-100 transition-colors dark:border-gray-800"
            :class="[
              (inTrash ? selectedTrashPaths.has(item.path) : selectedPaths.has(item.path))
                ? 'bg-primary/10 hover:bg-primary/15 dark:bg-primary/20 dark:hover:bg-primary/25'
                : isHiddenEntry(item)
                  ? 'bg-gray-50/50 hover:bg-gray-100 dark:bg-gray-800/25 dark:hover:bg-gray-800/70'
                  : 'hover:bg-gray-100 dark:hover:bg-gray-800/70',
              isHiddenEntry(item) ? 'group' : '',
            ]"
            :title="item.is_dir ? '双击进入目录' : '双击打开预览'"
            @dblclick="openItem(item)"
            @contextmenu.prevent.stop="openItemContextMenu($event, item)"
          >
            <td class="px-2 py-2" @dblclick.stop>
              <input
                v-if="canSelect(item)"
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="selectedPaths.has(item.path)"
                @change="toggleSelect(item.path)"
              />
              <input
                v-else-if="canSelectTrash(item)"
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="selectedTrashPaths.has(item.path)"
                @change="toggleSelectTrash(item.path)"
              />
            </td>
            <td class="min-w-0 px-3 py-2">
              <div class="min-w-0">
                <button
                  v-if="item.is_dir"
                  type="button"
                  class="flex min-w-0 items-center gap-2 text-left"
                  @click.stop="navigate(item.path)"
                  @dblclick.stop
                >
                  <component
                    :is="FolderIcon"
                    class="h-4 w-4 shrink-0 text-amber-500 transition-opacity"
                    :class="isHiddenEntry(item) ? 'opacity-65 group-hover:opacity-100' : ''"
                    aria-hidden="true"
                  />
                  <span v-if="inTrash" class="truncate font-medium text-gray-800 hover:text-primary dark:text-gray-200">{{ parseTrashedFileName(item.name).displayName }}</span>
                  <span v-else-if="isTrashRootItem(item)" class="truncate font-medium text-gray-800 hover:text-primary dark:text-gray-200">回收站</span>
                  <span
                    v-else
                    class="truncate font-medium hover:text-primary"
                    :class="isHiddenEntry(item) ? 'font-mono text-[13px] text-gray-600 dark:text-gray-300' : 'text-gray-800 dark:text-gray-200'"
                  >{{ displayFileName(item.name) }}</span>
                  <span
                    v-if="isHiddenEntry(item)"
                    class="shrink-0 rounded-full border border-dashed border-gray-300 bg-gray-50 px-1.5 py-0.5 text-[10px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400"
                  >隐藏</span>
                </button>
                <div v-else class="flex min-w-0 items-center gap-2">
                  <component
                    :is="fileIcon(item.name)"
                    class="h-4 w-4 shrink-0 transition-opacity"
                    :class="[fileIconTone(item.name), isHiddenEntry(item) ? 'opacity-65 group-hover:opacity-100' : '']"
                    aria-hidden="true"
                  />
                  <span v-if="inTrash" class="truncate text-gray-800 dark:text-gray-200" :title="parseTrashedFileName(item.name).originalName">{{ parseTrashedFileName(item.name).displayName }}</span>
                  <span
                    v-else
                    class="truncate"
                    :class="isHiddenEntry(item) ? 'font-mono text-[13px] text-gray-600 dark:text-gray-300' : 'text-gray-800 dark:text-gray-200'"
                    :title="item.path"
                  >{{ displayFileName(item.name) }}</span>
                  <span
                    v-if="isHiddenEntry(item)"
                    class="shrink-0 rounded-full border border-dashed border-gray-300 bg-gray-50 px-1.5 py-0.5 text-[10px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-400"
                  >隐藏</span>
                <button
                  v-if="!inTrash && sharesFor(item).some((row) => row.status === 'active')"
                  type="button"
                  class="shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700 hover:bg-emerald-100 dark:border-emerald-800/60 dark:bg-emerald-950/40 dark:text-emerald-300"
                  :title="shareChipTitle(item)"
                  @click.stop="openFileShareDrawer(item)"
                >{{ shareChipLabel(item) }}</button>
                </div>
                <p
                  v-if="searchMode === 'all'"
                  class="mt-0.5 truncate pl-6 text-[10px] text-gray-400"
                  :title="relativeParentLabel(item.path)"
                >
                  {{ relativeParentLabel(item.path) }}
                </p>
                <p
                  v-else-if="sysDirHint(item)"
                  class="mt-0.5 truncate pl-6 text-[10px] text-gray-400"
                  :title="sysDirHint(item)"
                >
                  {{ sysDirHint(item) }}
                </p>
              </div>
            </td>
            <td class="px-3 py-2 text-xs text-gray-500 dark:text-gray-400">
              <WorkspaceEmptyDirBadge v-if="!inTrash && item.is_dir && item.is_empty === true" />
              <template v-else>{{ item.is_dir ? "—" : formatSize(item.size) }}</template>
            </td>
            <td class="px-3 py-2 text-xs text-gray-500 dark:text-gray-400">{{ formatItemTime(item) }}</td>
            <td class="px-3 py-2" @dblclick.stop>
              <div class="flex justify-end">
                <WorkspaceRowActions
                  v-if="!isVirtualRoot || searchMode === 'all'"
                  :item="item"
                  :in-trash="inTrash"
                  :is-trash-root="isTrashRootItem(item)"
                  :is-admin-scope="scope === 'admin_all'"
                  :is-system-protected="isSystemProtectedItem(item)"
                  :can-manage="canManageItem(item)"
                  :user-workspace-root="userWorkspaceRoot"
                  :allow-copy-to-workspace="isTeamItem(item)"
                  :team-share-disabled="isTeamShareDisabled(item)"
                  @open-dir="handleOpenDir"
                  @preview="handlePreview"
                  @download="handleDownload"
                  @download-zip="handleDownloadZip"
                  @share="openShare"
                  @copy-and-share="handleCopyAndShare"
                  :allow-grant-directory="canGrantDirectory(item)"
                :has-writable-team-space="writableTeamSpaces.length > 0"
                  @grant-directory="askGrantDirectory"
                @file-versions="openVersionDrawer"
                @copy-to-team-space="askCopyToTeamSpace"
                  @copy-to-workspace="askCopyToWorkspace"
                  @ask-ai="handleAskAi"
                  @move="askMove"
                  @rename="openRename"
                  @copy-path="handleCopyPath"
                  @extract="askExtract"
                  @delete="askDelete"
                  @restore="handleRestore"
                  @purge="askPurge"
                  @empty-trash="askEmptyTrash(item)"
                />
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 卡片视图 -->
    <div
      v-else
      class="min-h-0 flex-1 overflow-y-auto overflow-x-hidden rounded-xl bg-white p-2 dark:bg-gray-900"
      :class="(selectedPaths.size && !inTrash) || (selectedTrashPaths.size && inTrash) ? 'pb-24 md:pb-2' : ''"
      @contextmenu.prevent="openEmptyContextMenu($event)"
    >
      <p v-if="loading || searching" class="py-10 text-center text-xs text-gray-400">
        {{ searching ? "正在搜索…" : "正在加载…" }}
      </p>
      <div v-else-if="!visibleItems.length" class="flex flex-col items-center gap-2 py-10 text-center text-xs text-gray-400">
        <span>
          {{ loadFailed ? "目录读取失败，请重试" : keyword ? "没有匹配的文件" : typeFilter !== "all" ? `当前目录没有「${activeTypeFilter.label}」类型的文件` : inTrash ? "回收站是空的" : onlyShared ? "这个目录没有分享过的文件，可用顶部「已分享」跨目录查看" : isPublicDir ? "公共资源里还没有可展示的内容" : "这个目录还是空的，上传一个文件试试" }}
        </span>
        <button
          v-if="loadFailed"
          type="button"
          class="rounded-lg border border-gray-200 bg-white px-3 py-1 text-xs font-medium text-gray-700 hover:border-primary hover:text-primary dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
          @click="refreshCurrentView(true)"
        >重试</button>
        <button
          v-else-if="!keyword && typeFilter !== 'all'"
          type="button"
          class="rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary hover:bg-primary/10"
          @click="selectTypeFilter('all')"
        >显示全部类型</button>
        <button
          v-else-if="!inTrash && !isVirtualRoot && !showHidden && hiddenCount > 0"
          type="button"
          class="rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary hover:bg-primary/10"
          @click="showHidden = true"
        >显示本目录的 {{ hiddenCount }} 个隐藏文件</button>
      </div>
      <!-- 大图相册风：aspect-[4/3] 满宽媒体区 + 左上悬浮勾选 + 紧凑信息底栏（文件名与 ⋮ 并排） -->
      <div v-else class="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 2xl:grid-cols-6">
        <div
          v-for="item in visibleItems"
          :key="item.path"
          class="group flex flex-col overflow-hidden rounded-xl border bg-white transition-all hover:border-primary/40 hover:shadow-sm dark:bg-gray-800/60"
          :class="[
            (inTrash ? selectedTrashPaths.has(item.path) : selectedPaths.has(item.path))
              ? 'border-primary/50 ring-2 ring-primary/70'
              : isHiddenEntry(item)
                ? 'border-dashed border-gray-300 bg-gray-50/40 dark:border-gray-700'
                : 'border-gray-200 dark:border-gray-800',
          ]"
          :title="item.is_dir ? '点击进入目录' : '双击打开预览'"
          @click="onMobileGridFileTap(item)"
          @dblclick.stop="item.is_dir ? undefined : openItem(item)"
          @contextmenu.prevent.stop="openItemContextMenu($event, item)"
        >
          <div
            class="relative flex aspect-[4/3] w-full items-center justify-center overflow-hidden bg-gray-50 dark:bg-gray-800/80"
            :class="item.is_dir ? 'cursor-pointer' : ''"
            :title="item.path"
            @click="item.is_dir ? navigate(item.path) : undefined"
          >
            <img
              v-if="shouldAutoLoadThumb(item)"
              :src="itemPreviewUrl(item)"
              :alt="displayFileName(item.name)"
              loading="lazy"
              decoding="async"
              class="h-full w-full object-cover transition-transform duration-200 group-hover:scale-[1.02]"
              @error="onThumbError(item.path)"
            />
            <!-- 大图先给占位（与行视图同一套判定）：点一下才拉这张原图 -->
            <button
              v-else-if="isHeavyImage(item)"
              type="button"
              class="grid h-full w-full place-items-center gap-1 text-gray-400 transition-colors hover:text-primary"
              :title="`${formatSize(Number(item.size || 0))} 的图片：点击加载缩略图`"
              @click.stop="forceLoadThumb(item)"
            >
              <component :is="fileIcon(item.name)" class="h-10 w-10 select-none" aria-hidden="true" />
              <span class="text-[10px] font-semibold leading-none">点击加载</span>
            </button>
            <component
              :is="fileIcon(item.name, item.is_dir)"
              v-else
              class="h-10 w-10 select-none transition-opacity"
              :class="[fileIconTone(item.name, item.is_dir), isHiddenEntry(item) ? 'opacity-65 group-hover:opacity-100' : '']"
              aria-hidden="true"
            />
            <span
              v-if="isHiddenEntry(item)"
              class="absolute right-2 top-2 rounded-full border border-dashed border-gray-300 bg-white/90 px-1.5 py-0.5 text-[10px] font-medium leading-none text-gray-500 dark:border-gray-600 dark:bg-gray-900/85 dark:text-gray-400"
            >隐藏</span>

            <label
              v-if="canSelect(item) || canSelectTrash(item)"
              class="absolute left-2 top-2 z-10 flex h-6 w-6 cursor-pointer items-center justify-center rounded-md bg-white/85 shadow-sm backdrop-blur-sm transition-opacity dark:bg-gray-900/80"
              :class="(inTrash ? selectedTrashPaths.has(item.path) : selectedPaths.has(item.path)) ? 'opacity-100' : 'opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:focus-within:opacity-100'"
              @click.stop
              @dblclick.stop
            >
              <input
                type="checkbox"
                class="rounded border-gray-300 text-primary focus:ring-primary/30"
                :checked="inTrash ? selectedTrashPaths.has(item.path) : selectedPaths.has(item.path)"
                @change="inTrash ? toggleSelectTrash(item.path) : toggleSelect(item.path)"
              />
            </label>
          </div>

          <div class="flex items-center justify-between gap-1.5 border-t border-gray-100 px-2.5 py-2 dark:border-gray-700/60">
            <div
              class="min-w-0 flex-1"
              :class="item.is_dir ? 'cursor-pointer' : ''"
              :title="item.path"
              @click="item.is_dir ? navigate(item.path) : undefined"
            >
              <p v-if="inTrash" class="truncate text-xs font-medium text-gray-800 dark:text-gray-100">{{ parseTrashedFileName(item.name).displayName }}</p>
              <p v-else-if="isTrashRootItem(item)" class="truncate text-xs font-medium text-gray-800 dark:text-gray-100">回收站</p>
              <p
                v-else
                class="truncate text-xs font-medium"
                :class="isHiddenEntry(item) ? 'font-mono text-gray-600 dark:text-gray-300' : 'text-gray-800 dark:text-gray-100'"
              >{{ displayFileName(item.name) }}</p>
              <!-- 卡片视图的「已分享」胶囊放在信息栏里，不能放进上面的缩略图容器：
                   那里是 `overflow-hidden` + 图片 `w-full`，胶囊会被裁掉或把图片挤变形。 -->
              <button
                v-if="!inTrash && sharesFor(item).some((row) => row.status === 'active')"
                type="button"
                class="mt-0.5 inline-flex shrink-0 items-center rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-emerald-700 hover:bg-emerald-100 dark:border-emerald-800/60 dark:bg-emerald-950/40 dark:text-emerald-300"
                :title="shareChipTitle(item)"
                @click.stop="openFileShareDrawer(item)"
              >{{ shareChipLabel(item) }}</button>
              <p class="mt-0.5 truncate text-[10px] text-gray-400" :title="sysDirHint(item) || undefined">
                <template v-if="searchMode === 'all'">{{ relativeParentLabel(item.path) }}</template>
                <template v-else-if="sysDirHint(item)">{{ sysDirHint(item) }}</template>
                <template v-else>{{ item.is_dir ? "文件夹" : formatSize(item.size) }}</template>
                <WorkspaceEmptyDirBadge
                  v-if="!inTrash && item.is_dir && item.is_empty === true"
                  class="ml-1 align-middle"
                />
              </p>
            </div>
            <div
              class="flex-shrink-0 transition-opacity"
              :class="openActionPath === item.path ? 'opacity-100' : 'opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:focus-within:opacity-100'"
              @click.stop
              @dblclick.stop
            >
              <WorkspaceRowActions
                v-if="!isVirtualRoot || searchMode === 'all'"
                :item="item"
                :in-trash="inTrash"
                :is-trash-root="isTrashRootItem(item)"
                :is-admin-scope="scope === 'admin_all'"
                :is-system-protected="isSystemProtectedItem(item)"
                :can-manage="canManageItem(item)"
                :user-workspace-root="userWorkspaceRoot"
                :allow-copy-to-workspace="isTeamItem(item)"
                :team-share-disabled="isTeamShareDisabled(item)"
                @open-dir="handleOpenDir"
                @preview="handlePreview"
                @download="handleDownload"
                @download-zip="handleDownloadZip"
                @share="openShare"
                @copy-and-share="handleCopyAndShare"
                :allow-grant-directory="canGrantDirectory(item)"
                :has-writable-team-space="writableTeamSpaces.length > 0"
                @grant-directory="askGrantDirectory"
                @file-versions="openVersionDrawer"
                @copy-to-team-space="askCopyToTeamSpace"
                @copy-to-workspace="askCopyToWorkspace"
                @ask-ai="handleAskAi"
                @move="askMove"
                @rename="openRename"
                @copy-path="handleCopyPath"
                @extract="askExtract"
                @delete="askDelete"
                @restore="handleRestore"
                @purge="askPurge"
                @empty-trash="askEmptyTrash(item)"
                @open-change="(isOpen) => onCardMenuOpenChange(item.path, isOpen)"
              />
            </div>
          </div>
        </div>
      </div>
    </div>
    </div>

    <!-- 底部统计状态栏 -->
    <div class="flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-gray-400">
      <div class="flex flex-wrap items-center gap-2">
        <span>
          <template v-if="visibleItems.length !== sourceItems.length">
            显示 {{ visibleItems.length }} / {{ sourceItems.length }} 项
          </template>
          <template v-else>
            共 {{ visibleItems.length }} 项
          </template>
        </span>
        <span v-if="visibleFileTotalBytes > 0">· 文件合计 {{ formatSize(visibleFileTotalBytes) }}</span>
        <button
          v-if="typeFilter !== 'all' || keyword.trim()"
          type="button"
          class="text-primary hover:underline"
          @click="resetFilters"
        >重置筛选</button>
      </div>
      <span class="hidden sm:inline text-[10px] text-gray-400/80">
        支持右键菜单 · 快捷键：F2 重命名 · Delete 删除 · Ctrl/⌘+A 全选
      </span>
    </div>

    <InputModal
      v-if="dialog"
      v-model:model-value="dialogDraft"
      :title="dialogTitle"
      :message="dialogMessage"
      :placeholder="dialogPlaceholder"
      :confirm-text="dialog === 'rename' ? '保存' : '创建'"
      :loading="dialogSubmitting"
      @confirm="submitDialog"
      @cancel="closeDialog"
    />

    <!-- 新建团队空间：只收一个名字，slug 由后端按名字生成（纯中文名会落到 space-xxxx） -->
    <InputModal
      v-if="createSpaceDialog"
      v-model:model-value="createSpaceName"
      title="新建团队空间"
      message="建好后从左栏「团队空间」进入，按目录授权"
      placeholder="空间名称，例如：产品设计"
      confirm-text="创建"
      :loading="createSpaceSubmitting"
      @confirm="submitCreateSpace"
      @cancel="closeCreateSpace"
    />

    <!-- 团队空间改名：与新建共用同一个 `InputModal`，预填当前空间名；确认走
         `updateTeamSpace(id, {name})`，成功后再重拉列表让左栏与面包屑一起变。 -->
    <InputModal
      v-if="renameSpaceTarget"
      v-model:model-value="renameSpaceName"
      title="编辑团队空间"
      :message="`修改「${renameSpaceTarget.name}」的空间名称`"
      placeholder="空间名称"
      confirm-text="保存"
      :loading="renameSpaceSubmitting"
      @confirm="submitRenameSpace"
      @cancel="closeRenameSpace"
    />

    <!-- 团队目录授权抽屉：显式授权可改、继承只读。写入目标来自 `grantTarget` 快照
         （打开时冻结），不绑实时的 `activeSpaceId` / `activeTeamRelPath`——抽屉开着时
         用户后退或导航，实时值换了人，保存就会把 A 空间的名单写到 B 空间。
         入口：左栏团队空间行的右键 / ⋯「授权」（= 空间根，见 `handleSpaceAction`）
         与团队目录工具栏的「授权此目录」（= 当前子目录，见 `openGrantDrawer`）。 -->
    <TeamSpaceGrantDrawer
      :open="grantDrawerOpen && !!grantTarget"
      :space-id="grantTarget?.spaceId || ''"
      :space-name="grantTarget?.spaceName || ''"
      :rel-path="grantTarget?.relPath ?? null"
      :member-count="grantTargetSpace?.member_count ?? 0"
      :usage-bytes="grantTargetSpace?.usage_bytes ?? 0"
      :file-count="grantTargetSpace?.file_count ?? 0"
      :owner-user-id="grantTargetSpace?.owner_user_id ?? 0"
      :owner-user-name="grantTargetSpace?.owner_user_name ?? null"
      :can-assign-owner="grantTargetSpace?.can_assign_owner === true"
      @close="closeGrantDrawer"
      @saved="onGrantsSaved"
      @save-failed="onGrantSaveFailed"
      @owner-changed="onOwnerChanged"
    />

    <!-- 属性详情：只读一屏，回答「这个空间是谁的、占多少、一共给了谁什么」。
         与授权抽屉的分工：那个回答「这个目录谁能做什么」。 -->
    <TeamSpaceInfoDialog
      v-if="infoSpaceTarget"
      :open="true"
      :space-id="infoSpaceTarget.id"
      :space-name="infoSpaceTarget.name"
      :can-manage="infoSpaceTarget.can_manage === true"
      @close="closeSpaceInfo"
      @changed="onSpaceMetaChanged"
    />

    <!-- 团队文件历史版本：覆盖写前平台自动留的副本，可预览、可回滚。
         目标是打开时冻结的快照（与授权抽屉同理），避免抽屉开着时导航导致展示错文件。 -->
    <FileVersionDrawer
      :open="versionDrawerOpen && !!versionTarget"
      :file-path="versionTarget?.path || ''"
      :file-name="versionTarget?.name || ''"
      :can-restore="versionTarget?.canRestore === true"
      @close="closeVersionDrawer"
      @restored="onVersionRestored"
    />

    <!-- 解压目标目录选择器：支持在「我的目录」与「可写且启用中的团队空间」之间切换 -->
    <WorkspaceDirectorySaveDialog
      :visible="!!extractDialog"
      :default-filename="extractDialog?.defaultName || ''"
      :default-path="extractDialog?.parentPath || null"
      :team-spaces="teamSpaces"
      :allow-team-spaces="true"
      :submitting="extractSubmitting"
      :allow-empty-name="true"
      title="解压到目录"
      subtitle="选择解压目标目录（团队空间目录需要可写权限）"
      name-label="子文件夹名（留空直接解到所选目录）"
      submit-label="解压"
      @close="extractDialog = null"
      @save="submitExtract"
    />

    <!-- 「复制到团队空间」的空间选择（多个可写空间时才出现）。
         只有一个空间时跳过这一步直接进目录选择——多一次无意义的选择只会拖慢动作。 -->
    <Teleport to="body">
      <div
        v-if="teamCopyPicker"
        class="fixed inset-0 z-[1240] flex items-end justify-center bg-gray-900/40 p-0 sm:items-center sm:p-4"
        @click.self="teamCopyPicker = null"
      >
        <div class="w-full max-w-md overflow-hidden rounded-t-2xl bg-white shadow-2xl sm:rounded-2xl dark:bg-gray-900">
          <div class="flex items-center justify-between border-b border-gray-100 px-4 py-3 dark:border-gray-800">
            <h3 class="text-sm font-bold text-gray-900 dark:text-gray-100">复制到哪个团队空间？</h3>
            <button
              type="button"
              class="text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
              aria-label="关闭"
              @click="teamCopyPicker = null"
            >✕</button>
          </div>
          <div class="max-h-[60vh] space-y-2 overflow-y-auto px-4 py-3">
            <button
              v-for="space in writableTeamSpaces"
              :key="`copy-target-${space.id}`"
              type="button"
              class="flex w-full items-start gap-2.5 rounded-xl border border-gray-200 px-3 py-2.5 text-left hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-800"
              @click="teamCopyPicker && openTeamCopyDirPicker(teamCopyPicker.item, space)"
            >
              <span class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-blue-500 to-blue-600 text-[11px] font-bold text-white">
                {{ (space.name || "空").slice(0, 1) }}
              </span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[13px] font-semibold text-gray-900 dark:text-gray-100">{{ space.name }}</span>
                <span class="mt-0.5 block text-[11px] text-gray-400">
                  {{ space.member_count ?? 0 }} 人 · {{ formatSize(space.usage_bytes ?? 0) }}
                </span>
              </span>
              <span class="shrink-0 text-gray-300 dark:text-gray-600">›</span>
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动 / 复制到目录选择器（复用同一套目录树） -->
    <WorkspaceDirectorySaveDialog
      :visible="!!dirActionDialog"
      :default-filename="''"
      :default-path="dirActionDialog?.defaultPath || null"
      :restrict-root-path="dirActionDialog?.restrictRootPath ?? null"
      :restrict-hint="dirActionDialog?.restrictHint || ''"
      :exclude-paths="dirActionDialog?.excludePaths || []"
      :submitting="dirActionSubmitting"
      :hide-name-input="true"
      :title="dirActionDialog?.mode === 'copy' ? '复制到我的目录' : dirActionDialog?.mode === 'copy-to-team' ? '复制到团队空间' : '移动到目录'"
      :subtitle="dirActionDialog?.subtitle || '选择目标目录（团队空间目录需要可写权限）'"
      :submit-label="dirActionDialog?.mode === 'copy' ? '复制到此目录' : dirActionDialog?.mode === 'copy-to-team' ? '复制到此目录' : '移动到此目录'"
      @close="dirActionDialog = null"
      @save="submitDirAction"
    />

    <!-- 右键上下文菜单（列表行 / 卡片 / 空白区） -->
    <Teleport to="body">
      <div
        v-if="contextMenu"
        ref="contextMenuRef"
        :style="{ top: `${contextMenu.top}px`, left: `${contextMenu.left}px` }"
        class="fixed z-[1250] w-48 overflow-hidden rounded-xl border border-gray-200 bg-white py-1 shadow-xl dark:border-gray-700 dark:bg-gray-800"
        role="menu"
        @click.stop
        @contextmenu.prevent
      >
        <template v-for="entry in contextMenuEntries" :key="entry.key">
          <div
            v-if="entry.key === 'header'"
            class="select-none border-b border-gray-100 px-3 py-1.5 text-[10px] font-bold text-primary/80 dark:border-gray-700/80 dark:text-primary/70"
          >
            <WorkspaceActionIcon :name="entry.icon" class="inline-block align-[-2px]" />
            <span class="ml-1">{{ entry.label }}</span>
          </div>
          <template v-else>
            <div
              v-if="entry.separatorBefore"
              class="my-1 border-t border-gray-100 dark:border-gray-700/80"
              role="separator"
            />
            <button
              type="button"
              role="menuitem"
              class="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40"
              :class="entry.danger
                ? 'text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40'
                : 'text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60'"
              :disabled="entry.disabled"
              :title="entry.disabledHint || entry.label"
              @click="runContextMenuAction(entry.key)"
            >
              <WorkspaceActionIcon :name="entry.icon" />
              <span class="truncate">{{ entry.label }}</span>
            </button>
          </template>
        </template>
      </div>
    </Teleport>

    <!-- 预览复用聊天页的 Canvas：markdown 渲染 / 代码高亮 / CSV 透视 / 文档查看器全都在这里，
         自己再写一套预览只会出现「同一个文件两种样子」 -->
    <ChatCanvas
      v-model:pinned="canvasPinned"
      :visible="canvasVisible"
      :data="canvasData"
      :user-workspace-root="userWorkspaceRoot"
      dock-side="right"
      @close="closeCanvas"
      @content-saved="handleCanvasSaved"
      @analyze-output="handleCanvasAnalyzeOutput"
    />

    <!-- 传准 rel_path：本页已按 userWorkspaceRoot 切好，比弹窗自己按目录名猜可靠 -->
    <ShareFileDialog
      :visible="!!shareTarget"
      :file-path="shareTarget?.path || ''"
      :rel-path="shareTarget?.relPath || ''"
      :file-name="shareTarget?.name || ''"
      :file-size="shareTarget?.size || 0"
      :source-scope="shareTarget?.sourceScope || 'personal'"
      :team-space-id="shareTarget?.teamSpaceId || ''"
      :share-kind="shareTarget?.shareKind || 'file'"
      @close="shareTarget = null"
      @created="handleShareCreated"
      @revoked="loadShareIndex"
      @toast="showToast"
    />

    <FileShareListDrawer
      v-if="shareDrawer.open"
      :open="shareDrawer.open" 
      :items="drawerShareRows"
      :title="shareDrawer.title"
      :subtitle="shareDrawer.subtitle"
      :grouped="shareDrawer.grouped"
      :busy-id="shareBusyId"
      @close="shareDrawer.open = false"
      @copy="onShareDrawerCopy"
      @revoke="onShareDrawerRevoke"
      @toggle-mode="onShareDrawerToggleMode"
      @go="onShareDrawerGo"
      @create="onShareDrawerCreate"
    />

    <ConfirmModal
      v-if="confirmAction"
      :title="confirmAction.title"
      :message="confirmAction.message"
      :confirm-text="confirmAction.confirmText"
      :type="confirmAction.type || 'danger'"
      :loading="confirmSubmitting"
      @confirm="runConfirmAction"
      @cancel="confirmAction = null"
    />

    <!-- 移动端（<768px）吸底批量操作栏（常规目录 & 回收站双态，适配安全区） -->
    <Teleport to="body">
      <div
        v-if="(selectedPaths.size && !inTrash) || (selectedTrashPaths.size && inTrash)"
        class="fixed bottom-3 left-3 right-3 z-[70] mb-[env(safe-area-inset-bottom)] rounded-2xl border border-slate-700/80 bg-slate-900 p-3 text-white shadow-2xl md:hidden"
      >
        <div class="mb-2 flex items-center justify-between text-xs text-slate-300">
          <span>
            {{ inTrash ? `回收站已选 ${selectedTrashPaths.size} 项` : `已选 ${selectedPaths.size} 项` }}
          </span>
          <button
            type="button"
            class="font-semibold text-sky-300"
            @click="inTrash ? clearTrashSelection() : clearSelection()"
          >取消选择</button>
        </div>
        <div v-if="!inTrash" class="grid gap-2 text-xs font-semibold" :class="canBatchMove ? 'grid-cols-3' : 'grid-cols-2'">
          <button
            type="button"
            class="whitespace-nowrap rounded-lg bg-white/15 py-2 text-white disabled:opacity-50"
            :disabled="batchDownloading"
            @click="handleBatchDownload"
          >{{ batchDownloading ? "打包中…" : "打包下载" }}</button>
          <button
            v-if="canBatchMove"
            type="button"
            class="whitespace-nowrap rounded-lg bg-white/15 py-2 text-white"
            @click="askBatchMove"
          >移动到…</button>
          <button
            type="button"
            class="whitespace-nowrap rounded-lg bg-rose-600 py-2 text-white"
            @click="askBatchDelete"
          >批量删除</button>
        </div>
        <div v-else class="grid grid-cols-2 gap-2 text-xs font-semibold">
          <button
            type="button"
            class="whitespace-nowrap rounded-lg bg-primary py-2 text-white"
            @click="askBatchRestore"
          >批量还原</button>
          <button
            type="button"
            class="whitespace-nowrap rounded-lg bg-rose-600 py-2 text-white"
            @click="askBatchPurge"
          >批量彻底删除</button>
        </div>
      </div>
    </Teleport>

    <!-- 移动端（<768px）新建 / 上传 / 最近 / 刷新 Bottom Sheet -->
    <Teleport to="body">
      <div
        v-if="mobileAddSheetOpen"
        class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileAddSheetOpen = false"
      >
        <div class="w-full max-h-[82dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900">
          <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="flex items-center justify-between pb-2.5 border-b border-gray-100 dark:border-gray-800">
            <span class="text-sm font-bold text-gray-900 dark:text-gray-100">工作空间操作</span>
            <button
              type="button"
              class="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
              @click="mobileAddSheetOpen = false"
            >关闭</button>
          </div>
          <div class="divide-y divide-gray-100 text-sm font-medium dark:divide-gray-800">
            <button
              type="button"
              class="flex w-full items-center justify-between py-3 text-primary disabled:opacity-40"
              :disabled="!canCreateHere"
              @click="mobileAddSheetOpen = false; fileInputRef?.click()"
            >
              <span>{{ uploading ? "继续上传到当前目录" : "上传文件到当前目录" }}</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center justify-between py-3 text-primary disabled:opacity-40"
              :disabled="!canCreateHere || !supportsFolderUpload"
              @click="mobileAddSheetOpen = false; pickUploadFolder()"
            >
              <span>上传文件夹到当前目录</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center justify-between py-3 text-gray-800 disabled:opacity-40 dark:text-gray-100"
              :disabled="!canCreateHere"
              @click="mobileAddSheetOpen = false; openCreate('dir')"
            >
              <span>新建文件夹</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center justify-between py-3 text-gray-800 disabled:opacity-40 dark:text-gray-100"
              :disabled="!canCreateHere"
              @click="mobileAddSheetOpen = false; openCreate('file')"
            >
              <span>新建文件</span>
            </button>
            <button
              type="button"
              class="flex w-full items-center justify-between py-3 text-gray-800 disabled:opacity-40 dark:text-gray-100"
              :disabled="loading || searching"
              @click="mobileAddSheetOpen = false; refreshCurrentView(true)"
            >
              <span>刷新当前目录</span>
            </button>
          </div>
          <div class="mt-3 border-t border-gray-100 pt-3 dark:border-gray-800">
            <p class="mb-2 text-xs font-semibold text-gray-400">最近打开的文件</p>
            <p v-if="!recentFiles.length" class="py-2 text-xs text-gray-400">还没有打开过文件</p>
            <div v-else class="space-y-1">
              <button
                v-for="recent in recentFiles.slice(0, 6)"
                :key="`m-recent-${recent.path}`"
                type="button"
                class="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-800"
                @click="mobileAddSheetOpen = false; openRecent(recent)"
              >
                <component :is="fileIcon(recent.name)" class="h-4 w-4 shrink-0" :class="fileIconTone(recent.name)" aria-hidden="true" />
                <span class="min-w-0 flex-1 truncate">{{ displayFileName(recent.name) }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端「我的」导航面板：我的目录 / 文档 / 上传 / 公共资源 / 回收站。
         取代原先六颗横排胶囊——375px 下六颗必然横向滚动，且滚动条被隐藏。 -->
    <Teleport to="body">
      <div
        v-if="mobileMySheetOpen"
        class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileMySheetOpen = false"
      >
        <div class="w-full max-h-[70dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900">
          <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="flex items-center justify-between border-b border-gray-100 pb-2.5 dark:border-gray-800">
            <span class="text-sm font-bold text-gray-900 dark:text-gray-100">我的</span>
            <button
              type="button"
              class="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
              @click="mobileMySheetOpen = false"
            >关闭</button>
          </div>
          <div class="pt-2">
            <button
              v-for="link in mobileMyLinks"
              :key="`m-my-${link.key}`"
              type="button"
              class="flex w-full items-center gap-2.5 rounded-xl px-2 py-2.5 text-left transition-colors hover:bg-gray-50 dark:hover:bg-gray-800"
              :class="link.active ? 'bg-primary/5' : ''"
              @click="onMobileMyNavClick(link)"
            >
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[13px] font-semibold text-gray-900 dark:text-gray-100">{{ link.label }}</span>
              </span>
              <span
                v-if="link.preferPublic"
                class="shrink-0 rounded-full border border-sky-300 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700 dark:border-sky-700 dark:text-sky-400"
              >只读</span>
              <span
                v-else-if="link.count"
                class="shrink-0 text-[11px] text-gray-400"
              >{{ link.count }}</span>
              <span class="shrink-0 text-gray-300 dark:text-gray-600">›</span>
            </button>
            <!-- 完整目录树：一次跳任意层级的能力不能因为胶囊改成面板就丢掉。
                 它是导航，所以留在导航面板里（原先排在「+操作」的新建/上传/刷新之后）。 -->
            <button
              type="button"
              class="mt-1 flex w-full items-center gap-2.5 rounded-xl border-t border-gray-100 px-2 py-2.5 text-left transition-colors hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800"
              @click="mobileMySheetOpen = false; openMobileTree()"
            >
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[13px] font-semibold text-gray-900 dark:text-gray-100">完整目录树</span>
                <span class="mt-0.5 block text-[11px] text-gray-400">我的 / 公共 / 团队空间，一次跳任意层级</span>
              </span>
              <span class="shrink-0 text-gray-300 dark:text-gray-600">›</span>
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端「团队」空间选择面板：全部空间 + 权限徽标 + 成员数 + 用量。
         原先只有一个胶囊指向「当前或第一个」空间，多空间时第 2、3 个进不去。 -->
    <Teleport to="body">
      <div
        v-if="mobileTeamSheetOpen"
        class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileTeamSheetOpen = false"
      >
        <div class="w-full max-h-[76dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900">
          <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="flex items-center justify-between border-b border-gray-100 pb-2.5 dark:border-gray-800">
            <span class="text-sm font-bold text-gray-900 dark:text-gray-100">
              团队空间<span class="ml-1 text-xs font-normal text-gray-400">{{ teamSpaces.length }} 个</span>
            </span>
            <button
              type="button"
              class="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
              @click="mobileTeamSheetOpen = false"
            >关闭</button>
          </div>
          <div class="space-y-2 pt-3">
            <button
              v-for="space in teamSpaces"
              :key="`m-team-${space.id}`"
              type="button"
              class="flex w-full items-start gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-colors"
              :class="space.status === 0
                ? 'cursor-not-allowed border-gray-200 bg-gray-50/70 opacity-60 dark:border-gray-800 dark:bg-gray-800/40'
                : space.id === activeSpaceId
                  ? 'border-primary bg-primary/5'
                  : 'border-gray-200 bg-white hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:hover:bg-gray-750'"
              :aria-disabled="space.status === 0 ? 'true' : undefined"
              @click="onMobileTeamSpaceClick(space)"
            >
              <span
                class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[11px] font-bold text-white"
                :class="space.status === 0 ? 'bg-gray-400' : 'bg-gradient-to-br from-blue-500 to-blue-600'"
              >
                {{ (space.name || "空").slice(0, 1) }}
              </span>
              <span class="min-w-0 flex-1">
                <span
                  class="block truncate text-[13px] font-bold"
                  :class="space.status === 0
                    ? 'text-gray-400 line-through dark:text-gray-500'
                    : 'text-gray-900 dark:text-gray-100'"
                >{{ space.name }}</span>
                <span class="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[10.5px] text-gray-500 dark:text-gray-400">
                  <span
                    v-if="space.status === 0"
                    class="rounded-full border border-gray-300 px-1.5 text-[10px] font-semibold text-gray-500 dark:border-gray-600 dark:text-gray-400"
                  >已停用</span>
                  <span
                    v-else
                    class="rounded-full border px-1.5 text-[10px] font-semibold"
                    :class="spacePermissionLabel(space).tone === 'emerald'
                      ? 'border-emerald-300 text-emerald-700 dark:border-emerald-700 dark:text-emerald-400'
                      : spacePermissionLabel(space).tone === 'amber'
                        ? 'border-amber-300 text-amber-700 dark:border-amber-700 dark:text-amber-400'
                        : 'border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'"
                  >{{ spacePermissionLabel(space).text }}</span>
                  <span>{{ space.member_count ?? 0 }} 人</span>
                  <span class="text-gray-300 dark:text-gray-600">·</span>
                  <span>{{ formatSize(space.usage_bytes ?? 0) }}</span>
                </span>
              </span>
              <span class="mt-1 shrink-0 text-gray-300 dark:text-gray-600">›</span>
            </button>
            <p v-if="!teamSpaces.length" class="py-6 text-center text-xs text-gray-400">
              还没有团队空间。点右上角「+ 操作」新建。
            </p>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端（<768px）目录树 Bottom Sheet：渲染与桌面左栏**同一个组件**，不另造一套导航 -->
    <Teleport to="body">
      <div
        v-if="mobileTreeSheetOpen"
        class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileTreeSheetOpen = false"
      >
        <div class="w-full max-h-[82dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl dark:bg-gray-900">
          <div class="mx-auto mb-2.5 h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="flex items-center justify-between pb-2.5 border-b border-gray-100 dark:border-gray-800">
            <span class="text-sm font-bold text-gray-900 dark:text-gray-100">目录树</span>
            <button
              type="button"
              class="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
              @click="mobileTreeSheetOpen = false"
            >关闭</button>
          </div>
          <div class="pt-3">
            <TeamSpaceTree
              ref="mobileTeamSpaceTreeRef"
              :user-root="userWorkspaceRoot"
              :public-entries="publicEntries"
              :current-path="currentPath"
              :spaces="teamSpaces"
              :active-space-id="activeSpaceId"
          :active-space-root-path="activeSpaceRootPath"
              :load-space-children="loadTeamSpaceChildren"
              @navigate="navigateFromMobileTree"
              @open-space="openSpaceFromMobileTree"
              @create-space="openCreateSpaceFromMobileTree"
              @space-action="handleSpaceAction"
            />
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 移动端（<768px）筛选与排序 Bottom Sheet -->
    <Teleport to="body">
      <div
        v-if="mobileFilterSheetOpen"
        class="fixed inset-0 z-[110] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden"
        @click.self="mobileFilterSheetOpen = false"
      >
        <div class="w-full max-h-[80dvh] overflow-y-auto rounded-t-2xl bg-white px-4 pt-3 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl space-y-4 dark:bg-gray-900">
          <div class="mx-auto h-1 w-9 rounded-full bg-gray-300 dark:bg-gray-700"></div>
          <div class="flex items-center justify-between">
            <h4 class="text-sm font-bold text-gray-900 dark:text-gray-100">筛选与排序</h4>
            <button
              type="button"
              class="rounded-lg bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-600 dark:bg-gray-800 dark:text-gray-300"
              @click="mobileFilterSheetOpen = false"
            >关闭</button>
          </div>
          <div v-if="!inTrash && !isVirtualRoot">
            <p class="mb-1.5 text-xs font-semibold text-gray-500">隐藏文件</p>
            <label
              class="flex cursor-pointer items-center justify-between gap-3 rounded-xl border px-3 py-2.5 transition-colors"
              :class="showHidden
                ? 'border-primary/40 bg-primary/5 dark:border-primary/50 dark:bg-primary/15'
                : 'border-gray-200 bg-gray-50/70 dark:border-gray-700 dark:bg-gray-800/60'"
            >
              <span class="min-w-0">
                <span class="flex items-center gap-1.5 text-xs font-semibold text-gray-800 dark:text-gray-100">
                  <span>隐藏文件（.xx）</span>
                  <span
                    v-if="hiddenCount > 0"
                    class="rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none"
                    :class="showHidden ? 'bg-primary/15 text-primary' : 'bg-gray-200/80 text-gray-600 dark:bg-gray-700 dark:text-gray-300'"
                  >{{ showHidden ? `+${hiddenCount}` : hiddenCount }}</span>
                </span>
                <span class="mt-0.5 block text-[11px] text-gray-400">展示 .env、.gitignore 等点文件；系统保留目录仍受保护</span>
              </span>
              <input
                v-model="showHidden"
                type="checkbox"
                class="h-4 w-4 shrink-0 rounded border-gray-300 text-primary focus:ring-primary/30"
              />
            </label>
          </div>
          <!-- 移动端没有桌面那排 chips，这里的「只看已分享」是唯一入口；下面那行补上跨目录清单，
               否则手机上只能一个目录一个目录翻。 -->
          <div v-if="!inTrash && !isVirtualRoot">
            <p class="mb-1.5 text-xs font-semibold text-gray-500">分享</p>
            <label
              class="flex cursor-pointer items-center justify-between gap-3 rounded-xl border px-3 py-2.5 transition-colors"
              :class="onlyShared
                ? 'border-primary/40 bg-primary/5 dark:border-primary/50 dark:bg-primary/15'
                : 'border-gray-200 bg-gray-50/70 dark:border-gray-700 dark:bg-gray-800/60'"
            >
              <span class="min-w-0">
                <span class="flex items-center gap-1.5 text-xs font-semibold text-gray-800 dark:text-gray-100">
                  <span>只看已分享</span>
                  <span
                    v-if="sharedFileCount > 0"
                    class="rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none"
                    :class="onlyShared ? 'bg-primary/15 text-primary' : 'bg-gray-200/80 text-gray-600 dark:bg-gray-700 dark:text-gray-300'"
                  >{{ sharedFileCount }}</span>
                </span>
                <span class="mt-0.5 block text-[11px] text-gray-400">只显示当前目录里分享出去的文件</span>
              </span>
              <input
                v-model="onlyShared"
                type="checkbox"
                class="h-4 w-4 shrink-0 rounded border-gray-300 text-primary focus:ring-primary/30"
              />
            </label>
            <button
              type="button"
              class="mt-2 flex w-full items-center justify-between rounded-xl border border-gray-200 bg-white px-3 py-2 text-xs font-medium text-gray-700 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              @click="openAllSharesDrawer(); mobileFilterSheetOpen = false"
            >
              <span>查看全部已分享文件</span>
              <span class="text-gray-400">{{ activeFileShareCount }} 条链接 ›</span>
            </button>
          </div>
          <div>
            <p class="mb-1.5 text-xs font-semibold text-gray-500">文件类型</p>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="opt in TYPE_FILTER_OPTIONS"
                :key="`m-type-${opt.key}`"
                type="button"
                class="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors"
                :class="typeFilter === opt.key
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
                @click="selectTypeFilter(opt.key)"
              >
                <component :is="opt.icon" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{{ opt.label }}</span>
              </button>
            </div>
          </div>
          <div>
            <p class="mb-1.5 text-xs font-semibold text-gray-500">排序方式</p>
            <div class="grid grid-cols-3 gap-1.5">
              <button
                v-for="opt in [{ key: 'mtime', label: '按时间' }, { key: 'name', label: '按名称' }, { key: 'size', label: '按大小' }]"
                :key="`m-sort-${opt.key}`"
                type="button"
                class="rounded-lg border py-1.5 text-xs font-medium transition-colors"
                :class="sortBy === opt.key
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
                @click="sortBy = opt.key as SortKey"
              >{{ opt.label }}</button>
            </div>
            <div class="mt-2 grid grid-cols-2 gap-1.5">
              <button
                type="button"
                class="rounded-lg border py-1.5 text-xs font-medium transition-colors"
                :class="sortDir === 'desc'
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
                @click="sortDir = 'desc'"
              >↓ 降序</button>
              <button
                type="button"
                class="rounded-lg border py-1.5 text-xs font-medium transition-colors"
                :class="sortDir === 'asc'
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-gray-200 bg-white text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300'"
                @click="sortDir = 'asc'"
              >↑ 升序</button>
            </div>
          </div>
          <div class="grid grid-cols-2 gap-2 border-t border-gray-100 pt-2 dark:border-gray-800">
            <button
              type="button"
              class="rounded-lg border border-gray-300 py-2 text-xs font-semibold text-gray-700 dark:border-gray-700 dark:text-gray-200"
              @click="selectTypeFilter('all'); sortBy = 'mtime'; sortDir = 'desc'; showHidden = false; onlyShared = false; mobileFilterSheetOpen = false"
            >重置</button>
            <button
              type="button"
              class="rounded-lg bg-primary py-2 text-xs font-semibold text-white"
              @click="mobileFilterSheetOpen = false"
            >完成</button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue"
import type { Component } from "vue"
import { useRoute, useRouter } from "vue-router"
import axios from "@/utils/axios"
import InputModal from "@/components/InputModal.vue"
import ConfirmModal from "@/components/ConfirmModal.vue"
import WorkspaceRowActions from "@/components/workspace/WorkspaceRowActions.vue"
import type { ManageRowActionEntry, ManageRowActionKey } from "@/components/workspace/WorkspaceRowActions.vue"
import TeamSpaceTree from "@/components/workspace/TeamSpaceTree.vue"
import WorkspaceActionIcon from "@/components/workspace/WorkspaceActionIcon.vue"
import WorkspaceTreeIcon from "@/components/workspace/WorkspaceTreeIcon.vue"
import type { WorkspaceTreeIconName } from "@/components/workspace/WorkspaceTreeIcon.vue"
import type { TeamSpaceAction, TeamSpaceChildEntry } from "@/components/workspace/TeamSpaceTree.vue"
import TeamSpaceGrantDrawer from "@/components/workspace/TeamSpaceGrantDrawer.vue"
import TeamSpaceInfoDialog from "@/components/workspace/TeamSpaceInfoDialog.vue"
import FileVersionDrawer from "@/components/workspace/FileVersionDrawer.vue"
import WorkspaceUploadPanel from "@/components/workspace/WorkspaceUploadPanel.vue"
import WorkspaceEmptyDirBadge from "@/components/workspace/WorkspaceEmptyDirBadge.vue"
import {
  createTeamSpace,
  deleteTeamSpace,
  fetchPathPermission,
  listTeamSpaces,
  updateTeamSpace,
  type TeamSpace,
} from "@/api/fsTeam"
import WorkspaceDirectorySaveDialog from "@/components/embed/WorkspaceDirectorySaveDialog.vue"
import { copyToTeamSpace } from "@/utils/workspaceFilePreview"
import { useConfirm } from "@/composables/useConfirm"
import HeroSilhouette from "@/components/common/HeroSilhouette.vue"
import {
  ArchiveBoxIcon,
  ArrowPathIcon,
  Bars3Icon,
  CheckIcon,
  ChevronDownIcon,
  CodeBracketIcon,
  DocumentPlusIcon,
  DocumentTextIcon,
  FolderIcon,
  FolderPlusIcon,
  LockClosedIcon,
  PhotoIcon,
  Squares2X2Icon,
  TableCellsIcon,
} from "@heroicons/vue/24/outline"
import ChatCanvas from "@/components/embed/ChatCanvas.vue"
import { useWorkspaceCanvas } from "@/composables/chat/useWorkspaceCanvas"
import ShareFileDialog from "@/components/ShareFileDialog.vue"
import FileShareListDrawer from "@/components/workspace/FileShareListDrawer.vue"
import {
  listFileShares,
  revokeFileShare,
  updateFileShareContentMode,
  type FileShareContentMode,
  type FileShareItem,
} from "@/api/fileShare"
import { buildShareCopyText } from "@/utils/shareCopy"
import { useToast } from "@/composables/useToast"
import type { WorkspaceFolderUploadFile } from "@/composables/useWorkspaceUploadQueue"
import {
  createWorkspaceUploadQueue,
  shouldAutoDismissUploads,
  type WorkspaceUploadQueue,
  type WorkspaceUploadSnapshot,
} from "@/utils/workspaceUploadQueue"
import {
  buildWorkspaceActionEntries,
  buildWorkspaceItemMenuContext,
  isExtractableArchive,
  isPublicWorkspaceItem,
} from "@/utils/workspaceActionEntries"
import { workspaceFileIcon, workspaceFileTone } from "@/utils/workspaceFileIcon"
import { planBatchDelete, selectAllState, toggleSelectAllPaths } from "@/utils/workspaceBatchSelection"
import {
  WORKSPACE_ROOT_PROTECTED_NAMES,
  buildWorkspaceBreadcrumbs,
  formatRelativeWorkspacePath,
  inferDataBaseDir,
  isProtectedWorkspaceEntry,
  isWithinDirectory,
  normalizeWorkspacePath,
  parentDirectoryOf,
} from "@/utils/workspacePath"
import { systemDirHintFor } from "@/utils/workspaceSystemDirs"
import { displayFileName } from "@/utils/workspaceFileName"
import { parseTrashedFileName } from "@/utils/workspaceFileName"
import { readErrorDetail } from "@/utils/httpErrorDetail"
import { findWorkbenchTeamFile } from "@/utils/workbenchTeamLinks"
import {
  IMAGE_EXTENSIONS,
  canPreviewWorkspaceFile,
  copyTextToClipboard,
  fetchWorkspaceUsage,
  buildWorkspaceCanvasPayload,
  resolveFsPreviewUrl,
  type WorkspaceUsageStats,
} from "@/utils/workspaceFilePreview"

interface FsItem {
  name: string
  path: string
  /**
   * 资源标识（`mine/...` | `pub/<root>/...` | `team/<space_id>/...` | `user/<user_key>/...`）。
   *
   * **可能为 null**：后端 `build_ref()` 表达不出这条路径时（典型是管理员浏览任意
   * data 子目录）给 null，前端回退 `path`。这是全页唯一允许用 path 寻址的场景。
   */
  ref?: string | null
  is_dir: boolean
  size: number
  mtime: number
  is_public?: boolean
  is_user_workspace?: boolean
  readonly?: boolean
  /**
   * 团队空间内的「我的权限」：`read` / `write`；非团队路径后端给 null。
   *
   * 徽标与行操作只能读它。`readonly` 是「路径是否可写」的派生值，团队目录对当前
   * 用户可写时也会是 false，反推权限会把「能写」误显示成「只读」。
   */
  my_permission?: string | null
  /**
   * 条目所属的团队空间 id（后端随列表下发）；非团队路径为 null/缺失。
   *
   * 行菜单 / 分享弹窗 / 「已分享」索引都用它区分团队条目与个人条目
   * （团队分享按 my_permission 判可分享，访客每次访问都会复核分享人的当前权限）。
   * 用 id 而不是 slug 判断，slug 只是磁盘目录名。
   */
  team_space_id?: string | null
  /**
   * 目录是否为空（后端列表接口下发）。
   *
   * 三态：`true` 空、`false` 非空、`null`/缺失 表示「读不到 / 无权限 / 来自搜索接口」。
   * 渲染时必须判 `=== true`——把 null 当空等于把「没读到」说成「空的」。
   */
  is_empty?: boolean | null
}

/**
 * 资源化地址：ref 优先，path 兜底。
 *
 * 这一层刻意做得极薄——只回答「这次请求发 ref 还是 path」，不碰 ACL、不改写字符串。
 * ref 的语法收口（`..`、绝对路径、百分号编码分隔符…）全在后端 `app/utils/fs_ref.py`，
 * 前端猜一次就会与服务端解析结果漂移。
 */
type FsAddress = {
  /** 资源标识；null = 表达不出来，只能走 path。 */
  ref: string | null
  /** 绝对路径；仅 `ref === null` 时使用。 */
  path: string
}

/**
 * 字符串 → 地址。
 *
 * 规则只有一条：绝对路径（`/` 开头）是 path，其余都是 ref。这样地址栏里的
 * `?ref=` 既能放 `mine` / `team/<id>`，也能放「ref 表达不出来」时写进去的绝对路径，
 * 刷新与分享都不用再分两套解析。
 */
function addressFromInput(input: string): FsAddress {
  const value = String(input || "")
  if (!value) return { ref: null, path: "" }
  return value.startsWith("/") ? { ref: null, path: value } : { ref: value, path: "" }
}

/** 列表项 → 地址：只在 `ref` 是**非空字符串**时认它（null / undefined / "" 都回退 path）。 */
function addressOfItem(item: Pick<FsItem, "path" | "ref">): FsAddress {
  const ref = typeof item.ref === "string" && item.ref ? item.ref : null
  return { ref, path: item.path }
}

/** 请求侧 query / body 片段：ref 优先，ref 为 null 才把 path 发出去。 */
function addressParams(address: FsAddress): Record<string, string> {
  return address.ref ? { ref: address.ref } : { path: address.path }
}

/** 并发去重用的 key：ref 与 path 不能互相命中。 */
function addressKey(address: FsAddress): string {
  return address.ref ? `ref:${address.ref}` : `path:${normalizeWorkspacePath(address.path)}`
}

/**
 * path → ref 缓存，**只由后端响应填充**（列表项 / 当前目录 / 最近文件），前端不推导。
 *
 * 画布预览走的是 `canvas://file?path=...` 协议：`useWorkspaceCanvas` 解析出 path 后回调
 * 本页的 `resolveFileUrl`，那里拿不到条目对象。有了这张表，预览请求也能换成 `?ref=`，
 * 同时 `sourcePath` 仍是真实路径（画布「保存 / 分享」依赖它）。
 */
const refByPath = new Map<string, string>()

/** 把后端给的 `{path, ref}` 记进缓存；没有 ref 的条目不上表（预览时自然回退 path）。 */
function rememberAddresses(entries: ReadonlyArray<{ path?: string | null; ref?: string | null }>) {
  for (const entry of entries) {
    const path = normalizeWorkspacePath(String(entry?.path || ""))
    const ref = typeof entry?.ref === "string" ? entry.ref : ""
    if (path && ref) refByPath.set(path, ref)
  }
}

/** 已知 path 的 ref；查不到返回空串（调用方据此回退 path）。 */
function refForPath(path: string): string {
  const norm = normalizeWorkspacePath(path)
  if (!norm) return ""
  return refByPath.get(norm) || ""
}

function refPreviewUrl(ref: string): string {
  return `/api/v1/chat/fs/preview?ref=${encodeURIComponent(ref)}`
}

/** 画布/缩略图共用的预览地址：ref 优先，ref 为 null 才用 path。 */
function previewUrlForPath(path: string): string {
  const ref = refForPath(path)
  if (ref) return refPreviewUrl(ref)
  // 兜底：ref 为 null（管理员任意 data 子目录）——全页唯一允许 path 的场景。
  return resolveFsPreviewUrl(path, null)
}

/** 列表项缩略图地址（图片卡片 / 移动端行）。 */
function itemPreviewUrl(item: Pick<FsItem, "path" | "ref">): string {
  const address = addressOfItem(item)
  if (address.ref) return refPreviewUrl(address.ref)
  return resolveFsPreviewUrl(item.path, null)
}

/** 面包屑一级：`ref` 与 `path` 至少要有一个，二者都没有表示不可点击（如「全部用户工作区」）。 */
type BreadcrumbSegment = {
  label: string
  ref?: string
  path?: string
}

/** 面包屑的可点击地址：ref 优先，path 兜底。 */
function segmentAddress(segment: BreadcrumbSegment): FsAddress {
  const ref = String(segment?.ref || "")
  if (ref) return { ref, path: "" }
  return { ref: null, path: String(segment?.path || "") }
}

/** 面包屑 key / title 用的展示串：ref 里不含主机信息，比 path 更适合露给用户。 */
function segmentKey(segment: BreadcrumbSegment): string {
  return segment?.ref || segment?.path || segment?.label || ""
}

const PREFS_STORAGE_KEY = "workspace_manage_prefs_v1"
const MAX_RECENT_FILES = 20

type ViewMode = "list" | "grid"
type SortKey = "mtime" | "name" | "size"
type SortDir = "asc" | "desc"
type TypeFilterKey = "all" | "doc" | "sheet" | "image" | "archive" | "code"

const SORT_KEYS: readonly SortKey[] = ["mtime", "name", "size"]
const TYPE_FILTER_KEYS: readonly TypeFilterKey[] = ["all", "doc", "sheet", "image", "archive", "code"]

/**
 * 类型筛选的展示项。
 *
 * 图标顺序与聊天侧「浏览工作空间」抽屉保持一致：同一个筛选在两个入口长得不一样，
 * 用户会以为筛的不是同一件事。选中态用 CheckIcon 标出，而不是靠颜色深浅去猜。
 */
const TYPE_FILTER_OPTIONS: Array<{ key: TypeFilterKey; label: string; icon: Component }> = [
  { key: "all", label: "全部类型", icon: Squares2X2Icon },
  { key: "doc", label: "文档", icon: DocumentTextIcon },
  { key: "sheet", label: "表格", icon: TableCellsIcon },
  { key: "image", label: "图片", icon: PhotoIcon },
  { key: "archive", label: "压缩包", icon: ArchiveBoxIcon },
  { key: "code", label: "代码", icon: CodeBracketIcon },
]

/**
 * 视图偏好：视图模式 / 排序 / 排序方向 / 类型筛选。
 *
 * 均存 localStorage，刷新后原样恢复。没有改用后端 `/fs/browser-prefs`：
 * 那份存的抽屉的偏好（是否含子目录、类型筛选），语义与独立页的表格/卡片取舍并不等价，
 * 硬接会让两个界面的偏好互相覆盖。
 */
/**
 * 左栏「目录」栏折叠。
 *
 * 存 localStorage 而不是后端偏好：这是「这台设备屏幕够不够宽」的本地选择，
 * 大屏收起为了看表格、笔记本再展开，两台机器不该互相覆盖。
 * 收起后留一列图标快捷入口，而不是彻底消失——否则用户要先找到「展开」才能导航，
 * 比不折叠更绕。
 */
const RAIL_COLLAPSED_STORAGE_KEY = "workspace.left-rail.collapsed"
const railCollapsed = ref(false)

interface RailShortcut {
  key: string
  label: string
  /** 语义图标名：与目录树共用 `WorkspaceTreeIcon`，两处图标必须长得一样。 */
  icon: WorkspaceTreeIconName
  /** 展开后要跳的地址（ref）；为 null 表示只展开不跳（团队空间需要用户自己选空间）。 */
  ref: string | null
}

const railShortcuts: RailShortcut[] = [
  { key: "mine", label: "我的目录", icon: "folder", ref: "mine" },
  { key: "docs", label: "我的文档", icon: "document", ref: "mine/docs" },
  { key: "projects", label: "我的项目", icon: "briefcase", ref: "mine/projects" },
  { key: "uploads", label: "上传目录", icon: "upload", ref: "mine/uploads" },
  { key: "trash", label: "回收站", icon: "trash", ref: "mine/.trash" },
  { key: "public", label: "公共资源", icon: "public", ref: "pub" },
  { key: "team", label: "团队空间", icon: "team", ref: null },
]

const persistRailCollapsed = (): void => {
  try {
    localStorage.setItem(RAIL_COLLAPSED_STORAGE_KEY, railCollapsed.value ? "1" : "0")
  } catch {
    // 隐私模式写不进去：本次会话内仍然生效
  }
}

const toggleRail = (): void => {
  railCollapsed.value = !railCollapsed.value
  persistRailCollapsed()
}

/** 收起态点图标：先展开（否则用户点完看不到自己去哪了），再按能表达的地址跳。 */
const goFromCollapsedRail = (shortcut: RailShortcut): void => {
  railCollapsed.value = false
  persistRailCollapsed()
  if (shortcut.ref) void load(shortcut.ref)
}

const restoreRailCollapsed = (): void => {
  try {
    railCollapsed.value = localStorage.getItem(RAIL_COLLAPSED_STORAGE_KEY) === "1"
  } catch {
    railCollapsed.value = false
  }
}

const readStoredPrefs = (): { viewMode?: ViewMode; sortBy?: SortKey; sortDir?: SortDir; typeFilter?: TypeFilterKey; showHidden?: boolean } => {
  try {
    const raw = localStorage.getItem(PREFS_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return {
      viewMode: parsed?.viewMode === "grid" ? "grid" : parsed?.viewMode === "list" ? "list" : undefined,
      sortBy: SORT_KEYS.find((key) => key === parsed?.sortBy),
      sortDir: parsed?.sortDir === "asc" ? "asc" : parsed?.sortDir === "desc" ? "desc" : undefined,
      typeFilter: TYPE_FILTER_KEYS.find((key) => key === parsed?.typeFilter),
      showHidden: typeof parsed?.showHidden === "boolean" ? parsed.showHidden : undefined,
    }
  } catch {
    return {}
  }
}

const storedPrefs = readStoredPrefs()

const route = useRoute()
const router = useRouter()
const { showToast } = useToast()

/**
 * 上传队列：直接用零依赖引擎自建实例，而不是 `useWorkspaceUploadQueue()`。
 *
 * 那个 composable 的传输层写死了 `uploadToWorkspaceDir(parentPath)`（发 `parent_path`），
 * 本页要求上传走 `parent_ref`。改它会影响文件选择器 / 聊天抽屉两处调用方（本任务范围外），
 * 所以在页面内用同一份引擎（同一套上限、并发、取消、重试、进度）接一个 ref 感知的传输。
 * `enqueue` 的第二个参数因此是「地址串」：ref 或绝对路径，由传输层自己分辨。
 */
const EMPTY_UPLOAD_SNAPSHOT: WorkspaceUploadSnapshot = {
  tasks: [],
  aggregate: {
    total: 0,
    done: 0,
    failed: 0,
    canceled: 0,
    totalBytes: 0,
    loadedBytes: 0,
    active: false,
  },
}
const snapshot = ref<WorkspaceUploadSnapshot>(EMPTY_UPLOAD_SNAPSHOT)
const uploadQueue: WorkspaceUploadQueue = createWorkspaceUploadQueue({
  upload: (file, uploadOptions) =>
    uploadWorkspaceFile(addressFromInput(uploadOptions.parentPath), file as File, uploadOptions),
})
uploadQueue.subscribe(() => {
  snapshot.value = uploadQueue.snapshot()
})
const enqueue = (files: WorkspaceFolderUploadFile[], parentAddress: string) =>
  uploadQueue.enqueue(files, parentAddress)
const cancelUpload = (taskId: string) => uploadQueue.cancel(taskId)
const retryUpload = (taskId: string) => uploadQueue.retry(taskId)
const clearFinished = () => uploadQueue.clearFinished()
const setMaxBytes = (bytes: number) => uploadQueue.setMaxBytes(bytes)

/** 面板「全部取消」：一次收掉所有未进终态的任务，不必逐行点。 */
const cancelAllUploads = () => {
  for (const task of snapshot.value.tasks) {
    if (task.status === "queued" || task.status === "transferring" || task.status === "committing") {
      cancelUpload(task.id)
    }
  }
}

/** 面板「重试全部」：整批失败（断网、空间满）后逐条点重试是灾难。 */
const retryFailedUploads = () => {
  for (const task of snapshot.value.tasks) {
    if (task.status === "failed" || task.status === "canceled") retryUpload(task.id)
  }
}

/**
 * 面板自己判定「该收场了」时清空队列（当前只有「全部成功且停留期满」这一种）。
 *
 * 刻意不再 `refreshCurrentView()`：目录已在 `watch(uploading)` 里刷过一次，
 * 这里再刷只会把滚动位置与勾选状态重置掉。
 */
const onUploadPanelDismiss = () => {
  clearFinished()
  announcedUploadTaskIds.clear()
}

/**
 * 把任务的落点地址串（`mine/docs` / `pub/skills` / `team/12/assets` / 绝对路径）
 * 翻成人能读的目录名，给面板的分组头用。
 *
 * 地址串本身是「寻址用的」，直接展示会变成 `mine/docs` 这种内部语法；
 * 但也不能只取末段——团队空间取末段会丢掉「在哪个空间」这一层。
 */
const uploadTargetLabel = (address: string): string => {
  const raw = String(address || "")
  if (!raw) return "未知目录"
  const segments = raw.split("/").filter(Boolean)
  const head = segments[0] || ""
  if (head === "mine") return segments.length > 1 ? segments.slice(1).join("/") : "我的目录"
  if (head === "pub") return segments.length > 1 ? `公共资源/${segments.slice(1).join("/")}` : "公共资源"
  if (head === "team") {
    const spaceId = segments[1] || ""
    const space = teamSpaces.value.find((entry) => String(entry.id) === spaceId)
    const rest = segments.slice(2).join("/")
    if (space) return rest ? `${space.name}/${rest}` : space.name
    return rest || "团队空间"
  }
  // 绝对路径只有「管理员浏览任意 data 子目录 / 老部署」才会出现，取末段足够定位
  return segments[segments.length - 1] || raw
}

const items = ref<FsItem[]>([])
const currentPath = ref("")
/**
 * 当前目录的资源标识（`mine/docs` / `pub/docs` / `team/<space_id>`…）。
 *
 * 空串表示后端 `current_ref` 为 null，只有两种可能：
 * 1. 管理员浏览任意 data 子目录——`build_ref()` 表达不出来；
 * 2. 「授权根汇总」虚拟视图——它本身不是目录，后端不给 ref。
 * 这两种情况只能退回 path 寻址（**全页唯一允许 path 的场景**），其余请求一律 ref。
 */
const currentRef = ref("")
const parentPath = ref("")
const parentRef = ref("")
const userWorkspaceRoot = ref("")
/**
 * 当前用户有权限的团队空间（后端已过滤：没授权的不会下发）。
 *
 * 只喂左栏目录树与「当前在哪个空间」的高亮，不参与首屏渲染判定——接口 404/500 时
 * 静默成空数组即可，团队空间不是进页面必需的数据。
 */
const teamSpaces = ref<TeamSpace[]>([])
/** 当前打开的团队空间 id，仅用于目录树高亮与面包屑命名。 */
const activeSpaceId = ref("")

/**
 * 当前团队空间的根绝对路径（`<workspace>/team/<slug>`）。
 *
 * 给左栏树判断选中态用：`activeSpaceId` 只说明「当前属于哪个空间」，点进子目录后依然成立，
 * 若只按它高亮，父行会一直亮着、真正选中的子目录没有任何反馈。传根路径才能区分
 * 「正好在根」「在根之下」「不在该空间」三态。
 */
const activeSpaceRootPath = computed(() => {
  if (!activeSpaceId.value) return ""
  const space = teamSpaces.value.find((item) => item.id === activeSpaceId.value)
  return space ? teamRootFor(space) : ""
})

/** 公共资源分组的一条：名字 / 绝对路径 / 资源标识都来自后端，前端不拼子目录名。 */
interface PublicResourceEntry {
  name: string
  path: string
  /** `pub/<root>`；老后端没有 ref 时为 null，此时左栏点进去只能按 path 加载。 */
  ref?: string | null
}
/**
 * 「公共资源」分组的条目（左栏 + 移动端 Sheet 共用）。
 *
 * 老实现里树组件硬编码 `publicRoot/branding|docs|skills`，而页面连 `publicRoot` 都没传，
 * 于是这一组从未渲染；`skills` 在部分部署下还不在公共根里，拼出来就是 403 死链。
 * 现在由后端 `prefer=public_root` 的根列表驱动，空数组时整组不渲染。
 */
const publicEntries = ref<PublicResourceEntry[]>([])
const isRoot = ref(true)
const isVirtualRoot = ref(false)

/**
 * 「分享索引」与「只看已分享」必须声明在 `visibleItems` **之前**。
 *
 * 踩过的坑（线上白屏）：`visibleItems` 的 getter 里读了 `onlyShared` 与 `shareIndex`，
 * 而它们原本声明在文件后段（5500 行附近）。setup 执行期间只要有人碰一次 `visibleItems`，
 * 就会访问到尚未初始化的 `const` → `Cannot access 'Bt' before initialization`（TDZ），
 * 整个组件渲染失败、页面只剩侧栏。原来 `visibleItems` 只依赖在它之前声明的东西，
 * 所以这个隐患直到这次加入新引用才暴露。
 */

/**
 * 行内匹配用的索引：`rel_path` → 该文件的分享记录。
 *
 * 键必须是**相对本人工作区根**的路径，与后端 `rel_path` 同口径。绝对路径不行：
 * 工作区根可配置（`agentscope_workspace_root`），换个部署路径整张索引就全对不上了。
 */
const shareIndex = ref<Record<string, FileShareItem[]>>({})
/** 只看已分享：本目录过滤开关，与顶部「已分享」chip 打开的清单抽屉是两件事。 */
const onlyShared = ref(false)
/** 团队分享身份缓存：`visibleItems → sharesFor → teamShareIdentityForItem` 会读取，必须声明在 visibleItems 之前防 TDZ。 */
const teamShareIdentityCacheStamp = computed(() =>
  teamSpaces.value.map((space) => `${space.id}:${space.slug}:${space.status ?? ""}`).join("|")
  + "\n" + userWorkspaceRoot.value,
)
let teamShareIdentityCacheSeenStamp = ""
let teamShareIdentityCache = new WeakMap<object, { spaceId: string; relPath: string } | null>()

/**
 * 当前视图是否为「公共资源」（平台公共只读目录）。
 *
 * 与 `isVirtualRoot` 分开：虚拟根是「授权根汇总」（文件选择器 / 抽屉用，有意包含本人私有根），
 * 公共资源是后端 `prefer=public_root` 专门返回的纯公共根视图，两者不能再混用同一份数据。
 */
const isPublicDir = ref(false)
/**
 * 当前视图是从哪个入口落进来的（空 path 的偏好）。
 *
 * 只记 `public_root`：公共资源视图的 `current_path` 就是 data 根，与「授权根汇总」
 * 在 URL/路径上无法区分，刷新时不带上同一偏好就会退回汇总视图（私有根又会混进来）。
 */
const currentPrefer = ref<"" | "public_root">("")
const writable = ref(false)
const scope = ref<"user_scoped" | "admin_all">("user_scoped")
const loading = ref(false)
const searching = ref(false)
const searchTruncated = ref(false)
/** 最近一次目录读取失败：路径保持旧值，列表不能被清空伪装成「空目录」。 */
const loadFailed = ref(false)
const keyword = ref("")
const searchAll = ref(false)
const recursiveItems = ref<FsItem[]>([])
const fileInputRef = ref<HTMLInputElement | null>(null)
const folderInputRef = ref<HTMLInputElement | null>(null)
const uploadMenuRef = ref<HTMLElement | null>(null)
const uploadMenuOpen = ref(false)
/**
 * 浏览器是否支持选择文件夹。
 *
 * `webkitdirectory` 在旧 Safari / 部分内嵌 WebView 里不存在，此时点「上传文件夹」
 * 会毫无反应；入口必须禁用并说明原因，而不是让用户以为是坏按钮。
 */
const supportsFolderUpload = ref(true)
const viewMode = ref<ViewMode>(storedPrefs.viewMode || "list")
const sortBy = ref<SortKey>(storedPrefs.sortBy || "mtime")
const sortDir = ref<SortDir>(storedPrefs.sortDir || (sortBy.value === "name" ? "asc" : "desc"))
const typeFilter = ref<TypeFilterKey>(storedPrefs.typeFilter || "all")
const showHidden = ref<boolean>(Boolean(storedPrefs.showHidden))
const hiddenCount = ref(0)
const typeFilterOpen = ref(false)
const typeFilterRef = ref<HTMLElement | null>(null)
const usageStats = ref<WorkspaceUsageStats | null>(null)
const batchDownloading = ref(false)
/** 当前筛选的展示项；`all` 必定存在，取不到时退回第一项，避免模板里出现空图标位。 */
const activeTypeFilter = computed(
  () => TYPE_FILTER_OPTIONS.find((opt) => opt.key === typeFilter.value) ?? TYPE_FILTER_OPTIONS[0]!,
)
const selectTypeFilter = (key: TypeFilterKey) => {
  typeFilter.value = key
  typeFilterOpen.value = false
}
const toggleSortDir = () => {
  sortDir.value = sortDir.value === "asc" ? "desc" : "asc"
}
const toggleHeaderSort = (key: SortKey) => {
  // 换字段时方向统一交给 watch(sortBy) 重置，保证「点表头」与「用下拉选排序方式」
  // 两种入口行为一致（此前下拉换字段会沿用旧方向，切到按名称会变成 Z→A）。
  if (sortBy.value === key) toggleSortDir()
  else sortBy.value = key
}
const selectedPaths = reactive(new Set<string>())
const selectedTrashPaths = reactive(new Set<string>())
const dragging = ref(false)
const createOpen = ref(false)
const recentOpen = ref(false)
const openActionPath = ref("")
/** 「最近」列表的一条：后端同口径下发 `ref`（可能为 null，老数据只有 path）。 */
interface RecentFileEntry {
  path: string
  ref?: string | null
  name: string
  mtime: number
}
const recentFiles = ref<RecentFileEntry[]>([])
const recentMenuRef = ref<HTMLElement | null>(null)
const createMenuRef = ref<HTMLElement | null>(null)

const SYSTEM_PROTECTED = WORKSPACE_ROOT_PROTECTED_NAMES

const ALWAYS_HIDDEN_DOT_NAMES = new Set([".trash", ".trash_meta.json", ".versions", ".versions_archive", ".deleted"])

const isHiddenEntry = (item: Pick<FsItem, "name" | "path">): boolean => {
  if (inTrash.value || isTrashRootItem(item as FsItem)) return false
  return String(item?.name || "").startsWith(".")
}

const persistPrefs = () => {
  try {
    localStorage.setItem(
      PREFS_STORAGE_KEY,
      JSON.stringify({
        viewMode: viewMode.value,
        sortBy: sortBy.value,
        sortDir: sortDir.value,
        typeFilter: typeFilter.value,
        showHidden: showHidden.value,
      }),
    )
  } catch {
    /* ignore storage quota or private mode errors */
  }
}

/** 切换排序字段时重置为该字段的自然方向（名称升序、大小/时间降序）。 */
watch(sortBy, (next) => {
  sortDir.value = next === "name" ? "asc" : "desc"
})
// 偏好项统一走一个 watch 落盘，避免多个 watch 互相覆盖同一个 localStorage 键
watch([viewMode, sortBy, sortDir, typeFilter, showHidden], persistPrefs)

let skipNextShowHiddenRefresh = false

watch(showHidden, () => {
  // 切换显示隐藏文件时，清掉团队树缓存；若本次由新建/重命名点条目触发并紧跟手动刷新，跳过重复请求
  for (const space of teamSpaces.value) {
    invalidateTeamSpaceTree(space.id)
  }
  if (skipNextShowHiddenRefresh) {
    skipNextShowHiddenRefresh = false
    return
  }
  if (!currentPath.value && !currentRef.value) return
  if (searchMode.value === "all") {
    void load(currentAddress.value, {
      preserveSearch: true,
      syncUrl: false,
      preferPublicRoot: currentPrefer.value === "public_root",
    })
    void runRecursiveSearch(keyword.value.trim())
    return
  }
  refreshCurrentView(false)
})

const uploading = computed(() => snapshot.value.aggregate.active)
/**
 * 面板只要队列里还有条目就显示。
 *
 * 旧实现是「进行中 || 有失败 || 有取消」——全部成功时面板立刻消失，用户只看到一个一闪
 * 而过的 toast。现在成功的收场交给组件：它先停 2.5 秒显示「已全部完成」，再 emit dismiss
 * 让这里清空队列（见 `onUploadPanelDismiss`）。
 */
const uploadPanelVisible = computed(() => snapshot.value.tasks.length > 0)
/**
 * 移动端勾选条目后底部会升起批量操作条，正好压住右下角浮层。
 *
 * 那期间把浮层顶上去，让「上传进度」和「已选 N 项」两条信息能同时被看到。
 */
const uploadSelectionActive = computed(
  () => selectedPaths.size > 0 || selectedTrashPaths.size > 0,
)
/**
 * 回收站按「子树」判定。
 *
 * 删掉的是文件夹时，它会整个躺在 `.trash/` 里；用户点进去之后如果还按普通目录处理，
 * 行菜单会退化成「重命名 / 删除」，后端也只拦 `.trash` 根，等于能把条目再套一层移进回收站。
 * 覆盖整棵子树后，里面的条目仍然是「恢复 / 永久删除」，且不允许再勾选批量删除。
 */
const inTrash = computed(() => Boolean(trashRootOfCurrentPath.value))
/**
 * 当前所在回收站根目录（`.../.trash`）。
 *
 * `inTrash` 只认本人回收站；管理员浏览他人工作区回收站时（URL 直达）必须按实际路径取根，
 * 否则「清空回收站」清的是管理员自己的，对方条目原封不动。
 */
const trashRootOfCurrentPath = computed(() => {
  const norm = normalizeWorkspacePath(currentPath.value)
  const marker = "/.trash"
  const idx = norm.indexOf(marker)
  if (idx >= 0) {
    const after = norm.slice(idx + marker.length)
    if (!after || after.startsWith("/")) return norm.slice(0, idx + marker.length)
  }
  return ""
})
const activeTrashRoot = computed(
  () =>
    trashRootOfCurrentPath.value ||
    (userWorkspaceRoot.value ? `${normalizeWorkspacePath(userWorkspaceRoot.value)}/.trash` : ""),
)
/** 当前 ref 落在回收站子树里时，返回回收站根的 ref（`mine/.trash` / `user/<key>/.trash`）。 */
const trashRootRef = computed(() => {
  const ref = currentRef.value
  if (!ref) return ""
  const marker = "/.trash"
  const idx = ref.indexOf(marker)
  if (idx >= 0) {
    const after = ref.slice(idx + marker.length)
    if (!after || after.startsWith("/")) return ref.slice(0, idx + marker.length)
  }
  return ""
})
/**
 * 「清空回收站」的地址。
 *
 * ref 优先：进过回收站就有 `trashRootRef`；停在本人目录里点回收站图标的「清空」时，
 * 目标是本人的 `mine/.trash`。管理员浏览**别人**的回收站时 `current_ref` 是
 * `user/<key>/.trash`，同样表达得出来；真拿不到 ref 才回退 path（唯一允许的场景）。
 */
const activeTrashRootAddress = computed<FsAddress>(() => {
  const ref =
    trashRootRef.value ||
    (currentRef.value === "mine" || currentRef.value.startsWith("mine/") ? "mine/.trash" : "")
  if (ref) return { ref, path: activeTrashRoot.value }

  // 管理员停在他人工作区根或子目录（`user/<key>` / `user/<key>/docs`）时，
  // 清空目标必须指向该用户的工作区根 `.trash`，绝不能拼到子目录或回退到管理员个人回收站。
  if (currentRef.value.startsWith("user/")) {
    const parts = currentRef.value.split("/")
    if (parts.length >= 2 && parts[1]) {
      const userTrashRef = `user/${parts[1]}/.trash`
      let userRootPath = normalizeWorkspacePath(currentPath.value)
      for (let depth = parts.length - 2; depth > 0 && userRootPath; depth -= 1) {
        userRootPath = parentDirectoryOf(userRootPath)
      }
      return {
        ref: userTrashRef,
        path: userRootPath ? `${userRootPath}/.trash` : activeTrashRoot.value,
      }
    }
  }

  // 团队空间：清空的必须是**这个空间自己的** `.trash`。
  // 不特判的话下面会回落到 `用户目录/.trash`——用户在团队空间根的 `.trash` 行点
  // 「清空回收站」，被永久清空的是他自己的个人回收站，团队回收站一条没动、
  // 界面还提示成功（个人回收站不可恢复）。这是本页最贵的一次误操作。
  const teamRef = teamTrashRootRef.value
  if (teamRef) {
    const root = teamRootFor(activeTeamSpace.value)
    return {
      ref: teamRef,
      path: root ? `${normalizeWorkspacePath(root)}/.trash` : activeTrashRoot.value,
    }
  }
  return { ref: null, path: activeTrashRoot.value }
})

/** 当前在团队空间里时，该空间回收站根的 ref（`team/<space_id>/.trash`）。 */
const teamTrashRootRef = computed(() => {
  const ref = currentRef.value
  if (!ref || !ref.startsWith("team/")) return ""
  const parts = ref.split("/")
  if (parts.length < 2 || !parts[1]) return ""
  return `team/${parts[1]}/.trash`
})
// 管理员默认落在自己的私有工作区：那里不是「全部用户」视图，别让徽标误导。
const isInsideOwnWorkspace = computed(() => isWithinDirectory(currentPath.value, userWorkspaceRoot.value))
const searchMode = computed<"current" | "all">(() => (searchAll.value && keyword.value.trim().length >= 2 ? "all" : "current"))
const searchTooShortHint = computed(() => searchAll.value && keyword.value.trim().length === 1)
// 虚拟根（「公共资源」）是授权根汇总，不是真实可写目录：新建/上传/勾选都必须关掉，
// 否则按钮点下去只会吃后端 403。
const canCreateHere = computed(
  () => !inTrash.value && !loading.value && Boolean(currentPath.value) && searchMode.value !== "all" && writable.value,
)

const sourceItems = computed(() => (searchMode.value === "all" ? recursiveItems.value : items.value))

const TYPE_GROUPS: Record<string, string[]> = {
  doc: ["md", "markdown", "txt", "doc", "docx", "pdf", "rtf", "epub", "html", "htm", "ppt", "pptx", "log"],
  sheet: ["xls", "xlsx", "xlsm", "csv", "tsv"],
  image: ["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp"],
  archive: ["zip", "tar", "gz", "tgz", "7z", "rar", "bz2", "xz", "zst"],
  code: [
    "py", "sh", "bash", "js", "ts", "jsx", "tsx", "mjs", "cjs", "vue",
    "json", "yaml", "yml", "toml", "ini", "conf", "xml", "env",
    "sql", "go", "java", "rs", "rb", "php", "c", "cpp", "h", "hpp", "css", "diff", "patch",
  ],
}

/** 取文件扩展名（不含点号）。无后缀文件或以点开头的纯隐藏名返回空串，避免把文件名本身误当扩展名。 */
const extOf = (name: string) => {
  const idx = name.lastIndexOf(".")
  if (idx <= 0 || idx === name.length - 1) return ""
  return name.slice(idx + 1).toLowerCase()
}

/**
 * 卡片缩略图只对后端 preview 真正放行的图片类型出图。
 *
 * 用 `IMAGE_EXTENSIONS` 而不是图标映射那份更宽的表：那份表含 svg，
 * 但 `/fs/preview` 的白名单（`IMAGE_PREVIEW_EXTENSIONS`）里没有它，给 svg 出图
 * 只会换来一串注定失败的请求。
 */
const isImageItem = (item: FsItem) => !item.is_dir && IMAGE_EXTENSIONS.has(`.${extOf(item.name)}`)

/**
 * 读取失败的缩略图退回 emoji。
 *
 * 坏文件、被移走的文件、以及不属于当前用户的路径都会让 preview 返回错误；
 * 不兜这一下，卡片里就会留一块空白，用户不知道那里到底有没有文件。
 */
const thumbFailed = ref<Record<string, boolean>>({})
const onThumbError = (path: string) => {
  thumbFailed.value = { ...thumbFailed.value, [path]: true }
}

/**
 * 超过这个体积的图片**不自动**当缩略图拉，先出占位、用户点一下才加载。
 *
 * 为什么需要这道闸：`/fs/preview` 返回的是**原图**（没有缩略图接口 —— 环境里没有
 * Pillow，见 `tests/frontend/test_workspace_grid_thumbnail_contract.py` 的取舍说明），
 * 而 `generated/` 里的生成图常见 5~7MB（实测某目录 50 张共 158MB）。HTTP/1.1 同域
 * 只有 6 条连接，一个可滚动的图片目录会把这 6 条全占住，后面的列表、未读数、已分享
 * 索引全在排队——用户感受就是「点进目录后很慢」。`loading="lazy"` 只延缓不解决量：
 * 原生 lazy 会预取视口外约 1250px，一屏加一屏就能拉掉十几张大图。
 *
 * 阈值 2MB：足以覆盖普通截图/照片（照常直接出图），只挡掉生成的大图。
 */
const THUMB_AUTO_MAX_BYTES = 2 * 1024 * 1024

/** 用户手动点过「加载缩略图」的大图（按 path 记，切目录会清空）。 */
const thumbForced = ref<Set<string>>(new Set())

/** 大图：能出图，但默认不自动加载。 */
const isHeavyImage = (item: FsItem) =>
  isImageItem(item) && Number(item.size || 0) > THUMB_AUTO_MAX_BYTES

/** 是否直接渲染 `<img>`：普通图片、或用户已经点过要加载的大图，且没有加载失败过。 */
const shouldAutoLoadThumb = (item: FsItem) =>
  isImageItem(item) &&
  !thumbFailed.value[item.path] &&
  (!isHeavyImage(item) || thumbForced.value.has(item.path))

/** 点占位块：只加载这一张，不动其它大图（避免「点一张、全目录一起拉」）；支持失败后重点击重试。 */
const forceLoadThumb = (item: FsItem) => {
  if (thumbFailed.value[item.path]) {
    const nextFailed = { ...thumbFailed.value }
    delete nextFailed[item.path]
    thumbFailed.value = nextFailed
  }
  if (!thumbForced.value.has(item.path)) {
    const next = new Set(thumbForced.value)
    next.add(item.path)
    thumbForced.value = next
  }
}

const isTrashRootItem = (item: FsItem) => {
  const path = normalizeWorkspacePath(item.path)
  if (!path) return false
  if (
    userWorkspaceRoot.value &&
    path === normalizeWorkspacePath(`${userWorkspaceRoot.value}/.trash`)
  ) {
    return true
  }
  // 团队空间回收站（`<data>/team/<slug>/.trash`）：后端只在所有者/管理员的空间根列表里
  // 追加它，判定口径必须与 `inTrash` 一致，否则这一行会按普通目录渲染出「重命名/删除」，
  // 点下去后端一律 400。
  const teamRoot = teamRootFor(activeTeamSpace.value)
  return Boolean(teamRoot) && path === normalizeWorkspacePath(`${teamRoot}/.trash`)
}

/**
 * 系统保留目录的小字说明（`sessions` / `generated` / `sandbox` …）。
 *
 * 只有「本人工作区根的直接子目录」才有说明；项目子目录里用户自建的同名文件夹、
 * 回收站里的同名条目都不会显示——判定逻辑在 `systemDirHintFor` 里。
 */
const sysDirHint = (item: FsItem) => systemDirHintFor(item, userWorkspaceRoot.value)

/**
 * 系统保护目录判定：结合目录层级（只保护根级保留目录与用户工作区根目录），
 * 避免误伤用户在项目子目录下自建的同名 `docs` / `uploads` 目录。
 * `is_user_workspace`（本人或其他用户的工作区根）由 `isProtectedWorkspaceEntry` 内部覆盖。
 */
const isSystemProtectedItem = (item: FsItem) =>
  isProtectedWorkspaceEntry(item, userWorkspaceRoot.value, SYSTEM_PROTECTED)

/**
 * 团队行是否可写：来自后端 `my_permission`，而不是 `readonly` 布尔值。
 *
 * `readonly` 是「路径是否可写」的派生值：团队目录对当前用户可写时它是 false，
 * 但非团队路径、管理员视图等分支都会改写它，拿它反推「我在团队里的权限」必然失真。
 */
const isTeamEditable = (item: { my_permission?: string | null }) => item.my_permission === "write"
/** 团队只读行：不可改名/删除/移动，但仍要能「复制到我的目录」。 */
const isTeamReadonly = (item: { my_permission?: string | null }) => item.my_permission === "read"

/**
 * 团队条目（读写皆算）。`my_permission` 只有团队条目才下发，非团队为 null/undefined。
 *
 * 「复制到我的目录」的入口用它而不是 `isTeamReadonly`：只读成员拿走的唯一出路固然要给，
 * 读写成员同样需要一份自己的副本（想在个人空间里改），而抽屉侧一直是不分读写一律给——
 * 两处口径不一致时，同一个文件会出现「抽屉里有、页面上没有」的割裂。
 */
const isTeamItem = (item: { my_permission?: string | null }) => item.my_permission != null

const canManageItem = (item: FsItem) => {
  if (inTrash.value || isVirtualRoot.value) return false
  if (isTrashRootItem(item) || isSystemProtectedItem(item) || item.is_user_workspace) return false
  /**
   * 团队条目按 `my_permission` 说了算：
   * - `write` → 可改。它不在本人工作区根下，走下面的「路径归属」判定会被误判成不可改；
   * - `read` → 一律不可改，只留「复制到我的目录」这一个出口。
   * 非团队条目（`my_permission` 为 null）继续沿用既有规则。
   */
  if (isTeamEditable(item)) return true
  if (isTeamReadonly(item)) return false
  if (isPublicWorkspaceItem(item, userWorkspaceRoot.value)) {
    return scope.value === "admin_all"
  }
  if (item.readonly && scope.value !== "admin_all") return false
  if (!userWorkspaceRoot.value) return false
  return scope.value === "admin_all" || isWithinDirectory(item.path, userWorkspaceRoot.value)
}

const canSelect = (item: FsItem) => !inTrash.value && !isVirtualRoot.value && canManageItem(item)
/** 回收站独立勾选判定：只允许回收站内条目（非 .trash 根），与常规批量删除物理隔离。 */
const canSelectTrash = (item: FsItem) => inTrash.value && !isTrashRootItem(item)

const canMoveItem = (item: FsItem) =>
  !inTrash.value &&
  !isVirtualRoot.value &&
  canManageItem(item) &&
  !isPublicWorkspaceItem(item, userWorkspaceRoot.value)

const visibleItems = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  let list = [...sourceItems.value]

  if (searchMode.value === "current" && kw) {
    list = list.filter((item) => item.name.toLowerCase().includes(kw))
  }
  if (typeFilter.value !== "all") {
    const exts = TYPE_GROUPS[typeFilter.value] || []
    list = list.filter((item) => item.is_dir || exts.includes(extOf(item.name)))
  }
  if (onlyShared.value && !inTrash.value && !isVirtualRoot.value) {
    // 只在当前目录里筛（跨目录看全部走顶部「已分享」chip 的清单抽屉）。
    // 目录也可以被分享（整站式），所以不能再按 !item.is_dir 排掉它。
    //
    // 回收站与虚拟根必须跳过：那边路径是 `.trash/...` 或根列表，索引里永远没有记录，
    // 过滤一开就显示"全没了"；而开关本身在回收站里是隐藏的（`v-if="!inTrash"`），
    // 用户根本看不到能关它的入口。这个组合曾经让回收站看起来被清空了。
    list = list.filter(
      (item) => sharesFor(item).some((row) => row.status === "active"),
    )
  }
  const dirFactor = sortDir.value === "asc" ? 1 : -1
  list.sort((a, b) => {
    if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
    if (sortBy.value === "name") {
      return displayFileName(a.name).localeCompare(displayFileName(b.name), "zh-CN") * dirFactor
    }
    if (sortBy.value === "size") return ((a.size || 0) - (b.size || 0)) * dirFactor
    return ((a.mtime || 0) - (b.mtime || 0)) * dirFactor
  })
  return list
})

const visibleFileTotalBytes = computed(() =>
  visibleItems.value.reduce((sum, item) => sum + (item.is_dir ? 0 : item.size || 0), 0),
)

const selectableItems = computed(() => visibleItems.value.filter((item) => canSelect(item)))
const selectablePaths = computed(() => selectableItems.value.map((item) => item.path))
const selectionState = computed(() => selectAllState(selectablePaths.value, selectedPaths))

const selectableTrashItems = computed(() => visibleItems.value.filter((item) => canSelectTrash(item)))
const selectableTrashPaths = computed(() => selectableTrashItems.value.map((item) => item.path))
const trashSelectionState = computed(() => selectAllState(selectableTrashPaths.value, selectedTrashPaths))

const canBatchMove = computed(() => {
  if (!selectedPaths.size || inTrash.value) return false
  const byPath = new Map(sourceItems.value.map((entry) => [entry.path, entry]))
  for (const path of selectedPaths) {
    const item = byPath.get(path)
    if (item && canMoveItem(item)) return true
  }
  return false
})

// 筛选/搜索变化导致部分已选项不再可见时，自动清理隐藏勾选，防止批量删除误删看不见的文件。
watch(selectablePaths, (nextPaths) => {
  const allowed = new Set(nextPaths)
  for (const path of [...selectedPaths]) {
    if (!allowed.has(path)) selectedPaths.delete(path)
  }
})
watch(selectableTrashPaths, (nextPaths) => {
  const allowed = new Set(nextPaths)
  for (const path of [...selectedTrashPaths]) {
    if (!allowed.has(path)) selectedTrashPaths.delete(path)
  }
})

/**
 * 面包屑。
 *
 * 有 `current_ref` 时**完全在 ref 空间里**构造：每一级都是 `mine...` / `pub/...` /
 * `team/<space_id>/...`，地址栏、面包屑、tooltip 都不会出现 `/app/...`、`/Users/...`
 * 或团队空间的磁盘 slug。拿不到 ref（管理员浏览任意 data 子目录）才回退到 path 版本，
 * 那是本页唯一允许 path 的导航场景。
 */
const pathSegments = computed<BreadcrumbSegment[]>(() => {
  if (searchMode.value === "all") return [{ label: `全目录搜索：${keyword.value.trim()}`, path: currentPath.value }]
  // 虚拟根不是真实目录，面包屑只留一级「公共资源」（空 path 即回到汇总）。
  if (isVirtualRoot.value) return [{ label: "公共资源", path: "" }]
  const ref = currentRef.value
  if (ref) return breadcrumbsForRef(ref)
  /**
   * 团队空间目录落在 data 根下，`buildWorkspaceBreadcrumbs` 会把首级写成「公共资源」，
   * 而公共资源是平台只读区——在团队目录里看到这个标签，用户会以为自己进错了地方。
   * 这里按空间名重写首级（只在 ref 不可用时走到，点击仍按 path 导航）。
   */
  const teamSpace = activeTeamSpace.value
  const teamRoot = teamRootFor(teamSpace)
  if (teamSpace && teamRoot && isWithinDirectory(currentPath.value, teamRoot)) {
    const segments: BreadcrumbSegment[] = [{ label: `团队空间 · ${teamSpace.name}`, path: teamRoot }]
    let acc = teamRoot
    const relative = normalizeWorkspacePath(currentPath.value).slice(teamRoot.length).replace(/^\/+/, "")
    for (const part of relative.split("/").filter(Boolean)) {
      acc = `${acc}/${part}`
      segments.push({ label: part, path: acc })
    }
    return segments
  }
  // 兜底：`current_ref` 为 null 只可能是「管理员浏览任意 data 子目录」——这是全页
  // 唯一允许把 path 交给导航与请求的场景。
  return buildWorkspaceBreadcrumbs({
    currentPath: currentPath.value,
    userWorkspaceRoot: userWorkspaceRoot.value,
    isVirtualRoot: isVirtualRoot.value,
    searchMode: searchMode.value,
    keyword: keyword.value,
  })
})

/**
 * ref → 面包屑。
 *
 * 只按 ref 的结构拆（`mine` / `pub` / `team` / `user` / `root`），**不查路径**：
 * 每级的 ref 都是后端 `resolve_ref()` 能直接吃的串，回退到上一级就是换个 ref 再 load 一次。
 * 团队空间这里只出现 `space_id`，展示名由 `teamSpaces` 查表补上（slug 永不出现）。
 */
function breadcrumbsForRef(ref: string): BreadcrumbSegment[] {
  const parts = ref.split("/").filter(Boolean)
  const prefix = parts[0] || ""
  if (prefix === "mine") {
    const segments: BreadcrumbSegment[] = [{ label: "我的目录", ref: "mine" }]
    let acc = "mine"
    parts.slice(1).forEach((part, index) => {
      acc = `${acc}/${part}`
      segments.push({ label: index === 0 && part === ".trash" ? "回收站" : part, ref: acc })
    })
    return segments
  }
  if (prefix === "pub") {
    const segments: BreadcrumbSegment[] = [{ label: "公共资源", ref: "pub" }]
    let acc = "pub"
    for (const part of parts.slice(1)) {
      acc = `${acc}/${part}`
      segments.push({ label: part, ref: acc })
    }
    return segments
  }
  if (prefix === "team") {
    const spaceId = parts[1] || ""
    const spaceName = teamSpaces.value.find((space) => space.id === spaceId)?.name || spaceId
    const segments: BreadcrumbSegment[] = [{ label: `团队空间 · ${spaceName}`, ref: `team/${spaceId}` }]
    let acc = `team/${spaceId}`
    for (const part of parts.slice(2)) {
      acc = `${acc}/${part}`
      segments.push({ label: part === ".trash" ? "回收站" : part, ref: acc })
    }
    return segments
  }
  if (prefix === "user") {
    // 仅管理员：`user/<user_key>/...`。首级落 `root`（data 根）——「全部用户工作区」那一层
    // （`<data>/agent_workspaces`）本身表达不成 ref，只能从 data 根点进去。
    const segments: BreadcrumbSegment[] = [{ label: "全部用户工作区", ref: "root" }]
    let acc = "user"
    parts.slice(1).forEach((part) => {
      acc = `${acc}/${part}`
      segments.push({ label: part, ref: acc })
    })
    return segments
  }
  // `root`（管理员 data 根）或未知前缀：单级，交给后端判 ref 是否合法。
  return [{ label: prefix === "root" ? "数据根" : parts[parts.length - 1] || ref, ref }]
}

const currentLabel = computed(() => pathSegments.value[pathSegments.value.length - 1]?.label || "我的目录")

type QuickNavLink = {
  key: string
  label: string
  /** 目标 ref：`mine` / `mine/docs` / `mine/uploads` / `mine/.trash`。 */
  ref?: string
  /** 同目录的绝对路径：只在老部署不认 ref 时作为重试地址。 */
  path: string
  /** 「公共资源」专用：空 path 走 `ref=pub`（回退 `prefer=public_root`），只取平台公共根。 */
  preferPublic?: boolean
  /** 「团队空间」专用：显示有几个空间，让用户知道点进去还有别的可选。 */
  count?: number
  active?: boolean
}

const quickNavLinks = computed<QuickNavLink[]>(() => {
  const root = userWorkspaceRoot.value
  if (!root) return []
  // 公共资源认后端标记的公共视图；旧虚拟根（文件选择器语义 / 老书签落在 data 根）也算，
  // 否则管理员直接浏览 data 根时四个 chip 全不点亮。
  const isAtPublicRoot = isPublicDir.value || isVirtualRoot.value
  const ref = currentRef.value
  const isActiveRef = (target: string) => {
    if (!ref) return false
    // 回收站与团队空间按**子树**高亮：
    // - 进了 `.trash/<条目>` 仍是「回收站」；
    // - 进了 `team/<id>/<子目录>` 仍属于**那个空间**，胶囊不该熄灭（否则用户在空间里
    //   下钻两级之后，顶栏看起来像「不在任何团队空间里」）。
    if (target === "mine/.trash" || target.startsWith("team/")) {
      return ref === target || ref.startsWith(`${target}/`)
    }
    return ref === target
  }
  const links: QuickNavLink[] = [
    { key: "home", label: "我的目录", ref: "mine", path: root },
    { key: "docs", label: "我的文档", ref: "mine/docs", path: `${root}/docs` },
    { key: "projects", label: "我的项目", ref: "mine/projects", path: `${root}/projects` },
    { key: "uploads", label: "上传目录", ref: "mine/uploads", path: `${root}/uploads` },
    { key: "trash", label: "回收站", ref: "mine/.trash", path: `${root}/.trash` },
    { key: "public", label: "公共资源", path: "", preferPublic: true },
  ]
  // 团队空间：有空间时才出现（没有就是噪音，左栏那一组也只在有内容时才有意义）。
  // 有多个空间时这一个 chip 只能指向其中之一，所以带计数——让用户知道「还有别的，
  // 左栏可切」，而不是以为只有这一个。目标优先取当前所在空间，其次第一个。
  const space = teamSpaces.value.find((item) => item.id === activeSpaceId.value) ?? teamSpaces.value[0]
  if (space) {
    links.push({
      key: "team",
      label: "团队空间",
      ref: `team/${space.id}`,
      path: teamRootFor(space),
      count: teamSpaces.value.length,
    })
  }
  return links.map((link) => ({
    ...link,
    active:
      searchMode.value !== "all" &&
      (link.preferPublic ? isAtPublicRoot : !isAtPublicRoot && isActiveRef(link.ref || "")),
  }))
})

/** 公共资源是只读区：需要改内容必须先复制到我的目录。 */
const showPublicReadonlyBadge = computed(() => isPublicDir.value)

/** 管理员在公共资源视图额外给出「全部用户工作区」入口，避免改造后丢失原有的全量浏览能力。 */
const adminWorkspacesRoot = computed(() => {
  if (scope.value !== "admin_all") return ""
  const dataBase = inferDataBaseDir(userWorkspaceRoot.value)
  return dataBase ? `${dataBase}/agent_workspaces` : ""
})

const onQuickNavClick = (link: QuickNavLink) => {
  closeContextMenu()
  if (link.preferPublic) {
    loadEntryRoot("pub")
    return
  }
  // ref 优先；老部署不认 ref 时 loadWithPathFallback 会退回同一目录的 path。
  void loadWithPathFallback({ ref: link.ref || null, path: link.path })
}

const formatSize = (bytes: number) => {
  if (!bytes) return "-"
  const units = ["B", "KB", "MB", "GB"]
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  return `${parseFloat((bytes / Math.pow(1024, index)).toFixed(1))} ${units[index]}`
}

const formatTime = (timestamp: number) => {
  if (!timestamp) return "-"
  return new Date(timestamp * 1000).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  })
}

const formatItemTime = (item: FsItem) => {
  if (inTrash.value) {
    const parsed = parseTrashedFileName(item.name)
    return formatTime(parsed.deletedAt || item.mtime)
  }
  return formatTime(item.mtime)
}

const relativeParentLabel = (path: string) =>
  formatRelativeWorkspacePath(parentDirectoryOf(path), userWorkspaceRoot.value, teamSpaces.value)

const resetFilters = () => {
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
  searchSeq += 1
  searching.value = false
  keyword.value = ""
  searchAll.value = false
  recursiveItems.value = []
  searchTruncated.value = false
  typeFilter.value = "all"
}

const refreshUsage = async (force = false) => {
  try {
    const stats = await fetchWorkspaceUsage(force)
    if (!stats) return
    usageStats.value = stats
    if (stats.upload_max_bytes > 0) {
      setMaxBytes(stats.upload_max_bytes)
    }
  } catch {
    /* 容量统计失败不影响主文件浏览 */
  }
}

/**
 * 文件类型图标（SVG）。
 *
 * 早先这里返回 emoji（📄📊🖼️🗜️📜），列表里靠它区分「文档 / 表格 / 图片 / 压缩包 / 代码」。
 * emoji 清理时函数体被换成了空返回，列表就只剩文件名了——所以改成按
 * `resolveFileTypeVisual` 的分类挑图标：形状负责区分类型，颜色只做弱提示。
 */
const fileIcon = workspaceFileIcon
const fileIconTone = workspaceFileTone

let loadSeq = 0
let openFileConsumerSeq = 0
/**
 * 正在进行的目录读取请求。
 *
 * 同一目标重复触发（批量操作后刷新 + 用户手动刷新）时复用同一个 Promise：
 * 此前用「loading 且同 path 就直接 return」的写法，调用方 await 会立即 resolve，
 * `refreshCurrentViewAsync()` 便可能在实际刷新完成前返回，导致它刚补回的失败项勾选
 * 被随后那次请求开头的 `clearSelection()` 清掉。
 */
/**
 * 加载结果的三种结局（review H17）。
 *
 * `stale` 是「这次请求被更晚的导航取代」，调用方必须**什么都不做**：
 * 过去统一靠全局 `loadFailed` 判断，stale 时读到的是别的请求的状态，
 * 于是「快速连点两个空间」会误报「进入团队空间失败」甚至触发回退。
 */
type LoadOutcome = 'ok' | 'stale' | 'error'

let inflightLoad: { key: string; promise: Promise<LoadOutcome> } | null = null
let searchSeq = 0
let searchTimer: ReturnType<typeof setTimeout> | null = null
let syncingUrlAddressCount = 0
const isSyncingUrlAddress = () => syncingUrlAddressCount > 0
/** 老地址栏里「公共资源」的占位 token（`?path=__public__`），只为读旧书签保留。 */
const VIRTUAL_ROOT_URL_TOKEN = "__public__"

/**
 * 当前地址：ref 优先，`current_ref` 为 null 时才是 path。
 *
 * `path` 始终填着，供「上一级」「移动目标」等必须用真实路径的旧组件使用。
 */
const currentAddress = computed<FsAddress>(() => ({ ref: currentRef.value || null, path: currentPath.value }))
/** 上一级地址：优先 `parent_ref`，拿不到才回退 `parent_path`。 */
const parentAddress = computed<FsAddress>(() => ({ ref: parentRef.value || null, path: parentPath.value }))
/** 地址栏里那一串：ref 优先；ref 为 null 时写绝对路径（管理员 data 子目录，唯一允许 path 的场景）。 */
const currentAddressToken = computed(() => currentRef.value || currentPath.value)

/**
 * 把当前地址写进 `?ref=`。
 *
 * 旧链接的 `?path=` 会在这里被**删掉**（不是并存）：两个参数同时出现时，
 * 刷新走哪一条取决于读代码的人有没有注意到优先级，地址栏会变成两套真相。
 */
const syncAddressToUrl = async (mode: "push" | "replace" = "push"): Promise<void> => {
  // ref 与 path 分开写：`?ref=` 只承载资源标识（`mine` / `pub` / `team/<id>`…），
  // 绝对路径一律写 `?path=`——否则地址栏里会出现 `?ref=%2FUsers%2F...`（§13.5 不变量 2），
  // 旧书签用的 `__public__` 也必须留在 path 形态，`resolve_ref()` 不认识它。
  const nextRef = currentRef.value || ""
  const nextPath = nextRef
    ? ""
    : isVirtualRoot.value && isPublicDir.value
      ? VIRTUAL_ROOT_URL_TOKEN
      : currentPath.value
  const existingRef = typeof route.query.ref === "string" ? route.query.ref : ""
  const existingPath = typeof route.query.path === "string" ? route.query.path : ""
  const hasOpenFileQuery = "open_file" in route.query
  const unchanged = nextRef
    ? existingRef === nextRef && !existingPath && !hasOpenFileQuery
    : !existingRef && existingPath === nextPath && !hasOpenFileQuery
  if (unchanged) return
  const nextQuery: Record<string, any> = { ...route.query }
  delete nextQuery.path
  delete nextQuery.ref
  // open_file 是一次性深链参数：地址同步代表这次加载已经有了新的落点，不能把它
  // 继续带到后续目录甚至刷新后的地址栏里。
  delete nextQuery.open_file
  if (nextRef) nextQuery.ref = nextRef
  else if (nextPath) nextQuery.path = nextPath
  syncingUrlAddressCount += 1
  try {
    await (mode === "push" ? router.push({ query: nextQuery }) : router.replace({ query: nextQuery }))
  } finally {
    syncingUrlAddressCount = Math.max(0, syncingUrlAddressCount - 1)
  }
}

/**
 * 读取目录。
 *
 * `preferUserRoot` / `preferPublicRoot` 只用于入口落点（且现在只是 **ref 的回退**）：
 * - `ref=mine` / `prefer=user_root` → 本人私有工作区（「我的目录」首屏）；
 * - `ref=pub` / `prefer=public_root` → 平台公共根汇总（「公共资源」，只含只读公共目录）。
 * 都不传时保持历史语义：空 path 拿「授权根汇总」（文件选择器 / 聊天抽屉在用）。
 */
type LoadOptions = {
  preferUserRoot?: boolean
  preferPublicRoot?: boolean
  preserveSearch?: boolean
  syncUrl?: boolean
  urlMode?: "push" | "replace"
  fallbackToHomeOnError?: boolean
  /** 入口回退用：失败不弹「读取目录失败」，交给回退请求统一提示，避免一次点击两条 toast。 */
  silentError?: boolean
}

const loadInner = async (address: FsAddress, options: LoadOptions): Promise<LoadOutcome> => {
  const seq = ++loadSeq
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
  searchSeq += 1
  searching.value = false
  loading.value = true
  loadFailed.value = false
  clearSelection()
  clearTrashSelection()
  try {
    // ref 优先：ref 为空才发 path（管理员 data 子目录，唯一允许 path 的场景）。
    const params: Record<string, string> = {}
    if (options.preferUserRoot) params.prefer = "user_root"
    if (options.preferPublicRoot) params.prefer = "public_root"
    if (showHidden.value) params.show_hidden = "true"
    if (address.ref) params.ref = address.ref
    else if (address.path) params.path = address.path
    const res = await axios.get("/api/v1/chat/fs/list", { params })
    if (seq !== loadSeq) return 'stale'
    const data = res.data?.data
    if (!data) return 'ok'
    currentPath.value = data.current_path || ""
    currentRef.value = typeof data.current_ref === "string" ? data.current_ref : ""
    parentPath.value = data.parent_path || ""
    parentRef.value = typeof data.parent_ref === "string" ? data.parent_ref : ""
    isRoot.value = Boolean(data.is_root)
    isVirtualRoot.value = Boolean(data.is_virtual_root)
    isPublicDir.value = Boolean(data.is_public_dir)
    currentPrefer.value = options.preferPublicRoot ? "public_root" : ""
    writable.value = Boolean(data.writable)
    scope.value = data.scope === "admin_all" ? "admin_all" : "user_scoped"
    items.value = Array.isArray(data.items) ? data.items : []
    hiddenCount.value = typeof data.hidden_count === "number" ? data.hidden_count : 0
    thumbFailed.value = {}
    if (data.user_workspace_root) userWorkspaceRoot.value = data.user_workspace_root
    // 预览请求要按 ref 发，但画布只回传 path：把这次响应里的 path→ref 记下来。
    rememberAddresses([
      { path: currentPath.value, ref: currentRef.value },
      ...items.value.map((item) => ({ path: item.path, ref: item.ref })),
    ])
    if (!options.preserveSearch) {
      keyword.value = ""
      searchAll.value = false
      recursiveItems.value = []
      searchTruncated.value = false
    }
    // 必须在 reset 搜索态之后清理：从全目录搜索切目录时 sourceItems 已回落到新目录 items.value，
    // 而全目录搜索态 preserveSearch 刷新则跳过此处，交由随后的 runRecursiveSearch 按新结果清理
    if (thumbForced.value.size > 0 && !(options.preserveSearch && searchMode.value === "all")) {
      const presentPaths = new Set(sourceItems.value.map((entry) => entry.path))
      thumbForced.value = new Set(Array.from(thumbForced.value).filter((p) => presentPaths.has(p)))
    }
    if (options.syncUrl !== false) {
      const mode = options.urlMode || (options.preferUserRoot ? "replace" : "push")
      await syncAddressToUrl(mode)
      // URL 同步也是一个 await 窗口：期间用户可能已切换目录或离开本页。
      // 不能再把旧请求当成成功交给深链消费者/刷新调用方。
      if (seq !== loadSeq) return 'stale'
    }
    return 'ok'
  } catch {
    if (seq !== loadSeq) return 'stale'
    // 首屏通过 URL 进入已被删除或无权访问的目录时，不能把用户困死在无快捷导航的报错页，自动降级回我的目录
    if (options.fallbackToHomeOnError && !userWorkspaceRoot.value) {
      showToast("原目录不存在或无权访问，已回到我的目录", "warning")
      // 老书签落点已失效：回「我的目录」同样 ref 优先（`ref=mine`，老部署回退 prefer）。
      loadEntryRoot("mine", { urlMode: "replace" })
      return 'error'
    }
    if (!options.silentError) showToast("读取目录失败，请稍后重试", "error")
    loadFailed.value = true
    // 刻意不清空 items：currentPath 仍是旧目录，清空会让旧目录看起来「空了」。
    return 'error'
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

/**
 * 读取目录（并发去重版）。
 *
 * 同一目标已有请求在飞时直接返回同一个 Promise，保证 `await load(...)` 的语义是
 * 「等到这次读取真的完成」，而不是「这次调用被丢弃」。
 *
 * `target` 既可以是 ref（`mine/docs`），也可以是绝对路径（`/app/data/...`）或地址对象；
 * 判定规则见 `addressFromInput`。空串表示「不发地址」，由 `prefer*` 决定落点。
 */
const load = (target: string | FsAddress = "", options: LoadOptions = {}): Promise<LoadOutcome> => {
  const address = typeof target === "string" ? addressFromInput(target) : target
  const preferKey = options.preferUserRoot
    ? "prefer-user:"
    : options.preferPublicRoot
      ? "prefer-public:"
      : ""
  const targetKey = `${preferKey}${showHidden.value ? "hidden:" : ""}${addressKey(address)}`
  if (inflightLoad && inflightLoad.key === targetKey) return inflightLoad.promise
  const promise = loadInner(address, options)
  inflightLoad = { key: targetKey, promise }
  const release = () => {
    if (inflightLoad?.promise === promise) inflightLoad = null
  }
  promise.then(release, release)
  return promise
}

/**
 * 入口落点：`ref=mine` / `ref=pub` 优先，老部署回退到 `prefer=*`。
 *
 * 回退不是历史包袱而是安全网：`ref` 参数是这一版后端才有的，回退分支保证首屏与
 * 「公共资源」这两个唯一入口在旧部署上不会变成一张错误页。
 */
const loadEntryRoot = (kind: "mine" | "pub", options: LoadOptions = {}): Promise<LoadOutcome> => {
  return load(kind, { ...options, silentError: true }).then((outcome) => {
    // 被更晚的导航取代：这不是失败，直接退出，绝不触发回退把新导航覆盖掉（review H17）
    if (outcome === "stale") return "stale"
    // 旧后端不认识 `ref` 时是 **200 + 错误视图**（落到授权根汇总），不是报错：
    // 只看 `loadFailed` 的话「公共资源」里会混进本人私有目录。落点不对也要回退。
    const landed =
      kind === "pub"
        ? isPublicDir.value
        : currentRef.value === "mine" ||
          Boolean(
            userWorkspaceRoot.value &&
              isWithinDirectory(currentPath.value, userWorkspaceRoot.value),
          )
    if (!loadFailed.value && landed) return outcome
    const fallbackOptions: LoadOptions = {
      syncUrl: options.syncUrl,
      urlMode: options.urlMode,
    }
    if (kind === "mine") return load("", { ...fallbackOptions, preferUserRoot: true })
    return load("", { ...fallbackOptions, preferPublicRoot: true })
  })
}

/** ref 优先 + path 兜底：ref 被旧部署拒绝（或该目录本来就表达不出 ref）时重试同目录的 path。 */
const loadWithPathFallback = async (address: FsAddress) => {
  const outcome = await load(address, { silentError: Boolean(address.ref) })
  if (outcome === "stale") return
  if (address.ref && loadFailed.value && address.path) {
    await load(address.path)
  }
}

/**
 * 跳转到地址。
 *
 * 空地址（`ref` 与 `path` 都没有的 `{path: ""}`）是「公共资源」虚拟根的历史写法：
 * 只有明确带着空 `path` 的对象才走它，避免把「不可点击的面包屑」误判成回首页。
 */
const navigateAddress = (address: { ref?: string | null; path?: string | null } | null | undefined) => {
  if (!address) return
  const ref = String(address.ref || "")
  const path = String(address.path || "")
  closeContextMenu()
  if (ref) {
    void load(ref)
    return
  }
  if (path) {
    void load(path)
    return
  }
  if (typeof address.path === "string") {
    void loadEntryRoot("pub")
  }
}

/** 面包屑一级 / 上一级按钮共用。 */
const navigateSegment = (segment: BreadcrumbSegment) => navigateAddress(segmentAddress(segment))
const navigateParent = () => navigateAddress(parentAddress.value)

/**
 * 路径形态的跳转（左栏目录树子组件、`@click="navigate(item.path)"` 这类历史入口）。
 *
 * 全部翻译成 ref 再发请求：
 * 1. 列表项 / 最近文件见过的 path 走 `refByPath`（后端下发的 ref，最权威）；
 * 2. 本人工作区根及其一级目录、公共根条目、团队空间根走 `treeAddressFor`；
 * 3. 都对不上（更深的子目录、管理员任意 data 子目录）才把 path 发出去——这也是
 *    全页唯一允许 path 的场景，加载成功后 `current_ref` 仍会把地址栏改写回 `?ref=`。
 */
const navigate = (path: string | null | undefined) => {
  // 空字符串是「公共资源」的合法目标，只有 null/undefined 才忽略。
  if (path === null || path === undefined) return
  if (!path) {
    loadEntryRoot("pub")
    return
  }
  const knownRef = refForPath(path)
  void load(knownRef ? { ref: knownRef, path } : treeAddressFor(path))
}

/**
 * 左栏目录树只回传 path：能对上 ref 的（本人四个快捷目录 / 公共根条目 / 团队空间根）优先用 ref。
 *
 * 对不上（更深的子目录、ref 表达不出来的管理员路径）就按 path 加载——加载成功后
 * `current_ref` 会把地址栏改写回 `?ref=`，所以手输/分享出去的地址仍是 ref 形态。
 */
function treeAddressFor(path: string): FsAddress {
  const norm = normalizeWorkspacePath(path)
  const root = normalizeWorkspacePath(userWorkspaceRoot.value)
  if (root && norm === root) return { ref: "mine", path }
  if (root && isWithinDirectory(norm, root)) {
    const rel = norm.slice(root.length).replace(/^\/+/, "")
    // 只翻译「本人工作区根的直接子目录」（docs / uploads / .trash 等）：更深层级的目录名
    // 可能含 `%2F` 之类无法往返的字符，拼 ref 会 400，交给后端给的 current_ref 更稳。
    if (rel && !rel.includes("/")) return { ref: `mine/${rel}`, path }
    return { ref: null, path }
  }
  const publicHit = publicEntries.value.find((entry) => normalizeWorkspacePath(entry.path) === norm)
  if (publicHit?.ref) return { ref: publicHit.ref, path }
  const space = teamSpaces.value.find((item) => {
    const spaceRoot = teamRootFor(item)
    return Boolean(spaceRoot) && normalizeWorkspacePath(spaceRoot) === norm
  })
  if (space) return { ref: `team/${space.id}`, path }
  return { ref: null, path }
}

/**
 * 左栏目录树点击（桌面左栏与移动端 Sheet 共用）。
 *
 * 走 `navigate()` 而不是直接 `treeAddressFor()`：`navigate` 会先查 `refByPath`，
 * 而团队子目录的 ref 已在 `loadTeamSpaceChildren` 里记进去了。否则团队子目录
 * 永远命中不了 `treeAddressFor` 的三条映射（本人根 / 公共条目 / 空间根），
 * 只能退化成一次绝对路径请求。
 */
const navigateFromTree = (path: string) => navigate(path)

/* ---------------- 团队空间 ---------------- */

/**
 * 团队空间列表：**失败不阻塞页面**。
 *
 * 团队空间不是首屏必需数据（本人的目录照常能浏览），后端还没上线或当前账号无权访问时
 * 抛出的 404/500 不能把整页丢进 `loadFailed`——那会让一个「左栏少一组」的问题
 * 升级成「页面白屏」。
 *
 * 但也不能把旧列表清掉：改名 / 保存授权后都会重拉一次，这一次失败就把左栏抹空，
 * 用户会以为空间被删了。所以只有**首次**加载失败才落成空数组，之后保留旧列表；
 * 连续失败只 toast 一次，避免每次刷新都弹同一条错误。`spacesSeq` 丢弃过期响应。
 */
let spacesSeq = 0
/** 是否成功加载过一次团队空间列表：刷新失败时据此决定「保留旧列表」还是「落空」。 */
const teamSpacesLoaded = ref(false)
/** 连续失败只提示一次；任意一次成功后复位。 */
let spacesFailureNotified = false

async function loadTeamSpaces() {
  const seq = ++spacesSeq
  try {
    const list = await listTeamSpaces()
    if (seq !== spacesSeq) return
    teamSpaces.value = list
    teamSpacesLoaded.value = true
    spacesFailureNotified = false
  } catch (err: any) {
    if (seq !== spacesSeq) return
    if (!teamSpacesLoaded.value) teamSpaces.value = []
    if (!spacesFailureNotified) {
      spacesFailureNotified = true
      showToast(err?.response?.data?.detail || "团队空间列表加载失败，请稍后重试", "error")
    }
  }
}

/**
 * 公共资源分组的条目：`GET /api/v1/chat/fs/list?prefer=public_root` 的根列表。
 *
 * 取完整根路径而不是让前端拼 `public/branding` 之类：公共根下实际有哪些目录（以及
 * `skills` 是否挂在公共根下）只有后端知道。失败静默成空数组——少一组导航，不影响浏览。
 */
let publicEntriesSeq = 0

async function loadPublicEntries() {
  const seq = ++publicEntriesSeq
  try {
    const res = await axios.get("/api/v1/chat/fs/list", { params: { prefer: "public_root" } })
    if (seq !== publicEntriesSeq) return
    const items = res.data?.data?.items
    const list: PublicResourceEntry[] = (Array.isArray(items) ? items : [])
      .filter((item: any) => item?.is_public !== false && typeof item?.path === "string" && item.path)
      .map((item: any) => ({
        name: String(item?.name || item.path),
        path: String(item.path),
        // `pub/<root>`：左栏点进来时直接用 ref，不再把绝对路径当地址。
        ref: typeof item?.ref === "string" && item.ref ? String(item.ref) : null,
      }))
    publicEntries.value = list
  } catch {
    if (seq !== publicEntriesSeq) return
    publicEntries.value = []
  }
}

/** 当前打开的团队空间（目录树高亮、面包屑命名、权限判定共用）。 */
const activeTeamSpace = computed(() =>
  teamSpaces.value.find((space) => space.id === activeSpaceId.value),
)

/**
 * 移动端顶栏当前落在「我的」还是「团队」组。
 *
 * 判定优先看 `currentRef`（`team/<id>` 形态最准），再回退到「当前路径是否落在
 * 某个空间根下」——管理员从 `admin_all` 视角直接导航到团队目录时没有 ref，
 * 只看 ref 会让顶栏高亮成「我的」，与实际位置矛盾。
 */
const mobileNavGroup = computed<"mine" | "team">(() => {
  const ref = currentRef.value || ""
  if (ref.startsWith("team/")) return "team"
  for (const space of teamSpaces.value) {
    const root = teamRootFor(space)
    if (root && isWithinDirectory(currentPath.value, root)) return "team"
  }
  return "mine"
})

/* ------------------------------------------------------------------ *
 * 移动端两个导航面板（方案 A）
 *
 * 「我的」面板：我的目录 / 我的文档 / 上传目录 / 公共资源 / 回收站
 * 「团队」面板：全部团队空间，每行带权限徽标 + 成员数 + 用量
 *
 * 为什么不复用 `quickNavLinks` 直接列 team：它只为「团队空间」生成**一颗**胶囊
 * （指向当前或第一个空间），多空间时第 2、3 个在移动端根本进不去。
 * ------------------------------------------------------------------ */
const mobileMySheetOpen = ref(false)
const mobileTeamSheetOpen = ref(false)

/**
 * 桌面端顶部胶囊：去掉「我的文档 / 我的项目」。
 *
 * 这两项在**左侧目录栏**里已经有了（展开态 tree 与收起态 rail 都有），顶部再放一遍
 * 就是同一入口出现两次。移动端仍用完整的 `quickNavLinks`——那里没有左栏，
 * 少了它们就真的没有入口了（见 `mobileMyLinks`）。
 */
/**
 * 桌面端顶部胶囊：只留**左栏没有**的入口。
 *
 * 左栏目录树里已经有「我的目录 / 我的文档 / 我的项目 / 上传目录 / 回收站 / 公共资源」，
 * 顶上再摆一遍就是纯重复——同一屏出现两套一样的入口，既占高度也让人犹豫该点哪个。
 * 这里只保留「一级视图」：我的目录、公共资源、团队空间（团队空间是左栏里最需要横切切换的一组）。
 *
 * **移动端不走这里**：手机上左栏是收起来的，`mobileMyLinks` 仍然保留全部条目。
 */
const DESKTOP_HIDDEN_NAV_KEYS = new Set(["docs", "projects", "uploads", "trash"])
const desktopQuickNavLinks = computed(() =>
  quickNavLinks.value.filter((link) => !DESKTOP_HIDDEN_NAV_KEYS.has(link.key)),
)

/** 「我的」面板条目：复用桌面胶囊的数据，去掉 team 那一条。 */
const mobileMyLinks = computed(() => quickNavLinks.value.filter((link) => link.key !== "team"))

/**
 * 可写团队空间：只有这些能作为「复制到团队空间」的目标。
 *
 * 所有者恒可写；其他成员看快照合成后的 `my_permission`。**不能**用「有没有任何
 * write 前缀」判断——空间根上只读、仅某个子目录可写的情况很常见，那种空间照样
 * 可以接收文件（进去再选那个子目录），所以这里只要「至少有一处可写」就算。
 */
const writableTeamSpaces = computed(() =>
  // 用后端下发的 `can_write`（空间内任意位置可写），而不是 `my_permission`
  // （空间根的权限）：根上只读但某个子目录可写很常见，用根权限过滤会把这类空间漏掉。
  // 停用空间（status=0）必须排除：它的目录已不可访问，选成目标只会让每个文件都 403
  // （review H14）。
  teamSpaces.value.filter((space) => space.can_write === true && space.status !== 0),
)

/** 空间行的权限徽标：owner 恒可写；否则看快照合成后的 my_permission。 */
function spacePermissionLabel(space: TeamSpace): { text: string; tone: "emerald" | "amber" | "muted" } {
  if (space.is_owner) return { text: "可编辑", tone: "emerald" }
  if (space.my_permission === "write") return { text: "可编辑", tone: "emerald" }
  if (space.my_permission === "read") return { text: "只读", tone: "amber" }
  // 空间根没有直接授权但子目录有：能进但不该说成「只读」
  return { text: "按目录", tone: "muted" }
}

function closeMobileNavSheets() {
  mobileMySheetOpen.value = false
  mobileTeamSheetOpen.value = false
}

/** 「我的」面板里点条目：走与桌面胶囊完全相同的跳转逻辑。 */
function onMobileMyNavClick(link: QuickNavLink) {
  closeMobileNavSheets()
  onQuickNavClick(link)
}

/** 「团队」面板里点空间：进入该空间根，并关面板。 */
function onMobileTeamSpaceClick(space: TeamSpace) {
  // 停用空间（status=0）进去只会 403/空目录，且在空间内点「停用」后页面会僵死在那里
  // （review H14）。这里直接拦下并给出可行动的提示。
  if (space.status === 0) {
    showToast('该团队空间已停用，可在「属性」里重新启用', 'warning')
    return
  }
  closeMobileNavSheets()
  void enterTeamSpace(space)
}

/** 面包屑首段（团队空间名）点击：直接打开空间选择面板，省一次「返回再切」。 */
function openTeamSpacePicker() {
  if (!teamSpaces.value.length) return
  mobileTeamSheetOpen.value = true
}

/**
 * 团队空间的磁盘根：`<data 根>/team/<slug>`。
 *
 * data 根一律由 `inferDataBaseDir(userWorkspaceRoot)` 反推，不写死 `/data`：
 * 本地开发、Docker 与其它部署的 data 根各不相同，硬编码会把导航指到不存在的目录。
 */
function teamRootFor(space: TeamSpace | null | undefined): string {
  const dataBase = inferDataBaseDir(userWorkspaceRoot.value)
  if (!space || !dataBase) return ""
  return `${dataBase}/team/${space.slug}`
}

/**
 * 当前目录**相对空间根**的路径（空串 = 空间根）。
 *
 * 授权接口只认 `rel_path`（相对空间根），页面手里只有绝对路径，必须在这里换算；
 * 不在任何团队空间里时返回空串，抽屉也不会被打开（`canManageTeamSpace` 先拦一道）。
 */
const activeTeamRelPath = computed(() => {
  const root = teamRootFor(activeTeamSpace.value)
  if (!root) return ""
  const normPath = normalizeWorkspacePath(currentPath.value)
  const normRoot = normalizeWorkspacePath(root)
  if (!isWithinDirectory(normPath, normRoot)) return ""
  return normPath.slice(normRoot.length).replace(/^\/+/, "")
})

/**
 * 按当前路径反推所在团队空间。
 *
 * 进空间除了点目录树，还会发生在这两种场景：带 ref / path 直接打开、刷新页面。
 * 只靠点击时记 id，刷新后左栏会没有高亮、面包屑还会把团队目录标成「公共资源」。
 * 仍按 path 反推：`current_ref` 里是 space_id，而 path 里是 slug，这条 watch 用的是
 * `teamRootFor()` 推出来的空间根，两者都能命中同一条路径。
 */
watch([teamSpaces, currentPath, userWorkspaceRoot], () => {
  const hit = teamSpaces.value.find((space) => {
    const root = teamRootFor(space)
    return Boolean(root) && isWithinDirectory(currentPath.value, root)
  })
  activeSpaceId.value = hit?.id ?? ""
})

/**
 * 进空间：先用 `team/<space_id>` 打开目录，**成功且确认落点在该空间内**才记当前空间。
 *
 * 用 space_id 而不是 slug：slug 是磁盘目录名（创建时冻结），改名/重名风险都由 id 兜住，
 * 地址栏与面包屑里也只会出现 id。`teamRootFor()` 仍要算，因为「落点校验」与「目录树高亮」
 * 依赖真实路径。
 *
 * 顺序很重要：原先先写 `activeSpaceId` 再 `load()`，读取失败时左栏高亮已是新空间、
 * 右侧内容还停在旧目录，两边对不上；现在失败就不改 id，并提示一次。
 */
/**
 * 展开空间时按需拉一级子目录。
 *
 * 走 `ref=team/<id>`：拿到的是**当前用户可进入**的子目录（后端已按授权剪枝），
 * 每项带 `my_permission`，树上据此显示「可编辑 / 只读」徽标。
 */
async function loadTeamSpaceChildren(space: TeamSpace): Promise<TeamSpaceChildEntry[]> {
  const params: Record<string, any> = { ref: `team/${space.id}` }
  if (showHidden.value) params.show_hidden = true
  const res = await axios.get("/api/v1/chat/fs/list", { params })
  const items = res.data?.data?.items
  const list = Array.isArray(items) ? items : []
  const children = list
    // 过滤掉平台内部目录（`.trash` 回收站、`.deleted` 软删除暂存、`.versions` 历史副本等）；
    // 开启 showHidden 时允许展示用户自己的点目录（如 `.github`），关闭时一并过滤点开头目录。
    .filter((item: any) => {
      const name = String(item?.name || "")
      if (ALWAYS_HIDDEN_DOT_NAMES.has(name.toLowerCase())) return false
      return showHidden.value ? true : !name.startsWith(".")
    })
    .filter((item: any) => item?.is_dir && typeof item?.path === "string" && item.path)
    .map((item: any) => ({
      name: displayFileName(String(item?.name || "")),
      path: String(item.path),
      ref: typeof item?.ref === "string" && item.ref ? item.ref : null,
      my_permission:
        typeof item?.my_permission === "string" ? item.my_permission : null,
    }))
  // 把子目录的 path→ref 记进全局表：树上点这些目录时 `navigate()` 会先查表，
  // 于是直接发 `?ref=team/<id>/<sub>`，不再退化成一次 `?path=<绝对路径>` 请求
  // （规格 §13.2：工作空间页用 ref 寻址，path 只留给表达不出 ref 的位置）。
  rememberAddresses(children)
  return children
}

const { state: confirmState } = useConfirm()
const teamSpaceTreeRef = ref<InstanceType<typeof TeamSpaceTree> | null>(null)
const mobileTeamSpaceTreeRef = ref<InstanceType<typeof TeamSpaceTree> | null>(null)

const invalidateTeamSpaceTree = (spaceId?: string) => {
  const targetId = spaceId ?? (activeSpaceId.value || undefined)
  if (!targetId && spaceId === undefined) return
  void teamSpaceTreeRef.value?.invalidateSpaceChildren(targetId)
  void mobileTeamSpaceTreeRef.value?.invalidateSpaceChildren(targetId)
}

async function enterTeamSpace(space: TeamSpace) {
  if (space.status === 0) {
    showToast("该团队空间已停用，无法访问；管理员可在「属性详情」中重新启用", "warning")
    return
  }
  const root = teamRootFor(space)
  if (!userWorkspaceRoot.value) {
    // 还没拿到本人工作区根（首屏接口未回）时说明页面数据未就绪，先别发请求。
    showToast("工作区根目录还没加载完成，请稍后重试", "warning")
    return
  }
  const ref = `team/${space.id}`
  const outcome = await load(ref, { silentError: true })
  // 被更晚的导航取代：这不是失败，什么都别做（既不改高亮，也不弹错）
  if (outcome === 'stale') return
  // `load()` 自己吞异常（页面继续可用），失败时 `currentRef` / `currentPath` 都不会变——
  // 此时写 id 就会让高亮指向一个内容并不在的空间。
  const landedByRef = currentRef.value === ref
  const landedByPath =
    Boolean(root) && isWithinDirectory(normalizeWorkspacePath(currentPath.value), normalizeWorkspacePath(root))
  if (outcome === 'error' || !(landedByRef || landedByPath)) {
    showToast("进入团队空间失败，请稍后重试", "error")
    return
  }
  activeSpaceId.value = space.id
}

const createSpaceDialog = ref(false)
const createSpaceName = ref("")
const createSpaceSubmitting = ref(false)

/**
 * 目录树里的「＋ 新建」。
 *
 * 计划里只点名了 `openCreateSpace` 这个入口，没有单独的建空间任务；这里用文件里已有的
 * `InputModal` 收一个名字，走 `createTeamSpace`（后端负责按名字生成 slug），
 * 创建成功后直接进这个新空间——否则「新建」是个点了没反应的死按钮。
 */
const openCreateSpace = () => {
  createSpaceName.value = ""
  createSpaceDialog.value = true
}

const closeCreateSpace = () => {
  if (createSpaceSubmitting.value) return
  createSpaceDialog.value = false
  createSpaceName.value = ""
}

const submitCreateSpace = async (value: string) => {
  const name = (value || "").trim()
  if (!name) {
    showToast("请输入空间名称", "warning")
    return
  }
  if (createSpaceSubmitting.value) return
  createSpaceSubmitting.value = true
  try {
    const space = await createTeamSpace({ name })
    await loadTeamSpaces()
    createSpaceDialog.value = false
    createSpaceName.value = ""
    showToast(`已创建团队空间「${space.name}」`, "success")
    await enterTeamSpace(space)
  } catch (err: any) {
    showToast(err?.response?.data?.detail || "创建团队空间失败，请稍后重试", "error")
  } finally {
    createSpaceSubmitting.value = false
  }
}

/**
 * 谁能改授权：**能写内容 ≠ 能改名单**。
 *
 * 判据只用后端下发的 `can_manage`（= owner 或平台管理员，与后端 `_assert_space_admin`
 * 同口径），前端不自己判角色、也不用 `is_owner` 单独推导（规格 §8）：管理员在别人的
 * 空间里需要这条兜底入口，否则「成员删错东西找管理员救」在界面上是断的。
 *
 * 回收站（含团队空间自己的 `.trash`）与虚拟根不是可授权目录，按钮一并收起来。
 */
const canManageTeamSpace = computed(
  () =>
    !trashRootOfCurrentPath.value &&
    !isVirtualRoot.value &&
    // `can_manage` = owner 或平台管理员（后端下发）。管理员在别人的空间里也要有兜底入口，
    // 否则「成员删错东西找管理员救」在界面上是断的。
    teamSpaces.value.find((item) => item.id === activeSpaceId.value)?.can_manage === true,
)

/**
 * 授权抽屉的写入目标：**打开时冻结**的快照。
 *
 * 抽屉开着的时候用户仍可以后退 / 点左栏 / 刷新当前目录，`activeSpaceId` 与
 * `activeTeamRelPath` 都会跟着变；若抽屉直接读实时值，保存就会把 A 空间的名单写到 B 空间去。
 * 所以打开时把 `{spaceId, relPath, spaceName}` 拷一份，关闭时置 null。
 */
interface GrantTarget {
  spaceId: string
  /** 相对空间根；空串 = 空间根（合法目标，不能与「没有目标」混为一谈）。 */
  relPath: string
  spaceName: string
}

const grantTarget = ref<GrantTarget | null>(null)
/**
 * 历史版本抽屉的目标（打开时冻结）。
 *
 * 与 `grantTarget` 同理：抽屉开着时用户可能导航到别处，实时值早已换人，
 * 用实时值去取历史会展示成另一个文件的历史。
 */
const versionTarget = ref<{ path: string; name: string; canRestore: boolean } | null>(null)
const versionDrawerOpen = ref(false)

/**
 * 打开历史版本抽屉。
 *
 * 只对团队空间文件有效——私有工作区没有版本机制（后端会返回 400），所以菜单里
 * 也只在团队条目上出现这一项。
 */
function openVersionDrawer(item: FsItem) {
  if (!item.team_space_id || item.is_dir) return
  versionTarget.value = {
    path: item.path,
    name: item.name,
    // 回滚是一次覆盖写：只读成员能看历史，但不该看到回滚按钮（后端也会拦）
    canRestore: item.my_permission === "write",
  }
  versionDrawerOpen.value = true
}

function closeVersionDrawer() {
  versionDrawerOpen.value = false
  versionTarget.value = null
}

/** 回滚后文件大小/修改时间都变了，重拉当前目录。 */
async function onVersionRestored() {
  // 回滚改了文件内容：刷新当前目录（含用量，让统计跟着变）
  await refreshCurrentViewAsync()
  // 画布里正开着**同一个文件**时，它显示的还是回滚前的正文：不刷新等于让用户
  // 对着旧内容继续编辑，再保存一次就把刚回滚的版本又覆盖回去（review P2#13）。
  const restoredPath = versionTarget.value?.path
  if (restoredPath) {
    const openPath = canvasData.value?.sourcePath
    if (
      canvasVisible.value &&
      openPath &&
      normalizeWorkspacePath(openPath) === normalizeWorkspacePath(restoredPath)
    ) {
      // 与「预览」同一入口：协议串交给 `handleOpenCanvas` 重新解析，才会拿到新正文。
      rememberAddresses([{ path: restoredPath, ref: null }])
      void handleOpenCanvas(
        buildWorkspaceCanvasPayload(restoredPath, displayFileName(versionTarget.value?.name || '')),
      )
    }
  }
  showToast("已回滚到所选版本（回滚前的内容也保留了，可再退回）", "success")
}
/**
 * 抽屉展示用的空间对象（统计与负责人）。
 *
 * 与 `grantTarget` 分开：`grantTarget` 是**写入目标**的冻结快照（换空间绝不能让保存落到
 * 别处），而统计与负责人是**只读展示**，跟着列表刷新更新才对（刚指派完负责人就应显示新人）。
 * 空间被删 / 不在列表里时返回 null，抽屉回落成 0 / 未指派。
 */
const grantTargetSpace = computed<TeamSpace | null>(() =>
  teamSpaces.value.find((item) => item.id === grantTarget.value?.spaceId) || null,
)
/** 授权抽屉开关；只由 `openGrantDrawer` / `openGrantDrawerFor` 打开。 */
const grantDrawerOpen = ref(false)

/**
 * 按「空间 + 相对目录」打开抽屉（目标在此刻冻结）。
 *
 * `relPath === null` 表示页面拿不到有效目标，宁可不打开，也不要开一个会写错地方的抽屉。
 */
function openGrantDrawerFor(space: TeamSpace | null | undefined, relPath: string | null) {
  if (!space || space.can_manage !== true) return
  if (relPath === null) return
  grantTarget.value = { spaceId: space.id, relPath, spaceName: space.name }
  grantDrawerOpen.value = true
}

/**
 * 工具栏「授权此目录」：目标 = 当前目录（`activeTeamRelPath`，空串即空间根）。
 *
 * 只对空间所有者显示/生效；普通成员的目录级授权由所有者在自己的界面里配。
 */
/**
 * 某个条目在当前团队空间里的相对目录（授权用的 `rel_path`）。
 *
 * 优先从条目自带的 `ref`（`team/<space_id>/a/b`）里切：ref 是后端算出来的权威相对路径，
 * 不受路径分隔符与工作区根差异影响。ref 缺失（管理员浏览任意 data 子目录）时才回退
 * 按空间根路径相减。两者都拿不到就退回「当前目录」，宁可授错层级让用户看见，也不静默
 * 授到空间根（那等于把整个空间交出去）。
 */
const teamRelPathOfItem = (item: FsItem): string => {
  const spaceId = activeSpaceId.value
  const ref = item.ref ?? ""
  if (spaceId && ref.startsWith(`team/${spaceId}`)) {
    return ref.slice(`team/${spaceId}`.length).replace(/^\/+/, "")
  }
  const space = activeTeamSpace.value
  const root = space ? teamRootFor(space) : ""
  if (root && item.path.startsWith(`${root}/`)) return item.path.slice(root.length + 1)
  return activeTeamRelPath.value
}

/** 目录行是否显示「授权此目录」：只有空间所有者、只有目录、且不在回收站里。 */
const canGrantDirectory = (item: FsItem): boolean =>
  canManageTeamSpace.value && item.is_dir && !inTrash.value && !isTrashRootItem(item)

/** 行菜单「授权此目录」：目标 = 那一行目录本身，不是当前所在目录。 */
const askGrantDirectory = (item: FsItem): void => {
  if (!canManageTeamSpace.value) return
  openGrantDrawerFor(activeTeamSpace.value, teamRelPathOfItem(item))
}


/** 关闭即释放快照：下次打开必须重新冻结目标，避免沿用上一次的写入地址。 */
const closeGrantDrawer = () => {
  grantDrawerOpen.value = false
  grantTarget.value = null
}

const onGrantsSaved = () => {
  const targetSpaceId = grantTarget.value?.spaceId || activeSpaceId.value || undefined
  showToast("授权已保存", "success")
  // 名单变了：空间根徽标（`my_permission`）与成员数都由列表接口算出来，重拉一次保持一致。
  void loadTeamSpaces()
  if (targetSpaceId) invalidateTeamSpaceTree(targetSpaceId)
}

/** 抽屉把保存失败抛上来：关掉抽屉后用户仍能看到失败原因，不会以为已经保存成功。 */
/**
 * 指派负责人后重拉空间列表。
 *
 * 所有权一变，`can_manage` / `is_owner` / 负责人名都会变；不重拉的话左栏还挂着旧名字，
 * 而当前页面的管理入口仍按旧权限显示。
 */
const onOwnerChanged = async () => {
  await loadTeamSpaces()
  showToast("已变更空间负责人", "success")
}

const onGrantSaveFailed = (message: string) => {
  showToast(message || "授权保存失败，请稍后重试", "error")
}

/* ---------------- 团队空间行的右键 / ⋯ 菜单 ---------------- */

/**
 * 左栏团队空间行的菜单动作：菜单 UI 在 `TeamSpaceTree` 里，页面只负责弹框与请求。
 *
 * 左栏的「授权」= 授权**空间根**（`relPath = ""`），不改当前浏览位置：抽屉打开时会冻结
 * 目标，所以「在 A 空间里给 B 空间配授权」也不会串位。子目录授权走工具栏的
 * 「授权此目录」。改名 / 删除同样不需要进入空间。
 */
async function handleSpaceAction(space: TeamSpace, action: TeamSpaceAction) {
  // 移动端菜单是从目录树 Bottom Sheet 里唤出的：动作一落地就收起，别让 Sheet 压在弹框下面。
  mobileTreeSheetOpen.value = false
  mobileAddSheetOpen.value = false
  if (action === "open") {
    await enterTeamSpace(space)
    return
  }
  if (action === "grant") {
    openGrantDrawerFor(space, "")
    return
  }
  if (action === "properties") {
    openSpaceInfo(space)
    return
  }
  if (action === "rename") {
    openRenameSpace(space)
    return
  }
  if (action === "delete") {
    askDeleteSpace(space)
    return
  }
  // 显式穷举，**不要**把删除当兜底：兜底意味着「任何没被接住的动作都删空间」。
  // 这不是假设——加「属性详情」时就踩到过：子组件热更新出了新菜单项，父组件还是旧
  // handler，`properties` 直接落进兜底，用户点一下就被问「确定删除吗」。
  // 未知动作宁可不响应，也不能变成破坏性操作。
  console.warn("[workspace] 未处理的空间动作，已忽略:", action)
}

/**
 * 属性详情：展示归属 / 统计 / 全空间授权名单。
 *
 * 只给能管理这个空间的人看——名单本身说明「谁能看到什么」，是管理信息。
 * 组件侧菜单已按 `can_manage` 收敛，这里再兜一道（快捷入口/脚本调用不该绕过）。
 */
const infoSpaceTarget = ref<TeamSpace | null>(null)

const openSpaceInfo = (space: TeamSpace) => {
  if (!space.can_manage) return
  infoSpaceTarget.value = space
}

const closeSpaceInfo = () => {
  infoSpaceTarget.value = null
}

/**
 * 属性面板里改了空间状态（停用 / 启用）：重拉空间列表。
 *
 * 停用的空间对**成员**彻底不可见、对管理员仍留在列表里（`SpaceItem.status = 0`），
 * 所以列表必须以后端为准重拉一次；本地不翻转任何字段。
 */
const onSpaceMetaChanged = async () => {
  await loadTeamSpaces()
  // 当前正在浏览的空间被停用（或删除）后，继续停留只会拿到 403 与空列表，
  // 页面看起来「坏掉了」。自动退回「我的目录」并提示（review H14）。
  const currentSpaceId = activeSpaceId.value
  if (!currentSpaceId) return
  const stillUsable = teamSpaces.value.some(
    (space) => space.id === currentSpaceId && space.status !== 0,
  )
  if (stillUsable) return
  // `loadEntryRoot` 是同步入口（内部自己起 loading 态），不能 await；同步 URL 避免地址栏滞留失效空间。
  loadEntryRoot('mine', { syncUrl: true })
  showToast('当前团队空间已停用，已切回「我的目录」', 'warning')
}

const renameSpaceTarget = ref<TeamSpace | null>(null)
const renameSpaceName = ref("")
const renameSpaceSubmitting = ref(false)

/** 改名只在所有者菜单里出现（组件侧已按 `is_owner` 过滤），这里再兜一道。 */
const openRenameSpace = (space: TeamSpace) => {
  if (!space.can_manage) return
  renameSpaceTarget.value = space
  renameSpaceName.value = space.name
}

const closeRenameSpace = () => {
  if (renameSpaceSubmitting.value) return
  renameSpaceTarget.value = null
  renameSpaceName.value = ""
}

const submitRenameSpace = async (value: string) => {
  const name = (value || "").trim()
  if (!name) {
    showToast("请输入空间名称", "warning")
    return
  }
  const target = renameSpaceTarget.value
  if (!target) return
  if (name === target.name) {
    closeRenameSpace()
    return
  }
  if (renameSpaceSubmitting.value) return
  renameSpaceSubmitting.value = true
  try {
    await updateTeamSpace(target.id, { name })
    await loadTeamSpaces()
    renameSpaceTarget.value = null
    renameSpaceName.value = ""
    showToast(`已重命名团队空间「${name}」`, "success")
  } catch (err: any) {
    showToast(err?.response?.data?.detail || "修改空间名称失败，请稍后重试", "error")
  } finally {
    renameSpaceSubmitting.value = false
  }
}

/**
 * 删除空间 = 软删除：后端立刻停用（所有人不可见），内容保留，可联系平台管理员找回，
 * **不真删文件**。确认框只讲用户能理解、能行动的话，不暴露内部磁盘路径（`data/team/...`
 * 对用户既无意义又像在泄露部署结构）。
 *
 * 当前正停在这个空间里时，删完必须离开：目录已经不可见，留在原地只剩一个空列表。
 */
const askDeleteSpace = (space: TeamSpace) => {
  if (!space.can_manage) return
  confirmAction.value = {
    title: "删除团队空间",
    message: `「${space.name}」删除后空间对所有人立即不可见；内容会被保留，需要时可由平台管理员协助找回。`,
    confirmText: "删除空间",
    type: "danger",
    run: async () => {
      await deleteTeamSpace(space.id)
      await loadTeamSpaces()
      const root = teamRootFor(space)
      const wasInside = Boolean(root) && isWithinDirectory(currentPath.value, root)
      if (wasInside) {
        if (activeSpaceId.value === space.id) activeSpaceId.value = ""
        await load("", { preferUserRoot: true })
      }
      showToast(`已删除团队空间「${space.name}」`, "success")
    },
  }
}

/* ---------------- 搜索 ---------------- */
const runRecursiveSearch = async (kw: string): Promise<LoadOutcome> => {
  const seq = ++searchSeq
  searching.value = true
  // 搜索起点同样 ref 优先：团队空间里搜子目录时 scope=team 的硬校验靠它定位到空间根，
  // 公共资源视图则靠 `scope=public` 圈定范围，两者都不能拿 path 去猜。
  const params: Record<string, any> = { q: kw, max_results: 100, ...addressParams(currentAddress.value) }
  if (showHidden.value) params.show_hidden = true
  // 公共资源视图内的「含子目录」搜索不能落到授权根汇总上，
  // 否则会返回本人私有目录里的同名称文件，用户在公共资源页却找不到它。
  if (isPublicDir.value) params.scope = "public"
  // 团队空间显式走 scope=team：后端会拒绝「起点不在团队空间内」的组合，
  // 避免从空间根搜索时把兄弟空间/私有目录混进结果。
  else if (activeSpaceId.value) params.scope = "team"
  try {
    const res = await axios.get("/api/v1/chat/fs/search", { params })
    if (seq !== searchSeq) return "stale"
    const payload = res.data?.data
    const found = payload?.items
    recursiveItems.value = Array.isArray(found) ? found : []
    if (thumbForced.value.size > 0) {
      const presentPaths = new Set(recursiveItems.value.map((entry) => entry.path))
      thumbForced.value = new Set(Array.from(thumbForced.value).filter((p) => presentPaths.has(p)))
    }
    rememberAddresses(recursiveItems.value)
    searchTruncated.value = Boolean(payload?.truncated)
    return "ok"
  } catch {
    if (seq !== searchSeq) return "stale"
    recursiveItems.value = []
    searchTruncated.value = false
    showToast("搜索失败，请稍后重试", "error")
    return "error"
  } finally {
    if (seq === searchSeq) searching.value = false
  }
}

const onKeywordInput = () => {
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
  const kw = keyword.value.trim()
  if (!searchAll.value || kw.length < 2) {
    searchSeq += 1
    searching.value = false
    recursiveItems.value = []
    searchTruncated.value = false
    return
  }
  searchTimer = setTimeout(() => {
    void runRecursiveSearch(kw)
  }, 300)
}

/** 保持当前视图模式刷新：含子目录搜索态下重跑搜索，普通态下重读当前目录并保留当前筛选词。 */
const refreshCurrentView = (forceUsage = false) => {
  if (forceUsage) void refreshUsage(true)
  if (searchMode.value === "all") {
    void runRecursiveSearch(keyword.value.trim())
    return
  }
  void load(currentAddress.value, {
    preserveSearch: true,
    syncUrl: false,
    // 公共资源视图的 currentPath 就是 data 根，不带 prefer 会被后端当成「授权根汇总」，
    // 刷新后自己的私有工作区又混进公共资源里。刷新必须延续入口语义（ref 形态时无副作用）。
    preferPublicRoot: currentPrefer.value === "public_root",
  })
}

/**
 * 等刷新完成再返回（批量操作用）。
 *
 * 失败的条目还留在原处，刷新后要重新勾上，用户点一次就能重试；
 * 而 `load()` 自己会清空选择，所以必须拿到「刷新已完成」的时点。
 */
const refreshCurrentViewAsync = async (): Promise<LoadOutcome> => {
  if (searchMode.value === "all") {
    return runRecursiveSearch(keyword.value.trim())
  }
  return load(currentAddress.value, {
    preserveSearch: true,
    syncUrl: false,
    preferPublicRoot: currentPrefer.value === "public_root",
  })
}

/* ---------------- 选择 ---------------- */
const toggleSelect = (path: string) => {
  if (selectedPaths.has(path)) selectedPaths.delete(path)
  else selectedPaths.add(path)
}
const toggleSelectAll = () => {
  const next = toggleSelectAllPaths(selectablePaths.value, selectedPaths)
  selectedPaths.clear()
  for (const path of next) selectedPaths.add(path)
}
const clearSelection = () => selectedPaths.clear()

const toggleSelectTrash = (path: string) => {
  if (selectedTrashPaths.has(path)) selectedTrashPaths.delete(path)
  else selectedTrashPaths.add(path)
}
const toggleSelectAllTrash = () => {
  const next = toggleSelectAllPaths(selectableTrashPaths.value, selectedTrashPaths)
  selectedTrashPaths.clear()
  for (const path of next) selectedTrashPaths.add(path)
}
const clearTrashSelection = () => selectedTrashPaths.clear()

/* ---------------- 上传 ---------------- */

/** 系统噪声：不进队列、不算进度分母（否则「传了 0 字节的 .DS_Store」会占满进度）。 */
const UPLOAD_NOISE_BASENAMES = new Set([".ds_store", "thumbs.db", "desktop.ini"])
const UPLOAD_NOISE_DIR_NAMES = new Set(["__macosx", ".git", "node_modules"])

const isSystemNoisePath = (relativePath: string): boolean => {
  const segments = relativePath.split("/").filter(Boolean)
  if (!segments.length) return true
  const base = segments[segments.length - 1]!.toLowerCase()
  if (UPLOAD_NOISE_BASENAMES.has(base)) return true
  return segments.some((segment) => UPLOAD_NOISE_DIR_NAMES.has(segment.toLowerCase()))
}

/**
 * 隐藏目录/文件（`.github`、`.vscode`、`.idea`、`.next`、`.env` …）。
 *
 * 必须与后端同口径跳过：后端对以 `.` 开头的路径段一律 400（防 `.trash` 等保留目录），
 * 前端只滤 3 个噪声名的话，上传一个普通代码项目文件夹会得到「一片 400 失败」，
 * 而提示里的名字还不是用户自己起的目录名，用户无法自救。
 */
const isHiddenPath = (relativePath: string): boolean =>
  relativePath
    .split("/")
    .filter(Boolean)
    .some((segment) => segment.startsWith("."))

/**
 * 工作区根下由后端隐藏的系统保留目录（对齐 `HIDDEN_PRIVATE_ROOT_DIR_NAMES`）。
 *
 * 只在「当前目录就是本人工作区根」时才拦：`mysite/public/` 是用户自己的目录，必须放行。
 * 不拦的后果比「少传几个文件」严重得多——`public` 在「我的目录」里根本列不出来，
 * 上传成功却找不到，写进 `public/docs` 的文件还会被容器内的只读挂载遮住（等于丢文件）。
 */
const RESERVED_UPLOAD_TOP_DIR_NAMES = new Set(["public", "personal-skills"])

const uploadingToPrivateRoot = computed(() => {
  const root = normalizeWorkspacePath(userWorkspaceRoot.value || "")
  const here = normalizeWorkspacePath(currentPath.value || "")
  return Boolean(root) && Boolean(here) && root === here
})

/** 目录项本身就是保留目录（拖拽时在 entry 层判定，整棵跳过，不递归进去）。 */
const isReservedTopDirName = (name: string, toPrivateRoot: boolean): boolean =>
  toPrivateRoot && RESERVED_UPLOAD_TOP_DIR_NAMES.has(name)

/**
 * 相对路径的**首段**是否命中保留目录。
 *
 * 要求至少两段：单段路径是「根目录下的一个文件」，首段是文件名不是目录名，
 * 不能误伤一个就叫 `public` 的文件。
 */
const isReservedTopDirPath = (relativePath: string, toPrivateRoot: boolean): boolean => {
  if (!toPrivateRoot) return false
  const segments = relativePath.split("/").filter(Boolean)
  if (segments.length < 2) return false
  return RESERVED_UPLOAD_TOP_DIR_NAMES.has(segments[0]!)
}

// 进度面板的行数上限、截断优先级与「另有 N 个未显示」提示在
// `components/workspace/WorkspaceUploadPanel.vue` 里（主页面吸顶与抽屉浮层共用同一套渲染）。

/**
 * 给 File 挂上相对路径。
 *
 * 队列与后端 `relative_path` 都读这个字段；File 实例本身可扩展，上传器仍拿到真实
 * File（FormData 需要的是原生 File），所以不另包一层壳。
 */
const withRelativePath = (file: File, relativePath: string): WorkspaceFolderUploadFile => {
  const wrapped = file as WorkspaceFolderUploadFile
  wrapped.relativePath = relativePath
  return wrapped
}

const toggleUploadMenu = () => {
  recentOpen.value = false
  createOpen.value = false
  uploadMenuOpen.value = !uploadMenuOpen.value
}

const pickUploadFiles = () => {
  uploadMenuOpen.value = false
  fileInputRef.value?.click()
}

const pickUploadFolder = () => {
  uploadMenuOpen.value = false
  if (!supportsFolderUpload.value) {
    showToast("当前浏览器不支持选择文件夹，请压缩为 ZIP 后上传，或先新建文件夹", "warning")
    return
  }
  // 浏览器对目录选择器有**强制**安全确认框（Chrome/Edge 的「将 N 个文件上传到此网站？」），
  // 没有任何 API 能关掉它。先把「接下来会弹什么、为什么弹」讲清楚再交出去，否则用户看到
  // 一个来源不明的原生弹窗，很容易直接点取消，还以为是我们出了问题。
  confirmAction.value = {
    title: "上传文件夹",
    message:
      "点「继续选择」后，浏览器会先弹窗确认「将文件上传到此网站」，选「上传」即可开始。\n" +
      "这是浏览器的安全检查，平台只读取你选中的这一个文件夹。\n\n" +
      "小提示：直接把文件夹拖进页面不会出现这个确认框。",
    confirmText: "继续选择",
    type: "primary",
    run: async () => {
      folderInputRef.value?.click()
    },
  }
}

/** 文件夹选择器回填：`webkitRelativePath` 就是相对路径（`website/src/App.vue`）。 */
const onPickFolder = (event: Event) => {
  const input = event.target as HTMLInputElement
  const picked = Array.from(input.files || [])
  input.value = ""
  if (!picked.length) {
    // 选了一个只有空目录的文件夹（或浏览器没回填文件）时不能静默无反应
    showToast("选中的文件夹里没有可上传的文件（空文件夹浏览器读不到）", "info")
    return
  }

  // 部分浏览器（iOS Safari 旧版 / Firefox Android）有 webkitdirectory 属性但
  // 不给 webkitRelativePath，此时只能退化成扁平上传——必须明确告诉用户层级丢了。
  const withoutStructure = picked.filter(
    (file) => !(file as File & { webkitRelativePath?: string }).webkitRelativePath,
  ).length

  const files: WorkspaceFolderUploadFile[] = []
  // 落点是否就是本人工作区根：决定 public / personal-skills 要不要拦（见 isReservedTopDirPath）
  const toPrivateRoot = uploadingToPrivateRoot.value
  let skipped = 0
  let hidden = 0
  let reserved = 0
  for (const file of picked) {
    const rawRel = (file as File & { webkitRelativePath?: string }).webkitRelativePath || ""
    const relative = rawRel || file.name
    if (isReservedTopDirPath(relative, toPrivateRoot)) {
      reserved += 1
      continue
    }
    // 先判系统噪声：`.DS_Store` / `.git` 也以 `.` 开头，落到 hidden 分支会给出
    // 「已跳过 N 个隐藏文件（.env / .git 等）」这种和事实对不上的提示
    if (isSystemNoisePath(relative)) {
      skipped += 1
      continue
    }
    if (isHiddenPath(relative)) {
      hidden += 1
      continue
    }
    // 浏览器不支持 webkitRelativePath（或不含目录分隔符）时按普通文件入队，不伪造单段 relativePath
    files.push(rawRel.includes("/") ? withRelativePath(file, rawRel) : file)
  }
  if (!files.length) {
    const reason =
      reserved > 0
        ? `选中的文件夹名是系统保留目录（${[...RESERVED_UPLOAD_TOP_DIR_NAMES].join(" / ")}），请改名后再上传`
        : hidden > 0 || skipped > 0
          ? "选中的文件夹里只有隐藏文件或系统文件，没有可上传的内容"
          : "没有选中文件"
    showToast(reason, reserved > 0 ? "warning" : "info")
    return
  }
  // 落点用当前目录的地址串（ref 优先）：传输层据此发 `parent_ref`，不再发 `parent_path`。
  enqueue(files, uploadAddressToken())
  if (withoutStructure === picked.length && picked.length > 1) {
    showToast("当前浏览器读不到文件夹结构，这些文件会按普通文件上传（不保留目录）", "warning")
  }
  if (reserved > 0) {
    showToast(`已跳过 ${reserved} 个系统保留目录下的文件（public / personal-skills 在列表里不可见）`, "info")
  }
  if (hidden > 0) showToast(`已跳过 ${hidden} 个隐藏文件（.env / .vscode 等）`, "info")
  if (skipped > 0) showToast(`已跳过 ${skipped} 个系统文件（.DS_Store / node_modules 等）`, "info")
}

/** `readEntries` 每次最多回一批（Chrome 100 条），必须循环读到空数组为止。 */
const readDirectoryEntries = (reader: any): Promise<any[]> =>
  new Promise((resolve) => {
    const collected: any[] = []
    const readBatch = () => {
      reader.readEntries(
        (batch: any[]) => {
          if (!batch.length) {
            resolve(collected)
            return
          }
          collected.push(...batch)
          readBatch()
        },
        () => resolve(collected),
      )
    }
    readBatch()
  })

interface DroppedCollection {
  files: WorkspaceFolderUploadFile[]
  emptyDirs: number
  /** 系统噪声文件（.DS_Store / Thumbs.db / __MACOSX / node_modules …）。 */
  skipped: number
  /** 隐藏目录/文件（.github、.vscode …）：后端会 400，这里直接跳过。 */
  hidden: number
  /** 系统保留目录（public / personal-skills）：后端会 400，且列表里根本看不到。 */
  reserved: number
  /** 拖进来的东西不是文件（选中文字、书签链接等）。 */
  nonFile: number
}

const collectEntryFiles = async (
  entry: any,
  prefix: string,
  result: DroppedCollection,
  toPrivateRoot: boolean,
): Promise<void> => {
  if (!entry) return
  if (entry.isFile) {
    const file = await new Promise<File | null>((resolve) => {
      entry.file((picked: File) => resolve(picked), () => resolve(null))
    })
    if (!file) {
      result.skipped += 1
      return
    }
    const relative = `${prefix}${file.name}`
    if (isSystemNoisePath(relative)) {
      result.skipped += 1
      return
    }
    // 仅在文件夹递归展开（prefix 非空）时跳过隐藏路径：与后端「文件夹上传 relative_path 不允许点开头段」同口径；
    // 单文件直接拖入 `.env` / `.gitignore` 时与「上传文件」按钮和后端保持一致，直接放行。
    if (prefix && isHiddenPath(relative)) {
      result.hidden += 1
      return
    }
    result.files.push(prefix ? withRelativePath(file, relative) : file)
    return
  }
  if (!entry.isDirectory) return

  const dirName = String(entry.name || "")
  // 顶层（prefix 为空）命中系统保留目录名：整棵跳过，不递归进去——后端会 400，
  // 而且就算写进去，这个目录在「我的目录」列表里也是隐藏的
  if (!prefix && isReservedTopDirName(dirName, toPrivateRoot)) {
    result.reserved += 1
    return
  }
  // 与 onPickFolder 保持一致：先判系统噪声目录（含 .git / node_modules），再判其他隐藏目录
  if (UPLOAD_NOISE_DIR_NAMES.has(dirName.toLowerCase())) {
    result.skipped += 1
    return
  }
  // 整个隐藏目录一次计数：不递归进去，否则一个 .vscode / .github 能刷出上千条提示
  if (dirName.startsWith(".")) {
    result.hidden += 1
    return
  }
  const children = await readDirectoryEntries(entry.createReader())
  if (!children.length) {
    // 浏览器永远不会把空文件夹交给我们，这里只统计，用于上传后提示
    result.emptyDirs += 1
    return
  }
  for (const child of children) {
    await collectEntryFiles(child, `${prefix}${dirName}/`, result, toPrivateRoot)
  }
}

/** 拖拽内容展开：文件直取，文件夹递归展开成「带相对路径的文件列表」。 */
const collectDroppedFiles = async (
  dataTransfer: DataTransfer | null,
  toPrivateRoot: boolean,
): Promise<DroppedCollection> => {
  const result: DroppedCollection = {
    files: [],
    emptyDirs: 0,
    skipped: 0,
    hidden: 0,
    reserved: 0,
    nonFile: 0,
  }
  if (!dataTransfer) return result

  const items = Array.from(dataTransfer.items || [])
  const supportsEntries =
    items.length > 0 && typeof (items[0] as any)?.webkitGetAsEntry === "function"

  // 必须在 drop 事件的**同步阶段**把每个 item 的 entry / file 全取出来：一旦进入 await，
  // DataTransfer 就失效了（Chrome 在事件处理结束后清空 items，`getAsFile()` 返回 null），
  // 「文件夹 + 文件」混拖时排在文件夹后面的文件会被静默丢成 skipped。
  // FileSystemEntry / File 本身是独立对象，取出来之后异步读不受影响。
  const snapshots: Array<{ entry: any | null; file: File | null }> = []
  for (const item of items) {
    const entry = supportsEntries ? (item as any).webkitGetAsEntry?.() ?? null : null
    snapshots.push({ entry, file: entry ? null : item.getAsFile?.() ?? null })
  }
  if (!snapshots.length) {
    for (const file of Array.from(dataTransfer.files || [])) {
      snapshots.push({ entry: null, file })
    }
  }

  for (const { entry, file } of snapshots) {
    // 文件也走 collectEntryFiles：统一在那里做噪声过滤与相对路径拼装
    if (entry?.isDirectory || entry?.isFile) {
      await collectEntryFiles(entry, "", result, toPrivateRoot)
      continue
    }
    if (!file) {
      // 拖入的是选中文字 / 链接之类，不是「系统文件」，别混进同一个计数
      result.nonFile += 1
      continue
    }
    if (isSystemNoisePath(file.name)) {
      result.skipped += 1
      continue
    }
    result.files.push(file)
  }
  return result
}

const onPickFiles = (event: Event) => {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ""
  if (!files.length) return
  enqueue(files, uploadAddressToken())
}

const clearFinishedUploads = () => {
  clearFinished()
  // 队列清空后旧任务 id 不会再出现：顺手回收播报记录，避免长期停留页面时无限增长。
  announcedUploadTaskIds.clear()
  refreshCurrentView()
}

/**
 * 已经播报过「上传完成」的任务 id（review P2#12）。
 *
 * 面板「全部完成」后会在屏上停留 2.5 秒再自动收起；这段时间里若又有任务进终态，
 * `uploading` 会再跳一次 true→false，同一批已完成任务就会被重复统计进 toast
 * （「已上传 3 个文件」连弹两次）。
 */
const announcedUploadTaskIds = new Set<string>()

watch(uploading, (now, before) => {
  if (before && !now) {
    const allDone = snapshot.value.tasks.filter((t) => t.status === "done")
    const doneTasks = allDone.filter((t) => !announcedUploadTaskIds.has(t.id))
    const renamed = doneTasks.filter((t) => t.storedName && t.storedName !== t.name)
    for (const task of doneTasks) announcedUploadTaskIds.add(task.id)
    // 只有「本轮新完成任务的落点就是当前视图」时才刷新列表：避免用 allDone 重复触发刷新
    const uploadTouchesCurrentView = doneTasks.some((task) => {
      const parent = String(task.parentPath || "").trim()
      if (!parent) return true
      if (currentRef.value && parent === currentRef.value) return true
      return (
        !!currentPath.value &&
        normalizeWorkspacePath(parent) === normalizeWorkspacePath(currentPath.value)
      )
    })
    if (uploadTouchesCurrentView) {
      refreshCurrentView(true)
    } else if (doneTasks.length > 0) {
      // 用户上传期间切走了目录：虽不刷新当前视图列表，但用量统计仍需更新
      void refreshUsage(true)
    }
    // 无论当前是否还停在原团队空间，凡有任务落在某个团队空间内，都失效对应空间的左栏目录树
    const touchedTeamSpaceIds = new Set<string>()
    if (uploadTouchesCurrentView && activeSpaceId.value) {
      touchedTeamSpaceIds.add(activeSpaceId.value)
    }
    for (const task of doneTasks) {
      const parent = String(task.parentPath || "").trim()
      if (!parent) continue
      if (parent.startsWith("team/")) {
        const spaceId = parent.split("/")[1]
        if (spaceId) touchedTeamSpaceIds.add(spaceId)
        continue
      }
      const normParent = normalizeWorkspacePath(parent)
      const matchedSpace = teamSpaces.value.find((space) => {
        const root = normalizeWorkspacePath(teamRootFor(space))
        return Boolean(root) && (normParent === root || normParent.startsWith(`${root}/`))
      })
      if (matchedSpace) touchedTeamSpaceIds.add(matchedSpace.id)
    }
    for (const spaceId of touchedTeamSpaceIds) {
      invalidateTeamSpaceTree(spaceId)
    }
    if (shouldAutoDismissUploads(snapshot.value.aggregate)) {
      // 文件夹上传时顶层目录名对用户更有意义（「已上传 34 个文件到 website/」）；
      // 仅单一顶层目录时拼接目录名，拖拽多个目录时去重汇总，避免把全部数量错报到第一个目录名上。
      const folderTops = Array.from(
        new Set(
          doneTasks
            .map((task) => (task.relativePath?.includes("/") ? task.relativePath.split("/")[0] : ""))
            .filter(Boolean),
        ),
      )
      const scopeSuffix =
        folderTops.length === 1
          ? `到 ${folderTops[0]}/`
          : folderTops.length > 1
            ? `到 ${folderTops.length} 个文件夹`
            : ""
      if (renamed.length === 1) {
        showToast(
          scopeSuffix
            ? `已上传${scopeSuffix}（重名自动存为 ${renamed[0]!.storedName}）`
            : `已上传（重名自动存为 ${renamed[0]!.storedName}）`,
          "success",
        )
      } else if (renamed.length > 1) {
        showToast(`已上传 ${doneTasks.length} 个文件${scopeSuffix}（其中 ${renamed.length} 个重名已自动加后缀）`, "success")
      } else if (doneTasks.length > 0) {
        showToast(`已上传 ${doneTasks.length} 个文件${scopeSuffix}`, "success")
      }
      // 不再在这里 clearFinished()：面板要先把「已全部完成 · N 个文件」显示 2.5 秒，
      // 由它 emit('dismiss') 再清空（见 onUploadPanelDismiss）。失败/取消时面板本来就不会自动清，
      // 这条分支也不会进来（shouldAutoDismissUploads 已否决）。
    }
  }
})

let dragDepth = 0
const onDragEnter = (event: DragEvent) => {
  if (!canCreateHere.value || !event.dataTransfer?.types.includes("Files")) return
  dragDepth += 1
  dragging.value = true
}
const onDragOver = (event: DragEvent) => {
  if (canCreateHere.value && event.dataTransfer?.types.includes("Files")) {
    event.dataTransfer.dropEffect = "copy"
  }
}
const onDragLeave = (event: DragEvent) => {
  if (!event.dataTransfer?.types.includes("Files")) return
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) dragging.value = false
}
let scanningDrop = false
const onDrop = (event: DragEvent) => {
  dragDepth = 0
  dragging.value = false
  if (!event.dataTransfer?.types.includes("Files")) return
  if (!canCreateHere.value) {
    showToast("当前目录不支持上传", "warning")
    return
  }
  if (scanningDrop) {
    showToast("正在扫描上一个拖入的文件夹，请稍候…", "info")
    return
  }
  const transfer = event.dataTransfer
  // 目标目录必须在**投放瞬间**固定：展开上千个文件要好几秒，
  // 期间用户点进别的目录时，整批文件不能落到新目录里。
  // 这里取的是地址串（ref 优先），传输层据此决定发 `parent_ref` 还是 `parent_path`。
  const targetDir = uploadAddressToken()
  // 「是不是落在本人工作区根」同理要在投放瞬间取定，否则用户中途切目录会让
  // public / personal-skills 的拦截口径与实际落点不一致。
  const toPrivateRoot = uploadingToPrivateRoot.value
  // 展开目录树是异步的（readEntries 分批回调），但 entry / file 已同步快照，
  // 所以这里可以安全地 await。
  scanningDrop = true
  void (async () => {
    try {
      const collected = await collectDroppedFiles(transfer, toPrivateRoot)
      if (collected.emptyDirs > 0) {
        showToast(`已跳过 ${collected.emptyDirs} 个空文件夹（浏览器读不到空目录）`, "info")
      }
      if (collected.reserved > 0) {
        showToast(
          `已跳过 ${collected.reserved} 个系统保留目录（${[...RESERVED_UPLOAD_TOP_DIR_NAMES].join(" / ")} 在列表里不可见）`,
          "info",
        )
      }
      if (collected.hidden > 0) {
        showToast(`已跳过 ${collected.hidden} 个隐藏目录/文件（.git / .github / .env 等）`, "info")
      }
      if (collected.skipped > 0) {
        showToast(`已跳过 ${collected.skipped} 个系统文件`, "info")
      }
      if (collected.nonFile > 0) {
        showToast(`已忽略 ${collected.nonFile} 项非文件内容（文字 / 链接）`, "info")
      }
      if (!collected.files.length) {
        const hasNotice =
          collected.emptyDirs > 0 ||
          collected.hidden > 0 ||
          collected.skipped > 0 ||
          collected.reserved > 0 ||
          collected.nonFile > 0
        if (!hasNotice) showToast("没有可上传的文件", "info")
        return
      }
      enqueue(collected.files, targetDir)
    } finally {
      scanningDrop = false
    }
  })()
}

/* ---------------- 最近文件 ---------------- */
const loadRecent = async () => {
  try {
    const res = await axios.get("/api/v1/chat/fs/recent-files")
    const list: RecentFileEntry[] = Array.isArray(res.data?.data?.items) ? res.data.data.items : []
    recentFiles.value = list
    // 后端会把每条记录的 ref 一并下发：记下来，点开时预览请求也能走 ref。
    rememberAddresses(list)
  } catch {
    recentFiles.value = []
  }
}

/**
 * 记一条最近打开的文件。
 *
 * `ref` 一并写回后端（`WorkspaceRecentFileItem.ref` 优先生效）：path 会随目录改名失效，
 * ref 不会；两者都存也让「最近」列表在 ref 解析失败时仍能用 path 兜底。
 */
const recordRecentFile = async (item: Pick<FsItem, "path" | "name" | "ref">) => {
  const norm = normalizeWorkspacePath(item.path)
  if (!norm || norm.includes("/.trash/") || norm.endsWith("/.trash")) return
  const ref = typeof item.ref === "string" && item.ref ? item.ref : undefined
  const nextEntry: RecentFileEntry = { path: norm, ref, name: item.name, mtime: Date.now() / 1000 }
  const merged = [
    nextEntry,
    ...recentFiles.value.filter((entry) => normalizeWorkspacePath(entry.path) !== norm),
  ].slice(0, MAX_RECENT_FILES)
  recentFiles.value = merged
  try {
    await axios.put("/api/v1/chat/fs/recent-files", { items: merged })
  } catch {
    /* 最近文件记录失败不影响主预览/下载流程 */
  }
}

const toggleRecentMenu = async () => {
  createOpen.value = false
  closeContextMenu()
  recentOpen.value = !recentOpen.value
  if (recentOpen.value) await loadRecent()
}

const toggleCreateMenu = () => {
  recentOpen.value = false
  closeContextMenu()
  createOpen.value = !createOpen.value
}

// 移动端（<768px）方案 A 底部抽屉与触屏单击预览
const mobileAddSheetOpen = ref(false)
const mobileFilterSheetOpen = ref(false)
const hasMobileFilterOrSort = computed(() => typeFilter.value !== "all" || sortBy.value !== "mtime" || sortDir.value !== "desc" || (!inTrash.value && !isVirtualRoot.value && (showHidden.value || onlyShared.value)))
const openMobileAddSheet = async () => {
  mobileFilterSheetOpen.value = false
  closeContextMenu()
  mobileAddSheetOpen.value = true
  await loadRecent()
}

/**
 * 移动端目录树 Bottom Sheet。
 *
 * 与桌面左栏共用 `TeamSpaceTree`：两份导航各自实现，迟早会在「有哪个组、点了去哪」
 * 上分叉。这里只在 Sheet 内多包一层关闭逻辑。
 */
const mobileTreeSheetOpen = ref(false)
const openMobileTree = () => {
  mobileAddSheetOpen.value = false
  // 两个导航面板与目录树互斥：叠两层 Sheet 会让返回路径变得说不清
  mobileMySheetOpen.value = false
  mobileTeamSheetOpen.value = false
  mobileTreeSheetOpen.value = true
}
const navigateFromMobileTree = (path: string) => {
  mobileTreeSheetOpen.value = false
  navigateFromTree(path)
}
const openSpaceFromMobileTree = (space: TeamSpace) => {
  mobileTreeSheetOpen.value = false
  void enterTeamSpace(space)
}
const openCreateSpaceFromMobileTree = () => {
  mobileTreeSheetOpen.value = false
  openCreateSpace()
}
const onMobileListItemTap = (item: FsItem) => {
  if (item.is_dir) {
    navigateItem(item)
    return
  }
  if (inTrash.value) {
    showToast("回收站文件请点击右侧 ⋮ 选择还原或彻底删除", "info")
    return
  }
  openItem(item)
}
const onMobileGridFileTap = (item: FsItem) => {
  if (item.is_dir) return
  if (typeof window !== "undefined" && window.innerWidth >= 768) return
  if (inTrash.value) {
    showToast("回收站文件请点击右侧 ⋮ 选择还原或彻底删除", "info")
    return
  }
  openItem(item)
}

const openRecent = (recent: RecentFileEntry) => {
  recentOpen.value = false
  // 最近记录带 ref 时，预览请求也走 ref（画布协议里仍是 path，见 handlePreview）。
  handlePreview({ path: recent.path, name: recent.name, ref: recent.ref ?? null })
}

const onCardMenuOpenChange = (path: string, isOpen: boolean) => {
  if (isOpen) openActionPath.value = path
  else if (openActionPath.value === path) openActionPath.value = ""
}

const onDocumentClick = (event: MouseEvent) => {
  const target = event.target as Node
  if (recentMenuRef.value && !recentMenuRef.value.contains(target)) recentOpen.value = false
  if (createMenuRef.value && !createMenuRef.value.contains(target)) createOpen.value = false
  if (uploadMenuRef.value && !uploadMenuRef.value.contains(target)) uploadMenuOpen.value = false
  if (typeFilterRef.value && !typeFilterRef.value.contains(target)) typeFilterOpen.value = false
  if (contextMenuRef.value && !contextMenuRef.value.contains(target)) closeContextMenu()
}

const onRowActionsOpen = () => {
  recentOpen.value = false
  createOpen.value = false
  uploadMenuOpen.value = false
  mobileAddSheetOpen.value = false
  mobileFilterSheetOpen.value = false
  closeContextMenu()
}

/* ---------------- 右键菜单 ---------------- */
const contextMenu = ref<null | { top: number; left: number; item: FsItem | null }>(null)
const contextMenuRef = ref<HTMLElement | null>(null)

const closeContextMenu = () => {
  contextMenu.value = null
}

const buildContextEntriesForItem = (item: FsItem): ManageRowActionEntry[] => {
  const target = {
    name: item.name,
    path: item.path,
    isDir: item.is_dir,
    isPreviewable: !item.is_dir && canPreviewWorkspaceFile(item.name),
  }
  const isProtected = isSystemProtectedItem(item)
  const canManage = canManageItem(item) && !isProtected
  const raw = buildWorkspaceActionEntries(
    buildWorkspaceItemMenuContext({
      item,
      target,
      userWorkspaceRoot: userWorkspaceRoot.value,
      isAdminScope: scope.value === "admin_all",
      inTrash: inTrash.value,
      isTrashRoot: isTrashRootItem(item),
      isSystemProtected: isProtected,
      canManage,
      teamSpaceId: item.team_space_id ?? null,
      isTeamEntry: isTeamSpaceEntry(item),
      myPermission: item.my_permission ?? null,
      shareDisabled: isTeamShareDisabled(item),
      hasWritableTeamSpace: writableTeamSpaces.value.length > 0,
    }),
  )
  const base: ManageRowActionEntry[] = raw
    .filter((entry) => entry.key !== "mount")
    .map((entry) => ({
      ...entry,
      label: entry.key === "preview" ? "预览" : entry.key === "download" ? "下载" : entry.label,
    }))
  const result: ManageRowActionEntry[] = []
  const isPublic = isPublicWorkspaceItem(item, userWorkspaceRoot.value)
  const canMove = !inTrash.value && !isTrashRootItem(item) && !isProtected && !isPublic && canManage
  for (const entry of base) {
    result.push(entry)
    if (entry.key === "open-dir" && item.is_dir && !inTrash.value && !isTrashRootItem(item)) {
      result.push({ key: "download-zip", label: "打包下载", icon: "download-zip" })
      if (canGrantDirectory(item)) {
        result.push({ key: "grant-directory", label: "授权此目录", icon: "grant-directory" })
      }
    }
    if (entry.key === "copy-and-share" && !item.is_dir) {
      result.push({ key: "copy-to-workspace", label: "复制到我的目录", icon: "copy-to-workspace" })
    }
    // 团队文件（只读或可写）都有这一项：右键菜单原先只有行内 ⋯ 才有出口，
    // 只读文件在右键里既不能改名也不能分享，等于没有「把内容拿走」的路。
    if (entry.key === "share" && item.team_space_id && !item.is_dir && !inTrash.value) {
      result.push({ key: "copy-to-workspace", label: "复制到我的目录", icon: "copy-to-workspace" })
    }
    if (entry.key === "copy-path" && !item.is_dir && !inTrash.value) {
      result.push({ key: "ask-ai", label: "用 AI 分析", icon: "ask-ai" })
    }
    if (entry.key === "rename" && canMove) {
      result.push({ key: "move", label: "移动到…", icon: "move" })
    }
  }
  return result
}

const contextMenuEntries = computed<ManageRowActionEntry[]>(() => {
  if (!contextMenu.value) return []
  if (contextMenu.value.item) {
    return buildContextEntriesForItem(contextMenu.value.item)
  }
  const emptyEntries: ManageRowActionEntry[] = []
  if (canCreateHere.value) {
    emptyEntries.push(
      { key: "create-dir", label: "新建文件夹", icon: "create-dir" },
      { key: "create-file", label: "新建文件", icon: "create-file" },
      { key: "upload", label: "上传文件到此目录", icon: "upload" },
    )
  }
  if (inTrash.value) {
    emptyEntries.push({ key: "empty-trash", label: "清空回收站", icon: "empty-trash", danger: true })
  }
  return emptyEntries
})

const positionContextMenu = async (clientX: number, clientY: number) => {
  await nextTick()
  if (!contextMenu.value) return
  const menuEl = contextMenuRef.value
  const width = menuEl?.offsetWidth || 192
  const height = menuEl?.offsetHeight || Math.max(44, contextMenuEntries.value.length * 32 + 12)
  const margin = 8
  const left = Math.max(margin, Math.min(clientX, window.innerWidth - width - margin))
  const top =
    clientY + height + margin > window.innerHeight
      ? Math.max(margin, clientY - height)
      : Math.max(margin, clientY)
  contextMenu.value = { ...contextMenu.value, left: Math.round(left), top: Math.round(top) }
}

const openItemContextMenu = (event: MouseEvent, item: FsItem) => {
  if (isVirtualRoot.value) return
  window.dispatchEvent(new CustomEvent("workspace-row-actions-open", { detail: "context-menu" }))
  recentOpen.value = false
  createOpen.value = false
  typeFilterOpen.value = false
  contextMenu.value = { top: event.clientY, left: event.clientX, item }
  void positionContextMenu(event.clientX, event.clientY)
}

const openEmptyContextMenu = (event: MouseEvent) => {
  if (isVirtualRoot.value || (!canCreateHere.value && !inTrash.value)) return
  window.dispatchEvent(new CustomEvent("workspace-row-actions-open", { detail: "context-menu" }))
  recentOpen.value = false
  createOpen.value = false
  typeFilterOpen.value = false
  contextMenu.value = { top: event.clientY, left: event.clientX, item: null }
  void positionContextMenu(event.clientX, event.clientY)
}

const runContextMenuAction = (key: ManageRowActionKey) => {
  const item = contextMenu.value?.item || null
  closeContextMenu()
  if (!item) {
    if (key === "create-dir") openCreate("dir")
    else if (key === "create-file") openCreate("file")
    else if (key === "upload") fileInputRef.value?.click()
    else if (key === "empty-trash") askEmptyTrash()
    return
  }
  switch (key) {
    case "open-dir":
      handleOpenDir(item)
      break
    case "preview":
      handlePreview(item)
      break
    case "download":
      handleDownload(item)
      break
    case "download-zip":
      handleDownloadZip(item)
      break
    case "grant-directory":
      askGrantDirectory(item)
      break
    // 右键菜单里团队文件的「历史版本」：条目由 `buildWorkspaceActionEntries` 产出
    // （团队文件才有），这里必须有对应的分发分支——缺了它点下去会落到 `default`，
    // 表现为「点了完全没反应」，与行内 ⋯ 的两个入口不一致。
    case "file-versions":
      openVersionDrawer(item)
      break
    // 「复制到团队空间」同理：条目由 `buildWorkspaceActionEntries` 在
    // `hasWritableTeamSpace && !teamSpaceId` 时产出，右键菜单会显示它。
    // 行内 ⋯ 走组件 emit（`WorkspaceRowActions` 有 dispatch），右键走这里——
    // 少这个分支就是「菜单里有、点下去什么都没发生」。
    case "copy-to-team-space":
      askCopyToTeamSpace(item)
      break
    case "share":
      openShare(item)
      break
    case "copy-and-share":
      void handleCopyAndShare(item)
      break
    case "copy-to-workspace":
      askCopyToWorkspace(item)
      break
    case "ask-ai":
      handleAskAi(item)
      break
    case "move":
      askMove(item)
      break
    case "rename":
      openRename(item)
      break
    case "copy-path":
      void handleCopyPath(item)
      break
    case "extract":
      askExtract(item)
      break
    case "delete":
      askDelete(item)
      break
    case "restore":
      void handleRestore(item)
      break
    case "purge":
      askPurge(item)
      break
    case "empty-trash":
      askEmptyTrash(item)
      break
    default:
      break
  }
}

/* ---------------- 文件操作 ---------------- */

/*
 * 动作请求层：每一次都 **ref 优先**，`ref` 为 null 才把 path 发出去。
 *
 * 这里为什么没有直接复用 `utils/workspaceFilePreview` 里的动作函数：那些函数把入参
 * 写死成 `{ path }`（query / body），而共享它们的是聊天抽屉、文件选择器与画布，
 * 改签名会波及本任务范围之外的调用方。所以本页保留**同名**的本地实现、只把入参换成地址——
 * 这样「页面里调的是哪个动作」与改造前一一对应，混用时 TS 也会因为形状不同直接报错。
 */

/**
 * 下载单个文件（`/fs/download`，不限格式；与预览白名单无关）。
 *
 * 与 `utils/workspaceFilePreview.downloadWorkspaceFile` 同名同职责，差别只在
 * **入参是地址**（该工具函数只会发 `path`）。参数是 `{ address }` 而不是 `{ path }`，
 * 两个同名函数混用时类型检查会立刻报错。
 */
const downloadWorkspaceFile = async (options: { address: FsAddress; name: string }) => {
  const { address, name } = options
  if (!address.ref && !address.path) {
    showToast("文件路径无效，无法下载", "error")
    return
  }
  try {
    const response = await axios.get("/api/v1/chat/fs/download", {
      params: addressParams(address),
      responseType: "blob",
    })
    const filename = name || "download"
    const blobUrl = URL.createObjectURL(response.data)
    const link = document.createElement("a")
    link.href = blobUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(blobUrl)
    showToast(`已开始下载 ${filename}`, "success")
  } catch (err: any) {
    console.error("下载工作空间文件失败:", err)
    let errMsg = "下载文件失败"
    // responseType=blob 时错误体也是 Blob，直接读 .detail 永远是 undefined。
    const detail = await readErrorDetail(err?.response?.data)
    if (detail) errMsg = detail
    else if (err?.response?.status === 404) errMsg = "文件不存在，请确认路径是否正确。"
    else if (err?.response?.status === 403) errMsg = "安全拦截：无权访问该服务器文件。"
    else if (err?.response?.status === 400) errMsg = "下载请求被拒绝。"
    showToast(errMsg, "error")
  }
}

/**
 * 打包下载。
 *
 * 后端 `BatchDownloadRequest` 的 `refs` 与 `paths` 可混用，所以有 ref 的进 `refs`、
 * 没有 ref 的（管理员 data 子目录）才进 `paths`——一次请求覆盖两种地址，不会退化成
 * 「有 ref 的走 ref、剩下的干脆下不了」。
 */
const batchDownloadWorkspaceEntries = async (options: { addresses: FsAddress[]; archiveName?: string }) => {
  const { addresses, archiveName } = options
  const usable = addresses.filter((address) => address.ref || address.path)
  if (!usable.length) {
    showToast("请先选择要下载的文件或文件夹", "warning")
    return
  }
  // 后端 max_length=200：超了会先吃 422，再把整段校验 JSON 弹给用户
  if (usable.length > 200) {
    showToast(`一次最多打包 200 项（当前 ${usable.length} 项），请分批下载`, "warning")
    return
  }
  const refs = usable.map((address) => address.ref).filter((ref): ref is string => Boolean(ref))
  const paths = usable.filter((address) => !address.ref).map((address) => address.path)
  try {
    const response = await axios.post(
      "/api/v1/chat/fs/batch-download",
      { refs, paths, archive_name: archiveName || null, include_hidden: showHidden.value },
      { responseType: "blob", timeout: 180000 },
    )
    const fallbackName =
      archiveName ||
      (usable.length === 1
        ? `${(usable[0]!.ref || usable[0]!.path).split("/").pop() || "workspace"}.zip`
        : `workspace-files-${usable.length}.zip`)
    const filename = fallbackName.toLowerCase().endsWith(".zip") ? fallbackName : `${fallbackName}.zip`
    const blobUrl = URL.createObjectURL(response.data)
    const link = document.createElement("a")
    link.href = blobUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(blobUrl)
    showToast(`已开始下载 ${filename}`, "success")
  } catch (err: any) {
    console.error("打包下载失败:", err)
    const status = err?.response?.status
    if (status === 422) {
      showToast("一次最多打包 200 项，请分批下载", "error")
      return
    }
    const detail = await readErrorDetail(err?.response?.data)
    const fallback = status === 413 ? "打包内容超出上限，请分批下载" : "打包下载失败，请稍后重试"
    showToast(detail || fallback, "error")
  }
}

/**
 * 目标目录的地址：能查到 ref 就用 ref，否则 path。
 *
 * 目录选择器（`WorkspaceDirectorySaveDialog`，本任务范围外）只回传绝对路径，所以
 * `target_ref` 只能靠 `refByPath` 里已经见过的目录来补——命中就发 `target_ref`，
 * 没命中就发 `target_dir`（后端两者二选一，语义完全一致）。
 */
const targetAddressForDir = (dirPath: string): FsAddress => {
  const ref = refForPath(dirPath)
  return ref ? { ref, path: dirPath } : { ref: null, path: dirPath }
}

/** 复制到我的目录（`copy-and-share` 与「复制到…」共用）。目标省略 = 本人工作区根。 */
const copyFileToWorkspace = (source: FsAddress, targetDir?: string | null) => {
  const payload: Record<string, any> = {}
  if (source.ref) payload.source_ref = source.ref
  else payload.source_path = source.path
  if (targetDir) {
    const target = targetAddressForDir(targetDir)
    if (target.ref) payload.target_ref = target.ref
    else payload.target_dir = target.path
  }
  return axios.post("/api/v1/chat/fs/copy-to-workspace", payload)
}

/** 移动：源 ref 优先；目标目录同上（能补 ref 就补，补不到用 path）。 */
const moveWorkspaceEntry = (source: FsAddress, targetDir: string) => {
  const payload: Record<string, any> = {}
  if (source.ref) payload.ref = source.ref
  else payload.path = source.path
  const target = targetAddressForDir(targetDir)
  if (target.ref) payload.target_ref = target.ref
  else payload.target_dir = target.path
  return axios.post("/api/v1/chat/fs/move-entry", payload)
}

/** 新建文件 / 文件夹：父目录 ref 优先（`parent_ref`）。 */
const createWorkspaceEntry = (options: { parent: FsAddress; name: string; kind: "file" | "dir" }) => {
  const payload: Record<string, any> = { name: options.name, kind: options.kind, content: "" }
  if (options.parent.ref) payload.parent_ref = options.parent.ref
  else payload.parent_path = options.parent.path
  return axios.post("/api/v1/chat/fs/create-entry", payload)
}

/** 重命名 / 删除（移入回收站）/ 还原 / 彻底删除：body 里 ref 优先。 */
const renameWorkspaceEntry = (address: FsAddress, newName: string) =>
  axios.post("/api/v1/chat/fs/rename-entry", { new_name: newName, ...addressParams(address) })
const deleteWorkspaceEntry = (address: FsAddress) =>
  axios.post("/api/v1/chat/fs/delete-entry", addressParams(address))
const restoreWorkspaceEntry = (address: FsAddress) =>
  axios.post("/api/v1/chat/fs/restore-entry", addressParams(address))
const purgeWorkspaceEntry = (address: FsAddress) =>
  axios.post("/api/v1/chat/fs/purge-entry", addressParams(address))

/** 清空回收站：`ref` 优先（`mine/.trash`），管理员浏览他人回收站时回退 path。 */
const emptyWorkspaceTrash = (address: FsAddress) => {
  const query = { params: addressParams(address) }
  return axios.post("/api/v1/chat/fs/empty-trash", null, query)
}

/** 解压：压缩包走 `archive_ref`，目标目录同上（能补 ref 就补）。 */
const extractWorkspaceArchive = (options: { archive: FsAddress; targetDir: string; subdir?: string }) => {
  const payload: Record<string, any> = { subdir: options.subdir ?? "" }
  if (options.archive.ref) payload.archive_ref = options.archive.ref
  else payload.archive_path = options.archive.path
  const target = targetAddressForDir(options.targetDir)
  if (target.ref) payload.target_ref = target.ref
  else payload.target_dir = target.path
  return axios.post("/api/v1/chat/fs/extract", payload, { timeout: 120000 })
}

/**
 * 上传一个文件到地址（队列传输层）。
 *
 * `parent_ref` 优先；ref 为 null（管理员 data 子目录）才发 `parent_path`。
 * 文件夹上传的 `relative_path` 语义不变：它是「相对父目录的目录部分」，后端逐级建目录。
 */
function uploadWorkspaceFile(
  parent: FsAddress,
  file: File,
  options: {
    relativePath?: string | null
    onProgress?: (payload: { loaded: number; total?: number }) => void
    onCommit?: () => void
    signal?: AbortSignal
  },
) {
  const form = new FormData()
  // 显式传 file.name：webkitdirectory 选出的 File 带有 webkitRelativePath，
  // 省略第三个参数时浏览器会把 multipart filename 填成「文件夹名/原文件名」，
  // 导致后端清洗 `/` 后落盘为「文件夹名_原文件名」；同时防御 file.name 为空/undefined 时变成 "undefined"。
  if (file.name) form.append("file", file, file.name)
  else form.append("file", file)
  const relativeDir = String(options?.relativePath || "")
    .split("/")
    .slice(0, -1)
    .join("/")
  const params: Record<string, string> = {}
  if (parent.ref) params.parent_ref = parent.ref
  else params.parent_path = parent.path
  if (relativeDir) params.relative_path = relativeDir
  return axios.post("/api/v1/chat/fs/upload", form, {
    params,
    signal: options?.signal,
    // 大文件落盘可能远超默认 60s：此处不设超时，交由用户取消或服务端 413 终止
    timeout: 0,
    onUploadProgress: (event: any) => {
      const total = Number(event?.total) || file.size
      const loaded = Number(event?.loaded) || 0
      options?.onProgress?.({ loaded, total })
      // 请求体写完即进入服务端落盘阶段，UI 需据此切换文案，避免进度停在 100% 无解释
      if (total > 0 && loaded >= total) options?.onCommit?.()
    },
  })
}

/**
 * 上传落点：ref 优先（`parent_ref`），ref 为 null 才用 path（唯一允许 path 的场景）。
 *
 * 队列的第二个参数是「地址串」，由 `addressFromInput` 分辨——这样用户在队列跑着的时候
 * 切目录也不会影响已入队任务的目标。
 */
const uploadAddressToken = () => currentRef.value || currentPath.value

/**
 * 勾选状态按 path 记（同一列表内 path 稳定），发请求前用它换回条目地址。
 *
 * 条目一定来自当前列表（`sourceItems`）。理论上查不到（列表刚好被刷新掉），
 * 此时回退 path，让后端给出准确的「不存在」报错，而不是前端静默失败。
 */
function addressOfSelectedPath(path: string): FsAddress {
  const item = sourceItems.value.find((entry) => entry.path === path)
  return item ? addressOfItem(item) : { ref: null, path }
}

/**
 * 预览走聊天页同一套画布。
 *
 * 关键：`buildWorkspaceCanvasPayload()` 产出的是 `canvas://file?path=...` 这种**协议字符串**，
 * 必须交给 `useWorkspaceCanvas.handleOpenCanvas()` 解析成真实内容（文本/图片/PDF/Office 分流、
 * CSV 透视、旧版 .ppt 降级为下载），再把结果喂给 `ChatCanvas` 渲染。
 * 独立页传入 `defaultPinned: false`，避免预览默认钉住右侧把列表操作列盖死。
 */
const {
  canvasVisible,
  canvasPinned,
  canvasData,
  handleOpenCanvas,
  closeCanvas,
} = useWorkspaceCanvas({
  // 独立页没有会话上下文：预览接口的 conversation_id 是可选参数
  // 预览请求同样 ref 优先：画布只回传 path，靠 `refByPath` 反查 ref（见 `previewUrlForPath`）。
  getConversationId: () => "",
  resolveFileUrl: (url: string) => previewUrlForPath(url),
  showToast,
  defaultPinned: false,
})

/** 当画布正在展示某个被删除/移动/重命名的路径（或其下子文件）时自动同步关闭或更新。 */
const syncCanvasOnPathAffected = (affectedPath: string, nextPath?: string, nextName?: string) => {
  const openPath = canvasData.value?.sourcePath
  if (!canvasVisible.value || !openPath) return
  if (!isWithinDirectory(openPath, affectedPath)) return
  if (nextPath && normalizeWorkspacePath(openPath) === normalizeWorkspacePath(affectedPath) && canvasData.value) {
    canvasData.value = {
      ...canvasData.value,
      sourcePath: nextPath,
      title: nextName ? displayFileName(nextName) : canvasData.value.title,
      // 目录预览的签名地址绑定的是**路径**：重命名/移动后旧地址会 404。
      // 丢掉它退回 srcdoc，至少还能看到已加载的内容；重新打开会换一张新票据。
      // 过期时间一并清掉：留着它等于留一个孤儿字段，续签逻辑看到「有 serveUrl 才有票据」也不会用它。
      serveUrl: undefined,
      serveExpiresAt: undefined,
    }
    return
  }
  closeCanvas()
}

const handleCanvasSaved = (payload: { path: string; content: string }) => {
  if (!payload?.path) return
  if (
    searchMode.value === "all" ||
    normalizeWorkspacePath(parentDirectoryOf(payload.path)) === normalizeWorkspacePath(currentPath.value)
  ) {
    refreshCurrentView(true)
  }
}

const handleCanvasAnalyzeOutput = (question: string) => {
  const trimmed = String(question || "").trim()
  if (!trimmed) return
  void router.push({
    path: "/dashboard/chat",
    query: {
      new: "1",
      portal_question: trimmed,
      portal_action: "fill",
    },
  })
}

const handleOpenDir = (item: FsItem) => {
  if (item.is_dir) navigateItem(item)
}

/** 列表项 → 地址（ref 优先，ref 为 null 才 path）。 */
const navigateItem = (item: Pick<FsItem, "path" | "ref">) => navigateAddress(addressOfItem(item))

/** 双击送达的统一入口：目录进去，文件开预览 */
const openItem = (item: FsItem) => {
  if (item.is_dir) {
    navigateItem(item)
    return
  }
  handlePreview(item)
}

const handlePreview = (item: Pick<FsItem, "path" | "name" | "ref">) => {
  if (!canPreviewWorkspaceFile(item.name)) {
    showToast("该格式不支持预览，请下载后查看", "warning")
    return
  }
  // 画布协议里必须放**真实路径**（`sourcePath` 供保存 / 分享使用），预览请求本身在
  // `resolveFileUrl` 里换成 ref —— 所以这里先把 path→ref 记上。
  rememberAddresses([{ path: item.path, ref: item.ref ?? null }])
  void recordRecentFile(item)
  void handleOpenCanvas(buildWorkspaceCanvasPayload(item.path, displayFileName(item.name)))
}

const handleDownload = (item: FsItem) => {
  void recordRecentFile(item)
  void downloadWorkspaceFile({ address: addressOfItem(item), name: displayFileName(item.name) })
}

const handleDownloadZip = (item: FsItem) => {
  void batchDownloadWorkspaceEntries({
    addresses: [addressOfItem(item)],
    archiveName: displayFileName(item.name),
  })
}

const handleBatchDownload = async () => {
  if (batchDownloading.value || !selectedPaths.size) return
  batchDownloading.value = true
  try {
    // 勾选状态按 path 记（同一列表内 path 稳定），发请求前统一换成地址。
    const byPath = new Map(sourceItems.value.map((entry) => [entry.path, entry]))
    const addresses = Array.from(selectedPaths).map((path) => {
      const item = byPath.get(path)
      return item ? addressOfItem(item) : { ref: null, path }
    })
    await batchDownloadWorkspaceEntries({ addresses })
  } finally {
    batchDownloading.value = false
  }
}

const handleAskAi = (item: FsItem) => {
  const root = normalizeWorkspacePath(userWorkspaceRoot.value)
  const norm = normalizeWorkspacePath(item.path)
  const logicalPath =
    root && isWithinDirectory(norm, root)
      ? `/workspace/${norm.slice(root.length).replace(/^\/+/, "")}`
      : item.path
  // 团队文件按 `my_permission` 说明可写性：AI 现在能写团队空间，
  // 一律写「只读」会让模型以为改不了、只给建议不动手（或反过来越权尝试）。
  const scopeNote = !item.team_space_id
    ? ""
    : item.my_permission === "write"
      ? "（团队空间，我可编辑）"
      : "（团队空间，我只读）"
  const prompt = `请帮我读取并分析工作空间里的文件「${displayFileName(item.name)}」${scopeNote}（路径：${logicalPath}），总结核心内容与关键结论。`
  // 用 fill（填进输入框、由用户回车发送）而不是 send：send 会把「发送」固定在挂件刚握手
  // 结束的那一瞬间，这一轮的 SSE 只要被紧随其后的会话重置打断，用户看到的就是「问题已发出
  // + 会话仍在后台处理中，已恢复实时同步」的恢复卡片，中间没有任何可干预的环节。
  // 真实的根因（首次确立身份被误判成换用户）已在 EmbedChat 的 initChat 里修掉，但 fill 仍
  // 更稳：发送动作交给用户回车，落在页面已稳定的正常交互路径上。
  // fill 也不再静默——挂件填入后会聚焦输入框并提示「已填入问题，按回车发送」。
  void router.push({
    path: "/dashboard/chat",
    query: {
      new: "1",
      portal_question: prompt,
      portal_action: "fill",
    },
  })
}

/* ---------------- 文件分享索引：「已分享」标识与筛选 ---------------- */

/**
 * 全部生效中的分享记录（含**没有** `rel_path` 的老记录）。
 *
 * 为什么进页面拉一次全量而不是逐行查：所有者列表本来就只有几十条（没人会给几百个文件挂外链），
 * 一次拉回后在内存里建索引，行内徽标与过滤都不再发请求；新建分享成功后就地刷新，不整页重载。
 * `include_revoked=false` 先排掉已作废的；过期记录仍会返回（`status='expired'`），
 * 它们不该算进「已分享」标识，但要在清单抽屉里作为历史可见。
 */
const allShareRows = ref<FileShareItem[]>([])
const shareIndexLoading = ref(false)
/** 「已分享」清单抽屉：`grouped=true` 是跨目录全量清单，`false` 是单个文件的链接。 */
const shareDrawer = reactive({
  open: false,
  grouped: false,
  title: "",
  subtitle: "",
  relPath: "",
  shareKey: "",
})
const shareBusyId = ref("")

/** 分享的唯一身份键：来源 + 空间 + 文件/目录 + 相对路径，缺一项就会把同名内容串在一起。 */
function shareRowKey(row: FileShareItem): string {
  return [
    row.source_scope || "personal",
    row.team_space_id || "",
    row.share_kind || "file",
    String(row.rel_path || row.file_name || ""),
  ].join("|")
}

function shareItemKey(item: { path: string; is_dir?: boolean; team_space_id?: string | null; ref?: string | null; my_permission?: string | null }): string {
  const identity = teamShareIdentityForItem(item)
  const isTeam = Boolean(identity) || Boolean(item.team_space_id) || item.my_permission != null
  const rel = identity ? identity.relPath : relPathOf(item.path)
  return [
    isTeam ? "team" : "personal",
    identity?.spaceId || "",
    item.is_dir ? "directory" : "file",
    rel,
  ].join("|")
}

const sharedFileCount = computed(() => {
  // 按「来源+空间+种类+路径」去重：团队与个人、文件与目录可以同名，不能并成一个文件
  const keys = new Set(
    allShareRows.value
      .filter((row) => row.status === "active" && Boolean(row.rel_path || row.file_name))
      .map(shareRowKey),
  )
  return keys.size
})
const activeFileShareCount = computed(
  () => allShareRows.value.filter((row) => row.status === "active").length,
)
/**
 * 分享过的文件数，**含只剩失效链接的**。
 *
 * 抽屉按文件分组会把它们都列出来，副标题要是只报「生效中的文件数」，就会出现
 * 「1 个文件」下面列了 6 组——用户第一反应是数错了。
 */
const allSharedFileCount = computed(() => {
  const keys = new Set(
    allShareRows.value
      .filter((row) => Boolean(row.rel_path || row.file_name))
      .map(shareRowKey),
  )
  return keys.size
})

/** 绝对路径 → 相对本人工作区根（末尾不带 /）；不在本人工作区内时返回空串。 */
function relPathOf(path: string): string {
  const root = normalizeWorkspacePath(userWorkspaceRoot.value || "")
  const full = normalizeWorkspacePath(path || "")
  if (!root || !full.startsWith(`${root}/`)) return ""
  return full.slice(root.length + 1)
}

/** 某一行文件对应的分享记录（未分享过返回空数组）。 */
function sharesFor(item: { path: string; is_dir?: boolean; team_space_id?: string | null; ref?: string | null; my_permission?: string | null }): FileShareItem[] {
  return shareIndex.value[shareItemKey(item)] || []
}

/** 行内胶囊文案：`已分享 · 2 条 · 实时`（有多条时只要有一条实时就标实时，其余按快照）。 */
function shareChipLabel(item: FsItem): string {
  const rows = sharesFor(item).filter((row) => row.status === "active")
  if (!rows.length) return ""
  const live = rows.some((row) => row.content_mode === "live")
  return `已分享 · ${rows.length} 条 · ${live ? "实时" : "快照"}`
}

/** 行内胶囊的 title：把「几条、哪种模式、有没有落后」一次说完，省掉点进去看。 */
function shareChipTitle(item: FsItem): string {
  const rows = sharesFor(item).filter((row) => row.status === "active")
  if (!rows.length) return "没有生效中的分享"
  const live = rows.some((row) => row.content_mode === "live")
  const stale = rows.some((row) => row.content_mode !== "live" && row.source_changed)
  const bits = [`${rows.length} 条生效中`]
  if (live) bits.push("含实时跟随")
  if (stale) bits.push("有快照已落后源文件")
  return `${bits.join(" · ")}（点击查看）`
}

let shareIndexSeq = 0
async function loadShareIndex(): Promise<void> {
  const seq = ++shareIndexSeq
  shareIndexLoading.value = true
  try {
    const res = await listFileShares({ include_revoked: false })
    if (seq !== shareIndexSeq) return
    const rows = res.items || []
    const index: Record<string, FileShareItem[]> = {}
    for (const row of rows) {
      // 没有 rel_path 的老记录无法对回文件行，只留在清单抽屉里按文件名兜底展示
      if (!row.rel_path) continue
      const key = shareRowKey(row)
      if (!index[key]) index[key] = []
      index[key].push(row)
    }
    allShareRows.value = rows
    shareIndex.value = index
  } catch {
    if (seq !== shareIndexSeq) return
    // 索引失败不阻断浏览：这次只是不显示「已分享」标识，下次进页面会重试
    allShareRows.value = []
    shareIndex.value = {}
  } finally {
    if (seq === shareIndexSeq) shareIndexLoading.value = false
  }
}

/** 抽屉数据：按当前模式筛出要展示的记录（单文件模式按 rel_path 过滤）。 */
const drawerShareRows = computed(() => {
  if (shareDrawer.grouped || !shareDrawer.shareKey) return allShareRows.value
  return allShareRows.value.filter((row) => shareRowKey(row) === shareDrawer.shareKey)
})

function openFileShareDrawer(item: FsItem): void {
  const identity = teamShareIdentityForItem(item)
  const rel = identity ? identity.relPath : relPathOf(item.path)
  const rows = sharesFor(item)
  shareDrawer.open = true
  shareDrawer.grouped = false
  shareDrawer.relPath = rel
  shareDrawer.shareKey = shareItemKey(item)
  shareDrawer.title = displayFileName(item.name)
  // 优先显示相对路径：绝对路径会带出服务器目录结构（`/app/data/agent_workspaces/...`），
  // 对用户没有意义，也没必要出现在界面上。团队条目优先展示相对空间根路径。
  const activeRows = rows.filter((row) => row.status === "active").length
  shareDrawer.subtitle = `${identity ? "团队空间 · " : ""}${rel || displayFileName(item.name)} · ${rows.length} 条链接${
    activeRows ? ` · ${activeRows} 条生效中` : " · 均已失效"
  }`
}

function openAllSharesDrawer(): void {
  if (!activeFileShareCount.value) {
    showToast("还没有分享出去的文件；在文件操作菜单里点「分享文件」即可创建链接", "info")
    return
  }
  shareDrawer.open = true
  shareDrawer.grouped = true
  shareDrawer.relPath = ""
  shareDrawer.shareKey = ""
  shareDrawer.title = "已分享的文件"
  shareDrawer.subtitle = `共 ${allSharedFileCount.value} 个文件 · ${activeFileShareCount.value} 条生效中的链接（其余已失效）`
}

async function onShareDrawerCopy(row: FileShareItem, kind: "info" | "url"): Promise<void> {
  const text = kind === "url"
    ? row.url
    : buildShareCopyText({
        kind: row.share_kind === "directory" ? "directory" : "file",
        title: row.file_name,
        url: row.url,
        secret: row.secret,
      })
  if (!text) {
    showToast("分享链接缺失，无法复制", "error")
    return
  }
  // copyTextToClipboard 失败时抛错而不是返回 false，别写 `if (ok)`（拿到的是 void）
  try {
    await copyTextToClipboard(text)
    showToast("已复制到剪贴板", "success")
  } catch {
    showToast("复制失败，请手动选中复制", "error")
  }
}

async function onShareDrawerRevoke(shareId: string): Promise<void> {
  if (shareBusyId.value) return
  shareBusyId.value = shareId
  try {
    await revokeFileShare(shareId)
    showToast("分享已作废", "success")
    await loadShareIndex()
  } catch (err: any) {
    showToast((await readErrorDetail(err?.response?.data)) || "作废失败，请稍后重试", "error")
  } finally {
    shareBusyId.value = ""
  }
}

async function onShareDrawerToggleMode(shareId: string, mode: FileShareContentMode): Promise<void> {
  if (shareBusyId.value) return
  shareBusyId.value = shareId
  try {
    await updateFileShareContentMode(shareId, mode)
    showToast(mode === "live" ? "已改为实时跟随" : "已切回快照（按此刻内容重新冻结）", "success")
    await loadShareIndex()
  } catch (err: any) {
    // 切回快照时源文件可能已经不在：后端 409，文案直接用它给的
    showToast((await readErrorDetail(err?.response?.data)) || "切换失败，请稍后重试", "error")
  } finally {
    shareBusyId.value = ""
  }
}

/** 清单里「在目录中打开」：跳到该文件所在目录（不做文件级定位，避免再引一套高亮逻辑）。 */
function onShareDrawerGo(relPath: string, isDirectory = false): void {
  const root = normalizeWorkspacePath(userWorkspaceRoot.value || "")
  shareDrawer.open = false
  // 工作区根还没回来时不拼路径：拼出来的 `/docs/a.xlsx` 会让 load() 按绝对路径去读，
  // 结果是「目录读取失败」而不是「稍后再试」。这种情况正常不会发生（索引也是跟着根一起拉的），
  // 但拼错比不动更难排查。
  if (!root || !relPath) return
  // 目录分享：打开该目录本身；文件分享：打开它所在目录。
  const target = isDirectory ? `${root}/${relPath}` : parentDirectoryOf(`${root}/${relPath}`)
  if (target) void load(target)
}

/** 清单里「再分享一条」：直接打开该文件 / 目录的分享弹窗。 */
function onShareDrawerCreate(relPath: string, isDirectory = false): void {
  const root = normalizeWorkspacePath(userWorkspaceRoot.value || "")
  shareDrawer.open = false
  const fileName = relPath.split("/").pop()
  shareTarget.value = {
    // 同 onShareDrawerGo：根未知时不要拼出 `/docs/a.xlsx` 这种半截绝对路径（后端会 400）
    path: root ? `${root}/${relPath}` : relPath,
    name: fileName && fileName.length ? fileName : relPath,
    size: 0,
    relPath,
    sourceScope: "personal",
    teamSpaceId: "",
    // 目录组的「再分享一条」必须仍按目录弹窗（否则已有目录链接会被 kind 过滤掉）
    shareKind: isDirectory ? "directory" : "file",
  }
}

/** 文件分享：路径原样交给后端解析（绝对路径或相对工作区根都能认）。 */
const shareTarget = ref<null | {
  path: string
  name: string
  size: number
  relPath?: string
  sourceScope?: "personal" | "team"
  teamSpaceId?: string
  shareKind?: "file" | "directory"
}>(null)

/**
 * 团队条目的分享相对路径（相对团队空间根）。
 * ref 的 `team/<space_id>/<rel...>` 是后端权威编码（路径里可能带中文/空格），
 * 不从绝对路径里切 slug——那会随 data 根配置漂移。
 */
function teamShareRelPathOf(item: { ref?: string | null }): string {
  const parts = String(item.ref || "").split("/")
  if (parts[0] === "team" && parts.length >= 3) return parts.slice(2).join("/")
  return ""
}

/**
 * 团队条目的分享身份 `{spaceId, relPath}`。
 *
 * 普通成员用后端下发的 team_space_id + ref；管理员浏览未授权空间时两者可能为空，
 * 但 my_permission 仍是 write（团队条目判据），从绝对路径反推空间根 / slug 兜底。
 */
function teamShareIdentityForItem(
  item: { path: string; ref?: string | null; team_space_id?: string | null; my_permission?: string | null },
): { spaceId: string; relPath: string } | null {
  const cacheStamp = teamShareIdentityCacheStamp.value
  if (cacheStamp !== teamShareIdentityCacheSeenStamp) {
    teamShareIdentityCacheSeenStamp = cacheStamp
    teamShareIdentityCache = new WeakMap()
  }
  const cacheKey = item as object
  if (teamShareIdentityCache.has(cacheKey)) return teamShareIdentityCache.get(cacheKey) ?? null
  const remember = (value: { spaceId: string; relPath: string } | null) => {
    teamShareIdentityCache.set(cacheKey, value)
    return value
  }
  const isTeam = Boolean(item.team_space_id) || item.my_permission != null
  if (!isTeam) return remember(null)
  let spaceId = String(item.team_space_id || "")
  let relPath = teamShareRelPathOf(item)
  let matchedSpace = spaceId
    ? teamSpaces.value.find((candidate) => candidate.id === spaceId)
    : undefined
  if (!relPath) {
    const root = normalizeWorkspacePath(teamRootPathFromItem(item as FsItem))
    const itemPath = normalizeWorkspacePath(item.path)
    const prefix = root ? `${root}/` : ""
    if (root && itemPath.startsWith(prefix)) {
      relPath = itemPath.slice(prefix.length)
      const slug = root.split("/").pop() || ""
      matchedSpace = teamSpaces.value.find((candidate) => candidate.slug === slug)
      if (!spaceId && matchedSpace) spaceId = String(matchedSpace.id)
    }
  }
  // 停用空间（status=0）对管理员仍可见，但不能再分享；空 rel（团队空间根）后端也会拒绝。
  if (matchedSpace && matchedSpace.status === 0) return remember(null)
  return remember(spaceId && relPath ? { spaceId, relPath } : null)
}

/** 团队条目当前不能分享（停用空间 / 根目录 / 身份无法确定）时在菜单置灰。 */
const isTeamShareDisabled = (item: FsItem): boolean =>
  isTeamSpaceEntry(item) && !teamShareIdentityForItem(item)

const openShare = async (item: FsItem) => {
  let identity = teamShareIdentityForItem(item)
  let isTeam = Boolean(item.team_space_id) || item.my_permission != null
  // 管理员未授权空间：列表项没有 team_space_id/ref，用轻量权限接口补权威身份。
  if (!identity && isTeam) {
    try {
      const info = await fetchPathPermission(item.path)
      if (info.is_team && info.team_space_id && info.team_rel_path) {
        identity = { spaceId: info.team_space_id, relPath: info.team_rel_path }
      }
    } catch {
      showToast("无法确认该团队文件的分享位置，请稍后重试", "error")
      return
    }
  }
  if (isTeam && !identity) {
    showToast("无法确认该团队文件的分享位置，请刷新后重试", "error")
    return
  }
  shareTarget.value = {
    path: item.path,
    name: displayFileName(item.name),
    size: item.size,
    relPath: identity ? identity.relPath : relPathOf(item.path),
    sourceScope: isTeam ? "team" : "personal",
    teamSpaceId: identity?.spaceId || "",
    shareKind: item.is_dir ? "directory" : "file",
  }
}

const handleShareCreated = () => {
  showToast("分享已创建", "success")
  // 就地刷新索引：刚创建的链接要立刻出现在行内胶囊与「已分享」清单里，不整页重载
  void loadShareIndex()
}

/**
 * 公共文件不能直接分享（分享只覆盖本人工作区内的文件），先复制一份到我的目录再分享。
 *
 * 复制成功后直接弹出副本的分享弹窗：用户点这个菜单项就是为了分享，
 * 再让他自己找到副本、再点一次分享纯属多余。
 *
 * 复制请求的源走 `source_ref`（ref 为 null 才 `source_path`）；副本落点未指定，
 * 由后端放在本人工作区根。分享弹窗要的是**真实路径**（后端按路径建分享记录），
 * 所以这里用响应里的 `created.path`，不换成 ref。
 */
const copyingShareSource = ref<Record<string, boolean>>({})
const handleCopyAndShare = async (item: FsItem) => {
  if (copyingShareSource.value[item.path]) return
  copyingShareSource.value = { ...copyingShareSource.value, [item.path]: true }
  try {
    const res = await copyFileToWorkspace(addressOfItem(item))
    const created = res.data?.data
    if (!created?.path) {
      showToast("复制失败：服务端未返回新文件路径", "error")
      return
    }
    showToast(`已复制到我的目录：${created.name}`, "success")
    // 副本落在本人工作区根（target_dir 未指定），而此刻用户看的是公共目录——
    // 刷新当前目录永远看不到副本，必须跳到副本所在目录才算「让副本可见」。
    void load(parentDirectoryOf(created.path))
    openShare({ path: created.path, name: created.name, size: created.size } as FsItem)
  } catch (err: any) {
    const msg = err?.response?.data?.detail || err?.message || "复制失败"
    showToast(msg, "error")
  } finally {
    const next = { ...copyingShareSource.value }
    delete next[item.path]
    copyingShareSource.value = next
  }
}

/* ---------------- 移动 / 复制到目录 ---------------- */
const dirActionDialog = ref<null | {
  /**
   * `copy-to-team`：个人工作区 → 团队空间（复制，不移动）。
   * 与 `copy` 分开是因为目标合法性判定完全不同：`copy` 恒落本人工作区且只收单文件，
   * `copy-to-team` 要过团队目录的写权限、且支持整目录。
   */
  mode: "move" | "copy" | "copy-to-team"
  items: FsItem[]
  defaultPath: string
  subtitle: string
  /**
   * 目标根限制（团队文件移动）：选择器只允许在该目录及其子目录里选。
   * `null` = 不限（沿用「本人工作区根」的老行为）。
   */
  restrictRootPath?: string | null
  /** 限制目标根时的定制提示文案（如复制到团队空间与移动区分说明）。 */
  restrictHint?: string
  /** 移动文件夹时排除自身及其子目录。 */
  excludePaths?: string[]
  /** 复制到团队空间时记录目标空间 id，用于成功后刷新左树子目录。 */
  targetSpaceId?: string
}>(null)
const dirActionSubmitting = ref(false)
/** 「复制到团队空间」的空间选择（多个可写空间时才用）。 */
const teamCopyPicker = ref<null | { item: FsItem }>(null)

/**
 * 「移动到…」的默认目标目录。
 *
 * 早先默认当前目录：用户点开选择器直接确认，后端必然回 400「目标目录与当前所在目录相同」。
 * 改为当前目录的父目录（仍限本人工作区内），根目录下才回落到工作区根。
 */
const moveDefaultDir = () => {
  const root = normalizeWorkspacePath(userWorkspaceRoot.value)
  const parent = normalizeWorkspacePath(parentDirectoryOf(currentPath.value))
  if (!inTrash.value && root && parent && parent !== root && isWithinDirectory(parent, root)) {
    return parent
  }
  return userWorkspaceRoot.value
}

/**
 * 团队条目判定：`my_permission` 只有团队条目才下发（后端按 `team_path_permission` 给值时），
 * 管理员浏览未授权团队空间时 `team_space_id` 与 `ref` 一样为空，但 `my_permission` 仍为
 * `write`，因此不能只靠 `team_space_id` 识别团队条目。
 */
const isTeamSpaceEntry = (item: FsItem) =>
  Boolean(item.team_space_id) || item.my_permission != null

/** 从团队条目的绝对路径反推空间根（`<dataBase>/team/<slug>`），用于管理员未授权 / 停用空间兜底。 */
function teamRootPathFromItem(item: FsItem): string {
  const normItemPath = normalizeWorkspacePath(item.path)
  const dataBase = normalizeWorkspacePath(inferDataBaseDir(userWorkspaceRoot.value))
  if (dataBase) {
    const teamBase = `${dataBase}/team/`
    if (normItemPath.startsWith(teamBase)) {
      const slug = normItemPath.slice(teamBase.length).split("/")[0]
      if (slug) return `${teamBase}${slug}`
    }
  }
  // dataBase 尚不可得时优先按已知空间 slug 精确匹配，避免 data 根里也含 `/team/` 时截错前缀
  for (const space of teamSpaces.value) {
    const slug = String(space.slug || "")
    if (!slug) continue
    const marker = `/team/${slug}`
    const idx = normItemPath.indexOf(marker)
    if (
      idx >= 0 &&
      (normItemPath.length === idx + marker.length || normItemPath.charAt(idx + marker.length) === "/")
    ) {
      return normItemPath.slice(0, idx + marker.length)
    }
  }
  const teamMarker = "/team/"
  const idx = normItemPath.indexOf(teamMarker)
  if (idx >= 0) {
    const slug = normItemPath.slice(idx + teamMarker.length).split("/")[0]
    if (slug) return `${normItemPath.slice(0, idx + teamMarker.length)}${slug}`
  }
  return ""
}

/**
 * 团队条目的「移动到…」可移动范围：**只能是它所在的空间**。
 *
 * 规格 §7 写明「空间内移动走 `write`；跨空间 / 移出空间一律 403」，后端
 * `move-entry` 也确实按空间 id 严格比对。原来的选择器是「本人工作区」那一套，
 * 团队条目打开时默认落在个人目录、列出的也全是个人目录，用户选完才吃 403
 * （「团队文件只能在同一个空间内移动」），等于走完一遍流程才知道走不通。
 *
 * 返回 `null` 表示不是团队条目，维持老行为。
 */
const teamMoveRestrictRoot = (items: FsItem[]): string | null => {
  const firstTeamItem = items.find((item) => isTeamSpaceEntry(item))
  if (!firstTeamItem) return null
  const firstTeamSpaceId = firstTeamItem.team_space_id
  // 管理员从 data 根全局搜索命中团队文件时 activeTeamSpace 为空，必须按 item.team_space_id 反查空间根
  // （管理员浏览未授权空间时后端不下发 team_space_id，再按路径反推空间根）。
  const space =
    (firstTeamSpaceId
      ? teamSpaces.value.find((candidate) => candidate.id === firstTeamSpaceId)
      : undefined) ??
    teamSpaces.value.find((candidate) => {
      const candidateRoot = normalizeWorkspacePath(teamRootFor(candidate))
      return Boolean(candidateRoot) && isWithinDirectory(firstTeamItem.path, candidateRoot)
    }) ??
    (activeTeamSpace.value &&
    isWithinDirectory(firstTeamItem.path, teamRootFor(activeTeamSpace.value))
      ? activeTeamSpace.value
      : null)
  const root = normalizeWorkspacePath(teamRootFor(space))
  if (root) return root
  // 若空间未列在 teamSpaces 中（如停用空间），从条目路径截取 `<...>/team/<slug>` 兜底，绝不静默放开到个人目录
  return teamRootPathFromItem(firstTeamItem) || null
}

const askMove = (item: FsItem) => {
  const restrictRootPath = teamMoveRestrictRoot([item])
  if (isTeamSpaceEntry(item) && !restrictRootPath) {
    showToast("无法确定该团队条目所在的空间，请从团队空间目录内重试", "warning")
    return
  }
  const defaultPath = restrictRootPath || moveDefaultDir()
  dirActionDialog.value = {
    mode: "move",
    items: [item],
    defaultPath,
    restrictRootPath,
    excludePaths: item.is_dir ? [item.path] : [],
    subtitle: restrictRootPath
      ? `将「${displayFileName(item.name)}」移到当前团队空间内的目录（团队资料不能移出空间）`
      : `将「${displayFileName(item.name)}」移动到所选目录`,
  }
}

const askBatchMove = () => {
  const byPath = new Map(sourceItems.value.map((entry) => [entry.path, entry]))
  const movable = Array.from(selectedPaths)
    .map((path) => byPath.get(path))
    .filter((item): item is FsItem => Boolean(item && canMoveItem(item)))
  if (!movable.length) {
    showToast("选中的项目不支持移动", "warning")
    return
  }
  // 全局搜索态下可能同时勾选多个不同团队空间或团队+个人混合条目：后端禁止跨空间移动，提前拦截提示
  const teamEntries = movable.filter((entry) => isTeamSpaceEntry(entry))
  const hasMixedEntries = teamEntries.length > 0 && teamEntries.length !== movable.length
  if (hasMixedEntries) {
    showToast("不能跨团队空间或与个人目录混合批量移动，请分批选择", "warning")
    return
  }
  if (teamEntries.length > 0) {
    const roots = new Set(teamEntries.map((entry) => teamMoveRestrictRoot([entry]) || ""))
    if (roots.size > 1 || roots.has("")) {
      showToast("选中的团队条目不属于同一个团队空间，请分批选择", "warning")
      return
    }
  }
  // 勾选是按目录来的：一个目录要么全是团队条目、要么全是个人条目，不会混。
  // 团队条目同样把目标收窄到当前空间（见 `teamMoveRestrictRoot`）。
  const restrictRootPath = teamMoveRestrictRoot(movable)
  const defaultPath = restrictRootPath || moveDefaultDir()
  dirActionDialog.value = {
    mode: "move",
    items: movable,
    defaultPath,
    restrictRootPath,
    excludePaths: movable.filter((entry) => entry.is_dir).map((entry) => entry.path),
    subtitle: restrictRootPath
      ? `将已选的 ${movable.length} 项移到当前团队空间内的目录（团队资料不能移出空间）`
      : `将已选的 ${movable.length} 项移动到所选目录`,
  }
}

/**
 * 把个人工作区的条目复制到团队空间。
 *
 * 只有一个可写空间时直接进目录选择（少一次点击）；多个时先让用户选空间。
 * 一个都没有就明确说清楚，而不是弹一个空列表。
 */
const askCopyToTeamSpace = (item: FsItem) => {
  const spaces = writableTeamSpaces.value
  if (!spaces.length) {
    showToast("你还没有可编辑的团队空间，无法接收文件", "warning")
    return
  }
  const only = spaces.length === 1 ? spaces[0] : undefined
  if (only) {
    openTeamCopyDirPicker(item, only)
    return
  }
  teamCopyPicker.value = { item }
}

/** 选好空间后打开目录选择器：只允许在该空间内选目录（跨空间复制不在本能力范围）。 */
const openTeamCopyDirPicker = (item: FsItem, space: TeamSpace) => {
  const root = teamRootFor(space)
  if (!root) {
    showToast("无法解析该团队空间的目录", "warning")
    return
  }
  teamCopyPicker.value = null
  dirActionDialog.value = {
    mode: "copy-to-team",
    items: [item],
    defaultPath: root,
    restrictRootPath: root,
    restrictHint: `正在复制到团队空间「${space.name}」，请选择有写入权限的目标目录（源文件会保留在个人目录中）。`,
    targetSpaceId: space.id,
    subtitle: `把「${displayFileName(item.name)}」复制到团队空间「${space.name}」`,
  }
}

const askCopyToWorkspace = (item: FsItem) => {
  dirActionDialog.value = {
    mode: "copy",
    items: [item],
    defaultPath: userWorkspaceRoot.value,
    subtitle: `将「${displayFileName(item.name)}」复制到我的目录`,
  }
}

const submitDirAction = async (payload: { parentPath: string; name: string }) => {
  if (!dirActionDialog.value || dirActionSubmitting.value) return
  const action = dirActionDialog.value
  dirActionSubmitting.value = true
  try {
    if (action.mode === "copy-to-team") {
      const target = action.items[0]
      if (!target) return
      const res = await copyToTeamSpace(addressOfItem(target), payload.parentPath)
      const created = res.data?.data
      const count = Number(created?.copied_files ?? 1)
      showToast(
        created?.is_dir
          ? `已复制 ${count} 个文件到团队空间`
          : `已复制「${created?.name || target.name}」到团队空间`,
        "success",
      )
      dirActionDialog.value = null
      void loadTeamSpaces()
      if (action.targetSpaceId) invalidateTeamSpaceTree(action.targetSpaceId)
      return
    }
    if (action.mode === "copy") {
      const target = action.items[0]
      if (!target) return
      const res = await copyFileToWorkspace(addressOfItem(target), payload.parentPath)
      const created = res.data?.data
      const relDir = formatRelativeWorkspacePath(payload.parentPath, userWorkspaceRoot.value, teamSpaces.value)
      showToast(`已复制到 ${relDir}${created?.name ? `：${created.name}` : ""}`, "success")
      dirActionDialog.value = null
      void refreshUsage(true)
      if (normalizeWorkspacePath(payload.parentPath) === normalizeWorkspacePath(currentPath.value)) {
        refreshCurrentView()
      }
      return
    }

    let movedOk = 0
    const failedMessages: string[] = []
    for (const item of action.items) {
      try {
        const res = await moveWorkspaceEntry(addressOfItem(item), payload.parentPath)
        const nextPath = res.data?.data?.path
        syncCanvasOnPathAffected(item.path, nextPath, item.name)
        selectedPaths.delete(item.path)
        movedOk += 1
      } catch (err: any) {
        failedMessages.push(err?.response?.data?.detail || `${displayFileName(item.name)} 移动失败`)
      }
    }
    const relDir = formatRelativeWorkspacePath(payload.parentPath, userWorkspaceRoot.value, teamSpaces.value)
    if (movedOk > 0 && failedMessages.length === 0) {
      showToast(`已将 ${movedOk} 项移动到 ${relDir}`, "success")
    } else if (movedOk > 0) {
      showToast(`已移动 ${movedOk} 项，${failedMessages.length} 项失败：${failedMessages[0]}`, "warning")
    } else {
      showToast(failedMessages[0] || "移动失败，请稍后重试", "error")
    }
    dirActionDialog.value = null
    refreshCurrentView(true)
    if (movedOk > 0 && activeSpaceId.value) invalidateTeamSpaceTree(activeSpaceId.value)
  } catch (err: any) {
    showToast(err?.response?.data?.detail || "操作失败，请稍后重试", "error")
  } finally {
    dirActionSubmitting.value = false
  }
}

const handleCopyPath = async (item: FsItem) => {
  try {
    await copyTextToClipboard(item.path)
    showToast("已复制路径", "success")
  } catch {
    showToast("复制失败，请手动选择", "error")
  }
}

/* ---------------- 新建 / 重命名 ---------------- */
const dialog = ref<null | "dir" | "file" | "rename">(null)
const dialogDraft = ref("")
const dialogSubmitting = ref(false)
const renameTarget = ref<FsItem | null>(null)

const dialogTitle = computed(() =>
  dialog.value === "dir" ? "新建文件夹" : dialog.value === "file" ? "新建文件" : "重命名",
)
const dialogMessage = computed(() => {
  if (dialog.value === "rename") return `修改「${renameTarget.value?.name ?? ""}」的名称`
  return `在「${currentLabel.value}」下创建`
})
const dialogPlaceholder = computed(() =>
  dialog.value === "file" ? "例如 report.md" : dialog.value === "dir" ? "文件夹名称" : "新名称",
)

const openCreate = (kind: "dir" | "file") => {
  createOpen.value = false
  dialog.value = kind
  dialogDraft.value = ""
}

const openRename = (item: FsItem) => {
  renameTarget.value = item
  dialog.value = "rename"
  dialogDraft.value = item.name
}

/** 无条件收掉弹窗（成功路径用；`dialogSubmitting` 会被 finally 复位）。 */
const forceCloseDialog = () => {
  dialog.value = null
  dialogSubmitting.value = false
  renameTarget.value = null
}

const closeDialog = () => {
  // 提交中不允许关闭（review P3#13）：关掉后 `dialog.value` 变 null，成功分支里的
  // toast 文案与 `syncCanvasOnPathAffected` 会读到错的上下文，产生「明明建好了却提示
  // 操作失败」这类错觉。用户点「取消」也走这里，提交期间统一被拦。
  if (dialogSubmitting.value) return
  forceCloseDialog()
}

const submitDialog = async (value: string) => {
  const name = (value || "").trim()
  if (!name) {
    showToast("请输入名称", "warning")
    return
  }
  if (dialog.value === "rename" && renameTarget.value && name === renameTarget.value.name) {
    closeDialog()
    return
  }
  dialogSubmitting.value = true
  const createdKind = dialog.value
  try {
    if (dialog.value === "dir" || dialog.value === "file") {
      // 父目录用当前目录的 ref（`parent_ref`）；ref 为 null 才回退 `parent_path`。
      await createWorkspaceEntry({
        parent: currentAddress.value,
        name,
        kind: dialog.value === "dir" ? "dir" : "file",
      })
      if (name.startsWith(".") && !showHidden.value) {
        skipNextShowHiddenRefresh = true
        showHidden.value = true
        showToast(createdKind === "dir" ? "隐藏文件夹已创建，已自动开启显示隐藏文件" : "隐藏文件已创建，已自动开启显示隐藏文件", "success")
      } else {
        showToast(createdKind === "dir" ? "文件夹已创建" : "文件已创建", "success")
      }
    } else if (dialog.value === "rename" && renameTarget.value) {
      const oldPath = renameTarget.value.path
      const res = await renameWorkspaceEntry(addressOfItem(renameTarget.value), name)
      const nextPath = res.data?.data?.path
      syncCanvasOnPathAffected(oldPath, nextPath, name)
      if (name.startsWith(".") && !showHidden.value) {
        skipNextShowHiddenRefresh = true
        showHidden.value = true
        showToast("已重命名，已自动开启显示隐藏文件", "success")
      } else {
        showToast("已重命名", "success")
      }
    }
    const autoOpenedHidden = name.startsWith(".") && skipNextShowHiddenRefresh
    forceCloseDialog()
    if (autoOpenedHidden && searchMode.value === "all") {
      // 全目录搜索态下自动开启了 showHidden：同步刷新底列表，避免清空搜索后看到旧列表
      void load(currentAddress.value, {
        preserveSearch: true,
        syncUrl: false,
        preferPublicRoot: currentPrefer.value === "public_root",
      })
    }
    refreshCurrentView(true)
    if (activeSpaceId.value) invalidateTeamSpaceTree(activeSpaceId.value)
  } catch (error: any) {
    showToast(error?.response?.data?.detail || "操作失败，请稍后重试", "error")
  } finally {
    dialogSubmitting.value = false
  }
}

/* ---------------- 解压 ---------------- */
const extractDialog = ref<{ item: FsItem; parentPath: string; defaultName: string } | null>(null)
const extractSubmitting = ref(false)

const askExtract = (item: FsItem) => {
  if (!isExtractableArchive(item.name)) {
    showToast("暂不支持 rar / 7z，请先转成 zip", "warning")
    return
  }
  // 在可写的团队空间目录内解压时，默认落在当前团队目录；在本人工作区内落在当前目录；其余回落本人根
  const inWritableTeamDir =
    !inTrash.value &&
    Boolean(activeTeamSpace.value && activeTeamSpace.value.status !== 0 && writable.value && currentPath.value)
  const defaultTargetDir = inWritableTeamDir
    ? currentPath.value
    : !inTrash.value && isWithinDirectory(currentPath.value, userWorkspaceRoot.value)
      ? currentPath.value
      : userWorkspaceRoot.value
  extractDialog.value = {
    item,
    parentPath: defaultTargetDir,
    defaultName: displayFileName(item.name).replace(/\.(tar\.gz|tgz|tar|zip)$/i, ""),
  }
}

const submitExtract = async (payload: { parentPath: string; name: string }) => {
  if (!extractDialog.value || extractSubmitting.value) return
  extractSubmitting.value = true
  try {
    // 压缩包走 `archive_ref`；目标目录由目录选择器给 path，能补出 ref 就发 `target_ref`。
    const res = await extractWorkspaceArchive({
      archive: addressOfItem(extractDialog.value.item),
      targetDir: payload.parentPath,
      subdir: payload.name,
    })
    const data = res.data?.data
    const count = Number(data?.file_count ?? 0)
    showToast(`已解压 ${count} 个文件`, "success")
    extractDialog.value = null
    void refreshUsage(true)
    const extractedSpace = teamSpaces.value.find((space) => {
      const root = teamRootFor(space)
      return root && isWithinDirectory(payload.parentPath, root)
    })
    if (extractedSpace) invalidateTeamSpaceTree(extractedSpace.id)
    if (normalizeWorkspacePath(payload.parentPath) === normalizeWorkspacePath(currentPath.value)) {
      refreshCurrentView()
    } else {
      // 解压到别处：先按 path 加载，成功后 current_ref 会把地址栏改写回 ?ref=。
      void load(payload.parentPath)
    }
  } catch (error: any) {
    showToast(error?.response?.data?.detail || "解压失败，请稍后重试", "error")
  } finally {
    extractSubmitting.value = false
  }
}

/* ---------------- 删除 / 回收站 ---------------- */
const confirmAction = ref<{
  title: string
  message: string
  confirmText: string
  type?: "danger" | "primary" | "warning"
  run: () => Promise<void>
} | null>(null)
const confirmSubmitting = ref(false)

/** 有限并发批量执行辅助，避免选中大量文件时串行阻塞。 */
const runConcurrentBatch = async <T>(
  list: T[],
  worker: (item: T) => Promise<void>,
  concurrency = 4,
) => {
  let cursor = 0
  const runners = Array.from({ length: Math.min(concurrency, list.length) }, async () => {
    while (cursor < list.length) {
      const idx = cursor
      cursor += 1
      await Promise.resolve(worker(list[idx]!))
    }
  })
  await Promise.all(runners)
}

/**
 * 删除确认。
 *
 * 管理员删公共目录（docs / skills / branding 等）时，后端 `/fs/delete-entry`
 * 直接 rmtree/remove，**不会**进本人回收站（公共目录不属于任何人的回收站）。
 * 所以确认框必须说「永久删除」，否则管理员会以为还能还原回来。
 * 判定复用 `isPublicWorkspaceItem`，与聊天抽屉同口径。
 *
 * 团队条目还要多说一句：删掉的文件进的是**空间自己的**回收站（Task 15 的
 * `_trash_dir_for` 已按团队路径改道），不是删它的人的个人回收站——所以只有空间所有者
 * 或管理员能还原，普通成员在本人回收站里找不到它。
 *
 * 「是不是团队条目」只认后端下发的 `team_space_id`（规格 §8：前端不靠派生值反推）。
 * 个人目录与公共目录的文案一个字都不改。
 */
const askDelete = (item: FsItem) => {
  const permanent = scope.value === "admin_all" && isPublicWorkspaceItem(item, userWorkspaceRoot.value)
  const isTeamItem = Boolean(item.team_space_id)
  confirmAction.value = permanent
    ? {
        title: "永久删除",
        message: `「${displayFileName(item.name)}」属于公共目录，删除后无法恢复，也不会进入回收站。`,
        confirmText: "永久删除",
        type: "danger",
        run: async () => {
          await deleteWorkspaceEntry(addressOfItem(item))
          syncCanvasOnPathAffected(item.path)
          showToast("已永久删除", "success")
          refreshCurrentView(true)
        },
      }
    : {
        title: "移到回收站",
        message: isTeamItem
          ? `「${displayFileName(item.name)}」会被移到团队回收站，只有空间所有者或管理员能还原。`
          : `「${displayFileName(item.name)}」会被移到回收站，可以再还原回来。`,
        confirmText: "移到回收站",
        type: "danger",
        run: async () => {
          await deleteWorkspaceEntry(addressOfItem(item))
          syncCanvasOnPathAffected(item.path)
          showToast("已移到回收站", "success")
          refreshCurrentView(true)
          if (activeSpaceId.value) invalidateTeamSpaceTree(activeSpaceId.value)
        },
      }
}

const askPurge = (item: FsItem) => {
  const cleanName = inTrash.value ? parseTrashedFileName(item.name).displayName : displayFileName(item.name)
  confirmAction.value = {
    title: "彻底删除",
    message: `「${cleanName}」将无法恢复，确定删除吗？`,
    confirmText: "彻底删除",
    type: "danger",
    run: async () => {
      await purgeWorkspaceEntry(addressOfItem(item))
      syncCanvasOnPathAffected(item.path)
      showToast("已彻底删除", "success")
      refreshCurrentView(true)
    },
  }
}

const askEmptyTrash = (targetItem?: FsItem | Event) => {
  // 必须判断 path 是字符串：旧版 Chromium/WebView 的 Event 带非标准 `path: EventTarget[]`，
  // 只看 `"path" in targetItem` 会把点击事件误当成 FsItem（明文清错回收站）。
  const explicitItem =
    targetItem && typeof targetItem === "object" && typeof (targetItem as FsItem).path === "string"
      ? (targetItem as FsItem)
      : null
  confirmAction.value = {
    title: "清空回收站",
    message: "回收站里的文件将全部永久删除，无法恢复。",
    confirmText: "清空",
    type: "danger",
    run: async () => {
      // 优先使用被右键/行菜单点击的 `.trash` 条目自身地址，避免从 currentPath/currentRef 反推误清个人回收站
      const trashAddress = explicitItem ? addressOfItem(explicitItem) : activeTrashRootAddress.value
      const trashRoot = explicitItem ? explicitItem.path : (trashAddress.path || activeTrashRoot.value)
      // ref 优先（`mine/.trash` / `user/<key>/.trash` / `team/<space_id>/.trash`）：
      // 管理员浏览他人或团队回收站时清掉的必须是对方的回收站。
      await emptyWorkspaceTrash(trashAddress)
      if (trashRoot) {
        syncCanvasOnPathAffected(trashRoot)
      }
      showToast("回收站已清空", "success")
      void refreshUsage(true)
      // 在回收站视图里清空时回到回收站根（子目录可能已不存在，刷新会 404）；
      // 在「我的目录」右键回收站图标清空时不能把用户强行切到回收站视图。
      if (trashRootOfCurrentPath.value) {
        void load(trashAddress)
      } else {
        refreshCurrentView()
      }
    },
  }
}

const askBatchDelete = () => {
  const byPath = new Map(sourceItems.value.map((entry) => [entry.path, entry]))
  const selectedItems = Array.from(selectedPaths)
    .map((path) => byPath.get(path))
    .filter((item): item is FsItem => !!item)
  const { deletable, skipped } = planBatchDelete(selectedItems, canManageItem)
  if (!deletable.length) {
    showToast("选中的项目都不能删除", "warning")
    return
  }
  // 管理员勾中的公共目录条目会被后端直接永久删除（不进任何人的回收站），
  // 文案必须分开说清楚，否则「可以再还原回来」是假的。
  const permanentCount = deletable.filter(
    (item) => scope.value === "admin_all" && isPublicWorkspaceItem(item, userWorkspaceRoot.value),
  ).length
  // 团队条目只认 `team_space_id`（规格 §8）；`my_permission` 在祖先目录上是 null，
  // 拿它判归属会把「可进入但无内容权限」的团队目录算成个人条目，文案就说错了地方。
  const teamCount = deletable.filter(
    (item) =>
      Boolean(item.team_space_id) &&
      !(scope.value === "admin_all" && isPublicWorkspaceItem(item, userWorkspaceRoot.value)),
  ).length
  const trashedCount = deletable.length - permanentCount
  const personalTrashedCount = Math.max(0, trashedCount - teamCount)
  const lines: string[] = []
  if (personalTrashedCount > 0) {
    lines.push(`${personalTrashedCount} 项将被移到我的回收站，可以再还原回来。`)
  }
  if (teamCount > 0) {
    lines.push(`${teamCount} 项将被移到团队回收站，只有空间所有者或管理员能还原。`)
  }
  if (permanentCount > 0) lines.push(`${permanentCount} 项属于公共目录，将被永久删除且不会进入回收站。`)
  if (skipped.length > 0) lines.push(`另有 ${skipped.length} 项受保护或只读，将自动跳过。`)
  confirmAction.value = {
    title: "批量删除",
    message: lines.join("\n"),
    confirmText: permanentCount > 0 ? "永久删除" : "移到回收站",
    type: "danger",
    run: async () => {
      let trashedOk = 0
      let permanentOk = 0
      const failedPaths: string[] = []
      await runConcurrentBatch(deletable, async (item) => {
        const isPermanent = scope.value === "admin_all" && isPublicWorkspaceItem(item, userWorkspaceRoot.value)
        try {
          await deleteWorkspaceEntry(addressOfItem(item))
          syncCanvasOnPathAffected(item.path)
          selectedPaths.delete(item.path)
          if (isPermanent) permanentOk += 1
          else trashedOk += 1
        } catch {
          failedPaths.push(item.path)
        }
      })
      const failedCount = failedPaths.length
      const summary: string[] = []
      if (trashedOk > 0) summary.push(`${trashedOk} 项已移到回收站`)
      if (permanentOk > 0) summary.push(`${permanentOk} 项已永久删除`)
      if (failedCount > 0) summary.push(`${failedCount} 项删除失败`)
      if (summary.length) {
        showToast(summary.join("，"), failedCount > 0 ? "warning" : "success")
      }
      void refreshUsage(true)
      const outcome = await refreshCurrentViewAsync()
      if (trashedOk > 0 && activeSpaceId.value) invalidateTeamSpaceTree(activeSpaceId.value)
      // 失败的条目仍在原处：仅当刷新未过期（用户未切走目录）且仍在当前列表内时补回勾选
      if (outcome !== "stale") {
        const currentSet = new Set(selectablePaths.value)
        failedPaths.forEach((path) => {
          if (currentSet.has(path)) selectedPaths.add(path)
        })
      }
    },
  }
}

const runConfirmAction = async () => {
  if (!confirmAction.value) return
  const action = confirmAction.value
  confirmSubmitting.value = true
  try {
    await action.run()
    confirmAction.value = null
  } catch (error: any) {
    showToast(error?.response?.data?.detail || "操作失败，请稍后重试", "error")
  } finally {
    confirmSubmitting.value = false
  }
}

const handleRestore = async (item: FsItem) => {
  try {
    // 还原走 body `ref`（`mine/.trash/<条目>`），后端据此定位条目与删除前原目录。
    const res = await restoreWorkspaceEntry(addressOfItem(item))
    const restored = res.data?.data
    if (restored?.path) {
      const targetDirLabel = formatRelativeWorkspacePath(parentDirectoryOf(restored.path), userWorkspaceRoot.value, teamSpaces.value)
      const renamedHint =
        restored.original_name && restored.name && restored.name !== restored.original_name
          ? `（重命名为 ${restored.name}）`
          : ""
      showToast(`已还原至 ${targetDirLabel}${renamedHint}`, "success")
    } else {
      showToast("已还原", "success")
    }
    refreshCurrentView(true)
    if (activeSpaceId.value) invalidateTeamSpaceTree(activeSpaceId.value)
  } catch (error: any) {
    showToast(error?.response?.data?.detail || "还原失败，请稍后重试", "error")
  }
}

const askBatchRestore = () => {
  const paths = Array.from(selectedTrashPaths)
  if (!paths.length) return
  confirmAction.value = {
    title: "批量还原",
    message: `将把选中的 ${paths.length} 项从回收站还原（优先恢复至删除前原目录，否则恢复至我的目录）。`,
    confirmText: "还原",
    type: "primary",
    run: async () => {
      let okCount = 0
      const failed: string[] = []
      await runConcurrentBatch(paths, async (path) => {
        try {
          await restoreWorkspaceEntry(addressOfSelectedPath(path))
          selectedTrashPaths.delete(path)
          okCount += 1
        } catch {
          failed.push(path)
        }
      })
      const msg = failed.length
        ? `已还原 ${okCount} 项，${failed.length} 项失败`
        : `已还原 ${okCount} 项`
      showToast(msg, failed.length ? "warning" : "success")
      void refreshUsage(true)
      const outcome = await refreshCurrentViewAsync()
      if (okCount > 0 && activeSpaceId.value) invalidateTeamSpaceTree(activeSpaceId.value)
      if (outcome !== "stale") {
        const currentSet = new Set(selectableTrashPaths.value)
        failed.forEach((p) => {
          if (currentSet.has(p)) selectedTrashPaths.add(p)
        })
      }
    },
  }
}

const askBatchPurge = () => {
  const paths = Array.from(selectedTrashPaths)
  if (!paths.length) return
  confirmAction.value = {
    title: "批量彻底删除",
    message: `选中的 ${paths.length} 项将被永久删除且无法恢复，确定继续吗？`,
    confirmText: "彻底删除",
    type: "danger",
    run: async () => {
      let okCount = 0
      const failed: string[] = []
      await runConcurrentBatch(paths, async (path) => {
        try {
          await purgeWorkspaceEntry(addressOfSelectedPath(path))
          syncCanvasOnPathAffected(path)
          selectedTrashPaths.delete(path)
          okCount += 1
        } catch {
          failed.push(path)
        }
      })
      const msg = failed.length
        ? `已彻底删除 ${okCount} 项，${failed.length} 项失败`
        : `已彻底删除 ${okCount} 项`
      showToast(msg, failed.length ? "warning" : "success")
      void refreshUsage(true)
      const outcome = await refreshCurrentViewAsync()
      if (outcome !== "stale") {
        const currentSet = new Set(selectableTrashPaths.value)
        failed.forEach((p) => {
          if (currentSet.has(p)) selectedTrashPaths.add(p)
        })
      }
    },
  }
}

/* ---------------- 键盘快捷键与 URL 同步 ---------------- */
const isTypingTarget = (target: EventTarget | null): boolean => {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable
}

/**
 * 有没有覆盖层压着文件列表。
 *
 * 覆盖层开着时全局快捷键必须整体让位：团队空间那几个浮层（授权抽屉、属性详情、
 * 历史版本、复制目标选择、新建/改名空间的输入框）不写在这里时，`Delete` / `F2` /
 * `Ctrl+A` 会直接作用到被盖住的底层勾选列表上——用户在抽屉里按 Delete 想删一行授权，
 * 结果删掉的是文件。
 *
 * 注意 `InputModal` 只拦截 `Escape` / `Enter`（capture + stopPropagation），
 * 焦点落在弹层的按钮或空白处时其余按键照样会冒泡到这里，所以它也必须算覆盖层。
 */
const hasBlockingOverlay = computed(() => Boolean(
  dialog.value
  || confirmAction.value
  || dirActionDialog.value
  || extractDialog.value
  || shareTarget.value
  || canvasVisible.value
  || grantDrawerOpen.value
  || versionDrawerOpen.value
  || infoSpaceTarget.value
  || teamCopyPicker.value
  || createSpaceDialog.value
  || renameSpaceTarget.value,
))

const onGlobalKeydown = (event: KeyboardEvent) => {
  if (event.key === "Escape") {
    // 全局确认框打开时由 ConfirmHost 独占 Escape，绝不穿透关掉下层抽屉或页面浮层
    if (confirmState.open) return
    if (
      mobileAddSheetOpen.value
      || mobileFilterSheetOpen.value
      || mobileTreeSheetOpen.value
      || mobileMySheetOpen.value
      || mobileTeamSheetOpen.value
    ) {
      mobileAddSheetOpen.value = false
      mobileFilterSheetOpen.value = false
      mobileTreeSheetOpen.value = false
      mobileMySheetOpen.value = false
      mobileTeamSheetOpen.value = false
      return
    }
    if (contextMenu.value) {
      closeContextMenu()
      return
    }
    // 这两个浮层自己没监听 Escape（授权抽屉有），不在这里关掉就只能靠点关闭按钮
    if (versionDrawerOpen.value) {
      closeVersionDrawer()
      return
    }
    if (infoSpaceTarget.value) {
      closeSpaceInfo()
      return
    }
    // 确认框 / 输入框在最上层，它们自己处理 Escape（capture + stopPropagation）。
    // 万一事件仍冒泡到这里，直接返回——否则一次 Escape 会「关掉确认框 + 又关掉下层
    // 抽屉」，用户点「取消」反而丢失整个操作上下文（review P2#13）。
    // 必须排在上面两个分支**之后**：历史版本抽屉与空间属性面板自己没监听 Escape，
    // 被这条早退挡住就再也关不掉（review P0 复核）。
    if (hasBlockingOverlay.value) return
    if (!hasBlockingOverlay.value) {
      clearSelection()
      clearTrashSelection()
    }
    return
  }
  if (isTypingTarget(event.target)) return
  if (hasBlockingOverlay.value) {
    return
  }

  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "a") {
    event.preventDefault()
    if (inTrash.value) toggleSelectAllTrash()
    else toggleSelectAll()
    return
  }

  if (event.key === "F2" && !inTrash.value && selectedPaths.size === 1) {
    const onlyPath = Array.from(selectedPaths)[0]
    const item = sourceItems.value.find((entry) => entry.path === onlyPath)
    if (item && canManageItem(item)) {
      event.preventDefault()
      openRename(item)
    }
    return
  }

  if (event.key === "Delete" || (event.metaKey && event.key === "Backspace")) {
    if (inTrash.value && selectedTrashPaths.size > 0) {
      event.preventDefault()
      askBatchPurge()
    } else if (!inTrash.value && selectedPaths.size > 0) {
      event.preventDefault()
      askBatchDelete()
    }
  }
}

/** 本页路由名：离页判定用（见下方 watcher 里的 P3#12 说明）。 */
const WORKSPACE_ROUTE_NAME = "WorkspaceManage"

/**
 * 一次性文件深链参数 open_file：消费后立刻从地址栏移除，避免刷新时重复打开。
 */
function clearInitialOpenFileQuery(): Promise<void> {
  if (route.name !== WORKSPACE_ROUTE_NAME) return Promise.resolve()
  if (!("open_file" in route.query)) return Promise.resolve()
  const { open_file: _openFile, ...nextQuery } = route.query
  syncingUrlAddressCount += 1
  return Promise.resolve(router.replace({ query: nextQuery }))
    .then(
      () => undefined,
      () => undefined,
    )
    .finally(() => {
      syncingUrlAddressCount = Math.max(0, syncingUrlAddressCount - 1)
    })
}

function consumeInitialOpenFile(openFileRef: string) {
  if (route.name !== WORKSPACE_ROUTE_NAME) return
  const queryOpenFile = typeof route.query.open_file === "string" ? route.query.open_file.trim() : ""
  if (queryOpenFile && queryOpenFile !== openFileRef) return
  // 同目录深链无需重新 load，也必须算作最新一次消费，令仍在途的旧深链任务失效。
  openFileConsumerSeq += 1
  void clearInitialOpenFileQuery()
  const target = findWorkbenchTeamFile(items.value, openFileRef)
  if (!target) {
    showToast("未找到要打开的文件，请从目录中重新选择", "warning")
    return
  }
  handlePreview(target)
}

function attachInitialOpenFileConsumer(task: Promise<LoadOutcome>, openFileTarget: string) {
  if (!openFileTarget) return
  const consumerSeq = ++openFileConsumerSeq
  void task.then((outcome) => {
    if (outcome === "stale") {
      // 这次深链加载已被更新的导航取代：一次性参数要么随新加载消费，要么清掉，
      // 不能留在地址栏里等下一次刷新去误开同名文件。
      if (consumerSeq === openFileConsumerSeq) void clearInitialOpenFileQuery()
      return
    }
    if (outcome !== "ok") {
      if (consumerSeq === openFileConsumerSeq) void clearInitialOpenFileQuery()
      return
    }
    if (consumerSeq !== openFileConsumerSeq) return
    consumeInitialOpenFile(openFileTarget)
  })
}

/**
 * 地址栏 → 视图。
 *
 * 只认 `?ref=`；`?path=` 只为老书签/老链接保留（读到后照旧加载，成功后由
 * `loadInner` 把地址栏改写成 `?ref=`）。两个参数同时存在时 ref 优先——与后端同口径。
 */
watch(
  () => [route.query.ref, route.query.path, route.query.open_file],
  ([nextRef, nextPath, nextOpenFile]) => {
    if (isSyncingUrlAddress()) return
    // 离页（跳到别的路由）时 `route.query` 会整体变空，这不是「用户要在本页回到根目录」，
    // 而是一次多余的 `loadEntryRoot("mine")`——它会在离开动画期间再打一轮列表请求
    // （review P3#12）。用当前路由名判定，非本页就直接忽略。
    if (route.name !== WORKSPACE_ROUTE_NAME) return
    const openFileTarget = typeof nextOpenFile === "string" ? nextOpenFile.trim() : ""
    const refTarget = typeof nextRef === "string" ? nextRef.trim() : ""
    if (refTarget) {
      // ref 里也可能是绝对路径（ref 表达不出来时写进去的那一种），交给 load 自己分辨。
      if (refTarget !== currentAddressToken.value) {
        const loadingTask = load(refTarget, { syncUrl: false })
        attachInitialOpenFileConsumer(loadingTask, openFileTarget)
      } else if (openFileTarget) {
        consumeInitialOpenFile(openFileTarget)
      }
      return
    }
    const target = typeof nextPath === "string" ? nextPath.trim() : ""
    if (target === VIRTUAL_ROOT_URL_TOKEN) {
      // 只认「已经是公共资源根视图」这一种情况；公共根的子目录（isPublicDir=true 但
      // isVirtualRoot=false）在浏览器后退到这里时必须真的回退，否则地址栏和列表对不上。
      if (!(isVirtualRoot.value && isPublicDir.value)) {
        const loadingTask = loadEntryRoot("pub", { syncUrl: false })
        attachInitialOpenFileConsumer(loadingTask, openFileTarget)
      } else if (openFileTarget) {
        consumeInitialOpenFile(openFileTarget)
      }
      return
    }
    const normTarget = normalizeWorkspacePath(target)
    const normCurrent = normalizeWorkspacePath(currentPath.value)
    if (!target) {
      if (isVirtualRoot.value || (userWorkspaceRoot.value && normCurrent !== normalizeWorkspacePath(userWorkspaceRoot.value))) {
        const loadingTask = loadEntryRoot("mine", { syncUrl: false })
        attachInitialOpenFileConsumer(loadingTask, openFileTarget)
      } else if (openFileTarget) {
        consumeInitialOpenFile(openFileTarget)
      }
      return
    }
    if (normTarget && normTarget !== normCurrent) {
      // 后退到一个老 `?path=` 记录：按 path 加载，成功后地址栏改写成 `?ref=`（replace，
      // 不额外压一条历史记录，否则前进/后退会在同一条路径上反复打转）。
      const loadingTask = load(target, { urlMode: "replace" })
      attachInitialOpenFileConsumer(loadingTask, openFileTarget)
    } else if (openFileTarget) {
      consumeInitialOpenFile(openFileTarget)
    }
  },
)

onMounted(() => {
  restoreRailCollapsed()
  document.addEventListener("click", onDocumentClick)
  document.addEventListener("keydown", onGlobalKeydown)
  window.addEventListener("workspace-row-actions-open", onRowActionsOpen)
  window.addEventListener("scroll", closeContextMenu, true)
  window.addEventListener("resize", closeContextMenu)
  try {
    supportsFolderUpload.value = "webkitdirectory" in document.createElement("input")
  } catch {
    supportsFolderUpload.value = false
  }
  const initialRef = typeof route.query.ref === "string" ? route.query.ref.trim() : ""
  const initialPath = typeof route.query.path === "string" ? route.query.path.trim() : ""
  const initialOpenFile = typeof route.query.open_file === "string" ? route.query.open_file.trim() : ""
  if (initialRef) {
    // 地址栏已经是 ref：直接按 ref 加载（replace，避免在历史里多压一条同样的记录）。
    // 首屏就失败（分享出去的目录已被删）时同样回「我的目录」，不至于停在空列表上。
    const initialLoad = load(initialRef, { urlMode: "replace", fallbackToHomeOnError: true })
    attachInitialOpenFileConsumer(initialLoad, initialOpenFile)
  } else if (initialPath === VIRTUAL_ROOT_URL_TOKEN) {
    // 老书签 `?path=__public__`：加载公共资源，成功后地址栏改写成 `?ref=pub`。
    const initialLoad = loadEntryRoot("pub", { urlMode: "replace" })
    attachInitialOpenFileConsumer(initialLoad, initialOpenFile)
  } else if (initialPath) {
    // 老书签 `?path=/app/data/...`：仍按原逻辑加载，成功后写回 `?ref=`（不 404）。
    const initialLoad = load(initialPath, { urlMode: "replace", fallbackToHomeOnError: true })
    attachInitialOpenFileConsumer(initialLoad, initialOpenFile)
  } else {
    // 首屏直接落「我的目录」（`ref=mine`；老部署回退 `prefer=user_root`），
    // 公共目录走侧栏「公共资源」入口。
    const initialLoad = loadEntryRoot("mine", { urlMode: "replace" })
    attachInitialOpenFileConsumer(initialLoad, initialOpenFile)
  }
  void loadRecent()
  void refreshUsage()
  // 「已分享」索引：失败也不影响浏览（见 loadShareIndex 的 catch）
  void loadShareIndex()
  // 团队空间 / 公共资源左栏都不阻塞首屏：失败也只是少一组，不影响本人目录的浏览。
  void loadTeamSpaces()
  void loadPublicEntries()
})

onBeforeUnmount(() => {
  loadSeq += 1
  document.removeEventListener("click", onDocumentClick)
  document.removeEventListener("keydown", onGlobalKeydown)
  window.removeEventListener("workspace-row-actions-open", onRowActionsOpen)
  window.removeEventListener("scroll", closeContextMenu, true)
  window.removeEventListener("resize", closeContextMenu)
  if (searchTimer) clearTimeout(searchTimer)
  // 队列由本页自建（见 `createWorkspaceUploadQueue`），卸载时必须销毁，否则进度定时器
  // 与在途请求会泄漏——之前这一步是 `useWorkspaceUploadQueue` 的 onBeforeUnmount 做的。
  uploadQueue.destroy()
})
</script>
