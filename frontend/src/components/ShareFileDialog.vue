<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[1300] flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      :aria-label="isDirectoryShare ? '分享目录' : '分享文件'"
      @click.self="close"
    >
      <!--
        容器三件套（max-h-80vh + 内容区滚动 + 底部不滚）是「创建分享永远点得到」的**唯一**保证：
        折叠与 chips 只是让常见屏不用滚，1366×768 这类矮屏仍会溢出。
      -->
      <div class="flex max-h-[80vh] w-full max-w-[520px] flex-col overflow-hidden rounded-2xl border border-white/60 bg-white shadow-2xl">
        <!-- 加载态：打开弹窗查询这个文件已有分享时的轻量骨架，避免先闪表单再跳列表 -->
        <template v-if="viewMode === 'loading'">
          <div class="flex items-start gap-2.5 border-b border-gray-100 px-5 pt-4 pb-3">
            <div class="min-w-0">
              <h3 class="text-[15px] font-extrabold text-gray-900">{{ isDirectoryShare ? '分享目录' : '分享文件' }}</h3>
              <p class="mt-1 line-clamp-1 text-[11.5px] leading-relaxed text-gray-400">
                {{ fileName || '正在读取已有分享…' }}
              </p>
            </div>
            <button class="ml-auto text-gray-400 hover:text-gray-600" aria-label="关闭" @click="close">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>
          <div class="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-5 py-4">
            <div class="h-4 w-44 animate-pulse rounded bg-gray-100"></div>
            <div class="h-[112px] animate-pulse rounded-xl bg-gray-100"></div>
            <div class="h-[104px] animate-pulse rounded-xl bg-gray-100"></div>
          </div>
        </template>

        <!-- 结果态：创建成功后的链接 / 密码 / 二维码（沿用改造前的视觉，只多一个「查看全部记录」入口） -->
        <template v-else-if="viewMode === 'result' && result">
          <div class="min-h-0 flex-1 overflow-y-auto px-5 pt-6 pb-3">
            <div class="text-center">
              <div class="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-full bg-emerald-500/10 text-emerald-600">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6">
                  <path d="M4.5 12.5l5 5 10-11" />
                </svg>
              </div>
              <h3 class="text-[15px] font-extrabold text-gray-900">分享已创建</h3>
              <p class="mt-1.5 text-[11.5px] text-gray-400">
                点「复制分享信息」一次带走文件名、链接和密码，对方打开后输入密码即可下载
              </p>
            </div>

            <!-- 二维码只编码链接：把密码也编进去等于谁扫码谁就能下 -->
            <div v-if="qrDataUrl" class="mt-3 flex flex-col items-center gap-1.5">
              <img
                :src="qrDataUrl"
                alt="分享链接二维码"
                class="h-[132px] w-[132px] rounded-lg border border-gray-200 bg-white p-1"
              />
              <p class="text-[10.5px] text-gray-400">
                {{ result.secret ? '手机扫码打开后仍需输入密码' : '手机扫码即可下载' }}
              </p>
            </div>

            <div class="mt-2 flex items-center gap-2 rounded-[10px] border border-gray-200 bg-gray-50/70 px-2.5 py-2">
              <span class="w-11 shrink-0 text-[10px] font-extrabold tracking-wider text-gray-400">链接</span>
              <span class="min-w-0 flex-1 truncate text-[11.5px] text-gray-700">{{ result.url }}</span>
              <button
                class="shrink-0 rounded-md border border-primary/30 px-2 py-1 text-[11px] font-bold text-primary"
                :aria-label="copied === 'url' ? '链接已复制' : '复制链接'"
                @click="copy(result.url)"
              >
                {{ copied === 'url' ? '已复制' : '复制' }}
              </button>
            </div>
            <div v-if="result.secret" class="mt-2 flex items-center gap-2 rounded-[10px] border border-gray-200 bg-gray-50/70 px-2.5 py-2">
              <span class="w-11 shrink-0 text-[10px] font-extrabold tracking-wider text-gray-400">密码</span>
              <span class="min-w-0 flex-1 truncate font-mono text-[12px] font-bold tracking-[0.16em] text-gray-800">{{ result.secret }}</span>
              <button
                class="shrink-0 rounded-md border border-primary/30 px-2 py-1 text-[11px] font-bold text-primary"
                :aria-label="copied === 'secret' ? '密码已复制' : '复制密码'"
                @click="copy(result.secret, 'secret')"
              >
                {{ copied === 'secret' ? '已复制' : '复制' }}
              </button>
            </div>
          </div>

          <div class="flex shrink-0 flex-wrap items-center gap-2 border-t border-gray-100 bg-slate-50/60 px-5 py-3">
            <span class="text-[10.5px] text-gray-500">{{ resultExpiryHint }}</span>
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-[11.5px] font-semibold text-gray-600 hover:bg-gray-50"
              @click="goList"
            >
              查看全部记录 ({{ displayRows.length }})
            </button>
            <div class="ml-auto flex items-center gap-1.5">
              <button class="rounded-lg px-2.5 py-1.5 text-[11.5px] font-semibold text-gray-500 hover:bg-gray-100" @click="openPreview">
                打开试试
              </button>
              <button
                class="rounded-lg bg-primary px-3 py-1.5 text-[11.5px] font-bold text-white shadow-sm"
                :aria-label="copied === 'all' ? '分享信息已复制' : '复制分享信息'"
                @click="copyShareInfo"
              >
                {{ copied === 'all' ? '已复制' : '复制分享信息' }}
              </button>
              <button class="rounded-lg px-2.5 py-1.5 text-[11.5px] font-semibold text-gray-500 hover:bg-gray-100" @click="close">
                完成
              </button>
            </div>
          </div>
        </template>

        <!-- 列表态：这个文件已有生效中的分享，先让用户复用，而不是甩一个新建表单 -->
        <template v-else-if="viewMode === 'list'">
          <div class="flex shrink-0 items-start gap-2.5 border-b border-gray-100 px-5 pt-4 pb-3">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <h3 class="text-[15px] font-extrabold text-gray-900">{{ isDirectoryShare ? '分享目录' : '分享文件' }}</h3>
                <span
                  v-if="activeRows.length > 0"
                  class="rounded-md bg-emerald-50 px-1.5 py-0.5 text-[10.5px] font-bold text-emerald-700"
                >
                  {{ activeRows.length }} 条生效中
                </span>
              </div>
              <p class="mt-1 flex items-center gap-1.5 text-[11.5px] leading-relaxed text-gray-500">
                <span class="max-w-[300px] truncate font-semibold text-gray-700">{{ fileName }}</span>
                <span v-if="fileSizeLabel">· {{ fileSizeLabel }}</span>
              </p>
              <p
                v-if="isHtmlFile && !isDirectoryShare && !isWorkspaceRootFile"
                class="mt-1 rounded-md bg-amber-50 px-2 py-1 text-[10.5px] font-semibold leading-relaxed text-amber-700"
              >
                HTML 页面：分享后同目录（含子目录）下的 css / js / json / 图片 / 其它 html 等静态资源也会对访客公开（密码分享需先解锁）
              </p>
              <p
                v-else-if="isHtmlFile && !isDirectoryShare && isWorkspaceRootFile"
                class="mt-1 rounded-md bg-slate-100 px-2 py-1 text-[10.5px] font-medium leading-relaxed text-slate-600"
              >
                当前 HTML 位于工作区根目录，出于安全限制仅支持单文件预览（不会公开同目录其他文件）；如需整站资源预览请移入子目录后再分享
              </p>
            </div>
            <button class="ml-auto text-gray-400 hover:text-gray-600" aria-label="关闭" @click="close">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto px-5 py-3">
            <!-- 有生效链接 → 卡片列表；只剩历史 → 空态 + 新建入口（历史折叠区在下面） -->
            <template v-if="activeRows.length > 0">
              <div class="mb-2.5 flex items-center gap-1.5 text-[11.5px] text-gray-500">
                <span class="inline-block h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                <span>{{ isDirectoryShare ? '当前目录已有' : '当前文件已有' }} <b class="text-gray-700">{{ activeRows.length }}</b> 条生效中的分享，可直接复制复用</span>
              </div>

              <div class="space-y-2.5">
                <div
                  v-for="(item, index) in activeRows"
                  :key="item.share_id"
                  class="rounded-xl border p-3 transition-colors"
                  :class="index === 0 && contentModeOf(item) === 'live'
                    ? 'border-blue-200 bg-gradient-to-b from-blue-50/40 to-white'
                    : 'border-gray-200 bg-white'"
                >
                  <div class="flex flex-wrap items-center justify-between gap-1.5">
                    <div class="flex flex-wrap items-center gap-1">
                      <span class="rounded-md bg-emerald-50 px-1.5 py-0.5 text-[10.5px] font-bold text-emerald-700">生效中</span>
                      <span class="rounded-md bg-gray-100 px-1.5 py-0.5 text-[10.5px] font-bold text-gray-600">
                        {{ item.access_mode === 'secret' ? '🔑 密钥访问' : '🌐 公开链接' }}
                      </span>
                      <span
                        class="rounded-md px-1.5 py-0.5 text-[10.5px] font-bold"
                        :class="contentModeOf(item) === 'live'
                          ? 'border border-blue-100 bg-blue-50 text-blue-700'
                          : 'bg-gray-100 text-gray-600'"
                        :title="contentModeOf(item) === 'live'
                          ? '对方每次打开都取源文件最新内容，你保存后他刷新就能看到'
                          : '内容冻结在这个链接创建的那一刻'"
                      >
                        {{ contentModeOf(item) === 'live' ? '实时跟随' : '快照' }}
                      </span>
                      <!-- 源文件状态：只在快照下有意义，实时永远跟最新所以不打标 -->
                      <span
                        v-if="showsSourceMissing(item)"
                        class="rounded-md border border-red-200 bg-red-50 px-1.5 py-0.5 text-[10.5px] font-bold text-red-600"
                        title="源文件已删除或移出工作区，对方现在打开会得到「文件不存在」，建议作废后重新分享"
                      >
                        源文件已不存在
                      </span>
                      <span
                        v-else-if="showsStaleSnapshot(item)"
                        class="rounded-md border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-700"
                        title="源文件在这个链接创建后被改动过：对方现在打开会看到「文件已更新，需重新分享」；点下面的「改为实时跟随」或新建一条分享即可"
                      >
                        源文件已更新
                      </span>
                      <span
                        v-if="hiddenViewerLabels(item).length > 0"
                        class="rounded-md border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[10px] font-bold text-violet-700"
                        :title="`访客页隐藏了 ${hiddenViewerLabels(item).length} 项：${hiddenViewerLabels(item).join('、')}`"
                      >
                        纯净页
                      </span>
                      <span
                        v-if="item.watermark_enabled !== false"
                        class="rounded-md border border-gray-200 bg-gray-50 px-1.5 py-0.5 text-[10px] font-semibold text-gray-500"
                        title="访客页平铺查看时间与分享人账号，防止截屏外泄"
                      >
                        水印
                      </span>
                    </div>
                    <span class="text-[10.5px] text-gray-400">{{ formatTime(item.created_at) }} 创建</span>
                  </div>

                  <p class="mt-1.5 text-[11px] text-gray-500">
                    {{ rowExpiryText(item) }}
                    · 已打开 <b class="text-gray-700">{{ item.view_count ?? 0 }}</b> 次
                    · 下载 <b class="text-gray-700">{{ item.download_count ?? 0 }}</b> 次
                    <template v-if="item.last_viewed_at">（最近 {{ relativeTime(item.last_viewed_at) }}）</template>
                  </p>

                  <!-- 链接与密码紧凑槽：点密码即复制，密码回显不了时明确提示并禁掉一键复制 -->
                  <div class="mt-2 flex items-center gap-1.5 rounded-lg border border-gray-100 bg-slate-50/90 px-2.5 py-1.5">
                    <span class="min-w-0 flex-1 truncate font-mono text-[11px] text-gray-600" :title="item.url">{{ item.url }}</span>
                    <button
                      v-if="item.access_mode === 'secret' && item.secret"
                      type="button"
                      class="inline-flex shrink-0 items-center gap-1 rounded-md border border-gray-200 bg-white px-2 py-0.5 font-mono text-[11px] font-bold tracking-[0.06em] text-gray-800 hover:border-primary/40 hover:text-primary"
                      title="点击复制访问密码"
                      @click="copyRowSecret(item)"
                    >
                      <span class="font-sans text-[10px] font-semibold tracking-normal text-gray-400">密码</span>
                      <span>{{ copiedRowKey === `pwd:${item.share_id}` ? '已复制' : item.secret }}</span>
                    </button>
                    <span
                      v-else-if="isSecretUnavailable(item)"
                      class="shrink-0 rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700"
                      title="加密密钥已轮换，旧分享密码无法回显，建议新建一条分享"
                    >
                      密码不可回显
                    </span>
                  </div>

                  <!-- 行内作废二次确认 -->
                  <div
                    v-if="confirmRevokeId === item.share_id"
                    class="mt-2 flex items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5"
                  >
                    <span class="text-[11px] font-bold text-red-600">作废后链接立即失效，无法恢复</span>
                    <span class="flex gap-1.5">
                      <button
                        type="button"
                        class="rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-semibold text-gray-600"
                        :disabled="revokingId === item.share_id"
                        @click="confirmRevokeId = ''"
                      >
                        取消
                      </button>
                      <button
                        type="button"
                        class="rounded-md border border-red-200 bg-white px-2 py-1 text-[11px] font-bold text-red-600 disabled:opacity-50"
                        :disabled="revokingId === item.share_id"
                        @click="revokeRow(item.share_id)"
                      >
                        {{ revokingId === item.share_id ? '作废中…' : '确认作废' }}
                      </button>
                    </span>
                  </div>

                  <!-- 卡片操作栏 -->
                  <div v-else class="mt-2 flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      class="rounded-md border border-primary/25 bg-primary/5 px-2.5 py-1 text-[11px] font-bold text-primary hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="isSecretUnavailable(item)"
                      :title="isSecretUnavailable(item) ? '密码无法回显，一键复制会漏掉密码，请改用「仅链接」或新建分享' : '一次复制文件名、链接与密码'"
                      @click="copyRowInfo(item)"
                    >
                      {{ copiedRowKey === `all:${item.share_id}` ? '✓ 已复制分享信息' : '复制分享信息' }}
                    </button>
                    <button
                      type="button"
                      class="rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50"
                      @click="copyRowUrl(item)"
                    >
                      {{ copiedRowKey === `url:${item.share_id}` ? '✓ 已复制' : '仅链接' }}
                    </button>
                    <button
                      type="button"
                      class="rounded-md border border-gray-200 bg-white px-2 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50"
                      @click="toggleRowQr(item)"
                    >
                      {{ qrOpenId === item.share_id ? '收起码' : '二维码' }}
                    </button>
                    <button
                      v-if="showsStaleSnapshot(item)"
                      type="button"
                      class="rounded-md border border-amber-200 bg-amber-50 px-2 py-1 text-[11px] font-bold text-amber-700 hover:bg-amber-100/70 disabled:opacity-50"
                      :disabled="switchingModeId === item.share_id"
                      title="改成实时后对方就能看到最新内容，不用重新发一条链接"
                      @click="switchRowToLive(item)"
                    >
                      {{ switchingModeId === item.share_id ? '切换中…' : '改为实时跟随' }}
                    </button>
                    <div class="ml-auto flex items-center gap-1.5">
                      <button
                        type="button"
                        class="rounded-md px-2 py-1 text-[11px] font-semibold text-gray-500 hover:bg-gray-100"
                        @click="openRowPreview(item)"
                      >
                        打开
                      </button>
                      <button
                        type="button"
                        class="rounded-md border border-red-200 bg-red-50/70 px-2 py-1 text-[11px] font-bold text-red-600 hover:bg-red-100/70"
                        @click="confirmRevokeId = item.share_id"
                      >
                        作废
                      </button>
                    </div>
                  </div>

                  <!-- 行内二维码展开区（同样只编码链接，不含密码） -->
                  <div
                    v-if="qrOpenId === item.share_id"
                    class="mt-2.5 flex items-center gap-3 rounded-lg border border-gray-200 bg-slate-50 px-3 py-2.5"
                  >
                    <img
                      v-if="qrCache[item.share_id]"
                      :src="qrCache[item.share_id]"
                      alt="分享链接二维码"
                      class="h-[78px] w-[78px] shrink-0 rounded-md border border-gray-200 bg-white p-1"
                    />
                    <div
                      v-else-if="qrFailed[item.share_id]"
                      class="grid h-[78px] w-[78px] shrink-0 place-items-center rounded-md border border-dashed border-gray-300 bg-white px-2 text-center text-[10px] leading-snug text-gray-400"
                    >
                      二维码生成失败
                    </div>
                    <div
                      v-else
                      class="grid h-[78px] w-[78px] shrink-0 place-items-center rounded-md border border-gray-200 bg-white text-[10px] text-gray-400"
                    >
                      生成中…
                    </div>
                    <div class="min-w-0 text-[11px] leading-relaxed text-gray-500">
                      <div class="font-bold text-gray-800">扫码打开该链接</div>
                      <p v-if="item.secret" class="mt-0.5">
                        手机扫码后需输入密码 <code class="font-mono font-bold text-gray-800">{{ item.secret }}</code>
                      </p>
                      <p v-else-if="isSecretUnavailable(item)" class="mt-0.5 text-amber-700">
                        该链接为密钥分享且密码不可回显，建议新建分享
                      </p>
                      <p v-else class="mt-0.5">公开链接，手机扫码即可直接打开</p>
                      <p class="mt-0.5 text-[10px] text-gray-400">二维码仅编码链接本身，不含密码</p>
                    </div>
                  </div>
                </div>
              </div>
            </template>
            <div v-else class="px-3 py-6 text-center">
              <div class="mx-auto mb-2 grid h-10 w-10 place-items-center rounded-xl bg-gray-100 text-gray-400">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M10 13a4.5 4.5 0 006.4 0l2.2-2.2a4.5 4.5 0 00-6.4-6.4L10.9 5.7" />
                  <path d="M14 11a4.5 4.5 0 00-6.4 0l-2.2 2.2a4.5 4.5 0 006.4 6.4l1.3-1.3" />
                </svg>
              </div>
              <p class="text-[12.5px] font-bold text-gray-700">当前没有生效中的分享</p>
              <p class="mt-1 text-[11px] text-gray-400">之前的分享已过期或作废，可创建一条新的独立链接</p>
              <button
                type="button"
                class="mt-3 rounded-lg bg-primary px-3.5 py-1.5 text-[12px] font-semibold text-white"
                @click="goCreate"
              >
                + 新建分享
              </button>
            </div>

            <div
              v-if="staleActiveRows.length > 0"
              class="mt-2.5 flex items-start gap-1.5 rounded-[9px] border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-800"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="mt-0.5 shrink-0">
                <circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16.5v.5" />
              </svg>
              <span>
                有 <b>{{ staleActiveRows.length }}</b> 条<b>快照</b>链接的源文件已被改动，对方现在打开会看到「文件已更新，请重新分享」。
                要么把该链接<b>改为实时跟随</b>，要么点右下角<b>新建分享</b>重新冻结一份。
              </span>
            </div>

            <!-- 历史（已过期 / 已作废）默认折叠：它们只用来查账，不该占着列表的注意力 -->
            <div v-if="inactiveRows.length > 0" class="mt-3">
              <button
                type="button"
                class="flex w-full items-center justify-between rounded-lg border border-dashed border-gray-200 bg-slate-50/80 px-3 py-2 text-[11.5px] font-semibold text-gray-500 hover:bg-slate-100/80"
                :aria-expanded="showInactive"
                @click="showInactive = !showInactive"
              >
                <span>{{ inactiveRows.length }} 条历史链接（已过期 / 已作废）</span>
                <span>{{ showInactive ? '收起 ▴' : '展开 ▾' }}</span>
              </button>
              <div v-if="showInactive" class="mt-2 space-y-2">
                <div
                  v-for="item in inactiveRows"
                  :key="item.share_id"
                  class="rounded-xl border border-dashed border-gray-200 bg-gray-50/70 p-2.5 opacity-85"
                >
                  <div class="flex flex-wrap items-center justify-between gap-1">
                    <div class="flex flex-wrap items-center gap-1">
                      <span
                        class="rounded-md px-1.5 py-0.5 text-[10px] font-bold"
                        :class="item.state === 'expired' ? 'bg-amber-50 text-amber-700' : 'bg-gray-200/70 text-gray-500'"
                      >
                        {{ item.state === 'expired' ? '已过期' : '已作废' }}
                      </span>
                      <span class="rounded-md bg-gray-100 px-1.5 py-0.5 text-[10px] font-bold text-gray-500">
                        {{ item.access_mode === 'secret' ? '🔑 密钥' : '🌐 公开' }}
                      </span>
                      <span class="rounded-md bg-gray-100 px-1.5 py-0.5 text-[10px] font-semibold text-gray-500">
                        {{ contentModeOf(item) === 'live' ? '实时跟随' : '快照' }}
                      </span>
                    </div>
                    <span class="text-[10.5px] text-gray-400">{{ formatTime(item.created_at) }} 创建</span>
                  </div>
                  <p class="mt-1 text-[10.5px] text-gray-400">
                    {{ rowExpiryText(item) }} · 累计打开 {{ item.view_count ?? 0 }} 次 · 下载 {{ item.download_count ?? 0 }} 次
                  </p>
                </div>
              </div>
            </div>
          </div>

          <div class="flex shrink-0 flex-wrap items-center gap-2 border-t border-gray-100 bg-slate-50/60 px-5 py-3">
            <span class="text-[10.5px] text-gray-400">同一个{{ isDirectoryShare ? '目录' : '文件' }}可以有多条链接，分别用于不同对象</span>
            <div class="ml-auto flex gap-2">
              <button class="rounded-lg px-3 py-1.5 text-[12px] font-semibold text-gray-500 hover:bg-gray-100" @click="close">
                关闭
              </button>
              <button
                type="button"
                class="rounded-lg bg-primary px-3.5 py-1.5 text-[12px] font-semibold text-white shadow-sm hover:opacity-95"
                @click="goCreate"
              >
                + 新建分享
              </button>
            </div>
          </div>
        </template>

        <!-- 配置态（新建分享）：核心四项留在外面，水印与访客页展示收进「更多设置」 -->
        <template v-else>
          <div class="flex shrink-0 items-start gap-2.5 px-5 pt-4 pb-3">
            <div class="min-w-0">
              <button
                v-if="displayRows.length > 0"
                type="button"
                class="mb-2 inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50"
                :disabled="submitting"
                @click="goList"
              >
                ← 返回已有分享 ({{ activeRows.length > 0 ? `${activeRows.length} 生效` : `${inactiveRows.length} 历史` }})
              </button>
              <h3 class="text-[15px] font-extrabold text-gray-900">
                {{ displayRows.length > 0 ? (isDirectoryShare ? '新建目录分享' : '新建文件分享') : (isDirectoryShare ? '分享目录' : '分享文件') }}
              </h3>
              <p class="mt-1 flex items-center gap-1.5 text-[11.5px] leading-relaxed text-gray-500">
                <span class="max-w-[300px] truncate font-semibold text-gray-700">{{ fileName }}</span>
                <span v-if="fileSizeLabel">· {{ fileSizeLabel }}</span>
              </p>
              <p
                v-if="isHtmlFile && !isDirectoryShare && !isWorkspaceRootFile"
                class="mt-1 rounded-md bg-amber-50 px-2 py-1 text-[10.5px] font-semibold leading-relaxed text-amber-700"
              >
                HTML 页面：分享后同目录（含子目录）下的 css / js / json / 图片 / 其它 html 等静态资源也会对访客公开（密码分享需先解锁）
              </p>
              <p
                v-else-if="isHtmlFile && !isDirectoryShare && isWorkspaceRootFile"
                class="mt-1 rounded-md bg-slate-100 px-2 py-1 text-[10.5px] font-medium leading-relaxed text-slate-600"
              >
                当前 HTML 位于工作区根目录，出于安全限制仅支持单文件预览（不会公开同目录其他文件）；如需整站资源预览请移入子目录后再分享
              </p>
            </div>
            <button
              class="ml-auto rounded-md p-1 text-gray-400 hover:bg-gray-100 disabled:opacity-40"
              :disabled="submitting"
              aria-label="关闭"
              @click="close"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto px-5 pb-1">
            <!-- 列表加载失败降级提示：绝不因为列表挂了就阻断创建 -->
            <div
              v-if="listError"
              class="mb-3 flex items-center justify-between gap-2 rounded-[9px] border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-800"
            >
              <span>{{ listError }}</span>
              <button type="button" class="shrink-0 font-bold text-primary hover:underline" @click="loadExistingShares">
                重试
              </button>
            </div>
            <!-- 「该文件曾有 N 条分享（均已失效）」这条提示已删除：顶部那颗
                 「← 返回已有分享（N 历史）」说的就是同一件事，两条并排既重复又白占一行
                 （正是它把「更多设置」挤出可视区的）。历史入口仍然只有顶部那一处，不会丢。 -->
            <div class="text-[11.5px] font-bold text-gray-700">访问方式</div>
            <div class="mt-2 grid grid-cols-2 gap-2">
              <button
                v-for="option in ACCESS_OPTIONS"
                :key="option.value"
                type="button"
                class="rounded-[11px] border px-2.5 py-2 text-left transition-colors"
                :class="accessMode === option.value
                  ? 'border-primary bg-primary/5 ring-1 ring-primary/25'
                  : 'border-gray-200 hover:border-gray-300'"
                :aria-pressed="accessMode === option.value"
                @click="accessMode = option.value"
              >
                <span class="flex items-center gap-1.5 text-[12.5px] font-bold text-gray-800">
                  <span
                    class="grid h-3.5 w-3.5 place-items-center rounded-full border"
                    :class="accessMode === option.value ? 'border-primary' : 'border-gray-300'"
                  >
                    <span v-if="accessMode === option.value" class="h-1.5 w-1.5 rounded-full bg-primary"></span>
                  </span>
                  {{ option.label }}
                </span>
                <span class="mt-1 block pl-5 text-[10.5px] leading-snug text-gray-400">{{ option.desc }}</span>
              </button>
            </div>

            <template v-if="accessMode === 'secret'">
              <div class="mt-3 flex items-center gap-1.5 text-[11.5px] font-bold text-gray-700">
                访问密码
                <span class="font-medium text-gray-400">可自动生成，也可以自己改</span>
              </div>
              <div class="mt-2 flex gap-2">
                <input
                  v-model="secret"
                  type="text"
                  maxlength="32"
                  aria-label="访问密码"
                  class="h-9 min-w-0 flex-1 rounded-[9px] border border-gray-200 px-2.5 font-mono text-[13px] tracking-[0.14em] text-gray-800 outline-none focus:border-primary"
                  @input="errorMessage = ''"
                />
                <button
                  type="button"
                  class="h-9 shrink-0 rounded-lg border border-gray-200 px-3 text-[12px] font-semibold text-gray-600 hover:bg-gray-50"
                  @click="secret = generateShareSecret()"
                >
                  换一个
                </button>
              </div>
            </template>

            <div class="mt-3 text-[11.5px] font-bold text-gray-700">有效期</div>
            <div
              class="mt-2 flex flex-wrap gap-1.5"
              role="group"
              aria-label="有效期，可选 1 小时、24 小时、7 天、30 天、永久，也可按小时或天数自定义"
            >
              <button
                v-for="preset in EXPIRY_PRESETS"
                :key="preset.value"
                type="button"
                class="h-[30px] rounded-lg border px-2.5 text-[12px] font-semibold"
                :class="isPresetActive(preset.value)
                  ? 'border-primary bg-primary text-white'
                  : 'border-gray-200 text-gray-700 hover:border-gray-300'"
                :aria-pressed="isPresetActive(preset.value)"
                @click="selectPreset(preset.value)"
              >
                {{ preset.label }}
              </button>
              <!-- 「自定义」收成预设行的最后一个 pill：不点它时省掉一整行输入框 -->
              <button
                type="button"
                class="h-[30px] rounded-lg border px-2.5 text-[12px] font-semibold"
                :class="isCustomExpiry
                  ? 'border-primary bg-primary text-white'
                  : 'border-gray-200 text-gray-700 hover:border-gray-300'"
                :aria-pressed="isCustomExpiry"
                @click="selectCustomExpiry"
              >
                自定义
              </button>
            </div>
            <div v-if="isCustomExpiry" class="mt-2 flex items-center gap-1.5">
              <input
                v-model.number="customValue"
                type="number"
                min="1"
                placeholder="自定义"
                aria-label="自定义有效期数值"
                class="h-8 w-[84px] rounded-lg border border-primary/60 px-2 text-[12.5px] outline-none focus:border-primary"
                @input="errorMessage = ''"
              />
              <select
                v-model="customUnit"
                aria-label="自定义有效期单位"
                class="h-8 rounded-lg border border-gray-200 px-2 text-[12.5px] outline-none focus:border-primary"
              >
                <option value="hour">小时</option>
                <option value="day">天</option>
              </select>
            </div>

            <div v-if="shareKind !== 'directory'" class="mt-3 flex items-center gap-1.5 text-[11.5px] font-bold text-gray-700">
              内容模式
              <span class="rounded-md border border-blue-100 bg-blue-50 px-1 py-0.5 text-[9.5px] font-extrabold tracking-wide text-blue-700">新增</span>
              <span class="font-medium text-gray-400">决定对方打开时看到哪一版内容</span>
            </div>
            <div v-if="shareKind !== 'directory'" class="mt-2 grid grid-cols-2 gap-2">
              <button
                v-for="option in CONTENT_MODE_OPTIONS"
                :key="option.value"
                type="button"
                class="rounded-[11px] border px-2.5 py-2 text-left transition-colors"
                :class="contentMode === option.value
                  ? 'border-primary bg-primary/5 ring-1 ring-primary/25'
                  : 'border-gray-200 hover:border-gray-300'"
                :aria-pressed="contentMode === option.value"
                @click="contentMode = option.value"
              >
                <span class="flex items-center gap-1.5 text-[12.5px] font-bold text-gray-800">
                  <span
                    class="grid h-3.5 w-3.5 place-items-center rounded-full border"
                    :class="contentMode === option.value ? 'border-primary' : 'border-gray-300'"
                  >
                    <span v-if="contentMode === option.value" class="h-1.5 w-1.5 rounded-full bg-primary"></span>
                  </span>
                  {{ option.label }}
                </span>
                <span class="mt-1 block pl-5 text-[10.5px] leading-snug text-gray-400">{{ option.desc }}</span>
              </button>
            </div>
            <p v-if="isDirectoryShare" class="mt-3 rounded-lg border border-blue-100 bg-blue-50/60 px-2.5 py-1.5 text-[11px] leading-relaxed text-blue-700">
              目录分享固定实时：访客总是看到目录里的最新文件；有 index.html 时优先打开它，否则显示文件清单。
            </p>

            <!-- 与内容模式无关的那条提醒：文件名像业务数据时再确认一次，不命中就完全不渲染 -->
            <p
              v-if="isSensitiveName"
              class="mt-2 flex items-start gap-1.5 rounded-[9px] border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-800"
            >
              <span aria-hidden="true">⚠</span>
              <span>文件名看着像业务数据，请确认对方可以拿到这份内容。</span>
            </p>



            <p v-if="errorMessage" class="mt-2 text-[11px] font-semibold text-red-500">{{ errorMessage }}</p>
          </div>
          <!-- 「更多设置」整块固定在滚动区**之外**：它原先放在滚动区末尾，
               表单稍长（多一条历史提示/屏幕矮一点）就滚出可视区，用户根本不知道
               下面还有设置可选——原型里量出 575px 也好、加 80vh 兜底也好，
               挡不住「看不见 = 不存在」。现在它常驻在底部操作栏上方，展开内容也在
               这里，展开后滚动区自动缩小，不会再出现「点了才发现在屏幕外」。 -->
          <div class="shrink-0 border-t border-gray-100 px-5 pb-2 pt-2">
            <!-- 关了下载 + 格式不可在线预览 = 访客拿不到内容。放在固定区（滚动区之外）而不是
                 设置面板里：选「纯净页」预设就会同时关掉下载，折叠着也必须在点创建前看见。 -->
            <p
              v-if="downloadBlockedWithoutPreview"
              class="mb-2 flex items-start gap-1.5 rounded-[9px] border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-800"
            >
              <span aria-hidden="true">⚠</span>
              <span>
                这个格式（{{ fileNameExt.replace('.', '').toUpperCase() }}）无法在浏览器里预览，当前又关闭了下载：
                访客打开链接拿不到任何内容。
                <button
                  type="button"
                  class="font-semibold underline decoration-amber-400 underline-offset-2"
                  @click="viewerOptions = { ...viewerOptions, allow_download: true }"
                >开启下载</button>
                或换成可在线查看的格式。
              </span>
            </p>
            <!-- 更多设置：默认收起，标题行右侧给出当前状态摘要（收起时也能看清配了什么） -->
            <button
              type="button"
              class="flex w-full items-center gap-2 rounded-[10px] border border-gray-200 bg-gray-50/70 px-3 py-2 text-left transition-colors hover:border-gray-300 hover:bg-gray-50"
              :aria-expanded="moreOpen"
              aria-controls="share-file-more-settings"
              @click="moreOpen = !moreOpen"
            >
              <span class="shrink-0 text-[11.5px] font-bold text-gray-700">更多设置</span>
              <span class="min-w-0 flex-1 truncate text-[10.5px] text-gray-400">{{ moreSummary }}</span>
              <span class="shrink-0 text-gray-400 transition-transform" :class="moreOpen ? 'rotate-180' : ''">
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3">
                  <path d="M6 9l6 6 6-6" />
                </svg>
              </span>
            </button>

            <div
              v-if="moreOpen"
              id="share-file-more-settings"
              class="mt-2 max-h-[38vh] overflow-y-auto rounded-[10px] border border-gray-200 bg-white px-3 py-2.5"
            >
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="shrink-0 text-[10.5px] text-gray-400">预设</span>
                <button
                  v-for="preset in VIEWER_PRESETS"
                  :key="preset.value"
                  type="button"
                  class="rounded-lg border px-2 py-0.5 text-[11px] font-bold"
                  :class="viewerPreset === preset.value
                    ? 'border-primary bg-primary text-white'
                    : 'border-gray-200 text-gray-600 hover:border-gray-300'"
                  :aria-pressed="viewerPreset === preset.value"
                  @click="applyViewerPreset(preset.value)"
                >
                  {{ preset.label }}
                </button>
                <!-- 「自定义」只是状态显示：改动下面任一 chip 会自动落到自定义 -->
                <span
                  class="rounded-lg border px-2 py-0.5 text-[11px] font-bold"
                  :class="viewerPreset === 'custom'
                    ? 'border-primary bg-primary text-white'
                    : 'border-dashed border-gray-200 text-gray-400'"
                  title="改动下面任一项后会自动切到自定义"
                >
                  自定义
                </span>
              </div>

              <div class="mt-2">
                <p class="mb-1 text-[10.5px] text-gray-400">页面上显示什么（点亮 = 显示）</p>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="chip in VIEWER_CHIPS_INFO"
                    :key="chip.key"
                    type="button"
                    class="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-bold transition-colors"
                    :class="isChipVisible(chip)
                      ? 'border-primary/40 bg-primary/5 text-primary'
                      : 'border-gray-200 bg-white text-gray-400 hover:border-gray-300'"
                    :aria-pressed="isChipVisible(chip)"
                    :title="chip.title"
                    @click="toggleViewerChip(chip)"
                  >
                    <span class="text-[9px]" aria-hidden="true">{{ isChipVisible(chip) ? '✓' : '·' }}</span>
                    {{ chip.label }}
                  </button>
                </div>
              </div>

              <div class="mt-2">
                <p class="mb-1 text-[10.5px] text-gray-400">其他</p>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="chip in VIEWER_CHIPS_EXTRA"
                    :key="chip.key"
                    type="button"
                    class="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-bold transition-colors"
                    :class="isChipVisible(chip)
                      ? 'border-primary/40 bg-primary/5 text-primary'
                      : 'border-gray-200 bg-white text-gray-400 hover:border-gray-300'"
                    :aria-pressed="isChipVisible(chip)"
                    :title="chip.title"
                    @click="toggleViewerChip(chip)"
                  >
                    <span class="text-[9px]" aria-hidden="true">{{ isChipVisible(chip) ? '✓' : '·' }}</span>
                    {{ chip.label }}
                  </button>
                  <!--
                    水印不是 viewer_options 的一项（它保护分享人，与「别暴露我是谁」是两件事），
                    所以单独用 role="switch" 表达开关状态，且点它不把预设改成「自定义」。
                  -->
                  <button
                    type="button"
                    role="switch"
                    :aria-checked="watermarkEnabled"
                    aria-label="页面水印"
                    class="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-bold transition-colors"
                    :class="watermarkEnabled
                      ? 'border-primary/40 bg-primary/5 text-primary'
                      : 'border-gray-200 bg-white text-gray-400 hover:border-gray-300'"
                    title="在分享页平铺查看时间与分享人账号，防止截屏外泄"
                    @click="watermarkEnabled = !watermarkEnabled"
                  >
                    <span class="text-[9px]" aria-hidden="true">{{ watermarkEnabled ? '✓' : '·' }}</span>
                    页面水印
                  </button>
                </div>
              </div>
            </div>
          </div>


          <div class="flex shrink-0 flex-wrap items-center gap-2 border-t border-gray-100 bg-slate-50/60 px-5 py-3">
            <span class="text-[10.5px] text-gray-500">{{ expiryHint }}</span>
            <div class="ml-auto flex gap-2">
              <button
                class="rounded-lg px-3 py-1.5 text-[12px] font-semibold text-gray-500 hover:bg-gray-100 disabled:opacity-40"
                :disabled="submitting"
                @click="displayRows.length > 0 ? goList() : close()"
              >
                {{ displayRows.length > 0 ? '返回' : '取消' }}
              </button>
              <button
                class="rounded-lg bg-primary px-4 py-1.5 text-[12px] font-bold text-white shadow-sm disabled:opacity-50"
                :disabled="submitting || customInvalid"
                @click="submit"
              >
                {{ submitting ? '创建中…' : '创建分享' }}
              </button>
            </div>
          </div>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
