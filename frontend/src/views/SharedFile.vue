<template>
  <div class="min-h-screen bg-[#f6f7fb] text-gray-900">
    <!-- 加载 -->
    <div v-if="phase === 'loading'" class="mx-auto flex min-h-screen max-w-[520px] flex-col justify-center gap-3 px-4">
      <div class="flex items-center gap-2">
        <div class="h-4 w-4 animate-pulse rounded-[5px] bg-gray-200"></div>
        <div class="h-3 w-24 animate-pulse rounded bg-gray-200"></div>
      </div>
      <div class="h-24 animate-pulse rounded-2xl bg-white"></div>
      <div class="h-10 animate-pulse rounded-xl bg-white"></div>
      <p class="mt-1 text-center text-[11.5px] text-gray-400">正在加载分享内容…</p>
    </div>

    <!-- 失效 / 出错 -->
    <div v-else-if="phase === 'error'" class="grid min-h-screen place-items-center px-4">
      <ShareGoneCard
        :message="errorMessage"
        :reasons="goneReasons"
        :owner-display="meta?.owner_display || ''"
        :hide-brand="hideBrand"
        @reload="reloadPage"
      />
    </div>

    <!-- 需要密码 -->
    <div v-else-if="phase === 'locked'" class="grid min-h-screen place-items-center px-4">
      <ShareLockCard
        :title="meta?.file_name || (isDirectoryShare ? '对方给你分享了一个目录' : '对方给你分享了一个文件')"
        :owner-display="meta?.owner_display || ''"
        :hide-brand="hideBrand"
        :expiry-label="showExpiryChip ? expiryLeftLabel : ''"
        :submit-label="isDirectoryShare ? '打开目录' : '打开文件'"
        :error="unlockError"
        :busy="unlocking"
        @submit="onUnlock"
      />
    </div>

    <!-- 目录分享（整站式）：有 index.html 优先渲染入口，否则列文件清单 -->
    <div v-else-if="isDirectoryShare" class="flex min-h-screen flex-col bg-[#f6f7fb]">
      <header v-if="!headerFolded" class="shrink-0 border-b border-gray-200 bg-white">
        <div class="mx-auto flex max-w-[1120px] flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
          <div v-if="!hideBrand" class="flex shrink-0 items-center gap-1.5 pr-1">
            <img
              v-if="branding.icon_url"
              :src="branding.icon_url"
              alt=""
              class="h-[18px] w-[18px] shrink-0 rounded-[5px]"
            />
            <span class="hidden text-[12px] font-bold text-gray-600 sm:inline">{{ brandName }}</span>
            <span class="hidden text-gray-300 sm:inline">|</span>
          </div>
          <div class="min-w-0 flex-1">
            <p class="text-[10.5px] font-bold tracking-wide text-gray-400">目录分享</p>
            <h1 class="truncate text-[14px] font-extrabold text-gray-900">{{ meta?.file_name }}</h1>
            <p class="mt-0.5 text-[11px] text-gray-500">
              <template v-if="meta?.owner_display">由 {{ meta.owner_display }} 分享</template>
              <template v-if="showExpiryChip">
                <span v-if="meta?.owner_display"> · </span>
                <span v-if="meta?.expires_at">⏳ {{ expiryLeftLabel }}</span>
                <span v-else>永久有效</span>
              </template>
            </p>
          </div>
          <div class="flex shrink-0 items-center gap-2">
            <button type="button" class="share-tool shrink-0" @click="copyLink">
              {{ copied === 'link' ? '已复制' : '复制链接' }}
            </button>
            <button type="button" class="share-tool shrink-0" @click="toggleHeaderFold">
              收起顶栏
            </button>
          </div>
        </div>
      </header>
      <button
        v-if="headerFolded && !isWorkbenchEmbed"
        type="button"
        class="fixed left-3 top-3 z-30 rounded-[10px] border border-slate-200 bg-white/95 px-3 py-1.5 text-[11px] font-semibold text-gray-600 shadow-lg backdrop-blur hover:text-primary"
        @click="toggleHeaderFold"
      >
        展开顶栏
      </button>

      <main
        class="flex w-full flex-1 flex-col"
        :class="isWorkbenchEmbed && dirMode === 'site' ? 'p-0' : 'mx-auto max-w-[1120px] px-3 py-4 sm:px-4'"
      >
        <div
          v-if="isWorkbenchEmbed && dirMode === 'site' && (dirOpenedFromList || Boolean(dirPath))"
          data-testid="embed-directory-back-bar"
          class="flex shrink-0 items-center justify-between gap-2 border-b border-gray-200 bg-white px-3 py-1.5"
        >
          <div class="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              class="share-tool shrink-0"
              @click="showDirectoryListing()"
            >
              ← 返回文件清单
            </button>
            <button
              v-if="dirPath"
              type="button"
              class="share-tool shrink-0"
              @click="goDirectory('')"
            >
              根目录
            </button>
          </div>
          <span class="min-w-0 truncate text-[11px] font-medium text-gray-500" :title="dirSitePath">
            {{ dirSitePath }}
          </span>
        </div>
        <div v-else-if="!(isWorkbenchEmbed && dirMode === 'site')" class="mb-3 flex flex-wrap items-center gap-2">
          <nav class="flex min-w-0 flex-1 flex-wrap items-center gap-1 text-[12px] text-gray-500" aria-label="目录路径">
            <button type="button" class="rounded px-1.5 py-0.5 font-semibold hover:bg-gray-200/70" @click="goDirectory('')">根目录</button>
            <template v-for="crumb in directoryCrumbs" :key="crumb.path">
              <span class="text-gray-300">/</span>
              <button type="button" class="max-w-[220px] truncate rounded px-1.5 py-0.5 hover:bg-gray-200/70" :title="crumb.path" @click="goDirectory(crumb.path)">{{ crumb.name }}</button>
            </template>
          </nav>
          <button v-if="dirMode === 'site'" type="button" class="share-tool shrink-0" @click="showDirectoryListing()">查看文件清单</button>
          <button v-else-if="dirEntryPath" type="button" class="share-tool shrink-0" @click="openDirectorySite(dirEntryPath, true)">打开目录首页</button>
        </div>

        <div v-if="dirLoading" class="flex flex-1 items-center justify-center py-20 text-[12px] text-gray-400">正在加载目录…</div>
        <div v-else-if="dirError" class="flex flex-col items-center justify-center gap-3 rounded-2xl border border-gray-200 bg-white py-16">
          <p class="text-[12px] text-red-500">{{ dirError }}</p>
          <button type="button" class="share-tool" @click="loadDirectory(dirPath)">重试</button>
        </div>
        <template v-else>
          <div
            v-if="dirMode === 'site'"
            class="flex flex-1 overflow-hidden bg-white"
            :class="
              isWorkbenchEmbed
                ? (dirOpenedFromList || Boolean(dirPath))
                  ? 'min-h-[calc(100vh-41px)] border-0 rounded-none'
                  : 'min-h-screen border-0 rounded-none'
                : 'min-h-[60vh] rounded-xl border border-gray-200'
            "
          >
            <iframe
              :key="directorySiteUrl"
              :src="directorySiteUrl"
              class="w-full flex-1 border-0 bg-white"
              :class="
                isWorkbenchEmbed
                  ? (dirOpenedFromList || Boolean(dirPath))
                    ? 'min-h-[calc(100vh-41px)]'
                    : 'min-h-screen'
                  : 'min-h-[70vh]'
              "
              :title="meta?.file_name || '目录首页'"
              sandbox="allow-scripts allow-forms"
              referrerpolicy="no-referrer"
            ></iframe>
          </div>
          <div v-else class="overflow-hidden rounded-xl border border-gray-200 bg-white">
            <div v-if="dirEntries.length === 0" class="px-4 py-16 text-center text-[12px] text-gray-400">这个目录里还没有可展示的文件</div>
            <ul v-else class="divide-y divide-gray-100">
              <li v-for="entry in dirEntries" :key="entry.rel_path" class="flex items-center gap-2 px-3 py-2 sm:px-4">
                <template v-if="entry.is_dir">
                  <button type="button" class="flex min-w-0 flex-1 items-center gap-2 text-left hover:text-primary" @click="goDirectory(entry.rel_path)">
                    <span aria-hidden="true">📁</span>
                    <span class="truncate text-[12.5px] font-semibold">{{ entry.name }}</span>
                    <span v-if="entry.entry_path && !hideMeta" class="shrink-0 rounded border border-blue-100 bg-blue-50 px-1 text-[10px] text-blue-700">有首页</span>
                  </button>
                </template>
                <template v-else>
                  <span class="min-w-0 flex-1 truncate text-[12.5px]" :title="entry.name">{{ entry.name }}</span>
                  <span v-if="!hideMeta" class="shrink-0 text-[10.5px] text-gray-400">{{ formatDirectorySize(entry.size) }}</span>
                  <span v-if="!hideMeta" class="hidden shrink-0 rounded border border-gray-200 px-1 text-[10px] text-gray-500 sm:inline">{{ directoryKindLabel(entry.preview_kind) }}</span>
                  <button v-if="entry.preview_kind === 'html'" type="button" class="share-tool shrink-0" @click="openDirectorySite(entry.rel_path, true)">打开</button>
                  <a v-else-if="entry.preview_kind !== 'download' || allowDownload" :href="directoryEntryUrl(entry.rel_path)" target="_blank" rel="noopener noreferrer" class="share-tool shrink-0">打开</a>
                  <span v-else class="shrink-0 text-[10.5px] text-gray-400">未开放下载</span>
                  <a v-if="allowDownload" :href="directoryEntryDownloadUrl(entry.rel_path)" target="_blank" rel="noopener noreferrer" class="share-tool shrink-0" download>下载</a>
                </template>
              </li>
            </ul>
          </div>
          <p v-if="dirTruncated" class="mt-2 text-center text-[11px] text-amber-600">目录较大：共 {{ dirTotal }} 项，这里只列出前 {{ dirEntries.length }} 项。</p>
        </template>
      </main>
    </div>

    <!-- 可在线预览：可折叠顶部条（单行） + 折叠浮层 + 预览区 + 页脚 -->
    <div v-else-if="isInlinePreview" class="relative flex h-screen flex-col">
      <!-- 顶部单行条：品牌 / 文件名 / 元信息 / 下载 / 收起 / 更多；可折叠成浮层 -->
      <div
        class="shrink-0 bg-white transition-all duration-200"
        :class="
          headerFolded
            ? 'max-h-0 overflow-hidden border-b border-transparent opacity-0'
            : [
                'max-h-[52px] border-b border-gray-200 opacity-100',
                // 「更多 ⋮」下拉是顶栏内部的 absolute top-full，展开态若继续 overflow-hidden
                // 就会被 max-h-[52px] 裁掉，只剩上边缘一条（用户截图反馈）。菜单打开期间放行
                // 溢出并提层，其余时间仍裁切，避免折叠/展开的高度过渡把内容漏到预览区上。
                menuOpen ? 'relative z-40 overflow-visible' : 'overflow-hidden',
              ]
        "
      >
        <div class="flex h-[52px] items-center gap-2.5 px-3">
          <template v-if="!hideBrand">
            <img
              v-if="branding.icon_url"
              :src="branding.icon_url"
              alt=""
              class="h-[18px] w-[18px] shrink-0 rounded-[5px]"
            />
            <span
              v-else
              class="h-[18px] w-[18px] shrink-0 rounded-[5px] bg-primary/15"
              aria-hidden="true"
            ></span>
          </template>

          <div class="min-w-0 flex-1">
            <p
              class="truncate text-[13.5px] font-extrabold leading-[1.3] text-gray-900"
              :title="meta?.file_name"
            >
              {{ meta?.file_name }}
            </p>
            <!-- 每一项都受「访客页展示」开关控制：隐藏项不是靠 CSS 藏起来，而是后端根本不下发值，
                 这里用 viewer_ui 判断「还要不要画这一段」，顺带把分隔点一起省掉（否则会出现孤零零的 ·）。 -->
            <p class="mt-0.5 flex items-center gap-1.5 truncate text-[10.5px] leading-[1.2] text-gray-400">
              <template v-if="!hideMeta">
                <span class="shrink-0">{{ kindLabel }}</span>
                <template v-if="sizeLabel">
                  <span class="shrink-0 text-gray-300">·</span>
                  <span class="shrink-0">{{ sizeLabel }}</span>
                </template>
              </template>
              <template v-if="meta?.owner_display">
                <span v-if="!hideMeta" class="hidden shrink-0 text-gray-300 sm:inline">·</span>
                <span class="hidden max-w-[180px] truncate sm:inline">由 {{ meta.owner_display }} 分享</span>
              </template>
              <template v-if="showExpiryChip">
                <span v-if="meta?.owner_display || !hideMeta" class="shrink-0 text-gray-300">·</span>
                <span
                  class="shrink-0"
                  :class="expirySoon ? 'font-bold text-amber-600' : ''"
                  :title="`失效时间 ${expiryAbsoluteLabel}`"
                >⏳ {{ expiryLeftLabel }}</span>
              </template>
              <span
                v-if="previewNotice"
                class="shrink-0 rounded bg-amber-50 px-1.5 py-px text-[9.5px] font-bold text-amber-700"
                :title="previewNotice"
              >{{ previewNotice }}</span>
            </p>
          </div>

          <div class="flex shrink-0 items-center gap-1">
            <!-- 分享人关掉下载后这里不放按钮：后端也会 403 兜底，这里只是不给人点空 -->
            <button
              v-if="allowDownload"
              type="button"
              class="inline-flex h-7 items-center justify-center gap-1 rounded-lg bg-primary px-2.5 text-[11.5px] font-bold leading-none text-white"
              @click="startDownload"
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                <path d="M12 4v11m0 0l-4-4m4 4l4-4M5 19h14" />
              </svg>
              下载
            </button>
            <span
              v-else
              class="inline-flex h-7 shrink-0 items-center justify-center rounded-lg border border-gray-200 px-2.5 text-[11px] font-bold leading-none text-gray-400"
              title="分享人未开放下载，仅可在页面内查看"
            >仅预览</span>
            <button
              type="button"
              class="share-tool share-tool-icon"
              title="收起顶部栏，沉浸查看"
              aria-label="收起顶部栏"
              @click="toggleHeaderFold"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
                <path d="M6 15l6-6 6 6" /><path d="M4 20h16" />
              </svg>
            </button>
            <button
              type="button"
              class="share-tool share-tool-icon"
              title="隐藏全部工具栏，只看内容（右下角可再唤出）"
              aria-label="隐藏全部工具栏"
              @click.stop="hideAllChrome"
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
            <div class="relative" data-share-menu>
              <button
                type="button"
                class="share-tool share-tool-icon"
                aria-label="更多操作"
                aria-haspopup="menu"
                @click.stop="menuOpen = !menuOpen"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <circle cx="12" cy="5.5" r="1.6" />
                  <circle cx="12" cy="12" r="1.6" />
                  <circle cx="12" cy="18.5" r="1.6" />
                </svg>
              </button>
              <div
                v-if="menuOpen"
                class="absolute right-0 top-full z-30 mt-1 w-[204px] rounded-xl border border-gray-200 bg-white p-1 shadow-xl"
              >
                <p v-if="previewSummary" class="px-2 pb-1 pt-1 text-[10px] text-gray-400">{{ previewSummary }}</p>
                <button type="button" class="share-menu-item" @click="copyLink(); menuOpen = false">
                  {{ copied === 'link' ? '已复制' : '复制链接' }}
                </button>
                <button
                  v-if="kind === 'html' || kind === 'pdf'"
                  type="button"
                  class="share-menu-item"
                  @click="openInNewWindow(); menuOpen = false"
                >在新窗口打开</button>
                <template v-if="kind === 'image' || kind === 'svg'">
                  <button type="button" class="share-menu-item" @click="imageActualSize = false; menuOpen = false">
                    适应宽度
                  </button>
                  <button type="button" class="share-menu-item" @click="imageActualSize = true; menuOpen = false">
                    原始尺寸
                  </button>
                </template>
                <template v-if="kind === 'text'">
                  <button type="button" class="share-menu-item" @click="stepTextScale(-1)">缩小字号</button>
                  <button type="button" class="share-menu-item" @click="stepTextScale(1)">放大字号</button>
                  <button type="button" class="share-menu-item" @click="copyFullText(); menuOpen = false">
                    {{ copied === 'text' ? '已复制' : '复制全文' }}
                  </button>
                </template>
                <button
                  v-if="csvTruncated && allowDownload"
                  type="button"
                  class="share-menu-item"
                  @click="startDownload(); menuOpen = false"
                >下载完整文件</button>
                <div class="my-1 h-px bg-gray-100"></div>
                <p class="px-2 py-1 text-[10px] leading-relaxed text-gray-400">
                  <template v-if="isLiveContent">内容跟随源文件更新<br /></template>
                  <template v-else>只读快照 · 冻结于 {{ shareCreatedAtLabel }}<br /></template>
                  <template v-if="!showExpiryChip">有效期不对访客展示</template>
                  <template v-else-if="meta?.expires_at">本链接将于 {{ expiryAbsoluteLabel }} 失效</template>
                  <template v-else>永久有效</template>
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 折叠态浮层：左上文件胶囊（hover 详情）+ 右上操作胶囊；2 秒无操作自动变淡；工作台嵌入时不遮挡正文 -->
      <template v-if="headerFolded && !isWorkbenchEmbed">
        <div
          v-if="!hideFileChip"
          class="group absolute left-3 top-3 z-30 max-w-[calc(100%-1.5rem)] transition-opacity duration-200"
          :class="headerIdle ? 'opacity-25 hover:opacity-100' : 'opacity-100'"
        >
          <div
            class="flex items-center gap-2 rounded-[10px] border border-black/10 bg-white/95 px-2 py-1.5 shadow-lg backdrop-blur"
          >
            <template v-if="!hideBrand">
              <img
                v-if="branding.icon_url"
                :src="branding.icon_url"
                alt=""
                class="h-4 w-4 shrink-0 rounded-[5px]"
              />
              <span v-else class="h-4 w-4 shrink-0 rounded-[5px] bg-primary/15" aria-hidden="true"></span>
            </template>
            <span class="max-w-[46vw] truncate text-[12px] font-extrabold text-gray-900">{{ meta?.file_name }}</span>
            <span class="shrink-0 text-[10.5px] text-gray-400">
              {{ kindLabel }}<template v-if="sizeLabel"> · {{ sizeLabel }}</template>
            </span>
            <button
              type="button"
              class="shrink-0 rounded-[6px] p-0.5 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700"
              title="隐藏文件信息胶囊（右下角可再唤出）"
              aria-label="隐藏文件信息"
              @click.stop="hideFileChip = true"
            >
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>
          <div
            class="absolute left-0 top-full mt-1.5 hidden w-[268px] rounded-[10px] border border-gray-200 bg-white p-2.5 text-[10.5px] leading-relaxed text-gray-500 shadow-lg group-hover:block"
          >
            <div v-if="!hideBrand" class="flex gap-2">
              <span class="w-[54px] shrink-0 text-gray-400">来源</span>
              <span class="font-semibold text-gray-700">{{ brandName }}</span>
            </div>
            <div v-if="meta?.owner_display" class="mt-1 flex gap-2">
              <span class="w-[54px] shrink-0 text-gray-400">分享人</span>
              <span class="font-semibold text-gray-700">{{ meta.owner_display }}</span>
            </div>
            <div class="mt-1 flex gap-2">
              <span class="w-[54px] shrink-0 text-gray-400">{{ contentTimeLabel }}</span>
              <span class="font-semibold text-gray-700">{{ contentTimeValue }}</span>
            </div>
            <div v-if="showExpiryChip" class="mt-1 flex gap-2">
              <span class="w-[54px] shrink-0 text-gray-400">失效于</span>
              <span class="font-semibold text-gray-700">{{
                meta?.expires_at ? expiryAbsoluteLabel : '永久有效'
              }}</span>
            </div>
            <p class="mt-1.5 border-t border-dashed border-gray-100 pt-1.5 text-gray-400">
              {{ allowDownload ? '只读：访客只能看和下载，不能改。' : '只读：访客只能在线查看，分享人未开放下载。' }}
            </p>
          </div>
        </div>

        <div
          v-if="!hideActionChip"
          class="absolute right-3 top-3 z-30 flex items-center gap-1 rounded-[10px] border border-black/10 bg-white/95 px-1.5 py-1 shadow-lg backdrop-blur transition-opacity duration-200"
          :class="headerIdle ? 'opacity-25 hover:opacity-100' : 'opacity-100'"
        >
          <button type="button" class="share-tool" @click="copyLink">
            {{ copied === 'link' ? '已复制' : '复制链接' }}
          </button>
          <button
            v-if="allowDownload"
            type="button"
            class="inline-flex h-7 items-center justify-center gap-1 rounded-lg bg-primary px-2.5 text-[11.5px] font-bold leading-none text-white"
            @click="startDownload"
          >
            下载
          </button>
          <button
            type="button"
            class="share-tool share-tool-icon"
            title="展开顶部栏"
            aria-label="展开顶部栏"
            @click="toggleHeaderFold"
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
              <path d="M6 9l6 6 6-6" /><path d="M4 20h16" />
            </svg>
          </button>
          <button
            type="button"
            class="shrink-0 rounded-[6px] p-0.5 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-700"
            title="隐藏工具栏（右下角可再唤出）"
            aria-label="隐藏工具栏"
            @click.stop="hideActionChip = true"
          >
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
      </template>

      <div
        v-if="downloadHint"
        class="shrink-0 border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-[11px] font-semibold text-amber-700"
      >{{ downloadHint }}</div>

      <!--
        sandbox 里刻意**没有** allow-same-origin：给了它，iframe 就与应用同源，
        里面的脚本能读你的登录凭证。只给 allow-scripts 时文档处于不透明源，脚本能跑
        但拿不到任何平台身份。后端响应头还会再带一次 CSP sandbox 兜底。
      -->
      <iframe
        v-if="kind === 'html'"
        :key="rawUrl"
        :src="rawUrl"
        class="flex-1 w-full border-0 bg-white"
        :title="meta?.file_name || '预览'"
        sandbox="allow-scripts allow-forms"
        referrerpolicy="no-referrer"
      ></iframe>

      <!--
        PDF 单独一个 iframe 且**不加 sandbox**：Chrome 的内置 PDF 阅读器在无
        allow-plugins 的沙箱里会直接白屏。PDF 内容跑在浏览器自己的阅读器里，
        拿不到本应用的登录态，不需要这层。
      -->
      <iframe
        v-else-if="kind === 'pdf'"
        :key="rawUrl"
        :src="rawUrl"
        class="flex-1 w-full border-0 bg-white"
        :title="meta?.file_name || 'PDF 预览'"
        referrerpolicy="no-referrer"
      ></iframe>

      <!-- svg 用 <img>：img 里的 svg 脚本不执行，比 iframe 更安全也更轻 -->
      <div
        v-else-if="kind === 'image' || kind === 'svg'"
        class="flex flex-1 items-center justify-center overflow-auto bg-[#f8fafc] p-4"
        :class="imageActualSize ? 'items-start justify-start' : ''"
      >
        <img
          :src="rawUrl"
          :alt="meta?.file_name || 'image'"
          class="rounded-lg bg-white shadow-sm"
          :class="imageActualSize ? 'max-w-none cursor-zoom-out' : 'max-h-full max-w-full cursor-zoom-in'"
          @click="toggleImageZoom"
        />
      </div>

      <!-- 文本类：markdown / csv / 代码 -->
      <div v-else class="flex-1 overflow-auto bg-white">
        <div v-if="textLoading" class="mx-auto max-w-[860px] px-5 py-8">
          <div class="h-5 w-2/5 animate-pulse rounded bg-gray-200"></div>
          <div class="mt-3 h-3 w-4/5 animate-pulse rounded bg-gray-100"></div>
          <div class="mt-2 h-3 w-3/5 animate-pulse rounded bg-gray-100"></div>
        </div>

        <div v-else-if="textError" class="mx-auto max-w-[860px] px-5 py-10 text-center">
          <p class="text-[12px] text-red-500">{{ textError }}</p>
          <button class="mt-2 text-[12px] font-semibold text-primary" @click="loadText()">重试</button>
        </div>

        <template v-else>
          <!-- CSV 截断提示：不加这句，访客会以为表格就这么多行 -->
          <div v-if="isCsv && csvTruncated" class="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2 text-[11px] font-semibold text-amber-700">
            <span>已截断：共约 {{ csvTotalRows.toLocaleString('en-US') }} 行，这里只显示前 {{ csvRows.length }} 行</span>
            <button
              v-if="allowDownload"
              type="button"
              class="share-tool ml-auto bg-white"
              @click="startDownload"
            >下载完整文件</button>
            <span v-else class="ml-auto font-semibold text-amber-700">完整文件请联系分享人开启下载</span>
          </div>

          <div class="mx-auto max-w-[860px] px-5 py-6" :style="textStyle">
            <div v-if="isMarkdown" class="markdown-body text-gray-800">
              <MessageRenderer
                :content="textContent"
                theme="default"
                hide-quick-buttons
                :readonly="true"
                @open-canvas="handleCanvasPreview"
                @preview-generated-file="handleGeneratedFilePreview"
              />
            </div>

            <div v-else-if="isCsv" class="overflow-auto">
              <table class="w-full border-collapse text-[12px]">
                <thead>
                  <tr>
                    <th v-for="(cell, i) in csvRows[0] || []" :key="i" class="border border-gray-200 bg-gray-50 px-2 py-1.5 text-left font-bold">{{ cell }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, ri) in csvRows.slice(1)" :key="ri">
                    <td v-for="(cell, ci) in row" :key="ci" class="border border-gray-200 px-2 py-1.5">{{ cell }}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <pre v-else class="overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.7] text-gray-800">{{ textContent }}</pre>

            <p v-if="truncated" class="mt-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] text-amber-700">
              文件较大，这里只显示前 {{ Math.round((maxBytes || 0) / 1024 / 1024) }} MB，完整内容请下载查看。
            </p>
          </div>
        </template>
      </div>
    </div>

    <!-- 不可预览：只给下载 -->
    <div v-else class="flex min-h-screen flex-col">
      <div v-if="!isWorkbenchEmbed" class="border-b border-gray-200 bg-white">
        <ShareBrandBar :hide-brand="hideBrand">
          <template #actions>
            <button type="button" class="share-tool" @click="copyLink">
              {{ copied === 'link' ? '已复制' : '复制链接' }}
            </button>
          </template>
        </ShareBrandBar>
      </div>

      <div class="grid flex-1 place-items-center px-4 py-8">
        <div class="w-full max-w-[460px] rounded-2xl border border-gray-200 bg-white px-6 py-8 shadow-sm">
          <div class="flex items-center gap-3">
            <div class="grid h-12 w-12 shrink-0 place-items-center rounded-xl bg-emerald-50 text-[20px]">
              {{ fileGlyph }}
            </div>
            <div class="min-w-0">
              <h1 class="truncate text-[14px] font-extrabold text-gray-900">{{ meta?.file_name }}</h1>
              <p class="mt-1 text-[11px] text-gray-500">
                {{ sizeLabel }}<template v-if="meta?.owner_display"> · 由 {{ meta.owner_display }} 分享</template>
              </p>
            </div>
          </div>

          <button
            v-if="allowDownload"
            class="mt-5 h-10 w-full rounded-lg bg-primary text-[13px] font-bold text-white"
            @click="startDownload"
          >
            下载文件
          </button>
          <!-- 分享人关掉下载 + 格式本身不可预览：这种情况下访客拿不到内容，必须说清楚是
               「分享人的选择」而不是「链接坏了」，否则他会反复刷新或去问分享人要新链接。 -->
          <p
            v-else
            class="mt-5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-3 text-center text-[11.5px] leading-relaxed text-amber-700"
          >
            分享人未开放下载，而这个格式（{{ kindLabel || '该文件' }}）无法在浏览器里预览。
            <br />如需拿到内容，请让分享人开启下载或换成可在线查看的格式。
          </p>

          <div class="mt-3 flex flex-wrap items-center justify-center gap-1.5">
            <span v-if="!hideMeta && kindLabel" class="share-chip">{{ kindLabel }}</span>
            <template v-if="showExpiryChip">
              <span v-if="meta?.expires_at" class="share-chip" :class="{ 'share-chip-warn': expirySoon }">⏳ {{ expiryLeftLabel }}</span>
              <span v-else class="share-chip">永久有效</span>
            </template>
          </div>

          <p class="mt-3 text-center text-[10.5px] leading-relaxed text-gray-400">
            <template v-if="allowDownload">这种格式浏览器不能直接预览，下载后用本地软件打开。</template>
            <template v-else>这种格式浏览器不能直接预览。</template>
            <template v-if="isLiveContent">内容由分享人维护，随时可能更新。</template>
            <template v-if="showExpiryChip && meta?.expires_at">链接将于 {{ expiryAbsoluteLabel }} 失效。</template>
            <template v-else-if="showExpiryChip">本链接长期有效，分享人可随时作废。</template>
          </p>
          <p v-if="downloadHint" class="mt-2 text-center text-[11px] font-semibold text-amber-600">{{ downloadHint }}</p>
        </div>
      </div>
    </div>

    <!-- 唤回手柄：任何一个浮层被叉掉后出现，贴右下角不遮挡正文，hover/focus 时恢复不透明。 -->
    <button
      v-if="chromeAnyHidden"
      type="button"
      class="fixed bottom-3 right-3 z-40 flex items-center gap-1 rounded-full border border-black/10 bg-white/90 px-2.5 py-1 text-[10.5px] font-bold text-gray-600 opacity-20 shadow-md backdrop-blur transition-opacity hover:opacity-100 focus-visible:opacity-100 print:hidden"
      title="显示被隐藏的工具栏"
      aria-label="显示被隐藏的工具栏"
      @click="restoreChrome"
    >
      ⋯ 工具
    </button>

    <!-- 防截屏水印：当前查看时间 + 分享人账号名（按条分享可开关，覆盖在线预览与下载卡片，打印时隐藏） -->
    <ShareWatermark
      v-if="phase === 'ready'"
      :owner-display="meta?.owner_display || ''"
      :enabled="meta?.watermark_enabled !== false"
    />

    <LogFilePreviewModal
      :open="!!filePreview"
      :payload="filePreview"
      @close="closeFilePreview"
    />
  </div>
