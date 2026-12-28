<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[9999] flex justify-end bg-gray-900/40 backdrop-blur-sm"
      @click.self="close"
    >
      <div class="flex h-full w-full max-w-3xl flex-col bg-white shadow-2xl">
        <!-- 头部 -->
        <div class="flex shrink-0 items-start justify-between border-b border-gray-100 px-6 py-4">
          <div>
            <h2 class="text-lg font-bold text-gray-900">同步 LDAP 用户</h2>
            <p class="mt-0.5 text-xs text-gray-400">
              配置自动同步周期与手动同步，数据来自企业目录
            </p>
          </div>
          <button class="rounded-lg p-2 transition-colors hover:bg-gray-100" @click="close">
            <span class="text-lg leading-none text-gray-400">×</span>
          </button>
        </div>

        <!-- 页签：配置 / 同步日志 -->
        <div class="flex shrink-0 gap-5 border-b border-gray-100 px-6">
          <button
            type="button"
            class="-mb-px border-b-2 pb-2.5 pt-1 text-[13px] font-semibold transition-colors"
            :class="activeTab === 'config'
              ? 'border-primary text-primary'
              : 'border-transparent text-gray-500 hover:text-gray-700'"
            @click="activeTab = 'config'"
          >配置</button>
          <button
            type="button"
            class="-mb-px flex items-center gap-1.5 border-b-2 pb-2.5 pt-1 text-[13px] font-semibold transition-colors"
            :class="activeTab === 'logs'
              ? 'border-primary text-primary'
              : 'border-transparent text-gray-500 hover:text-gray-700'"
            @click="activeTab = 'logs'"
          >
            同步日志
          </button>
        </div>

        <!-- 同步日志 -->
        <div v-if="activeTab === 'logs'" class="flex-1 overflow-y-auto p-6">
          <SyncLogPanel source="ldap" />
        </div>

        <!-- 主体 -->
        <div v-else class="flex-1 space-y-6 overflow-y-auto p-6">
          <!-- 总开关：关闭即隐藏下方全部配置（与「同步第三方用户」一致） -->
          <div class="flex items-center justify-between gap-3 rounded-xl border border-gray-200 bg-gray-50 px-4 py-3">
            <div>
              <p class="text-[13px] font-semibold text-gray-800">启用 LDAP 用户同步</p>
              <p class="mt-0.5 text-[11px] text-gray-400">关闭后下方配置不可用，已注册的定时任务会立即移除</p>
            </div>
            <button
              type="button"
              role="switch"
              :aria-checked="syncEnabled"
              class="relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border-2 border-transparent transition-colors"
              :class="syncEnabled ? 'bg-primary' : 'bg-gray-300'"
              @click="syncEnabled = !syncEnabled"
            >
              <span
                class="inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform"
                :class="syncEnabled ? 'translate-x-5' : 'translate-x-0'"
              ></span>
            </button>
          </div>

          <div
            v-if="!syncEnabled"
            class="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-8 text-center"
          >
            <p class="text-[12.5px] text-gray-500">同步已关闭，配置项已隐藏</p>
            <p class="mt-1.5 text-[11px] text-gray-400">打开上方开关后才会出现目录匹配、字段映射与同步设置</p>
          </div>

          <template v-else>
          <div
            v-if="loadError"
            class="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[12px] leading-relaxed text-rose-700"
          >
            {{ loadError }}
          </div>
          <div
            v-if="actionError"
            class="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[12px] leading-relaxed text-rose-700"
          >
            {{ actionError }}
          </div>
          <!-- ⓪ 目录连接与用户匹配（只读，配置在参数页） -->
          <section class="space-y-3">
            <h3 class="border-l-4 border-primary pl-2 text-sm font-bold text-gray-800">目录连接与用户匹配</h3>
            <div class="rounded-xl border border-gray-200 bg-white p-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="rounded-full border border-gray-200 bg-gray-50 px-2 py-0.5 text-[11px] font-medium text-gray-500">
                  连接信息在参数页维护
                </span>
                <button
                  type="button"
                  class="text-[11.5px] font-semibold text-primary hover:text-primary-dark"
                  @click="goToParams"
                >
                  去参数页修改 →
                </button>
              </div>

              <div class="mt-2 flex flex-wrap gap-1.5">
                <span
                  v-for="chip in connectionChips"
                  :key="chip"
                  class="rounded border border-gray-200 bg-gray-50 px-1.5 py-0.5 font-mono text-[10.5px] text-gray-600"
                >
                  {{ chip }}
                </span>
              </div>

              <div class="mt-3 border-t border-gray-100 pt-2.5">
                <p class="text-[11px] font-semibold text-gray-600">用户过滤器（只读）</p>
                <div class="mt-1 rounded-lg border border-gray-200 bg-gray-50 px-2.5 py-1.5">
                  <code class="break-all font-mono text-[11px] text-slate-700">{{ userFilter || '（未配置，使用默认范围）' }}</code>
                </div>
                <p class="mt-1.5 text-[11px] leading-relaxed text-gray-400">
                  它决定「哪些人算这个目录里的用户」，登录与预览都在用同一份。改它会同时改变可登录范围与同步范围，
                  所以只允许在参数页改 —— 那里配完能立刻点预览验证效果。
                </p>
              </div>
            </div>
          </section>

          <!-- ① 字段映射 -->
          <section class="space-y-3">
            <LdapFieldMapping v-model="attrMap" :disabled="!syncEnabled" />
          </section>

          <!-- ② 账号处理策略 -->
          <section class="space-y-3">
            <h3 class="border-l-4 border-primary pl-2 text-sm font-bold text-gray-800">账号处理策略</h3>
            <div class="rounded-xl border border-gray-200 bg-white p-3">
              <p class="mb-2.5 text-[11.5px] font-semibold text-gray-700">同步建号的参数</p>
              <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <p class="mb-1 text-[11px] text-gray-400">系统身份</p>
                  <div class="flex items-center gap-2">
                    <span class="rounded border border-gray-200 bg-gray-100 px-1.5 py-0.5 text-[11px] text-gray-600">普通用户 (user)</span>
                    <span class="text-[10.5px] text-gray-400">固定，不提供管理员选项</span>
                  </div>
                </div>
                <div>
                  <p class="mb-1 text-[11px] text-gray-400">
                    初始状态 <code class="font-mono text-[10px]">ldap_initial_status</code>
                  </p>
                  <select
                    v-model="initialStatus"
                    :disabled="!syncEnabled"
                    class="w-full rounded-lg border border-gray-300 bg-white px-2 py-1.5 text-[12.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
                  >
                    <option value="enabled">直接启用</option>
                    <option value="pending">待审核</option>
                  </select>
                </div>
              </div>

              <div class="mt-3">
                <p class="mb-1 text-[11px] text-gray-400">
                  默认业务角色 <code class="font-mono text-[10px]">ldap_default_business_roles</code>
                </p>
                <RolePicker
                  v-model="defaultRoleIds"
                  :roles="businessRoles"
                  :disabled="!syncEnabled"
                  :loading="roleLoading"
                  loading-text="正在加载角色…"
                />
                <p class="mt-1 text-[11px] leading-relaxed text-gray-400">
                  可多选、支持搜索。同步建出来的账号一律是普通用户，权限只由业务角色兑现 ——
                  建号不该顺带给人管理员身份。
                </p>
              </div>
            </div>

            <div class="rounded-xl border border-gray-200 bg-gray-50/60 px-3 py-2.5">
              <p class="text-[11.5px] font-semibold text-gray-600">组织架构（OU）不同步</p>
              <p class="mt-1 text-[11px] leading-relaxed text-gray-500">
                部门继续由「部门管理」维护，同步时只把 OU 路径写进用户备注。
                内置保护账号（<code class="font-mono">admin</code>）在登录 / 同步 / 归位三条路径上由代码直接跳过，不提供配置项。
              </p>
            </div>
          </section>

          <!-- ⑤ 定时同步 -->
          <section class="space-y-3">
            <div class="flex items-center justify-between">
              <h3 class="border-l-4 border-primary pl-2 text-sm font-bold text-gray-800">定时同步</h3>
              <label class="inline-flex cursor-pointer items-center gap-2">
                <input
                  v-model="autoEnabled"
                  type="checkbox"
                  class="h-4 w-4 accent-primary"
                  @change="onAutoEnabledChange"
                />
                <span class="text-xs text-gray-500">{{ autoEnabled ? "已开启" : "已关闭" }}</span>
              </label>
            </div>
            <p class="text-xs text-gray-400">
              与「第三方用户同步」用同一个调度器，周期选项一致。
            </p>

            <div class="grid grid-cols-2 gap-2">
              <button
                v-for="opt in scheduleOptions"
                :key="opt.value"
                type="button"
                class="rounded-xl border px-3 py-2.5 text-left transition-all disabled:cursor-not-allowed disabled:opacity-50"
                :class="schedule === opt.value ? 'border-primary bg-primary/10 text-primary' : 'border-gray-200 text-gray-600 hover:border-gray-300'"
                :disabled="!autoEnabled"
                @click="schedule = opt.value"
              >
                <div class="text-sm font-medium">{{ opt.label }}</div>
                <div class="mt-0.5 text-[11px] opacity-70">{{ opt.desc }}</div>
              </button>
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label class="mb-1 block text-xs font-medium text-gray-600">同步范围</label>
                <select v-model="scope" class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm outline-none focus:border-primary">
                  <option value="both">新建 + 更新资料（推荐）</option>
                  <option value="create_only">仅新建未开通的人</option>
                  <option value="refresh_only">仅更新已有用户的资料</option>
                </select>
              </div>
              <div>
                <label class="mb-1 block text-xs font-medium text-gray-600">目录里查不到的人</label>
                <div class="flex items-center gap-2 py-2">
                  <span class="rounded bg-gray-100 px-1.5 py-0.5 text-xs text-gray-600">不动本地账号</span>
                  <span class="text-[11px] text-gray-400">固定行为</span>
                </div>
              </div>
            </div>

            <div class="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-[11px] leading-relaxed text-amber-800">
              离职的人本来就登不进来（登录时目录会直接拒绝），所以「不动账号」已经是安全的。
              自动禁用反而是风险最高的一步：目录临时不可达或搜索不全时，一次误判就能把全员下线。
            </div>
          </section>

          <!-- ② 账号来源归位 -->
          <section class="space-y-3">
            <h3 class="border-l-4 border-primary pl-2 text-sm font-bold text-gray-800">账号来源归位</h3>
            <p class="text-xs leading-relaxed text-gray-500">
              目录里存在、但来源仍标着「本地」的账号，可改标为 LDAP。
              这只是<strong>修正来源标记</strong>（用户列表与审计会显示为「目录」）——
              <strong>不封本地密码通道</strong>：本地密码与域密码是两条独立通道，标完照样能登。
              目录里没有的账号（平台手工建的外部账号）会被自动跳过。
            </p>
            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="rounded-lg border border-gray-200 px-3 py-1.5 text-sm font-medium text-gray-600 hover:border-primary hover:text-primary disabled:opacity-50"
                :disabled="busy.retag"
                @click="previewRetag"
              >
                {{ busy.retag ? "读取中…" : "预览将标记名单" }}
              </button>
              <span class="text-[11px] text-gray-400">只出报告不落库，确认名单没问题再执行</span>
            </div>

            <div v-if="retagResult" class="space-y-2 rounded-lg border border-sky-200 bg-sky-50 p-3">
              <p class="text-xs font-semibold text-sky-900">
                干跑结果：将标记 {{ retagResult.would_tag.length }} 人，跳过 {{ retagResult.skipped.length }} 人
              </p>
              <p class="text-[11px] leading-relaxed text-sky-800">
                跳过原因：不在目录 <strong>{{ retagResult.not_in_directory ?? skippedReason('not_in_directory') }}</strong> 人 ·
                保护账号 <strong>{{ skippedReason('protected') }}</strong> 人
              </p>
              <p v-if="retagResult.truncated" class="text-[11px] font-semibold text-rose-700">
                ⚠ 目录返回达 {{ retagResult.directory_limit || 5000 }} 条上限，超出部分未纳入本次归位判断。
              </p>
              <details class="text-[11px] text-sky-800">
                <summary class="cursor-pointer select-none">查看将标记的账号（前 50 个）</summary>
                <div class="mt-1 max-h-32 overflow-y-auto font-mono text-[10px] leading-relaxed">
                  {{ retagResult.would_tag.slice(0, 50).join("、") || "（无）" }}
                </div>
              </details>
              <button
                type="button"
                class="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
                :disabled="busy.retag || retagResult.would_tag.length === 0"
                @click="applyRetag"
              >
                确认标记这 {{ retagResult.would_tag.length }} 个账号
              </button>
            </div>
          </section>

          <!-- ⑦ 手动同步 -->
          <section class="space-y-3">
            <div class="flex items-center justify-between gap-3">
              <h3 class="border-l-4 border-primary pl-2 text-sm font-bold text-gray-800">手动同步</h3>
              <button
                type="button"
                class="text-sm font-medium text-primary hover:text-primary-dark disabled:opacity-50"
                :disabled="busy.load"
                @click="loadDirectory"
              >
                {{ busy.load ? "刷新中…" : "刷新目录" }}
              </button>
            </div>

            <div
              v-if="directoryTruncated"
              class="rounded-lg border-l-[3px] border-rose-400 bg-rose-50 px-3 py-2 text-[11.5px] leading-relaxed text-rose-700"
            >
              ⚠ 目录返回达 {{ directoryLimit }} 条上限，列表只包含前 {{ directoryLimit }} 人 —— 超出部分未列出，请缩小「用户过滤器」或根 DN 后再同步。
            </div>

            <div class="inline-flex rounded-full bg-gray-100 p-1">
              <button
                type="button"
                class="rounded-full px-4 py-1.5 text-xs font-semibold transition-all"
                :class="mode === 'create' ? 'bg-white text-primary shadow-sm' : 'text-gray-500'"
                @click="switchMode('create')"
              >
                新建账号（{{ createCandidates.length }}）
              </button>
              <button
                type="button"
                class="rounded-full px-4 py-1.5 text-xs font-semibold transition-all"
                :class="mode === 'refresh' ? 'bg-white text-primary shadow-sm' : 'text-gray-500'"
                @click="switchMode('refresh')"
              >
                仅更新资料（{{ refreshCandidates.length }}）
              </button>
            </div>

            <input
              v-model="keyword"
              type="search"
              placeholder="搜索姓名 / 账号 / 邮箱"
              class="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm outline-none focus:border-primary"
            />

            <div class="overflow-hidden rounded-xl border border-gray-200">
              <table class="min-w-full divide-y divide-gray-100 text-sm">
                <thead class="bg-gray-50">
                  <tr>
                    <th class="w-10 px-3 py-2">
                      <input type="checkbox" :checked="allPicked" class="h-4 w-4 accent-primary" @change="toggleAll" />
                    </th>
                    <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">账号 / 姓名</th>
                    <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">邮箱</th>
                    <th class="px-3 py-2 text-left text-xs font-semibold text-gray-500">
                      备注（OU）
                    </th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-gray-50">
                  <tr v-if="currentList.length === 0">
                    <td colspan="4" class="px-3 py-10 text-center text-sm text-gray-400">
                      {{ busy.load ? "加载中…" : loadError ? "目录读取失败，见上方提示" : mode === "create" ? "没有未开通的账号" : "没有可更新的已开通账号" }}
                    </td>
                  </tr>
                  <tr v-for="item in currentList" :key="item.user_name" class="hover:bg-gray-50/60">
                    <td class="px-3 py-2">
                      <input
                        v-model="pickedNames"
                        type="checkbox"
                        :value="item.user_name"
                        class="h-4 w-4 accent-primary"
                      />
                    </td>
                    <td class="px-3 py-2">
                      <div class="font-semibold text-gray-800">{{ item.user_name }}</div>
                      <div class="text-xs text-gray-400">{{ item.real_name }}</div>
                    </td>
                    <td class="px-3 py-2 text-xs text-gray-600">{{ item.email || "—" }}</td>
                    <td class="px-3 py-2 text-xs text-gray-500">{{ item.remark || "—" }}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <div v-if="mode === 'refresh'" class="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-[11px] leading-relaxed text-amber-800">
              仅更新资料：对列出的每个已开通账号重写姓名 / 邮箱 / 手机 / 职位与备注里的 OU 文本，
              <strong>不动角色、不动密码、不动状态、不改部门挂靠</strong>。
              这里列出的是全部已开通账号（没有做差异比对，内容一致的会记成「无变化」跳过）。
            </div>
          </section>
          </template>
        </div>

        <!-- 底部操作 -->
        <div class="shrink-0 space-y-3 border-t border-gray-100 bg-gray-50 px-6 py-4">
          <!-- 角色统一由上方「默认业务角色」决定，这里不再重复选一次 -->
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-4 py-2 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-100 disabled:opacity-50"
              :disabled="busy.submit || busy.save || configLoadFailed"
              @click="saveConfig"
            >
              {{ busy.save ? "保存中…" : "保存配置" }}
            </button>
            <div class="flex-1"></div>
            <button
              type="button"
              class="rounded-lg bg-primary/10 px-4 py-2 text-sm font-semibold text-primary transition-colors hover:bg-primary/20 disabled:opacity-50"
              :disabled="busy.submit || !syncEnabled || currentList.length === 0"
              @click="askSyncAll"
            >
              同步全部 ({{ currentList.length }})
            </button>
            <button
              type="button"
              class="rounded-lg bg-primary px-5 py-2 text-sm font-bold text-white shadow-sm transition-all hover:bg-primary-dark disabled:opacity-50"
              :disabled="busy.submit || !syncEnabled || pickedNames.length === 0"
              @click="submit"
            >
              {{ busy.submit ? "同步中…" : mode === "create" ? `同步选中 ${pickedNames.length} 个` : `更新选中 ${pickedNames.length} 人` }}
            </button>
          </div>
          <!-- 同步结果：此前只写 console，管理员以为「列表刷新了 = 全部成功」 -->
          <div
            v-if="lastResult"
            class="rounded-lg border px-3 py-2 text-[11.5px] leading-relaxed"
            :class="(lastResult.failed || []).length ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-emerald-200 bg-emerald-50 text-emerald-800'"
          >
            上次同步：新建 <strong>{{ lastResult.created || 0 }}</strong> ·
            更新 <strong>{{ lastResult.updated || 0 }}</strong> ·
            跳过 <strong>{{ (lastResult.skipped || []).length }}</strong> ·
            失败 <strong>{{ (lastResult.failed || []).length }}</strong>
            <ul v-if="(lastResult.warnings || []).length" class="mt-1.5 space-y-1">
              <li
                v-for="w in lastResult.warnings"
                :key="w.code"
                class="rounded border-l-[3px] border-amber-400 bg-amber-50 px-2 py-1.5 text-[11px] leading-relaxed text-amber-800"
              >
                {{ w.message }}
              </li>
            </ul>
            <p v-if="lastResult.truncated" class="mt-1 font-semibold text-rose-700">
              ⚠ 目录返回达 {{ lastResult.directory_limit || 5000 }} 条上限，超出部分本次未处理 —— 请按名单分批同步。
            </p>
            <details v-if="(lastResult.failed || []).length" class="mt-1">
              <summary class="cursor-pointer select-none">查看失败明细</summary>
              <ul class="mt-1 max-h-24 space-y-0.5 overflow-y-auto font-mono text-[10.5px]">
                <li v-for="f in (lastResult.failed || []).slice(0, 50)" :key="f.user_name + (f.reason || '')">
                  {{ f.user_name || '—' }} · {{ f.reason || 'unknown' }}{{ f.detail ? ` · ${f.detail}` : '' }}
                </li>
              </ul>
            </details>
          </div>
          <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-gray-400">
            <span v-if="configDirty()" class="font-semibold text-amber-600">● 有未保存改动</span>
            <span>角色统一用上方「默认业务角色」；部门只写备注里的 OU 文本，不改挂靠关系。</span>
          </div>
        </div>
      </div>

      <!-- 同步全部的二次确认：一次影响整个目录，不能一键就跑 -->
      <div
        v-if="confirmAllOpen"
        class="absolute inset-0 z-10 flex items-center justify-center bg-gray-900/40 p-6"
        @click.self="confirmAllOpen = false"
      >
        <div class="w-full max-w-md rounded-2xl bg-white p-5 shadow-2xl">
          <h3 class="text-[15px] font-bold text-gray-900">
            确认同步全部 {{ currentList.length }} 个{{ mode === "create" ? "未开通账号" : "已开通账号" }}？
          </h3>
          <div class="mt-2.5 space-y-2 text-[12px] leading-relaxed text-gray-600">
            <p v-if="mode === 'create'">
              将为目录里这 <strong>{{ currentList.length }}</strong> 个还没开通的人<strong>批量建号</strong>，
              并按上方「默认业务角色」分配权限。
            </p>
            <p v-else>
              将用目录资料<strong>更新</strong>这 <strong>{{ currentList.length }}</strong> 个人的姓名 / 邮箱 / 手机 / 职位与备注里的 OU 文本。
              <strong>不动角色、不动密码、不动状态、不改部门挂靠</strong>。
            </p>
            <p class="rounded-lg bg-amber-50 px-2.5 py-2 text-amber-800">
              这是一次批量写入，人数较多时可能耗时较久。确认前请先核对上方预览列表。
            </p>
          </div>
          <div class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded-lg border border-gray-200 bg-white px-4 py-2 text-sm text-gray-700 hover:bg-gray-50"
              @click="confirmAllOpen = false"
            >
              取消
            </button>
            <button
              type="button"
              class="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white hover:bg-primary-dark disabled:opacity-50"
              :disabled="busy.submit"
              @click="confirmSyncAll"
            >
              确认同步全部
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import axios from "../utils/axios";
import LdapFieldMapping from "./system/LdapFieldMapping.vue";
import SyncLogPanel from "./SyncLogPanel.vue";
import RolePicker from "./system/RolePicker.vue";