/**
 * 文件分享弹窗：`loading / list / create / result` 四态（骨架照抄 `ShareConversationDialog.vue`）。
 *
 * 为什么要有列表态：改造前不管分享过没有都直接甩一个新建表单，用户连点两次就得到两条
 * 链接、两个密码，最后自己都记不清发给谁的是哪条——会话分享踩过这个坑，文件分享照同一套
 * 骨架做，只是把「落后 N 轮」换成文件语义的「源文件已更新」。
 *
 * **层级为什么是 1300 而不是会话分享弹窗原来的 70**：本弹窗有两个入口，其中一个是从
 * 「浏览工作空间」抽屉里点分享——抽屉自身是 `z-[125]`、它内部弹窗是 `z-[131]`，
 * 70 会被整块压在下面（表现为弹窗只有左边露出来）。1300 同时在抽屉（131）、
 * 画布拖拽遮罩（300）与聊天输入浮层（1200）之上，又在 toast（9950+）之下。
 *
 * **高度**：核心四项（访问方式 / 密码 / 有效期 / 内容模式）留在外面，「页面水印」与
 * 「访客页展示」收进「更多设置」折叠区、展开后 7 个开关压成一行行 chips；容器再加
 * `max-h-[80vh]` + 内容区滚动 + 底部操作栏不滚。前两条只让常见屏不用滚，**第三条才是
 * 「创建分享永远点得到」的保证**（1366×768 与浏览器缩放都会把前两条打穿）。
 *
 * **删掉了原来那条常驻黄色警告条**（「⚠ 分享的是**此刻的文件内容指纹**：之后你再编辑、
 * 重命名或删除原文件，本链接会自动失效…」）：加了内容模式两张单选卡之后，这句话的每条
 * 信息都能在快照卡的说明里找到，并排说两遍除了多占 76px，还会让人以为「是不是还有别的
 * 风险」。失效语义现在只在内容模式卡里讲，实时卡补它独有的那句（「你保存后对方刷新就能
 * 看到」）。与内容模式无关的那条 `isSensitiveName` 提醒保留，但压成单行。
 *
 * 有效期换算、密码生成、状态推导都走 `shareExpiry` 里的纯函数，不在这里重算——前端自己
 * 算一套就会出现「弹窗写 7 天、列表显示 6 天后过期」。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  createFileShare,
  listFileShares,
  revokeFileShare,
  updateFileShareContentMode,
  type AuthHeaders,
  type FileShareContentMode,
  type FileShareItem,
  type FileShareViewerOptions,
  type ShareExpiryPayload,
} from '@/api/fileShare'
import { copyToClipboard } from '@/utils/clipboard'
import { generateQRCodeDataUrl } from '@/utils/qrcode'
import { buildShareCopyText } from '@/utils/shareCopy'
import { readErrorDetail } from '@/utils/httpErrorDetail'
import { formatInPlatformTimezone, formatInPlatformTimezoneCompact } from '@/utils/platformTimezone'
import {
  EXPIRY_PRESETS,
  deriveShareStatus,
  describeExpiry,
  formatRemaining,
  generateShareSecret,
  isExpiryPresetActive,
  resolveExpiry,
  type ExpiryChoice,
  type ExpiryPresetValue,
  type ShareStatus,
} from '@/utils/shareExpiry'

const props = withDefaults(
  defineProps<{
    visible: boolean
    /** 工作区路径（绝对路径或相对工作区根），原样交给后端解析与校验。 */
    filePath: string
    /**
     * 产物 ID。生成的图片只有 `download_url`、没有工作区路径，此时用 ID 让后端反查，
     * 与 `filePath` 二选一即可。
     */
    artifactId?: string
    fileName: string
    fileSize?: number
    /**
     * 这个文件在所有者接口里的相对路径（`docs/报表.xlsx`）。
     *
     * **知道路径的宿主应该直接传**：工作空间自己就是用 `userWorkspaceRoot` 切出来的，
     * 与后端 `rel_path` 同口径；不传才退回本组件按 `/agent_workspaces/<user_key>/` 推导，
     * 而那条推导认不出自定义的工作区根，会退化成「拉全量 + 按文件名兜底」——两个目录的
     * 同名文件（两个 `报表.xlsx`）就会互相串链接，用户在列表态点「作废」作用到的是别人那条。
     */
    relPath?: string
    /** 来源：personal / team；缺省 personal。 */
    sourceScope?: 'personal' | 'team'
    /** 团队空间 id（sourceScope=team 时由宿主传入，用于精确过滤已有链接）。 */
    teamSpaceId?: string
    /** 分享的是文件还是目录；目录分享隐藏「内容模式」（固定实时）。 */
    shareKind?: 'file' | 'directory'
    /** 嵌入场景由调用方注入 Bearer / X-API-Key，门户页不传（走 Cookie）。 */
    authHeaders?: AuthHeaders
  }>(),
  {
    fileSize: 0,
    artifactId: '',
    relPath: '',
    sourceScope: 'personal',
    teamSpaceId: '',
    shareKind: 'file',
    authHeaders: undefined,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'created', item: FileShareItem): void
  (e: 'revoked', shareId: string): void
  (e: 'toast', message: string, type: 'success' | 'error' | 'info' | 'warning'): void
}>()