</template>

<script setup lang="ts">
/**
 * 文件分享落地页（访客视角，免登录）。
 *
 * 呈现方式按 ``meta.preview_kind`` 分流，与「下载」并行提供：
 *
 * | kind | 呈现 |
 * |---|---|
 * | html | 沙箱 iframe 直接渲染（生成的应用、报告页可用） |
 * | pdf  | iframe 内嵌浏览器 PDF 阅读器 |
 * | image | `<img>` 直接显示，可切「适应宽度 / 原始尺寸」并点击放大 |
 * | svg  | `<img>` 显示——img 里的 svg **脚本不执行**，比 iframe 更安全 |
 * | text | 拉 `/text` 后渲染：markdown 复用消息渲染器，csv 截断成表格，其余 `<pre>` |
 * | download | 只给下载（Office / 压缩包等无法在浏览器里正常显示） |
 *
 * 品牌条 / 密码卡 / 失效卡与会话分享页共用 `components/share/*`，两页不再各写一套。
 *
 * 安全边界全在后端：所有响应带 `X-Content-Type-Options: nosniff`，html/svg 额外带
 * `Content-Security-Policy: sandbox`。这里的 `sandbox` 属性是第二道，用来防「后端头被
 * 中间层摘掉」；反过来访客直接打开 raw 地址时，靠的是后端那道。
 */
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import {
  downloadSharedFileUrl,
  fetchFileShareDirectory,
  fetchFileShareMeta,
  fetchFileShareText,
  probeFileShareDirectory,
  sharedFileDirectoryDownloadUrl,
  sharedFileRawUrl,
  sharedFileSiteAssetUrl,
  sharedFileSiteUrl,
  unlockFileShare,
  type FileShareDirectoryEntry,
  type FileShareMeta,
} from '@/api/fileShare'
import ShareBrandBar from '@/components/share/ShareBrandBar.vue'
import ShareGoneCard from '@/components/share/ShareGoneCard.vue'
import ShareLockCard from '@/components/share/ShareLockCard.vue'
import ShareWatermark from '@/components/share/ShareWatermark.vue'
import { useBranding } from '@/composables/useBranding'
import { useReadonlyFilePreview } from '@/composables/useReadonlyFilePreview'
import { copyToClipboard } from '@/utils/clipboard'
import { formatRemaining } from '@/utils/shareExpiry'
import { clampTextScale, parseCsvPreview, TEXT_SCALES } from '@/utils/shareFilePreview'
import { installSharePageGuard } from '@/utils/sharePageGuard'
import { formatInPlatformTimezone } from '@/utils/platformTimezone'
import { formatShareDateTime, parseShareTime } from '@/utils/shareTime'