const props = defineProps<{ visible: boolean }>();
const activeTab = ref<'config' | 'logs'>('config')

const emit = defineEmits<{ (e: "close"): void; (e: "synced"): void }>();

interface DirUser {
  user_name: string;
  real_name: string;
  email: string | null;
  remark: string;
  is_synced: boolean;
  disabled_in_dir: boolean;
  dn: string;
}

const directoryUsers = ref<DirUser[]>([]);
/** 目录拉取触达上限时置 true：列表被截断，必须显式提示 */
const directoryTruncated = ref(false);
/** 单次拉取上限由后端返回，避免前端文案与后端常量漂移 */
const directoryLimit = ref(5000);
const mode = ref<"create" | "refresh">("create");
const keyword = ref("");
const pickedNames = ref<string[]>([]);
/** 同步全部的二次确认弹层 */
const confirmAllOpen = ref(false);
const router = useRouter();
const businessRoles = ref<Array<{ id: number; name: string }>>([]);
const roleLoading = ref(false);

const autoEnabled = ref(false);
const schedule = ref("off");
const scope = ref("both");
const retagResult = ref<any>(null);

const busy = ref({ load: false, submit: false, retag: false, save: false });
/** 最近一次同步的结果（不只写 console） */
const lastResult = ref<Record<string, any> | null>(null);
/** 目录读取/操作失败的提示。之前全是静默 console.warn，界面显示「没有需要同步的人」。 */
const loadError = ref("");
/** 配置读取失败：此时界面显示的是默认值，保存会把已配好的同步设置覆盖掉。 */
const configLoadFailed = ref(false);
/**
 * 跳到参数页的「登录选项」分组。
 *
 * 路由名是 System（不是 SystemConfig —— 写错会变成点了没反应的死链）；
 * 带 query 让参数页直接打开 login 分组，否则跳到首屏是「常规设置」，用户还得自己找。
 */