const ACCESS_OPTIONS = [
  { value: 'public' as const, label: '公开链接', desc: '拿到链接的人都能直接下载' },
  { value: 'secret' as const, label: '密钥访问', desc: '需要输入访问密码才能下载' },
]

const CONTENT_MODE_OPTIONS: Array<{
  value: FileShareContentMode
  label: string
  desc: string
}> = [
  {
    value: 'snapshot',
    label: '快照（默认）',
    desc: '冻结此刻内容。源文件被改 / 重命名 / 删除后链接自动失效，不会把新内容暴露出去。',
  },
  {
    value: 'live',
    label: '实时跟随',
    desc: '对方每次打开都取源文件最新内容：你保存后对方刷新就能看到，不用重新分享。文件被删或移出工作区才失效。',
  },
]

/** 标准页（全默认）。显式写出来是为了让「重置」只有一处出处，不必在 7 个字段上各写一遍。 */
const STANDARD_VIEWER_OPTIONS: FileShareViewerOptions = {
  hide_owner: false,
  hide_brand: false,
  hide_name: false,
  hide_meta: false,
  hide_expiry: false,
  allow_download: true,
  header_folded: false,
}

/**
 * 纯净页：只隐藏「平台与我是谁」，**不动水印**——水印保护的是分享人（截屏外泄能追到人），
 * 与「别让对方知道这是哪家平台的谁」是两件事。
 */