// markdown 渲染含 echarts/mermaid 等重依赖，落地页首屏不该背着它们
const MessageRenderer = defineAsyncComponent(() => import('@/components/MessageRenderer.vue'))
const LogFilePreviewModal = defineAsyncComponent(
  () => import('@/components/chat/LogFilePreviewModal.vue'),
)

// 分享的 markdown 里若带 PDF / Office / 图片链接，readonly 会拦掉默认行为导致点了没反应；
// 接上只读预览后访客至少能看一眼（产物链接自带 token，不需要登录态）。
const {
  filePreview,
  closeFilePreview,
  handleCanvasPreview,
  handleGeneratedFilePreview,
} = useReadonlyFilePreview()

type Phase = 'loading' | 'locked' | 'ready' | 'error'

const route = useRoute()
const shareId = computed(() => String(route.params.shareId || ''))
const tokenKey = computed(() => `file_share_token:${shareId.value}`)

const phase = ref<Phase>('loading')
const meta = ref<FileShareMeta | null>(null)
/** 响应式访问令牌：与 sessionStorage 同步，驱动 rawUrl 在重新解锁后即时刷新。 */
const accessToken = ref('')
const unlocking = ref(false)
const unlockError = ref('')
const errorMessage = ref('')
const downloadHint = ref('')
const copied = ref('')