async function goToParams() {
  // 有未保存改动先存掉：路由一跳本组件就卸载，改动会静默丢失
  if (configDirty()) {
    try {
      await saveConfig();
    } catch {
      return;
    }
  }
  await router.push({ name: "System", query: { cat: "login" } });
}

/** 用户过滤器（只读展示）：与参数页同一份，决定可登录与可同步的范围。 */
const userFilter = ref("");
/** 同步总开关（与登录总开关分离）：关闭后配置区隐藏、定时任务移除。 */
const syncEnabled = ref(true);
/** 同步建号参数 */
const initialStatus = ref("enabled");
const defaultRoleIds = ref<number[]>([]);
/** 字段映射（JSON 字符串，与参数页同一份配置） */
const attrMap = ref("{}");
/** 连接摘要 chips：从配置里拼出来，避免在这里重复输入。 */
const connectionChips = ref<string[]>([]);
const actionError = ref("");

const scheduleOptions = [
  { value: "off", label: "关闭", desc: "不执行定时同步" },
  { value: "hourly", label: "每小时", desc: "每小时整点执行" },
  { value: "daily", label: "每天", desc: "每天凌晨 2:00" },
  { value: "weekly", label: "每周", desc: "每周一凌晨 2:00" },
];

const createCandidates = computed(() =>
  directoryUsers.value.filter((u) => !u.is_synced && !u.disabled_in_dir),
);
const refreshCandidates = computed(() => directoryUsers.value.filter((u) => u.is_synced));

