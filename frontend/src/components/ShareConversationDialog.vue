<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[1300] flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="分享会话"
      @click.self="close"
    >
      <div class="flex max-h-[85vh] w-full max-w-[500px] flex-col overflow-hidden rounded-2xl border border-white/60 bg-white shadow-2xl">
        <!-- 加载态：打开弹窗查询当前会话已有分享时的轻量骨架，避免先闪表单再跳列表 -->
        <template v-if="viewMode === 'loading'">
          <div class="flex items-start gap-2.5 border-b border-gray-100 px-5 pt-4 pb-3">
            <div class="min-w-0">
              <h3 class="text-[15px] font-extrabold text-gray-900">分享会话</h3>
              <p class="mt-1 line-clamp-1 text-[11.5px] leading-relaxed text-gray-400">
                {{ conversationTitle || '正在读取已有分享…' }}
              </p>
            </div>
            <button class="ml-auto text-gray-400 hover:text-gray-600" aria-label="关闭" @click="close">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>
          <div class="space-y-2.5 px-5 py-4">
            <div class="h-4 w-44 animate-pulse rounded bg-gray-100"></div>
            <div class="h-[116px] animate-pulse rounded-xl bg-gray-100"></div>
            <div class="h-[104px] animate-pulse rounded-xl bg-gray-100"></div>
          </div>
        </template>

        <!-- 结果态 -->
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
                点「复制分享信息」一次带走主题、链接和密码，对方打开后输入密码即可查看
              </p>
            </div>

            <!-- 二维码只编码链接：把密码也编进去等于谁扫码谁就能看，密钥就失去意义 -->
            <div v-if="qrDataUrl" class="mt-3 flex flex-col items-center gap-1.5">
              <img
                :src="qrDataUrl"
                alt="分享链接二维码"
                class="h-[132px] w-[132px] rounded-lg border border-gray-200 bg-white p-1"
              />
              <p class="text-[10.5px] text-gray-400">
                {{ result.secret ? '手机扫码打开后仍需输入密码' : '手机扫码即可打开' }}
              </p>
            </div>

            <div class="mt-2.5 flex items-center gap-2 rounded-[10px] border border-gray-200 bg-gray-50/70 px-2.5 py-2">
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

          <div class="flex shrink-0 items-center gap-2 border-t border-gray-100 bg-slate-50/60 px-5 py-3.5">
            <button
              v-if="totalHistoryCount > 0"
              class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-[12px] font-semibold text-gray-600 hover:bg-gray-50"
              @click="goList"
            >
              全部记录 ({{ totalHistoryCount }})
            </button>
            <button
              class="flex-1 rounded-lg bg-primary px-4 py-2 text-[12.5px] font-semibold text-white shadow-sm transition-all active:scale-[0.98]"
              :aria-label="copied === 'all' ? '分享信息已复制' : '复制分享信息'"
              @click="copyShareInfo"
            >
              {{ copied === 'all' ? '已复制，可直接粘贴' : '复制分享信息' }}
            </button>
            <button class="rounded-lg px-2.5 py-2 text-[12.5px] font-semibold text-gray-500 hover:bg-gray-100" @click="openPreview">打开预览</button>
            <button class="rounded-lg px-2.5 py-2 text-[12.5px] font-semibold text-gray-500 hover:bg-gray-100" @click="close">完成</button>
          </div>
        </template>

        <!-- 已有分享列表态（方案 A：当前会话已有生效分享时优先展示） -->
        <template v-else-if="viewMode === 'list'">
          <div class="flex shrink-0 items-start gap-2.5 border-b border-gray-100 px-5 pt-4 pb-3">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <h3 class="text-[15px] font-extrabold text-gray-900">分享会话</h3>
                <span
                  v-if="activeRows.length > 0"
                  class="rounded-md bg-emerald-50 px-1.5 py-0.5 text-[10.5px] font-bold text-emerald-700"
                >
                  {{ activeRows.length }} 条生效中
                </span>
                <span
                  v-if="running"
                  class="rounded-md bg-amber-50 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-700"
                  title="当前会话仍在生成新回复，尚未进入已有快照"
                >
                  生成中
                </span>
              </div>
              <p class="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] leading-relaxed text-gray-400">
                <span class="max-w-[260px] truncate font-medium text-gray-500">{{ conversationTitle || '当前会话' }}</span>
                <template v-if="latestTurnCount > 0">
                  <span>·</span>
                  <span>当前共 {{ latestTurnCount }} 轮问答</span>
                </template>
              </p>
            </div>
            <button class="ml-auto text-gray-400 hover:text-gray-600" aria-label="关闭" @click="close">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto px-5 py-3">
            <template v-if="activeRows.length > 0">
              <div class="mb-2.5 flex items-center gap-1.5 text-[11.5px] text-gray-500">
                <span class="inline-block h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                <span>当前会话已有 <b class="text-gray-700">{{ activeRows.length }}</b> 条生效中的分享，可直接复制复用</span>
              </div>

              <div class="space-y-2.5">
                <div
                  v-for="(item, index) in activeRows"
                  :key="item.share_id"
                  class="rounded-xl border p-3 transition-colors"
                  :class="index === 0 && isSnapshotFresh(item)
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
                        v-if="latestTurnCount > 0 && isSnapshotFresh(item)"
                        class="rounded-md border border-blue-100 bg-blue-50 px-1.5 py-0.5 text-[10.5px] font-bold text-blue-700"
                        :title="`该快照包含当前全部 ${latestTurnCount} 轮问答`"
                      >
                        含最新 {{ item.turn_count }} 轮
                      </span>
                      <span
                        v-else-if="latestTurnCount > 0 && item.turn_count < latestTurnCount"
                        class="rounded-md border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-700"
                        :title="`此链接创建于第 ${item.turn_count} 轮，之后又新增了 ${latestTurnCount - item.turn_count} 轮问答`"
                      >
                        仅前 {{ item.turn_count }} 轮 · 落后 {{ latestTurnCount - item.turn_count }} 轮
                      </span>
                      <span
                        v-else-if="item.turn_count > 0"
                        class="rounded-md bg-gray-100 px-1.5 py-0.5 text-[10.5px] font-semibold text-gray-600"
                      >
                        快照 {{ item.turn_count }} 轮
                      </span>
                      <span
                        v-if="item.watermark_enabled !== false"
                        class="rounded-md border border-gray-200 bg-gray-50 px-1.5 py-0.5 text-[10px] font-semibold text-gray-500"
                      >
                        水印
                      </span>
                    </div>
                    <span class="text-[10.5px] text-gray-400">{{ formatTime(item.created_at) }} 创建</span>
                  </div>

                  <p class="mt-1.5 text-[11px] text-gray-500">
                    {{ rowExpiryText(item) }} · 已打开 <b class="text-gray-700">{{ item.view_count }}</b> 次
                    <template v-if="item.last_viewed_at">（最近 {{ relativeTime(item.last_viewed_at) }}）</template>
                  </p>

                  <!-- 链接与密码紧凑槽 -->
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

                  <!-- 卡片主操作栏 -->
                  <div v-else class="mt-2 flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      class="rounded-md border border-primary/25 bg-primary/5 px-2.5 py-1 text-[11px] font-bold text-primary hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-50"
                      :disabled="isSecretUnavailable(item)"
                      :title="isSecretUnavailable(item) ? '密码无法回显，建议新建分享' : '一次复制主题、链接与密码'"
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
                      <div class="font-bold text-gray-800">扫码打开该会话快照</div>
                      <p v-if="item.secret" class="mt-0.5">
                        手机扫码后需输入密码 <code class="font-mono font-bold text-gray-800">{{ item.secret }}</code>
                      </p>
                      <p v-else-if="isSecretUnavailable(item)" class="mt-0.5 text-amber-700">
                        该链接为密钥分享且密码不可回显，建议新建分享
                      </p>
                      <p v-else class="mt-0.5">公开链接，手机扫码即可直接阅读</p>
                      <p class="mt-0.5 text-[10px] text-gray-400">二维码仅编码链接本身，不含密码</p>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 落后快照或进行中提示条 -->
              <div
                v-if="hasStaleActive || running"
                class="mt-2.5 flex items-start gap-1.5 rounded-[9px] border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-800"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="mt-0.5 shrink-0">
                  <circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16.5v.5" />
                </svg>
                <span v-if="allActiveStale">
                  当前生效的分享均未包含最新对话（共 <b>{{ latestTurnCount }}</b> 轮），如需分享完整内容请点右下角「新建分享」。
                </span>
                <span v-else-if="hasStaleActive">
                  会话分享为<b>冻结快照</b>：标注「落后」的旧链接不含之后新增的问答，可按需复用或新建。
                </span>
                <span v-else>
                  当前会话仍在生成中，正在生成的回复不会自动同步到已有快照。
                </span>
              </div>
            </template>

            <!-- 全部作废或仅有历史已失效记录时的引导空态 -->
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

            <!-- 历史已失效折叠区 -->
            <div v-if="inactiveRows.length > 0" class="mt-3">
              <button
                type="button"
                class="flex w-full items-center justify-between rounded-lg border border-dashed border-gray-200 bg-slate-50/80 px-3 py-2 text-[11.5px] font-semibold text-gray-500 hover:bg-slate-100/80"
                @click="showInactive = !showInactive"
              >
                <span>已过期 / 已作废的历史分享（{{ inactiveRows.length }}）</span>
                <span>{{ isInactiveExpanded ? '收起 ▴' : '展开 ▾' }}</span>
              </button>
              <div v-if="isInactiveExpanded" class="mt-2 space-y-2">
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
                        快照 {{ item.turn_count }} 轮
                      </span>
                    </div>
                    <span class="text-[10.5px] text-gray-400">{{ formatTime(item.created_at) }} 创建</span>
                  </div>
                  <p class="mt-1 text-[10.5px] text-gray-400">
                    {{ rowExpiryText(item) }} · 共打开 {{ item.view_count }} 次
                  </p>
                </div>
              </div>
            </div>

            <p v-if="hasTruncatedHistory" class="mt-2.5 text-center text-[10.5px] text-gray-400">
              仅展示最近 {{ existingShares.length }} 条（共 {{ totalHistoryCount }} 条），更多可在侧栏「我分享的」查看
            </p>
          </div>

          <div class="flex shrink-0 items-center gap-2 border-t border-gray-100 bg-slate-50/60 px-5 py-3.5">
            <span class="text-[10.5px] text-gray-400">支持为不同对象创建多条独立链接</span>
            <div class="ml-auto flex gap-2">
              <button class="rounded-lg px-3 py-2 text-[12.5px] font-semibold text-gray-500 hover:bg-gray-100" @click="close">关闭</button>
              <button
                type="button"
                class="rounded-lg bg-primary px-4 py-2 text-[12.5px] font-semibold text-white shadow-sm hover:opacity-95"
                @click="goCreate"
              >
                + 新建分享
              </button>
            </div>
          </div>
        </template>

        <!-- 配置态（新建分享） -->
        <template v-else>
          <div class="flex shrink-0 items-start gap-2.5 px-5 pt-4 pb-3">
            <div class="min-w-0">
              <button
                v-if="totalHistoryCount > 0"
                type="button"
                class="mb-2 inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50"
                :disabled="submitting"
                @click="goList"
              >
                ← 返回已有分享 ({{ activeRows.length > 0 ? `${activeRows.length} 生效` : `${totalHistoryCount} 历史` }})
              </button>
              <h3 class="text-[15px] font-extrabold text-gray-900">
                {{ totalHistoryCount > 0 ? '新建会话分享' : '分享会话' }}
              </h3>
              <p class="mt-1 line-clamp-2 text-[11.5px] leading-relaxed text-gray-400">{{ conversationTitle }}</p>
            </div>
            <button
              class="ml-auto text-gray-400 hover:text-gray-600 disabled:opacity-40"
              :disabled="submitting"
              aria-label="关闭"
              @click="close"
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto px-5 pb-1">
            <!-- 列表加载失败降级提示：不阻塞新建，允许手动重试 -->
            <div
              v-if="listError"
              class="mb-3 flex items-center justify-between gap-2 rounded-[9px] border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-800"
            >
              <span>{{ listError }}</span>
              <button type="button" class="shrink-0 font-bold text-primary hover:underline" @click="loadExistingShares">重试</button>
            </div>

            <!-- 仅有已失效记录时的轻量历史提示条 -->
            <div
              v-else-if="activeRows.length === 0 && inactiveRows.length > 0"
              class="mb-3 flex items-center justify-between gap-2 rounded-[9px] border border-gray-200 bg-slate-50 px-2.5 py-1.5 text-[11px] text-gray-500"
            >
              <span>该会话曾有 <b class="text-gray-700">{{ inactiveRows.length }}</b> 条分享（均已失效）</span>
              <button type="button" class="shrink-0 font-bold text-primary hover:underline" @click="goList">查看历史记录 &gt;</button>
            </div>

            <div class="mt-1 text-[11.5px] font-bold text-gray-700">访问方式</div>
            <div class="mt-2 grid grid-cols-2 gap-2">
              <button
                v-for="option in ACCESS_OPTIONS"
                :key="option.value"
                class="rounded-[11px] border px-2.5 py-2.5 text-left transition-colors"
                :class="accessMode === option.value
                  ? 'border-primary bg-primary/5 ring-1 ring-primary/25'
                  : 'border-gray-200 hover:border-gray-300'"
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
                <span class="mt-1 block text-[10.5px] leading-snug text-gray-400">{{ option.desc }}</span>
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
                  maxlength="32"
                  aria-label="访问密码"
                  class="h-9 flex-1 rounded-[9px] border border-gray-200 px-2.5 font-mono text-[13px] tracking-[0.14em] text-gray-800 outline-none focus:border-primary"
                  @input="errorMessage = ''"
                />
                <button class="h-9 shrink-0 rounded-lg border border-gray-200 px-3 text-[12px] font-semibold text-gray-600" @click="secret = generateShareSecret()">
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
            </div>
            <div class="mt-2 flex items-center gap-1.5">
              <input
                v-model.number="customValue"
                type="number"
                min="1"
                placeholder="自定义"
                aria-label="自定义有效期数值"
                class="h-8 w-[76px] rounded-lg border border-gray-200 px-2 text-[12.5px] outline-none focus:border-primary"
                @focus="expiryMode = 'custom'"
              />
              <select
                v-model="customUnit"
                aria-label="自定义有效期单位"
                class="h-8 rounded-lg border border-gray-200 px-2 text-[12.5px] outline-none focus:border-primary"
                @focus="expiryMode = 'custom'"
                @change="expiryMode = 'custom'"
              >
                <option value="hour">小时</option>
                <option value="day">天</option>
              </select>
            </div>

            <div class="mt-3 flex items-center justify-between gap-3 rounded-[10px] border border-gray-200 bg-gray-50/60 px-3 py-2">
              <div class="min-w-0">
                <div class="text-[11.5px] font-bold text-gray-700">页面水印</div>
                <p class="mt-0.5 text-[10.5px] text-gray-400">在分享页平铺查看时间与分享人账号，防止截屏外泄</p>
              </div>
              <button
                type="button"
                role="switch"
                :aria-checked="watermarkEnabled"
                aria-label="页面水印开关"
                class="relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors"
                :class="watermarkEnabled ? 'bg-primary' : 'bg-gray-300'"
                @click="watermarkEnabled = !watermarkEnabled"
              >
                <span
                  class="inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow transition-transform"
                  :class="watermarkEnabled ? 'translate-x-[18px]' : 'translate-x-[3px]'"
                />
              </button>
            </div>

            <div class="mt-3 flex items-start gap-1.5 rounded-[9px] border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] leading-relaxed text-amber-800">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="mt-0.5 shrink-0">
                <circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16.5v.5" />
              </svg>
              <span>
                只包含已完成的 <b>{{ latestTurnCount }}</b> 轮问答{{ running ? '（当前仍在生成，后续轮次不会带出）' : '' }}；
                思考过程、工具调用与生成的文件不会随分享带出。
              </span>
            </div>

            <p v-if="effectiveActiveCount > 0" class="mt-2 text-[10.5px] text-gray-400">
              该会话已有 {{ effectiveActiveCount }} 条生效中的分享，本次会创建一条新的独立链接。
            </p>
            <p v-if="errorMessage" class="mt-2 text-[11px] text-red-500">{{ errorMessage }}</p>
          </div>

          <div class="mt-3 flex shrink-0 items-center gap-2 border-t border-gray-100 bg-slate-50/60 px-5 py-3.5">
            <span class="text-[10.5px] text-gray-400">{{ expiryHint }}</span>
            <div class="ml-auto flex gap-2">
              <button
                class="rounded-lg px-3 py-2 text-[12.5px] font-semibold text-gray-500 hover:bg-gray-100 disabled:opacity-40"
                :disabled="submitting"
                @click="totalHistoryCount > 0 ? goList() : close()"
              >
                {{ totalHistoryCount > 0 ? '返回' : '取消' }}
              </button>
              <button
                class="rounded-lg bg-primary px-4 py-2 text-[12.5px] font-semibold text-white disabled:opacity-60"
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
 * 会话分享弹窗（方案 A：智能视图切换）：
 * - 打开时按 `conversation_id` 拉取该会话的已有分享记录：
 *   - 已有生效中分享 → 先展示列表态（支持复制分享信息/仅链接/密码、行内展开二维码、
 *     作废二次确认、识别快照轮次是否落后当前会话），点「+ 新建分享」切入配置态；
 *   - 无生效中分享（首次分享或仅剩历史已失效）→ 直接进入配置态，零多余点击；
 * - 配置态（访问方式 / 密码 / 有效期 / 水印）→ 结果态（二维码与链接/密码分开复制）。
 *
 * **层级是 1300，不是原来的 70**：聊天页里「浏览工作空间」抽屉是 `z-[125]`、它内部弹窗
 * `z-[131]`、画布拖拽遮罩 `z-[300]`、聊天输入浮层 `z-[1200]`——70 在抽屉打开时会被整块压在
 * 下面（弹窗只露出左边一截）。1300 同时盖住上述各层，又低于 toast（9950+）。
 * 文件分享弹窗 `ShareFileDialog` 用的是同一个值，两者视觉层级保持一致。
 *
 * 有效期换算、密码生成、状态推导都走 `shareExpiry` 里的纯函数，不在这里重算——前端自己算一套
 * 就会出现「弹窗写 7 天、列表显示 6 天后过期」。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import {
  createConversationShare,
  listConversationShares,
  revokeConversationShare,
  type AuthHeaders,
  type ShareExpiryPayload,
  type ShareListItem,
} from '@/api/chatShare'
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
    conversationId: string
    conversationTitle?: string
    turnCount?: number
    running?: boolean
    existingActiveCount?: number
    /** 嵌入场景由调用方注入 Bearer / X-API-Key，门户页不传（走 Cookie）。 */
    authHeaders?: AuthHeaders
  }>(),
  {
    conversationTitle: '',
    turnCount: 0,
    running: false,
    existingActiveCount: 0,
    authHeaders: undefined,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'created', item: ShareListItem): void
  (e: 'revoked', shareId: string): void
  (e: 'toast', message: string, type: 'success' | 'error' | 'info' | 'warning'): void
}>()