const CLEAN_VIEWER_OPTIONS: FileShareViewerOptions = {
  hide_owner: true,
  hide_brand: true,
  hide_name: true,
  hide_meta: true,
  hide_expiry: true,
  allow_download: false,
  header_folded: true,
}

const VIEWER_PRESETS: Array<{ value: 'standard' | 'clean'; label: string }> = [
  { value: 'standard', label: '标准页' },
  { value: 'clean', label: '纯净页' },
]

interface ViewerChipDef {
  key: keyof FileShareViewerOptions
  label: string
  title: string
  /** true 表示 chip 语义与存储字段相反（chip 点亮 = 显示，字段是 `hide_*` = 隐藏）。 */
  invert?: boolean
}

/** 「页面上显示什么」一组：5 个 `hide_*`，chip 点亮 = 显示 = 没有隐藏。 */
const VIEWER_CHIPS_INFO: ViewerChipDef[] = [
  { key: 'hide_owner', label: '分享人', title: '访客页不显示「由 xxx 分享」', invert: true },
  {
    key: 'hide_brand',
    label: '平台 logo',
    title: '不显示平台 logo（顶栏与折叠胶囊），浏览器标签页标题也不带平台名',
    invert: true,
  },
  {
    key: 'hide_name',
    label: '文件名',
    title: '页内显示为「共享文件」，标签页标题与下载保存的文件名同步改掉',
    invert: true,
  },
  { key: 'hide_meta', label: '大小/类型', title: '不显示大小与类型这类元信息', invert: true },
  { key: 'hide_expiry', label: '有效期', title: '访客看不到还有几天失效', invert: true },
]