const currentList = computed(() => {
  const base = mode.value === "create" ? createCandidates.value : refreshCandidates.value;
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return base;
  return base.filter(
    (u) =>
      u.user_name.toLowerCase().includes(kw) ||
      (u.real_name || "").toLowerCase().includes(kw) ||
      (u.email || "").toLowerCase().includes(kw),
  );
});

const allPicked = computed(
  () =>
    currentList.value.length > 0 &&
    currentList.value.every((u) => pickedNames.value.includes(u.user_name)),
);

function switchMode(next: "create" | "refresh") {
  mode.value = next;
  pickedNames.value = [];
}

function toggleAll(event: Event) {
  const checked = (event.target as HTMLInputElement).checked;
  pickedNames.value = checked ? currentList.value.map((u) => u.user_name) : [];
}

function skippedReason(reason: string) {
  return (retagResult.value?.skipped || []).filter((s: any) => s.reason === reason).length;
}

async function loadDirectory() {
  busy.value.load = true;
  loadError.value = "";
  actionError.value = "";
  directoryTruncated.value = false;
  try {
    const res = await axios.get("/api/portal/management/ldap-users");
    directoryUsers.value = res.data?.data?.items || [];
    directoryTruncated.value = Boolean(res.data?.data?.truncated);
    directoryLimit.value = res.data?.data?.directory_limit || 5000;
    pickedNames.value = [];
  } catch (e: any) {
    directoryUsers.value = [];
    directoryTruncated.value = false;
    // 关键：不能静默。目录不可达 / 配置不全 / 无权限都会走到这里，
    // 而界面原本只显示「没有未开通的账号」—— 管理员会转头去查 AD。
    loadError.value =
      (typeof e?.response?.data?.detail === "string" && e.response.data.detail) ||
      "读取目录失败，请检查连接配置或稍后重试";
  } finally {
    busy.value.load = false;
  }
}