/**
 * 顶部条折叠（沉浸查看）：默认展开成 52px 单行条，收起后只剩左上文件胶囊 + 右上操作胶囊。
 * 折叠是访问者的个人偏好，按浏览器记忆；自动变淡见 `armHeaderIdleGuard`。
 */
const HEADER_FOLDED_KEY = 'file_share_header_folded'
const headerFolded = ref(false)
/** 工作台 iframe 嵌入时通过 ?embed=1 或 ?clean=1 启用纯净无顶栏呈现 */
const isWorkbenchEmbed = computed(
  () => route.query.embed === '1' || route.query.clean === '1',
)
/** 折叠后闲置：胶囊自动淡到 25%，鼠标回到顶部区域再恢复，减少对 PDF 阅读器工具栏的遮挡。 */
const headerIdle = ref(false)

/**
 * 访客侧的「纯净视图」：左下/右上的浮动胶囊与页脚可以各自叉掉。
 *
 * 为什么要给访客这个能力：分享出去的常常是整页 HTML 报告，这两颗胶囊正好压在报告的
 * 页头与右上角，挡住标题与内容；页脚也占掉一行。分享人的「顶栏默认收起」只能做到
 * 收起，做不到彻底消失，而访客自己最清楚此刻要不要看这些入口。
 *
 * **必须可恢复**：隐藏任何一个之后，右下角会出现一个很淡的「⋯ 工具」手柄，点一下全部
 * 恢复。否则访客关掉工具栏就再也找不到下载与复制链接的入口了——这比遮挡更糟。
 *
 * 偏好按分享 id 记忆：给 A 报告关掉的工具栏，不该影响 B 报告的打开状态。
 */