/** 「其他」一组：这两个字段与 chip 同向（点亮 = 允许下载 / 顶栏收起），不取反。 */
const VIEWER_CHIPS_EXTRA: ViewerChipDef[] = [
  { key: 'allow_download', label: '下载按钮', title: '关掉后只能在线预览，下载接口直接返回 403' },
  { key: 'header_folded', label: '顶栏收起', title: '打开即沉浸看内容，只留左上角悬浮胶囊' },
]

type DialogViewMode = 'loading' | 'list' | 'create' | 'result'
type ShareRow = FileShareItem & { state: ShareStatus }
type ViewerPreset = 'standard' | 'clean' | 'custom'

const viewMode = ref<DialogViewMode>('create')
const existingShares = ref<FileShareItem[]>([])
const listError = ref('')
const showInactive = ref(false)
const qrOpenId = ref('')
const qrCache = ref<Record<string, string>>({})
const qrFailed = ref<Record<string, boolean>>({})
const confirmRevokeId = ref('')
const revokingId = ref('')
const switchingModeId = ref('')
const copiedRowKey = ref('')
/**
 * 列表侧请求代数：关闭、切文件、重新拉取时递增，所有异步回调写状态前都校验它。
 * 关掉 A 再打开 B 时，A 的慢响应绝不能把 A 的链接写进 B 的列表（会话弹窗同款防护）。
 */