/**
 * 配置快照。关闭抽屉时只有「读到了原值且确实变了」才写回 ——
 * 否则打开看一眼就关，会把别处配好的定时同步写成 off：
 * 读不到配置时 schedule 停在默认 'off'、autoEnabled 为 false，
 * 无条件 PUT 一次就等于悄悄关掉了定时同步。
 */
const loadedConfig = ref<Record<string, any> | null>(null)

async function loadConfig() {
  try {
    const res = await axios.get("/api/portal/management/ldap-sync-config");
    const data = res.data?.data || {};
    const loadedSchedule = data.schedule || "off";
    const loadedScope = data.scope || "both";
    schedule.value = loadedSchedule;
    scope.value = loadedScope;
    syncEnabled.value = data.sync_enabled !== false;
    initialStatus.value = data.initial_status || "enabled";
    defaultRoleIds.value = Array.isArray(data.default_business_roles)
      ? data.default_business_roles.map(Number).filter((n: number) => Number.isFinite(n))
      : [];
    attrMap.value = JSON.stringify(data.attr_map || {});
    userFilter.value = data.user_filter || "";
    // 带标签展示：裸值（尤其测试时随手填的 1/2/3）看不出是哪一项
    connectionChips.value = [
      data.server_url && `地址：${data.server_url}`,
      data.base_dn && `根 DN：${data.base_dn}`,
      data.bind_dn && `连接账号：${data.bind_dn}`,
      `证书校验：${data.tls_verify === true ? "开启" : "关闭"}`,
    ].filter((x): x is string => Boolean(x));
    // 注意：data.enabled 是「登录总开关」，data.sync_enabled 才是同步开关。
    // 用错会让「登录开着、同步关着」时界面显示「定时已开启」。
    autoEnabled.value = data.sync_enabled !== false && loadedSchedule !== "off";
    loadedConfig.value = {
      schedule: loadedSchedule,
      scope: loadedScope,
      sync_enabled: syncEnabled.value,
      initial_status: initialStatus.value,
      default_business_roles: JSON.stringify(defaultRoleIds.value),
      attr_map: attrMap.value,
    };
  } catch (e: any) {
    // 读不到配置时界面全是默认值，此时保存 = 把真实配置覆盖成默认
    loadedConfig.value = null;
    configLoadFailed.value = true;
    actionError.value =
      (typeof e?.response?.data?.detail === "string" && e.response.data.detail) ||
      "读取同步配置失败，请刷新重试 —— 不要在本页保存，否则会覆盖现有配置";
  }
}