const hideFileChip = ref(false)
const hideActionChip = ref(false)
const chromePrefKey = computed(() => `file_share_chrome:${shareId.value}`)
/** 有任一浮层被隐藏 → 显示唤回手柄（保证永远回得来）；工作台沉浸嵌入模式不展示唤回手柄 */
const chromeAnyHidden = computed(
  () => !isWorkbenchEmbed.value && (hideFileChip.value || hideActionChip.value),
)

/** 读本分享的浮层偏好；存储不可用（隐私模式 / iframe 禁用 storage）时按「全显示」走。 */
function readChromePref(): void {
  hideFileChip.value = false
  hideActionChip.value = false
  try {
    const raw = window.localStorage.getItem(chromePrefKey.value)
    if (!raw) return
    const parsed = JSON.parse(raw) as Record<string, unknown>
    hideFileChip.value = parsed.file === true
    hideActionChip.value = parsed.action === true
  } catch {
    /* 读不到就当没设置过 */
  }
}

function persistChromePref(): void {
  try {
    window.localStorage.setItem(
      chromePrefKey.value,
      JSON.stringify({
        file: hideFileChip.value,
        action: hideActionChip.value,
      }),
    )
  } catch {
    /* 写不进去也不影响本次浏览 */
  }
}

/**
 * 顶栏态的一键「纯净视图」：收起顶栏 + 两颗胶囊都不出现。
 *
 * 顶栏态下若只给胶囊两个 × 按钮，访客得先点「收起顶部栏」再逐个叉，多两步；
 * 而他此刻的意图很明确——只想看内容。所以顶部条上直接给一个 ×，一步到位。
 * 复用 `toggleHeaderFold()` 是为了沿用它的本地记忆与闲置淡出逻辑，不另写一套。
 */
function hideAllChrome(): void {
  if (!headerFolded.value) toggleHeaderFold()
  hideFileChip.value = true
  hideActionChip.value = true
}

/** 唤回：三个一起恢复（分三次点太麻烦，且手柄只有一颗） */
function restoreChrome(): void {
  hideFileChip.value = false
  hideActionChip.value = false
}

/** 读访客本地的「顶栏是否收起」偏好；隐私模式读不到存储时按展开走。 */
function readHeaderFoldedPref(): boolean {
  try {
    return window.localStorage.getItem(HEADER_FOLDED_KEY) === '1'
  } catch {
    return false
  }
}
const menuOpen = ref(false)
let headerIdleTimer: number | null = null

const textContent = ref('')
const textLoading = ref(false)
const textError = ref('')
const truncated = ref(false)
const maxBytes = ref(0)

/**
 * 目录分享（整站式）的状态。
 *
 * 两态共用同一套清单缓存：`list` 展示文件清单；`site` 用 iframe 渲染 index.html（或清单里
 * 点开的 html）。有入口页时默认进 site，仍可一键回清单——整站渲染不能把「下载某个文件」
 * 这个能力藏掉。
 */
const isDirectoryShare = computed(() => meta.value?.share_kind === 'directory')
const dirPath = ref('')
const dirEntries = ref<FileShareDirectoryEntry[]>([])
const dirEntryPath = ref<string | null>(null)
const dirTruncated = ref(false)
const dirTotal = ref(0)
const dirLoading = ref(false)
const dirError = ref('')
const dirMode = ref<'list' | 'site'>('list')
const dirSitePath = ref('')
const dirOpenedFromList = ref(false)
let dirLoadSeq = 0

const directoryCrumbs = computed(() => {
  const parts = String(dirPath.value || '').split('/').filter(Boolean)
  const crumbs: Array<{ name: string; path: string }> = []
  let acc = ''
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part
    crumbs.push({ name: part, path: acc })
  }
  return crumbs
})

const directorySiteUrl = computed(() =>
  sharedFileSiteAssetUrl(shareId.value, dirSitePath.value, effectiveSiteToken.value || undefined),
)

const imageActualSize = ref(false)
const textScaleIndex = ref(1)

/** 品牌信息：分享页首屏要能告诉访客这是哪个系统发的链接。 */
const { branding, loadBranding } = useBranding()
const brandName = computed(() => branding.value.product_name || 'NanZi AI Agent')

/**
 * 分享人是否要求隐藏平台品牌：logo、产品名、标签页标题里的品牌名都要去掉。
 *
 * 这一项**后端裁不掉**（品牌来自前端 `useBranding()`），所以由 meta 的 `viewer_ui` 下发；
 * 其余五项（分享人/文件名/大小/有效期/下载）是后端直接裁剪 meta 字段，这里看不到任何痕迹。
 */
const hideBrand = computed(() => meta.value?.viewer_ui?.hide_brand === true)

/**
 * 是否允许下载：分享人关掉后只剩在线预览，下载接口本身也会 403。
 *
 * 前端隐藏按钮只是体验；真正的边界在后端 `assert_download_allowed()`。
 */