let loadSeq = 0
let copyResetTimer: ReturnType<typeof setTimeout> | null = null
let rowCopyResetTimer: ReturnType<typeof setTimeout> | null = null

const accessMode = ref<'public' | 'secret'>('secret')
const secret = ref(generateShareSecret())
const expiryMode = ref<'preset' | 'custom' | 'permanent'>('preset')
const presetValue = ref<ExpiryPresetValue>('7d')
const customValue = ref<number | null>(null)
const customUnit = ref<'hour' | 'day'>('day')
const contentMode = ref<FileShareContentMode>('snapshot')
const viewerOptions = ref<FileShareViewerOptions>({ ...STANDARD_VIEWER_OPTIONS })
const moreOpen = ref(false)
const watermarkEnabled = ref(true)
const submitting = ref(false)
const errorMessage = ref('')
const result = ref<FileShareItem | null>(null)
const copied = ref<'' | 'url' | 'secret' | 'all'>('')
/** 结果态二维码：只编码链接，不编码密码（扫码者仍需自行输入密码）。 */
const qrDataUrl = ref('')
const resultExpiryHint = ref('')

/**
 * 由宿主的 `filePath`（通常是自己工作区里的**绝对路径**）推出的后端的 `rel_path` 兜底。
 *
 * 只有在宿主没传 `relPath` prop 时才用（见下方 `relPath`）。两个必须守住的点：
 *
 * 1. **认不出就返回空，绝不把绝对路径当相对路径用**。工作区根是后台可配置的
 *    （`agentscope_workspace_root`），不能假设它一定以 `agent_workspaces` 结尾。
 *    早期写法在认不出时 `return raw.replace(/^\/+/, '')`，绝对路径会变成一个
 *    查不到任何记录的"相对路径"——更糟的是 `keepRowsForThisFile` 看到 target 非空
 *    就不再走文件名兜底，于是列表态**永远是空的**，用户每次都被甩进新建表单。
 * 2. 返回空串时下游一律退化成「拉全量 + 按文件名兜底」，功能仍在，只是精确度下降。
 */
const derivedRelPath = computed(() => {
  const raw = String(props.filePath || '').replace(/\\/g, '/').trim()
  if (!raw) return ''
  // 已经是相对工作区根的路径（部分宿主直接传 `docs/报表.xlsx`）
  if (!raw.startsWith('/') && !/^[a-zA-Z]:\//.test(raw)) return raw.replace(/^\/+/, '')

  // 绝对路径：只有认出工作区根的目录结构才推导。标记按「斜杠 + 目录名 + 斜杠」匹配，
  // 避免把 `/srv/agent_workspaces_bak/...` 这种前缀相同但不是同一个根的路径也认成工作区。
  const marker = '/agent_workspaces/'
  const idx = raw.indexOf(marker)
  if (idx < 0) return ''
  const segments = raw.slice(idx + marker.length).split('/')
  // 第一段是用户目录名（`admin__1`），不属于 rel_path
  segments.shift()
  const joined = segments.join('/')
  return joined && joined !== raw ? joined : ''
})

/**
 * 这个文件在所有者接口里的相对路径（`docs/报表.xlsx`）。
 *
 * **宿主知道路径就让它传**：工作空间是用自己的 `userWorkspaceRoot` 切出来的，与后端
 * `rel_path` 同口径，比这里按目录名猜准得多。猜错的代价不是「查不到」那么简单——
 * 退化成按 `file_name` 兜底后，两个目录里的同名文件会互相串链接，用户在列表态点
 * 「作废 / 改为实时」就会作用到另一个文件的链接上。所以 prop 优先，推导只作兜底。
 */
const relPath = computed(() => {
  const provided = String(props.relPath || '')
    .replace(/\\/g, '/')
    .trim()
    .replace(/^\/+/, '')
  return provided || derivedRelPath.value
})

const displayRows = computed<ShareRow[]>(() =>
  existingShares.value.map((item) => ({ ...item, state: deriveShareStatus(item) })),
)
const activeRows = computed<ShareRow[]>(() =>
  displayRows.value.filter((item) => item.state === 'active'),
)
const inactiveRows = computed<ShareRow[]>(() =>
  displayRows.value.filter((item) => item.state !== 'active'),
)
/** 快照 + 源文件已改：这是「对方现在打开会看到报错」的那一类，需要显眼的补救入口。 */
const staleActiveRows = computed<ShareRow[]>(() =>
  activeRows.value.filter((item) => showsStaleSnapshot(item)),
)

const expiryChoice = computed<ExpiryChoice>(() => {
  if (expiryMode.value === 'permanent') return { mode: 'permanent' }
  if (expiryMode.value === 'custom') {
    return { mode: 'custom', value: Number(customValue.value) || undefined, unit: customUnit.value }
  }
  return { mode: 'preset', preset: presetValue.value }
})

/** 自定义模式尚未填值：既不能提交，也不该拿「null 天后失效」去骗用户。 */
const customInvalid = computed(
  () => expiryMode.value === 'custom' && !(Number(customValue.value) > 0),
)

const isCustomExpiry = computed(() => expiryMode.value === 'custom')

const expiryHint = computed(() => {
  if (customInvalid.value) return '请填写自定义有效期'
  const choice = expiryChoice.value
  const target = resolveExpiry(choice)
  if (!target) return describeExpiry(choice)
  return `${describeExpiry(choice)}（${formatInPlatformTimezone(target)}）`
})

/**
 * 业务数据类文件名给一句额外提醒：分享出去最容易出事的就是这类表。
 *
 * 词表只收「一眼就是敏感业务数据」的词，**刻意去掉了 `export`**：它太宽，
 * `数据导出.xlsx` / `user_export.csv` 这类恰恰是"准备给别人看的报告"，也会被提示一次；
 * 提示一旦常态化误报，用户就会无视它，真正该确认的合同/名单反而漏看。
 * 需要更宽的口径时应该加具体词（如"花名册""工资条"），不要再把 export 放回来。
 */
const isSensitiveName = computed(() =>
  /(cmdb|资产|明细|清单|名单|客户|合同|财务|工资|薪酬|密码|密钥|token)/i.test(props.fileName),
)

const fileSizeLabel = computed(() => {
  const size = Number(props.fileSize || 0)
  if (!(size > 0)) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
})

/** 分享 HTML 会连带公开同目录静态资源（与后端 `resolve_site_asset_path` 的白名单口径一致）。 */
const isHtmlFile = computed(() => /\.html?$/i.test(String(props.fileName || '')))
const isDirectoryShare = computed(() => props.shareKind === 'directory')
/** 文件是否直接放在工作区根目录（无上级子目录）；后端出于安全边界仅允许子目录 HTML 开启 `/site/` 整站预览。 */
const isWorkspaceRootFile = computed(() => {
  const normalized = relPath.value
    .replace(/^\/+|\/+$/g, '')
    .replace(/^(?:\.\/)+/, '')
  return Boolean(normalized) && !normalized.includes('/')
})

/** 隐藏了几项（5 个 hide_* + 不可下载 + 顶栏收起），用于「纯净页」徽标的 title。 */
const hiddenInfoCount = computed(
  () =>
    [
      viewerOptions.value.hide_owner,
      viewerOptions.value.hide_brand,
      viewerOptions.value.hide_name,
      viewerOptions.value.hide_meta,
      viewerOptions.value.hide_expiry,
    ].filter(Boolean).length,
)

function sameViewerOptions(a: FileShareViewerOptions, b: FileShareViewerOptions): boolean {
  return (
    a.hide_owner === b.hide_owner &&
    a.hide_brand === b.hide_brand &&
    a.hide_name === b.hide_name &&
    a.hide_meta === b.hide_meta &&
    a.hide_expiry === b.hide_expiry &&
    a.allow_download === b.allow_download &&
    a.header_folded === b.header_folded
  )
}

/**
 * 预设由 7 个布尔反推，而不是单独存一个 ref。
 *
 * 存 ref 就必然出现「点了 chip 却忘了改预设」这类分叉，反推则永远和实际配置一致。
 */
const viewerPreset = computed<ViewerPreset>(() => {
  const current = viewerOptions.value
  if (sameViewerOptions(current, STANDARD_VIEWER_OPTIONS)) return 'standard'
  if (sameViewerOptions(current, CLEAN_VIEWER_OPTIONS)) return 'clean'
  return 'custom'
})

/** 折叠区标题右侧的摘要：收起状态下也能看清配了什么。 */
const moreSummary = computed(() => {
  const presetLabel =
    viewerPreset.value === 'clean'
      ? '纯净页'
      : viewerPreset.value === 'custom'
        ? (hiddenInfoCount.value > 0 ? `自定义 · 隐藏 ${hiddenInfoCount.value} 项` : '自定义')
        : '标准页'
  const bits = [watermarkEnabled.value ? '页面水印开' : '页面水印关', presetLabel]
  if (!viewerOptions.value.allow_download) bits.push('不可下载')
  if (viewerOptions.value.header_folded) bits.push('顶栏收起')
  return bits.join(' · ')
})

function isPresetActive(value: ExpiryPresetValue): boolean {
  return isExpiryPresetActive(expiryChoice.value, value)
}

function selectPreset(value: ExpiryPresetValue): void {
  if (value === 'permanent') {
    expiryMode.value = 'permanent'
    return
  }
  expiryMode.value = 'preset'
  presetValue.value = value
}

/** 点「自定义」只负责展开输入行；具体数值填了才算数（没填时底部提示「请填写自定义有效期」）。 */
function selectCustomExpiry(): void {
  expiryMode.value = 'custom'
  errorMessage.value = ''
}

function applyViewerPreset(preset: 'standard' | 'clean'): void {
  viewerOptions.value = {
    ...(preset === 'clean' ? CLEAN_VIEWER_OPTIONS : STANDARD_VIEWER_OPTIONS),
  }
}

/**
 * chip 的语义是「页面上显示什么」：**点亮 = 显示**。
 *
 * 存储字段里 5 个是 `hide_*`（点亮 = 不隐藏，两者正好相反），
 * 只有 `allow_download` / `header_folded` 与 chip 同向。取反只写在这一个函数里，
 * 提交时直接下发 `viewerOptions`——这样「渲染一套、提交另一套」的错位不可能发生。
 */
function isChipVisible(chip: ViewerChipDef): boolean {
  const stored = viewerOptions.value[chip.key]
  return chip.invert ? !stored : stored
}

function toggleViewerChip(chip: ViewerChipDef): void {
  const next: FileShareViewerOptions = { ...viewerOptions.value }
  next[chip.key] = !next[chip.key]
  viewerOptions.value = next
  errorMessage.value = ''
}

/**
 * 访客页能在浏览器里直接渲染的扩展名。
 *
 * 与后端 `classify_preview_kind()`（`TEXT_EXTENSIONS` / `IMAGE_EXTENSIONS` + html/svg/pdf）
 * 对齐——判定只在那里做一处，这里仅用于**关下载之前**提醒分享人，没有必要再引入一次
 * 后端调用。判错的方向是「未知扩展名 → 当成不可预览 → 多提醒一次」，不会出现
 * 「以为能看、其实看不到」。`test_file_share_viewer_options_contract.py` 有一条契约
 * 逐项比对两份清单，后端加格式而这里漏加会直接失败。
 */
const INLINE_PREVIEWABLE_EXTS = new Set([
  '.html', '.htm', '.svg', '.pdf',
  '.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.avif',
  '.md', '.markdown', '.txt', '.log', '.csv', '.tsv', '.json', '.yaml', '.yml',
  '.py', '.js', '.ts', '.tsx', '.jsx', '.vue', '.sh', '.sql', '.ini',
  '.toml', '.conf', '.xml', '.css',
])

const fileNameExt = computed(() => {
  const name = String(props.fileName || '').toLowerCase()
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot) : ''
})