const ACCESS_OPTIONS = [
  { value: 'public' as const, label: '公开链接', desc: '拿到链接的人都能直接查看' },
  { value: 'secret' as const, label: '密钥访问', desc: '需要输入访问密码才能查看' },
]

const EXISTING_PAGE_SIZE = 100

type DialogViewMode = 'loading' | 'list' | 'create' | 'result'
type ShareRow = ShareListItem & { state: ShareStatus }

const viewMode = ref<DialogViewMode>('create')
const existingShares = ref<ShareListItem[]>([])
const remoteTotal = ref(0)
const listError = ref('')
const showInactive = ref(false)
const qrOpenId = ref('')
const qrCache = ref<Record<string, string>>({})
const qrFailed = ref<Record<string, boolean>>({})
const confirmRevokeId = ref('')
const revokingId = ref('')
const copiedRowKey = ref('')
/** 请求代数：关闭或切换会话时递增，所有异步回调写弹窗状态前均校验代数，杜绝跨会话串数据。 */
let loadSeq = 0
let copyResetTimer: ReturnType<typeof setTimeout> | null = null
let rowCopyResetTimer: ReturnType<typeof setTimeout> | null = null

const accessMode = ref<'public' | 'secret'>('secret')
const secret = ref(generateShareSecret())
const expiryMode = ref<'preset' | 'custom' | 'permanent'>('preset')
const presetValue = ref<ExpiryPresetValue>('7d')
const customValue = ref<number | null>(null)
const customUnit = ref<'hour' | 'day'>('day')
const watermarkEnabled = ref(true)
const submitting = ref(false)
const errorMessage = ref('')
const result = ref<ShareListItem | null>(null)
const copied = ref<'' | 'url' | 'secret' | 'all'>('')
/** 结果态二维码：只编码链接，不编码密码（扫码者仍需自行输入密码）。 */
const qrDataUrl = ref('')