/** 当前界面上的目标配置（关闭时用于与快照比对）。 */
/**
 * 勾上「已开启」但周期还是「关闭」时自动兜底成「每天」。
 *
 * 否则界面显示「已开启」、四张卡里高亮的还是「关闭」，
 * 而 targetConfig().schedule 仍是 off → configDirty() 为假 → 关抽屉时什么都不保存。
 */
function onAutoEnabledChange() {
  if (autoEnabled.value && schedule.value === "off") {
    schedule.value = "daily";
  }
}

const targetConfig = () => ({
  schedule: autoEnabled.value ? schedule.value : "off",
  scope: scope.value,
  sync_enabled: syncEnabled.value,
  initial_status: initialStatus.value,
  default_business_roles: JSON.stringify(defaultRoleIds.value),
  attr_map: attrMap.value,
})

const configDirty = () => {
  if (loadedConfig.value === null) return false;
  const target = targetConfig();
  return Object.keys(target).some(
    (key) => loadedConfig.value![key] !== (target as any)[key],
  );
}

async function loadRoles() {
  roleLoading.value = true;
  try {
    const res = await axios.get("/api/portal/roles", { params: { page: 1, size: 100 } });
    businessRoles.value = res.data?.items || [];
  } catch {
    businessRoles.value = [];
  } finally {
    roleLoading.value = false;
  }
}