/**
 * 「关了下载 = 访客什么都拿不到」：格式本身无法在线预览，下载又被关掉。
 *
 * 「纯净页」预设恰好把这两件事一起做（`hide_meta` + `allow_download=false`），而它面对的
 * 常常正是 xlsx / docx / zip 这类不可预览的报表与附件。访客页对这种情况有兜底文案
 * （「请联系分享人开启下载」），但那是**已经发出去之后**才看到的——分享人点纯净页时
 * 没有任何感知，会以为只是「页面干净了一点」。所以提醒必须在弹窗里给，且只在真正
 * 无法交付内容时出现，不做常态化提示。
 *
 * 没有扩展名时不提示：无从判断，误报比漏报更伤（用户会无视这条警告）。
 */
const downloadBlockedWithoutPreview = computed(
  () =>
    !isDirectoryShare.value &&
    viewerOptions.value.allow_download === false &&
    !!fileNameExt.value &&
    !INLINE_PREVIEWABLE_EXTS.has(fileNameExt.value),
)

function contentModeOf(item: FileShareItem): FileShareContentMode {
  return item.content_mode === 'live' ? 'live' : 'snapshot'
}

/**
 * 源文件状态只对**快照**打标：实时模式每次打开都重新取源文件，「内容变了」对它不是问题，
 * 标上去只会让人以为链接坏了。
 */
function showsStaleSnapshot(item: FileShareItem): boolean {
  return (
    contentModeOf(item) === 'snapshot' && item.source_changed === true && item.source_missing !== true
  )
}

/**
 * 源文件已不存在：**两种模式都要标红**。
 *
 * 与「源文件已更新」不同——后者只对快照有意义（实时模式本来就跟着最新内容走，改了不算问题），
 * 但文件被删除/移出工作区后，实时链接同样打不开（路径已经不在了）。只在快照下标红，
 * 会让实时链接看起来还能用，用户直到对方反馈「点不开」才发现。
 */
function showsSourceMissing(item: FileShareItem): boolean {
  return item.source_missing === true
}

/** 访客页被藏起来的项（人类可读），空数组表示标准页。 */
function hiddenViewerLabels(item: FileShareItem): string[] {
  const options = item.viewer_options
  if (!options) return []
  const labels: string[] = []
  if (options.hide_owner) labels.push('分享人')
  if (options.hide_brand) labels.push('平台 logo')
  if (options.hide_name) labels.push('文件名')
  if (options.hide_meta) labels.push('大小与类型')
  if (options.hide_expiry) labels.push('有效期')
  if (options.allow_download === false) labels.push('下载按钮')
  if (options.header_folded) labels.push('顶栏')
  return labels
}

function isSecretUnavailable(item: FileShareItem): boolean {
  return item.access_mode === 'secret' && !item.secret
}

function rowExpiryText(item: ShareRow): string {
  if (item.state === 'revoked') {
    return `${formatTime(item.revoked_at || item.created_at)} 作废`
  }
  if (!item.expires_at) return '永久有效'
  if (item.state === 'expired') return `${formatTime(item.expires_at)} 失效`
  return formatRemaining(item.expires_at)
}

function formatTime(value: string | null): string {
  if (!value) return ''
  return formatInPlatformTimezoneCompact(value)
}

function relativeTime(value: string): string {
  const date = new Date(value)
  const diff = Date.now() - date.getTime()
  const minutes = Math.floor(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  return `${Math.floor(hours / 24)} 天前`
}

function clearCopyTimers(): void {
  if (copyResetTimer) {
    clearTimeout(copyResetTimer)
    copyResetTimer = null
  }
  if (rowCopyResetTimer) {
    clearTimeout(rowCopyResetTimer)
    rowCopyResetTimer = null
  }
}

/** 表单回到默认值：上次填的密码不该在别人面前残留。 */
function resetForm(): void {
  accessMode.value = 'secret'
  secret.value = generateShareSecret()
  expiryMode.value = 'preset'
  presetValue.value = '7d'
  customValue.value = null
  customUnit.value = 'day'
  contentMode.value = 'snapshot'
  viewerOptions.value = { ...STANDARD_VIEWER_OPTIONS }
  moreOpen.value = false
  watermarkEnabled.value = true
  submitting.value = false
  errorMessage.value = ''
  result.value = null
  qrDataUrl.value = ''
  resultExpiryHint.value = ''
  copied.value = ''
}

function resetAll(): void {
  clearCopyTimers()
  loadSeq += 1
  submitSeq += 1
  viewMode.value = 'loading'
  existingShares.value = []
  listError.value = ''
  showInactive.value = false
  qrOpenId.value = ''
  qrCache.value = {}
  qrFailed.value = {}
  confirmRevokeId.value = ''
  revokingId.value = ''
  switchingModeId.value = ''
  copiedRowKey.value = ''
  resetForm()
}

/**
 * 只保留「属于这个文件」的分享。
 *
 * 正常情况下接口已按 `rel_path` 过滤；这里再筛一遍是因为两种情况都会漏进来别人的行：
 * 一是调用方只给了 `artifact_id`（画布里的产物没有工作区路径）**拿不到 rel_path**，
 * 于是退化成拉全量、在这里按 `file_name` 兜底；二是老后端不认识 `rel_path` 参数。
 */
function keepRowsForThisFile(items: FileShareItem[]): FileShareItem[] {
  const target = relPath.value
  return items.filter((item) => {
    // 同名路径可能同时存在于个人工作区与团队空间、文件与目录 —— 必须先按身份对齐。
    if ((item.source_scope || 'personal') !== (props.sourceScope || 'personal')) return false
    if (props.sourceScope === 'team' && props.teamSpaceId
      && String(item.team_space_id || '') !== props.teamSpaceId) return false
    if ((item.share_kind || 'file') !== (props.shareKind || 'file')) return false
    const itemPath = String(item.rel_path || '').replace(/^\/+/, '')
    if (target && itemPath) return itemPath === target
    return item.file_name === props.fileName
  })
}

async function loadExistingShares(): Promise<void> {
  const seq = ++loadSeq
  viewMode.value = 'loading'
  listError.value = ''
  try {
    const data = await listFileShares(
      // include_revoked=true：列表态的「历史链接」里要能看到**已作废**的（不只已过期）。
      // 只拉 active 的话，用户刚作废的链接会从历史里凭空消失，看起来像记录被删了。
      {
        include_revoked: true,
        rel_path: relPath.value || undefined,
        source_scope: props.sourceScope || 'personal',
        team_space_id: props.teamSpaceId || undefined,
      },
      props.authHeaders,
    )
    if (seq !== loadSeq || !props.visible) return
    existingShares.value = keepRowsForThisFile(data?.items || [])
    // 有生效的就先让用户复用；没有（首次分享或只剩历史）直达表单，零多余点击
    viewMode.value = activeRows.value.length > 0 ? 'list' : 'create'
  } catch {
    if (seq !== loadSeq || !props.visible) return
    // 列表拉取失败绝不阻断创建：降级进表单并给一行可重试提示
    listError.value = '未能读取已有分享记录，仍可直接新建分享'
    viewMode.value = 'create'
  }
}

/** 提交序号：关闭后重开、或连点两次「创建分享」时，旧响应不得再改写界面。 */
let submitSeq = 0

watch(
  () => [props.visible, props.filePath, props.artifactId, props.sourceScope, props.teamSpaceId, props.shareKind] as const,
  ([visible]) => {
    if (!visible) {
      loadSeq += 1
      submitSeq += 1
      clearCopyTimers()
      return
    }
    resetAll()
    void loadExistingShares()
  },
  { immediate: true },
)

function close(): void {
  if (submitting.value) return
  // 作废在途请求：点了「创建分享」又在响应回来之前关掉、再打开另一个文件时，
  // 旧响应会满足 `seq === submitSeq`，把 A 的链接/密码渲进 B 的弹窗并 emit('created')。
  loadSeq += 1
  submitSeq += 1
  emit('close')
}

/** Escape 关闭：capture 阶段拦截并阻止冒泡，避免穿透关掉下层抽屉（提交中不关闭但同样消费按键）。 */
function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  if (!props.visible) return
  event.preventDefault()
  event.stopImmediatePropagation()
  if (submitting.value) return
  close()
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown, true)
})