const allowDownload = computed(() => meta.value?.viewer_ui?.allow_download !== false)

/** 内容模式：`live` 时页脚、折叠详情与失效原因都不能再写「冻结于某一刻」。 */
const isLiveContent = computed(() => meta.value?.content_mode === 'live')

/**
 * 「大小 / 类型」是否被分享人隐藏。
 *
 * 读 `viewer_ui` 的显式开关，而不是用 `file_size === 0` 反推：反推脆且隐晦，
 * 一旦哪天允许分享空文件就会误判。原始值（真实大小、真实 mime）后端已经不下发了。
 */
const hideMeta = computed(() => meta.value?.viewer_ui?.hide_meta === true)
/** 有效期是否被隐藏：`expires_at` 被置空，若不显式判断，"永久有效" 会把 7 天说成永久。 */
const hideExpiry = computed(() => meta.value?.viewer_ui?.hide_expiry === true)
/** 是否要画有效期胶囊：只被 `hide_expiry` 关掉；永久有效仍然显示「永久有效」，那是有效信息。 */
const showExpiryChip = computed(() => !!meta.value && !hideExpiry.value)
/** 折叠胶囊 hover 详情里的「内容时间」：快照写「冻结于」，实时写「内容来源」。 */
const contentTimeLabel = computed(() => (isLiveContent.value ? '内容来源' : '冻结于'))
const contentTimeValue = computed(() =>
  isLiveContent.value ? '始终跟随源文件最新内容' : shareCreatedAtLabel.value,
)

const kind = computed(() => meta.value?.preview_kind || 'download')
const isInlinePreview = computed(() =>
  ['html', 'pdf', 'image', 'svg', 'text'].includes(kind.value),
)
const previewNotice = computed(() => {
  if (kind.value === 'html') return '沙箱预览'
  if (kind.value === 'svg') return '图片预览'
  return ''
})

/**
 * HTML 走「站点入口」：
 * - 公开分享：`/site/`
 * - 加密分享：解锁后（或分享人本人自动拿到 `meta.site_token`）走 `/site-t/{token}/`，
 *   把短期令牌放进路径段，iframe 内的相对引用 `./css/`、`./js/` 自动保留令牌不会 401。
 * - 位于工作区根目录的 HTML：后端出于安全边界返回 `site_preview_enabled: false`，
 *   前端回退 `/raw` 单文件沙箱预览。
 */
const effectiveSiteToken = computed(() => accessToken.value || meta.value?.site_token || '')
const usesSitePreview = computed(() => {
  if (kind.value !== 'html' || meta.value?.site_preview_enabled === false) return false
  if (meta.value?.access_mode === 'secret') return Boolean(effectiveSiteToken.value)
  return true
})
const rawUrl = computed(() =>
  usesSitePreview.value
    ? sharedFileSiteUrl(shareId.value, effectiveSiteToken.value || undefined)
    : sharedFileRawUrl(shareId.value, accessToken.value || undefined),
)

const isMarkdown = computed(() => ['.md', '.markdown'].includes(ext()))
const isCsv = computed(() => ['.csv', '.tsv'].includes(ext()))

function ext(): string {
  return String(meta.value?.file_ext || '').toLowerCase()
}

const kindLabel = computed(() => {
  // 大小/类型被裁剪时连类型名也不显示：只留扩展名等于把文件名的一部分还回去
  if (hideMeta.value) return ''
  const suffix = ext().replace('.', '').toUpperCase()
  if (suffix) return suffix
  const fallback: Record<string, string> = {
    html: 'HTML', pdf: 'PDF', image: '图片', svg: 'SVG', text: '文本', download: '文件',
  }
  return fallback[kind.value] || '文件'
})

const sizeLabel = computed(() => {
  const size = Number(meta.value?.file_size || 0)
  if (!(size > 0)) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
})

/** 剩余有效期：给「还剩多久」，精确时刻只放 title —— 访客不想自己算。 */
const expiryLeftLabel = computed(() => {
  if (!meta.value?.expires_at) return '永久有效'
  return formatRemaining(meta.value.expires_at)
})
const expiryAbsoluteLabel = computed(() => {
  const target = parseShareTime(meta.value?.expires_at)
  return target ? formatInPlatformTimezone(target) : ''
})
/** 48 小时内到期换琥珀色：访客可能刚收藏就失效。 */
const expirySoon = computed(() => {
  const target = parseShareTime(meta.value?.expires_at)
  if (!target) return false
  const diff = target.getTime() - Date.now()
  return diff > 0 && diff <= 48 * 3600 * 1000
})
const shareCreatedAtLabel = computed(() => formatShareDateTime(meta.value?.created_at))

/**
 * CSV 只解析前 `PREVIEW_MAX_ROWS` 行：整段逐字符扫 + 全量 `<tr>` 会让 MB 级文件白屏。
 * 保留 `csvRows` 这个名字，避免外部契约（源码级）断言失效。
 */
const csvPreview = computed(() => parseCsvPreview(textContent.value, ext() === '.tsv' ? '\t' : ','))
const csvRows = computed(() => csvPreview.value.rows)
const csvTruncated = computed(() => csvPreview.value.truncated)
const csvTotalRows = computed(() => csvPreview.value.totalRows)

const textStyle = computed(() => ({ fontSize: `${TEXT_SCALES[clampTextScale(textScaleIndex.value)]}rem` }))

const previewSummary = computed(() => {
  if (isCsv.value) {
    return csvTruncated.value
      ? ''
      : `共 ${csvRows.value.length.toLocaleString('en-US')} 行 · ${(csvRows.value[0] || []).length} 列`
  }
  if (kind.value === 'image' || kind.value === 'svg') return sizeLabel.value
  if (kind.value === 'text') {
    // hide_meta 会把类型与大小都裁掉，这时只剩一个 " · " 分隔符，比不显示更怪
    const bits = [kindLabel.value, sizeLabel.value].filter(Boolean)
    return bits.join(' · ')
  }
  return kindLabel.value
})

const goneReasons = computed(() => {
  // 文件分享多一条「被改写」：后端 410 就是这个语义，其余与非文件分享一致
  const reasons = ['分享已到达有效期，被自动关闭', '分享人主动作废了这个链接']
  // 快照模式下「文件被改写」会让链接失效；实时模式不校验内容，只可能是源文件没了。
  // 两种模式给同一句「文件已被更新或已删除」会让实时分享的访客一头雾水。
  reasons.push(
    isLiveContent.value
      ? '源文件已被分享人删除或移出了工作区'
      : '文件已被更新，旧链接不再指向同一版内容',
  )
  return reasons
})

const fileGlyph = computed(() => {
  switch (kind.value) {
    case 'html':
      return '🌐'
    case 'pdf':
      return '📕'
    case 'image':
    case 'svg':
      return '🖼️'
    case 'text':
      return ['.md', '.markdown'].includes(ext()) ? '📄' : '📃'
    default:
      if (['.zip', '.tar', '.gz', '.7z', '.rar'].includes(ext())) return '🗜️'
      if (['.xlsx', '.xls', '.csv'].includes(ext())) return '📊'
      if (['.docx', '.doc'].includes(ext())) return '📝'
      if (['.pptx', '.ppt'].includes(ext())) return '📽️'
      return '📎'
  }
})

function readToken(): string {
  if (accessToken.value) return accessToken.value
  try {
    const saved = sessionStorage.getItem(tokenKey.value) || ''
    accessToken.value = saved
    return saved
  } catch {
    return ''
  }
}

function writeToken(token: string): void {
  accessToken.value = token || ''
  try {
    if (token) sessionStorage.setItem(tokenKey.value, token)
    else sessionStorage.removeItem(tokenKey.value)
  } catch {
    /* 隐私模式下 storage 可能不可用：退化为仅本次内存有效 */
  }
}

function markError(message: string): void {
  errorMessage.value = message
  phase.value = 'error'
}

function reloadPage(): void {
  window.location.reload()
}

function toggleHeaderFold(): void {
  headerFolded.value = !headerFolded.value
  menuOpen.value = false
  try {
    window.localStorage.setItem(HEADER_FOLDED_KEY, headerFolded.value ? '1' : '0')
  } catch {
    /* 隐私模式下 storage 不可用：仅本次会话生效 */
  }
  armHeaderIdleGuard()
}