async function saveConfig() {
  if (configLoadFailed.value) {
    actionError.value = "配置未能读取成功，请刷新抽屉后再保存";
    throw new Error("config not loaded");
  }
  busy.value.save = true;
  try {
    // attr_map 由子组件的 JSON.stringify 产出，理论恒合法；仍兜一层防「保存按钮点了没反应」
    let parsedAttrMap: Record<string, any> = {};
    try {
      parsedAttrMap = JSON.parse(attrMap.value || "{}");
    } catch {
      parsedAttrMap = {};
    }
    await axios.put("/api/portal/management/ldap-sync-config", {
      enabled: syncEnabled.value,
      schedule: autoEnabled.value ? schedule.value : "off",
      scope: scope.value,
      initial_status: initialStatus.value,
      default_business_roles: defaultRoleIds.value,
      attr_map: parsedAttrMap,
    });
    // 保存后刷新快照，避免关闭抽屉时又重复写一次
    loadedConfig.value = { ...targetConfig() };
    actionError.value = "";
  } catch (e: any) {
    // 没有 try/catch 时保存失败是一条未处理的 rejection，界面零反馈
    actionError.value =
      (typeof e?.response?.data?.detail === "string" && e.response.data.detail) ||
      "保存失败，请稍后重试";
    throw e;
  } finally {
    busy.value.save = false;
  }
}