onBeforeUnmount(() => {
  loadSeq += 1
  submitSeq += 1
  clearCopyTimers()
  document.removeEventListener('keydown', onKeydown, true)
})

function goCreate(): void {
  if (submitting.value) return
  resetForm()
  viewMode.value = 'create'
}

function goList(): void {
  if (submitting.value) return
  result.value = null
  qrDataUrl.value = ''
  copied.value = ''
  viewMode.value = 'list'
}

async function copy(text: string, kind: 'url' | 'secret' | 'all' = 'url'): Promise<void> {
  const ok = await copyToClipboard(text)
  if (!ok) {
    emit('toast', '复制失败，请手动选中复制', 'error')
    return
  }
  copied.value = kind
  emit('toast', '已复制到剪贴板', 'success')
  clearCopyTimers()
  copyResetTimer = setTimeout(() => {
    if (copied.value === kind) copied.value = ''
  }, 1800)
}

async function copyRowText(text: string, key: string, label: string): Promise<void> {
  if (!text) {
    emit('toast', `${label}缺失，无法复制`, 'error')
    return
  }
  const ok = await copyToClipboard(text)
  if (!ok) {
    emit('toast', '复制失败，请手动选中复制', 'error')
    return
  }
  copiedRowKey.value = key
  emit('toast', `${label}已复制`, 'success')
  if (rowCopyResetTimer) clearTimeout(rowCopyResetTimer)
  rowCopyResetTimer = setTimeout(() => {
    if (copiedRowKey.value === key) copiedRowKey.value = ''
  }, 1800)
}

async function copyRowInfo(item: FileShareItem): Promise<void> {
  if (isSecretUnavailable(item)) {
    emit('toast', '该分享密码无法回显，建议新建分享', 'warning')
    return
  }
  const text = buildShareCopyText({
    kind: item.share_kind === 'directory' ? 'directory' : 'file',
    title: item.file_name,
    url: item.url,
    secret: item.secret,
  })
  await copyRowText(text, `all:${item.share_id}`, '分享信息')
}

async function copyRowUrl(item: FileShareItem): Promise<void> {
  await copyRowText(item.url, `url:${item.share_id}`, '分享链接')
}

async function copyRowSecret(item: FileShareItem): Promise<void> {
  await copyRowText(item.secret || '', `pwd:${item.share_id}`, '访问密码')
}

/** 行内展开二维码；库不可用或链接为空时静默降级（链接仍可复制）。 */
async function toggleRowQr(item: FileShareItem): Promise<void> {
  if (qrOpenId.value === item.share_id) {
    qrOpenId.value = ''
    return
  }
  qrOpenId.value = item.share_id
  if (qrCache.value[item.share_id]) return
  if (!item.url) {
    qrFailed.value = { ...qrFailed.value, [item.share_id]: true }
    return
  }
  const reqSeq = loadSeq
  if (qrFailed.value[item.share_id]) {
    qrFailed.value = { ...qrFailed.value, [item.share_id]: false }
  }
  const dataUrl = await generateQRCodeDataUrl(item.url)
  if (reqSeq !== loadSeq || !props.visible) return
  if (dataUrl) {
    qrCache.value = { ...qrCache.value, [item.share_id]: dataUrl }
  } else {
    qrFailed.value = { ...qrFailed.value, [item.share_id]: true }
  }
}

function openRowPreview(item: FileShareItem): void {
  if (!item.url) return
  window.open(item.url, '_blank', 'noopener,noreferrer')
}

/**
 * 把一条落后的快照改成实时跟随：比「作废再新建」省事得多——链接和密码都不变，
 * 对方手里的旧链接当场复活。
 */
async function switchRowToLive(item: ShareRow): Promise<void> {
  if (switchingModeId.value) return
  const reqSeq = loadSeq
  switchingModeId.value = item.share_id
  try {
    const updated = await updateFileShareContentMode(item.share_id, 'live', props.authHeaders)
    emit('toast', '已改为实时跟随，对方刷新即可看到最新内容', 'success')
    if (reqSeq !== loadSeq || !props.visible) return
    existingShares.value = existingShares.value.map((row) =>
      row.share_id === item.share_id ? { ...row, ...updated } : row,
    )
  } catch (error) {
    if (reqSeq !== loadSeq || !props.visible) return
    const detail = await readErrorDetail(
      (error as { response?: { data?: unknown } })?.response?.data,
    )
    emit('toast', detail || '切换内容模式失败，请稍后重试', 'error')
  } finally {
    if (reqSeq === loadSeq) switchingModeId.value = ''
  }
}

async function revokeRow(shareId: string): Promise<void> {
  const reqSeq = loadSeq
  revokingId.value = shareId
  try {
    await revokeFileShare(shareId, props.authHeaders)
    emit('revoked', shareId)
    if (reqSeq !== loadSeq || !props.visible) return
    const revokedAt = new Date().toISOString()
    existingShares.value = existingShares.value.map((item) =>
      item.share_id === shareId
        ? { ...item, status: 'revoked' as const, revoked_at: revokedAt }
        : item,
    )
    confirmRevokeId.value = ''
    if (qrOpenId.value === shareId) qrOpenId.value = ''
    emit('toast', '分享已作废', 'success')
  } catch (error) {
    if (reqSeq !== loadSeq || !props.visible) return
    const detail = await readErrorDetail(
      (error as { response?: { data?: unknown } })?.response?.data,
    )
    emit('toast', detail || '作废失败，请稍后重试', 'error')
  } finally {
    if (reqSeq === loadSeq) revokingId.value = ''
  }
}

/** 生成结果态二维码；库不可用或链接为空时静默降级（链接行仍可复制）。 */
async function loadQrCode(url: string): Promise<void> {
  const reqSeq = loadSeq
  const next = url ? await generateQRCodeDataUrl(url) : ''
  if (reqSeq !== loadSeq || !props.visible) return
  qrDataUrl.value = next
}

/** 一键复制「文件名 + 链接 + 密码」，省掉分别复制两次。 */
async function copyShareInfo(): Promise<void> {
  if (!result.value) return
  const text = buildShareCopyText({
    kind: (result.value.share_kind || props.shareKind) === 'directory' ? 'directory' : 'file',
    title: result.value.file_name,
    url: result.value.url,
    secret: result.value.secret,
  })
  if (!text) {
    emit('toast', '分享链接缺失，无法复制', 'error')
    return
  }
  await copy(text, 'all')
}

function openPreview(): void {
  if (!result.value) return
  window.open(result.value.url, '_blank', 'noopener,noreferrer')
}

async function submit(): Promise<void> {
  if (!props.filePath && !props.artifactId) {
    errorMessage.value = '缺少文件路径，无法分享'
    return
  }
  if (accessMode.value === 'secret' && secret.value.trim().length < 6) {
    errorMessage.value = '访问密码至少 6 位'
    return
  }
  if (customInvalid.value) {
    errorMessage.value = '请填写自定义有效期'
    return
  }

  // 提交的 expiry 与弹窗展示的 expiry 必须是同一份数据，否则会出现
  // 「底部写永久有效、实际创建了 7 天」这种只有用户过几天才发现的偏差。
  const expiry: ShareExpiryPayload = { ...expiryChoice.value }
  const hintText = expiryHint.value

  const seq = ++submitSeq
  submitting.value = true
  errorMessage.value = ''
  try {
    const created = await createFileShare(
      {
        path: props.filePath || undefined,
        artifact_id: props.artifactId || undefined,
        access_mode: accessMode.value,
        secret: accessMode.value === 'secret' ? secret.value.trim() : undefined,
        expiry,
        watermark_enabled: watermarkEnabled.value,
        content_mode: contentMode.value,
        // viewerOptions 已经是落库形态（5 个 hide_* + allow_download + header_folded），
        // chip 的「点亮 = 显示」在 toggleViewerChip 里就换算过了，这里原样下发。
        viewer_options: { ...viewerOptions.value },
      },
      props.authHeaders,
    )
    // 序号不匹配：这次提交已被更新的提交/关闭取代，结果不该再写进界面，
    // 也**不该**通知父组件「分享已创建」——否则父组件会为一个用户已经关掉的弹窗刷新索引
    if (seq !== submitSeq) return
    emit('created', created)
    // 就地插入，不整页刷新：新建成功的链接必须立刻出现在「查看全部记录」里
    const existingIndex = existingShares.value.findIndex((row) => row.share_id === created.share_id)
    existingShares.value =
      existingIndex >= 0
        ? existingShares.value.map((row) => (row.share_id === created.share_id ? created : row))
        : [created, ...existingShares.value]
    result.value = created
    resultExpiryHint.value = hintText
    viewMode.value = 'result'
    void loadQrCode(created.url)
  } catch (error) {
    if (seq !== submitSeq) return
    const detail = await readErrorDetail(
      (error as { response?: { data?: unknown } })?.response?.data,
    )
    errorMessage.value = detail || '创建分享失败，请稍后重试'
  } finally {
    if (seq === submitSeq) submitting.value = false
  }
}
</script>