const shareRows = computed<ShareRow[]>(() =>
  existingShares.value.map((item) => ({ ...item, state: deriveShareStatus(item) })),
)
const activeRows = computed<ShareRow[]>(() =>
  shareRows.value.filter((item) => item.state === 'active'),
)
const inactiveRows = computed<ShareRow[]>(() =>
  shareRows.value.filter((item) => item.state !== 'active'),
)
const totalHistoryCount = computed(() => Math.max(remoteTotal.value, shareRows.value.length))
const hasTruncatedHistory = computed(() => totalHistoryCount.value > existingShares.value.length)
const effectiveActiveCount = computed(() =>
  activeRows.value.length > 0 ? activeRows.value.length : props.existingActiveCount,
)
const isInactiveExpanded = computed(() => showInactive.value || activeRows.value.length === 0)
/** 轮次对比基准：取侧栏传入轮次与已知快照最大轮次的较大值，避免侧栏缓存滞后导致数字打架。 */
const latestTurnCount = computed(() => {
  let maxTurns = Number(props.turnCount || 0)
  for (const item of existingShares.value) {
    const turns = Number(item.turn_count || 0)
    if (turns > maxTurns) maxTurns = turns
  }
  return maxTurns
})
const hasStaleActive = computed(
  () =>
    latestTurnCount.value > 0 &&
    activeRows.value.some((item) => item.turn_count < latestTurnCount.value),
)
const allActiveStale = computed(
  () =>
    latestTurnCount.value > 0 &&
    activeRows.value.length > 0 &&
    activeRows.value.every((item) => item.turn_count < latestTurnCount.value),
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

const expiryHint = computed(() => {
  if (customInvalid.value) return '请填写自定义有效期'
  const choice = expiryChoice.value
  const target = resolveExpiry(choice)
  if (!target) return describeExpiry(choice)
  return `${describeExpiry(choice)}（${formatInPlatformTimezone(target)}）`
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

function isSnapshotFresh(item: ShareListItem): boolean {
  return latestTurnCount.value <= 0 || item.turn_count >= latestTurnCount.value
}

function isSecretUnavailable(item: ShareListItem): boolean {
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

/** 每次打开或切入新建表单都回到默认值：上次填的密码不该在别人面前残留。 */
function resetForm(): void {
  accessMode.value = 'secret'
  secret.value = generateShareSecret()
  expiryMode.value = 'preset'
  presetValue.value = '7d'
  customValue.value = null
  customUnit.value = 'day'
  watermarkEnabled.value = true
  submitting.value = false
  errorMessage.value = ''
  result.value = null
  qrDataUrl.value = ''
  copied.value = ''
}

function resetAll(): void {
  clearCopyTimers()
  resetForm()
  existingShares.value = []
  remoteTotal.value = 0
  listError.value = ''
  showInactive.value = false
  qrOpenId.value = ''
  qrCache.value = {}
  qrFailed.value = {}
  confirmRevokeId.value = ''
  revokingId.value = ''
  copiedRowKey.value = ''
}

async function loadExistingShares(): Promise<void> {
  const convId = String(props.conversationId || '').trim()
  if (!convId) {
    existingShares.value = []
    remoteTotal.value = 0
    viewMode.value = 'create'
    return
  }
  const seq = ++loadSeq
  viewMode.value = 'loading'
  listError.value = ''
  try {
    const data = await listConversationShares(
      { conversation_id: convId, page: 1, page_size: EXISTING_PAGE_SIZE },
      props.authHeaders,
    )
    if (seq !== loadSeq || !props.visible) return
    existingShares.value = data?.items || []
    remoteTotal.value = Number(data?.total || existingShares.value.length)
    // 有生效中的分享优先展示列表复用；否则直达新建表单，首次分享零额外步骤
    viewMode.value = activeRows.value.length > 0 ? 'list' : 'create'
  } catch {
    if (seq !== loadSeq || !props.visible) return
    // 拉取已有列表失败时不阻断创建，降级进表单并提示可重试
    listError.value = '未能读取已有分享记录，仍可直接新建分享'
    viewMode.value = 'create'
  }
}

watch(
  () => [props.visible, props.conversationId] as const,
  ([visible]) => {
    if (!visible) {
      loadSeq += 1
      clearCopyTimers()
      return
    }
    resetAll()
    void loadExistingShares()
  },
  { immediate: true },
)

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.visible && !event.isComposing) {
    close()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  loadSeq += 1
  clearCopyTimers()
  window.removeEventListener('keydown', handleKeydown)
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

function close(): void {
  if (submitting.value) return
  emit('close')
}

async function copy(text: string, kind: 'url' | 'secret' | 'all' = 'url'): Promise<void> {
  const ok = await copyToClipboard(text)
  if (!ok) {
    emit('toast', '复制失败，请手动选中复制', 'error')
    return
  }
  copied.value = kind
  emit('toast', '已复制到剪贴板', 'success')
  if (copyResetTimer) clearTimeout(copyResetTimer)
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

async function copyRowInfo(item: ShareListItem): Promise<void> {
  if (isSecretUnavailable(item)) {
    emit('toast', '该分享密码无法回显，建议新建分享', 'warning')
    return
  }
  const text = buildShareCopyText({
    title: item.title || props.conversationTitle,
    url: item.url,
    secret: item.secret,
  })
  await copyRowText(text, `all:${item.share_id}`, '分享信息')
}

async function copyRowUrl(item: ShareListItem): Promise<void> {
  await copyRowText(item.url, `url:${item.share_id}`, '分享链接')
}

async function copyRowSecret(item: ShareListItem): Promise<void> {
  await copyRowText(item.secret || '', `pwd:${item.share_id}`, '访问密码')
}

async function toggleRowQr(item: ShareListItem): Promise<void> {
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

function openRowPreview(item: ShareListItem): void {
  if (!item.url) return
  window.open(item.url, '_blank', 'noopener,noreferrer')
}

async function revokeRow(shareId: string): Promise<void> {
  const reqSeq = loadSeq
  revokingId.value = shareId
  try {
    await revokeConversationShare(shareId, props.authHeaders)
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
    if (reqSeq === loadSeq) {
      revokingId.value = ''
    }
  }
}

/** 生成二维码；库不可用或链接为空时静默降级（详情行仍可复制）。 */
async function loadQrCode(url: string): Promise<void> {
  const reqSeq = loadSeq
  const next = url ? await generateQRCodeDataUrl(url) : ''
  if (reqSeq !== loadSeq || !props.visible) return
  qrDataUrl.value = next
}

/** 一键复制「介绍 + 链接 + 密码」，省掉分别复制两次。 */
async function copyShareInfo(): Promise<void> {
  if (!result.value) return
  const text = buildShareCopyText({
    title: result.value.title,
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
  if (!props.conversationId) {
    errorMessage.value = '当前会话还不支持分享'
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
  const reqSeq = loadSeq

  submitting.value = true
  errorMessage.value = ''
  try {
    const created = await createConversationShare(
      {
        conversation_id: props.conversationId,
        access_mode: accessMode.value,
        secret: accessMode.value === 'secret' ? secret.value.trim() : undefined,
        expiry,
        watermark_enabled: watermarkEnabled.value,
      },
      props.authHeaders,
    )
    emit('created', created)
    // 若提交期间弹窗已关闭或切到了其它会话，绝不把旧会话的新分享写进当前弹窗
    if (reqSeq !== loadSeq || !props.visible) return
    existingShares.value = [created, ...existingShares.value]
    remoteTotal.value = Math.max(remoteTotal.value + 1, existingShares.value.length)
    result.value = created
    viewMode.value = 'result'
    void loadQrCode(created.url)
  } catch (error) {
    if (reqSeq !== loadSeq || !props.visible) return
    const detail = await readErrorDetail(
      (error as { response?: { data?: unknown } })?.response?.data,
    )
    errorMessage.value = detail || '创建分享失败，请稍后重试'
  } finally {
    if (reqSeq === loadSeq) {
      submitting.value = false
    }
  }
}
</script>