async function previewRetag() {
  busy.value.retag = true;
  try {
    const res = await axios.post("/api/portal/management/ldap-sync/retag-legacy", { dry_run: true });
    retagResult.value = res.data?.data || null;
  } catch (e: any) {
    actionError.value =
      (typeof e?.response?.data?.detail === "string" && e.response.data.detail) ||
      "读取归位名单失败";
  } finally {
    busy.value.retag = false;
  }
}

async function applyRetag() {
  busy.value.retag = true;
  try {
    await axios.post("/api/portal/management/ldap-sync/retag-legacy", { dry_run: false });
    retagResult.value = null;
    await loadDirectory();
    emit("synced");
  } catch (e: any) {
    actionError.value =
      (typeof e?.response?.data?.detail === "string" && e.response.data.detail) ||
      "执行归位失败";
  } finally {
    busy.value.retag = false;
  }
}

/**
 * 执行一次同步。
 *
 * `role_ids` 一律不传：角色统一由「默认业务角色」在建号时分配，
 * 手动同步不再重复选一次（否则底部与账号策略里各有一个角色选择，
 * 管理员分不清哪个生效）。
 */
async function runSync(names: string[]) {
  if (names.length === 0) return;
  // 改了配置没保存就点同步，跑的是库里的旧配置 —— 典型现象：
  // 界面上字段映射已经选了 uid，库里还是 sAMAccountName，同步静默空转。
  // 这里先存一次（用户意图显然是用「看到的」配置），存失败就不继续。
  if (configDirty()) {
    try {
      await saveConfig();
    } catch {
      return;
    }
  }
  busy.value.submit = true;
  try {
    const res = await axios.post("/api/portal/management/ldap-sync", {
      mode: mode.value,
      user_names: names,
      role: "user",
      role_ids: null,
      dry_run: false,
    });
    const data = res.data?.data || {};
    // 结果直接落到界面卡片上（含失败明细），不再往 console 打一遍
    lastResult.value = data;
    pickedNames.value = [];
    await loadDirectory();
    emit("synced");
  } catch (e: any) {
    actionError.value =
      (typeof e?.response?.data?.detail === "string" && e.response.data.detail) ||
      "同步失败，请稍后重试";
  } finally {
    busy.value.submit = false;
  }
}

async function submit() {
  await runSync(pickedNames.value);
}

/** 同步全部：先弹确认，不直接跑。 */
function askSyncAll() {
  if (currentList.value.length === 0) return;
  confirmAllOpen.value = true;
}

async function confirmSyncAll() {
  // 显式传全部名单，而不是传空数组 —— 空数组在接口层会被明确拒绝（防误触发全量）
  const names = currentList.value.map((u) => u.user_name);
  confirmAllOpen.value = false;
  await runSync(names);
}

function close() {
  // 只在「读到过原配置且确有改动」时写回，避免无意义的 PUT 与误覆盖
  if (configDirty()) saveConfig().catch(() => {});
  emit("close");
}

watch(
  () => props.visible,
  async (open) => {
    if (!open) return;
    retagResult.value = null;
    pickedNames.value = [];
    await Promise.all([loadConfig(), loadRoles()]);
    await loadDirectory();
  },
);
</script>