/** 折叠态下 2 秒无操作就把浮层淡下去；鼠标回到顶部区域时重新计时。 */
function armHeaderIdleGuard(): void {
  if (headerIdleTimer !== null) {
    window.clearTimeout(headerIdleTimer)
    headerIdleTimer = null
  }
  headerIdle.value = false
  if (!headerFolded.value) return
  headerIdleTimer = window.setTimeout(() => {
    headerIdle.value = true
  }, 2000)
}

function onShellMouseMove(event: MouseEvent): void {
  if (!headerFolded.value) return
  if (event.clientY < 96) armHeaderIdleGuard()
}

function closeMenuOnOutsideClick(event: MouseEvent): void {
  if (!menuOpen.value) return
  const target = event.target as HTMLElement | null
  if (target?.closest('[data-share-menu]')) return
  menuOpen.value = false
}

async function copyLink(): Promise<void> {
  let shareUrl = window.location.href
  try {
    const parsed = new URL(window.location.href)
    parsed.searchParams.delete('embed')
    parsed.searchParams.delete('clean')
    shareUrl = parsed.toString()
  } catch {
    // 解析失败时回退原地址
  }
  const ok = await copyToClipboard(shareUrl)
  if (!ok) return
  copied.value = 'link'
  window.setTimeout(() => {
    if (copied.value === 'link') copied.value = ''
  }, 1800)
}

async function copyFullText(): Promise<void> {
  if (!textContent.value) return
  const ok = await copyToClipboard(textContent.value)
  if (!ok) return
  copied.value = 'text'
  window.setTimeout(() => {
    if (copied.value === 'text') copied.value = ''
  }, 1800)
}

function stepTextScale(delta: number): void {
  textScaleIndex.value = clampTextScale(textScaleIndex.value + delta)
}

function toggleImageZoom(): void {
  imageActualSize.value = !imageActualSize.value
}

function openInNewWindow(): void {
  if (!rawUrl.value) return
  // noopener：新窗口不能通过 window.opener 反向操纵分享页
  window.open(rawUrl.value, '_blank', 'noopener,noreferrer')
}

function formatDirectorySize(size: number): string {
  const value = Number(size || 0)
  if (!(value > 0)) return ''
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

function directoryKindLabel(previewKind: string): string {
  const labels: Record<string, string> = {
    html: '网页', pdf: 'PDF', image: '图片', svg: 'SVG', text: '文本', download: '文件', directory: '目录',
  }
  return labels[previewKind] || '文件'
}

function directoryEntryUrl(relPath: string): string {
  return sharedFileSiteAssetUrl(shareId.value, relPath, effectiveSiteToken.value || undefined)
}

function directoryEntryDownloadUrl(relPath: string): string {
  return sharedFileDirectoryDownloadUrl(shareId.value, relPath, effectiveSiteToken.value || undefined)
}

/** 列一个相对分享根的目录；`preferSite` 时按「有 index.html 优先渲染」进整站视图。 */
async function loadDirectory(path = '', preferSite = true, openedFromList = false): Promise<void> {
  const seq = ++dirLoadSeq
  dirLoading.value = true
  dirError.value = ''
  try {
    const data = await fetchFileShareDirectory(shareId.value, path, effectiveSiteToken.value || undefined)
    if (seq !== dirLoadSeq) return
    dirPath.value = String(data.path || '')
    dirEntries.value = data.entries || []
    dirEntryPath.value = data.entry_path || null
    dirTruncated.value = !!data.truncated
    dirTotal.value = Number(data.total || (data.entries || []).length)
    if (preferSite && data.entry_path) {
      dirSitePath.value = data.entry_path
      dirOpenedFromList.value = openedFromList || Boolean(dirPath.value)
      dirMode.value = 'site'
    } else {
      dirSitePath.value = ''
      dirOpenedFromList.value = false
      dirMode.value = 'list'
    }
  } catch (error: any) {
    if (seq !== dirLoadSeq) return
    const status = error?.response?.status
    if (status === 401) {
      writeToken('')
      phase.value = 'locked'
      return
    }
    if (status === 404 && !path) {
      markError('分享可能已被作废或已过期。')
      return
    }
    dirError.value = status === 404 ? '目录不存在或已被移除' : '目录加载失败，请稍后重试'
  } finally {
    if (seq === dirLoadSeq) dirLoading.value = false
  }
}

function goDirectory(path = ''): void {
  const fromSubdirectory = Boolean(path)
  dirOpenedFromList.value = fromSubdirectory
  void loadDirectory(path, true, fromSubdirectory)
}

function showDirectoryListing(path = dirPath.value): void {
  dirOpenedFromList.value = false
  void loadDirectory(path, false)
}

function openDirectorySite(path: string, fromList = false): void {
  dirSitePath.value = path
  dirOpenedFromList.value = fromList
  dirMode.value = 'site'
  dirError.value = ''
}

type ProbeResult = 'ok' | 'unauthorized' | 'gone' | 'changed' | 'unreachable'

/**
 * 用 HEAD 探测：令牌还有效吗、文件还是分享时那一版吗。
 *
 * 必须用 HEAD 而不是 GET：GET 会在后端计一次预览/下载，落地页多刷几次计数就虚高
 * （后端已把 HEAD 排除在计数之外）。
 */
async function probeReadable(token?: string): Promise<ProbeResult> {
  if (meta.value?.share_kind === 'directory') {
    // 目录分享没有单文件 /raw 可探测；用 HEAD 清单接口验令牌（同样走 _authorize 且不计浏览）。
    try {
      await probeFileShareDirectory(shareId.value, token)
      return 'ok'
    } catch (error: any) {
      const status = error?.response?.status
      if (status === 401) return 'unauthorized'
      if (status === 404) return 'gone'
      if (status === 410) return 'changed'
      return 'unreachable'
    }
  }
  try {
    const resp = await fetch(sharedFileRawUrl(shareId.value, token), {
      method: 'HEAD',
      credentials: 'include',
    })
    if (resp.status === 401) return 'unauthorized'
    if (resp.status === 404) return 'gone'
    if (resp.status === 410) return 'changed'
    return resp.ok ? 'ok' : 'unreachable'
  } catch {
    return 'unreachable'
  }
}

async function loadText(): Promise<void> {
  textLoading.value = true
  textError.value = ''
  try {
    const result = await fetchFileShareText(shareId.value, readToken() || undefined)
    textContent.value = result.content
    truncated.value = !!result.truncated
    maxBytes.value = Number(result.max_bytes || 0)
    if (result.file) meta.value = { ...meta.value, ...result.file }
  } catch (error: any) {
    const status = error?.response?.status
    if (status === 401) {
      writeToken('')
      phase.value = 'locked'
      return
    }
    if (status === 404) {
      markError('分享可能已被作废或已过期。')
      return
    }
    if (status === 410) {
      markError('文件已更新或已删除，旧链接不再指向同一版内容，请让分享人重新分享。')
      return
    }
    textError.value = '内容加载失败，请稍后重试'
  } finally {
    textLoading.value = false
  }
}

async function enterReady(token?: string): Promise<void> {
  if (meta.value?.share_kind === 'directory') {
    phase.value = 'ready'
    await loadDirectory('', true)
    return
  }
  if (meta.value?.preview_kind === 'text') {
    phase.value = 'ready'
    void loadText()
    return
  }
  if (isInlinePreview.value) {
    // 非文本在线预览先探测一次：文件若已被改写/删除（410），直接展示失效卡，
    // 避免 iframe 把 JSON 错误体裸渲染出来或 <img> 直接裂图。
    const probe = await probeReadable(token)
    if (probe === 'unauthorized') {
      writeToken('')
      phase.value = 'locked'
      return
    }
    if (probe === 'changed') {
      markError('文件已更新或已删除，旧链接不再指向同一版内容，请让分享人重新分享。')
      return
    }
    if (probe === 'gone') {
      markError('分享可能已被作废或已过期。')
      return
    }
    if (probe === 'unreachable') {
      markError('加载失败，请稍后重试。')
      return
    }
  }
  phase.value = 'ready'
}

async function boot(): Promise<void> {
  if (!shareId.value) {
    markError('链接地址不完整。')
    return
  }
  try {
    meta.value = await fetchFileShareMeta(shareId.value)
  } catch (error: any) {
    const status = error?.response?.status
    markError(status === 404 ? '分享可能已被作废或已过期。' : '加载失败，请稍后重试。')
    return
  }

  document.title = meta.value.file_name
    ? `${meta.value.file_name} - ${brandName.value}`
    : brandName.value

  // 分享人设了「顶栏默认收起」或处于工作台嵌入模式（?embed=1 / ?clean=1）时默认收起顶栏
  if (meta.value.viewer_ui?.header_folded || isWorkbenchEmbed.value) headerFolded.value = true
  readChromePref()
  // 收起后立刻启动「闲置自动变淡」：onMounted 里那次跑在 boot 之前，那时还是展开态，
  // `armHeaderIdleGuard` 直接返回了。少了这一句，纯净页落地后胶囊会一直亮着不淡，
  // 直到鼠标划过顶部——与顶栏默认收起的本意（沉浸看内容）相反。
  armHeaderIdleGuard()

  if (meta.value.access_mode === 'public' || meta.value.is_owner) {
    await enterReady()
    return
  }

  // 设密分享：先试上次解锁留下的令牌，失效才落回密码卡片
  const cached = readToken()
  if (cached) {
    const probe = await probeReadable(cached)
    if (probe === 'ok') {
      phase.value = 'ready'
      if (meta.value.share_kind === 'directory') {
        await enterReady()
      } else if (meta.value.preview_kind === 'text') {
        void loadText()
      }
      return
    }
    if (probe === 'changed') {
      markError('文件已更新或已删除，旧链接不再指向同一版内容，请让分享人重新分享。')
      return
    }
    if (probe === 'gone') {
      markError('分享可能已被作废或已过期。')
      return
    }
    writeToken('')
  }
  phase.value = 'locked'
}

/** 密码卡片回传的密码（卡片自己负责清空与聚焦）。 */
async function onUnlock(secret: string): Promise<void> {
  if (unlocking.value) return
  unlocking.value = true
  unlockError.value = ''
  try {
    const result = await unlockFileShare(shareId.value, secret)
    writeToken(result.token)
    // 目录分享：解锁后直接进入清单 / 首页；文本类拉文本、非文本在线预览先探测 410；
    // 不可预览的格式直接发起下载，别让访客再点一次
    if (meta.value?.share_kind === 'directory') {
      await enterReady(result.token)
    } else if (meta.value?.preview_kind === 'text') {
      phase.value = 'ready'
      void loadText()
    } else if (isInlinePreview.value) {
      await enterReady(result.token)
    } else {
      phase.value = 'ready'
      void startDownload()
    }
  } catch (error: any) {
    const status = error?.response?.status
    if (status === 404) {
      markError('分享可能已被作废或已过期。')
      return
    }
    unlockError.value = status === 429 ? '输错次数过多，请 10 分钟后再试' : '密码不正确，请重新输入'
  } finally {
    unlocking.value = false
  }
}

/**
 * 先 HEAD 探测再下载：直接点 `<a download>` 的话，一旦文件已被改写（410）或令牌过期（401），
 * 浏览器会把这个 JSON 错误页当下载内容存下来，访客只会得到一个坏文件。
 */
async function startDownload(): Promise<void> {
  downloadHint.value = ''
  // 兜底：分享人关掉下载时所有入口都不该走到这里。UI 上各处都加了 v-if，
  // 但入口分散在顶栏 / 折叠胶囊 / 更多菜单 / CSV 截断提示 / 解锁后自动下载五处，
  // 漏一处就会让访客拿到 403 的 JSON 被浏览器当成文件存下来。所以在这里再拦一次。
  if (!allowDownload.value) {
    downloadHint.value = '分享人未开放下载，可联系对方开启后再取文件'
    return
  }
  const token = readToken() || undefined
  const probe = await probeReadable(token)
  if (probe === 'unauthorized') {
    writeToken('')
    phase.value = 'locked'
    return
  }
  if (probe === 'changed') {
    markError('文件已更新或已删除，旧链接不再指向同一版内容，请让分享人重新分享。')
    return
  }
  if (probe === 'gone') {
    markError('分享可能已被作废或已过期。')
    return
  }
  if (probe === 'unreachable') {
    downloadHint.value = '暂时无法下载，请稍后重试'
    return
  }

  const link = document.createElement('a')
  link.href = downloadSharedFileUrl(shareId.value, token)
  link.rel = 'noopener'
  link.download = meta.value?.file_name || 'download'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
}

watch(
  () => [meta.value?.file_name, brandName.value, hideBrand.value] as const,
  ([fileName, brand, noBrand]) => {
    if (!meta.value) return
    // hide_brand 时标题里也不能留平台名，否则「隐藏品牌」只挡住了页面、没挡住标签页
    if (noBrand) {
      document.title = fileName || '共享文件'
      return
    }
    document.title = fileName ? `${fileName} - ${brand}` : brand
  },
  { immediate: true },
)

watch([hideFileChip, hideActionChip], () => {
  persistChromePref()
  // 隐藏后要重新排一次闲置淡出：否则下一个胶囊仍按隐藏前的计时器状态显示
  armHeaderIdleGuard()
})

watch(
  () => shareId.value,
  (next, prev) => {
    if (!next || next === prev) return
    phase.value = 'loading'
    meta.value = null
    accessToken.value = ''
    unlockError.value = ''
    errorMessage.value = ''
    downloadHint.value = ''
    textContent.value = ''
    textError.value = ''
    dirPath.value = ''
    dirEntries.value = []
    dirEntryPath.value = null
    dirTruncated.value = false
    dirTotal.value = 0
    dirLoading.value = false
    dirError.value = ''
    dirMode.value = 'list'
    dirSitePath.value = ''
    dirOpenedFromList.value = false
    dirLoadSeq += 1
    // 换分享时先回到访客本地的浏览偏好：否则 A（分享人设了收起）→ B（没设）会残留收起态
    headerFolded.value = isWorkbenchEmbed.value ? true : readHeaderFoldedPref()
    readChromePref()
    void boot()
  },
)

let cleanupPageGuard: (() => void) | null = null

onMounted(() => {
  cleanupPageGuard = installSharePageGuard()
  headerFolded.value = isWorkbenchEmbed.value ? true : readHeaderFoldedPref()
  armHeaderIdleGuard()
  window.addEventListener('mousemove', onShellMouseMove)
  document.addEventListener('click', closeMenuOnOutsideClick)
  void loadBranding()
  void boot()
})

onBeforeUnmount(() => {
  cleanupPageGuard?.()
  cleanupPageGuard = null
  if (headerIdleTimer !== null) {
    window.clearTimeout(headerIdleTimer)
    headerIdleTimer = null
  }
  window.removeEventListener('mousemove', onShellMouseMove)
  document.removeEventListener('click', closeMenuOnOutsideClick)
})
</script>

<style scoped>
/* 分享页固定浅色：公开链接不跟随访客的系统主题，避免深色下 Markdown 对比度失控 */
:deep(.markdown-body) {
  color: #1f2937;
  word-break: break-word;
}
:deep(.markdown-body table) {
  width: 100%;
  border-collapse: collapse;
}
:deep(.markdown-body th),
:deep(.markdown-body td) {
  border: 1px solid #e5e7eb;
  padding: 6px 10px;
  font-size: 12px;
}

.share-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1.5px 7px;
  border: 1px solid #e5e9f0;
  border-radius: 999px;
  background: #fbfcfe;
  color: #6b7280;
  font-size: 10.5px;
  font-weight: 700;
}
.share-chip-warn {
  border-color: #fde68a;
  background: #fffbeb;
  color: #b45309;
}

.share-tool {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  height: 28px;
  padding: 0 8px;
  border: 1px solid #e5e9f0;
  border-radius: 8px;
  background: #fff;
  color: #6b7280;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
}
.share-tool-icon {
  width: 28px;
  padding: 0;
}
.share-tool:hover {
  border-color: #1677ff;
  color: #0958d9;
}
.share-tool-on {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}

/* 顶部条「更多」菜单项：与 share-tool 的胶囊按钮区分开，做成整行可点 */
.share-menu-item {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 7px;
  padding: 6px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  font-size: 11.5px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}
.share-menu-item:hover {
  background: #f1f5f9;
}

@media print {
  .share-tool {
    display: none !important;
  }
}
</style>
