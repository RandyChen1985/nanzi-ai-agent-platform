<!--
  授权抽屉：一个目录的显式授权 + 从上层继承的授权，**必须分两块显示**。

  合成一块的后果：用户看到名单里没有张三，却能在列表里看到张三写的文件，
  然后开始怀疑系统。所以继承块只读，并注明这条授权落在哪一层目录上——要改就去那一层改。

  数据来自 `GET .../effective` **一次**返回的 `chain`：`inherited=false` 是本目录显式授权，
  `inherited=true` 是上层来源。不要为了拿「显式名单」再单独请求一次 `GET .../grants`：
  两次请求之间别人改了名单，页面上「显式 + 继承」就会互相矛盾。

  保存走 `saveGrants`：整体替换这一层的授权集合。逐条增删会让「已移除」和「还没保存」
  在页面上长得一样，而整体提交天然幂等。

  「添加授权」用后端候选接口 `GET .../grant-candidates`，三个页签（成员 / 部门 / 角色）
  直接勾选**真实**对象加入名单——不要再让用户手输对象 ID：ID 从界面上抄不出来，
  输错一位就授权给了另一个人，而且保存前根本没法人眼核对。

  名称一律取后端解析好的 `target_name`。解析不到（对象已删除）时退回「成员 #12」占位，
  并在悬停 title 里说明「对象可能已被删除」：空白行会被当成渲染故障，而删掉授权行又会
  悄悄改变历史数据——两者都比一句诚实的占位更糟。

  **保存必须建立在「名单已成功加载」之上。** 保存是整体替换，名单没加载出来时点保存
  等于用空名单清空该目录的授权。所以加载失败 / 未加载时 `loaded` 恒为 false，按钮禁用，
  `save()` 里也再兜一道。

  **写入目标由页面在打开抽屉时冻结**（`grantTarget` 快照 → props），抽屉自己不读
  「当前空间 / 当前目录」：抽屉开着时用户后退或导航，实时值早已换人，拿它保存就会把
  A 空间的名单写到 B 空间去。`reload()` 用 `reloadSeq` 丢弃过期响应，避免慢请求把
  B 的名单回填到 A 的抽屉里。

  **未保存的改动不能静默丢弃**：`initialDirect` 是加载成功时的快照，点遮罩 / ✕ / 取消
  或按 Esc 时若有 dirty，先走 `useConfirm` 的页面内确认框（不用原生 `confirm`：它在内嵌
  WebView 里可能被拦截，样式也和全站不统一）。保存失败同时留在抽屉里显示并
  `emit('save-failed')` 交给页面 toast，用户关掉抽屉后仍能看到失败原因。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[130] bg-slate-900/34" @click="requestClose"></div>
    <aside
      v-if="open"
      class="fixed right-0 top-0 z-[131] flex h-full w-[min(560px,94vw)] flex-col bg-white shadow-2xl dark:bg-gray-900"
      role="dialog"
      aria-modal="true"
      aria-label="团队空间授权"
    >
      <header class="border-b border-gray-200 px-4 py-3 dark:border-gray-700">
        <div class="flex items-center gap-2">
          <h3 class="text-sm font-bold text-gray-900 dark:text-gray-100">授权 · {{ spaceName }}</h3>
          <button
            class="ml-auto text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
            type="button"
            aria-label="关闭"
            @click="requestClose"
          >✕</button>
        </div>
        <p class="mt-1 text-[11.5px] text-gray-500 dark:text-gray-400">
          当前目录：{{ spaceName }} / {{ relPathLabel }}
        </p>
        <p class="mt-0.5 text-[11px] text-gray-400 dark:text-gray-500">
          「可编辑 / 只读」是这一层目录的授权；勾了含下级部门的部门授权，对子目录同样生效。
        </p>
      </header>

      <div class="flex-1 overflow-auto px-4 py-3 text-[12.5px] text-gray-700 dark:text-gray-200">
        <!-- 空间概况：成员数 / 用量 / 文件数。这三项此前只有接口没有界面，
             用户看不到「几个人在用、占了多少盘」，也无从判断该不该清理。 -->
        <div
          class="mb-3 rounded-xl border border-gray-200 bg-gray-50/70 px-3 py-2 dark:border-gray-700 dark:bg-gray-800/40"
        >
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-gray-600 dark:text-gray-300">
            <span>成员 <b class="text-gray-900 dark:text-gray-100">{{ memberCount }}</b> 人</span>
            <span class="text-gray-300 dark:text-gray-600">·</span>
            <span>用量 <b class="text-gray-900 dark:text-gray-100">{{ formatBytes(usageBytes) }}</b></span>
            <span class="text-gray-300 dark:text-gray-600">·</span>
            <span><b class="text-gray-900 dark:text-gray-100">{{ fileCount }}</b> 个文件</span>
          </div>
          <div class="mt-1.5 flex items-center gap-2 text-[11.5px]">
            <span class="text-gray-500 dark:text-gray-400">空间负责人</span>
            <span
              class="font-semibold"
              :class="ownerName ? 'text-gray-900 dark:text-gray-100' : 'text-amber-600 dark:text-amber-400'"
              :title="ownerTitle"
            >{{ ownerLabel }}</span>
            <button
              v-if="canAssignOwner"
              type="button"
              class="ml-auto rounded-md border border-gray-300 px-1.5 py-0.5 text-[11px] font-semibold text-primary hover:bg-primary/5 dark:border-gray-600"
              @click="startOwnerPick"
            >{{ ownerPicking ? '取消' : '变更' }}</button>
          </div>
          <!-- 变更负责人：复用授权候选接口的成员搜索，不新造一套选人器 -->
          <div v-if="ownerPicking" class="mt-2 flex items-center gap-1.5">
            <input
              v-model="ownerKeyword"
              type="search"
              placeholder="输入账号名或姓名（至少 2 个字符）"
              class="min-w-0 flex-1 rounded-md border border-gray-300 px-2 py-1 text-[11.5px] dark:border-gray-600 dark:bg-gray-800"
              @input="onOwnerKeywordInput"
            />
            <span v-if="ownerAssigning" class="shrink-0 text-[11px] text-gray-400">指派中…</span>
          </div>
          <p v-if="ownerPicking && ownerKeyword.trim().length > 0 && ownerKeyword.trim().length < 2" class="mt-1 text-[11px] text-gray-400">
            再输入 1 个字符开始搜索
          </p>
          <div v-if="ownerPicking && ownerOptions.length" class="mt-1 max-h-40 overflow-auto rounded-lg border border-gray-200 dark:border-gray-700">
            <button
              v-for="candidate in ownerOptions"
              :key="candidate.id"
              type="button"
              class="flex w-full items-center gap-2 border-b border-gray-100 px-2 py-1.5 text-left text-[11.5px] last:border-b-0 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800"
              :disabled="ownerAssigning"
              @click="assignOwner(candidate)"
            >
              <span class="min-w-0 flex-1 truncate">{{ candidate.name }}</span>
              <span class="shrink-0 text-[10.5px] text-gray-400">{{ candidate.user_name }}</span>
            </button>
          </div>
          <p v-else-if="ownerPicking && ownerSearched" class="mt-1 text-[11px] text-gray-400">
            没有匹配的成员
          </p>
          <p v-if="ownerError" class="mt-1 text-[11px] text-red-600 dark:text-red-400">{{ ownerError }}</p>
        </div>

        <!-- 加载 / 保存失败：只能留在抽屉里说清楚，别让空名单看起来像「这个目录没授权」 -->
        <p
          v-if="errorText"
          class="mb-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11.5px] text-red-700 dark:border-red-800/60 dark:bg-red-950/40 dark:text-red-300"
        >{{ errorText }}</p>
        <p v-if="loading" class="mb-2 text-[11.5px] text-gray-400">授权加载中…</p>

        <!-- 本目录显式授权：可改（切只读/可编辑、移除、部门逐条切含下级），保存时整体替换这一层的名单。 -->
        <h4 class="mb-2 font-semibold">本目录显式授权（{{ direct.length }}）</h4>
        <div class="rounded-xl border border-gray-200 dark:border-gray-700">
          <div
            v-for="(grant, index) in direct"
            :key="`${grant.target_type}-${grant.target_id}`"
            class="flex items-center gap-2 border-b border-gray-100 px-3 py-2 last:border-b-0 dark:border-gray-800"
          >
            <span class="shrink-0 rounded-full border border-gray-300 px-1.5 py-0.5 text-[10px] font-semibold dark:border-gray-600">
              {{ targetLabel(grant.target_type) }}
            </span>
            <span class="min-w-0 flex-1 truncate" :title="titleOf(grant)">{{ nameOf(grant) }}</span>
            <!-- 部门授权是逐条的：这里的小开关只影响这一行，不跟右上角「新增时的含下级」联动 -->
            <label
              v-if="grant.target_type === 'dept'"
              class="flex shrink-0 items-center gap-1 text-[10.5px] text-gray-500 dark:text-gray-400"
              title="这条部门授权是否同时覆盖下级部门（逐条设置）"
            >
              <input
                v-model="grant.include_children"
                type="checkbox"
                class="h-3.5 w-3.5 shrink-0 rounded border-gray-300 accent-primary"
              />
              含下级
            </label>
            <select
              v-model="grant.permission"
              class="rounded-md border border-gray-300 bg-white px-1 py-0.5 text-[11px] dark:border-gray-600 dark:bg-gray-800"
              :aria-label="`${nameOf(grant)} 的权限`"
            >
              <option value="write">可编辑</option>
              <option value="read">只读</option>
            </select>
            <button
              class="shrink-0 text-[11px] font-semibold text-red-600 dark:text-red-400"
              type="button"
              @click="direct.splice(index, 1)"
            >移除</button>
          </div>
          <p v-if="!direct.length" class="px-3 py-2 text-[11.5px] text-gray-400">
            这个目录还没有直接授权
          </p>
        </div>

        <!-- 从上层继承：只读展示 + 注明来自哪一层，改动要去那一层做（这里没有可改控件）。 -->
        <h4 class="mb-2 mt-4 font-semibold">
          从上层继承（{{ inherited.length }}）
          <span class="font-normal text-gray-400">只读展示，需到对应目录去改</span>
        </h4>
        <div class="rounded-xl border border-dashed border-gray-300 bg-gray-50/50 dark:border-gray-700 dark:bg-gray-800/40">
          <div
            v-for="entry in inherited"
            :key="`${entry.rel_path}-${entry.target_type}-${entry.target_id}`"
            class="flex items-center gap-2 border-b border-gray-100 px-3 py-2 last:border-b-0 dark:border-gray-800"
          >
            <span class="shrink-0 rounded-full border border-gray-300 px-1.5 py-0.5 text-[10px] dark:border-gray-600">继承</span>
            <span class="min-w-0 flex-1 truncate" :title="titleOf(entry)">
              {{ nameOf(entry) }}
              <small class="block text-[10.5px] text-gray-400">
                来自 {{ entry.rel_path || '空间根' }}<template
                  v-if="entry.target_type === 'dept' && entry.include_children"
                >（含下级部门）</template>
              </small>
            </span>
            <span class="shrink-0 text-[11px] text-gray-500 dark:text-gray-400">{{
              entry.permission === 'write' ? '可编辑' : '只读'
            }}</span>
          </div>
          <p v-if="!inherited.length" class="px-3 py-2 text-[11.5px] text-gray-400">
            没有上层授权
          </p>
        </div>

        <!-- 添加授权：三个页签都是**真实**候选（成员可搜索），勾选即进上面的名单，
             点「保存」才整体提交。不提供手输 ID —— ID 抄不出来，输错一位就授权给了别人。 -->
        <div class="mt-4 rounded-xl border border-dashed border-gray-300 p-3 dark:border-gray-700">
          <div class="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1">
            <h4 class="font-semibold">添加授权</h4>
            <span class="text-[10.5px] text-gray-400">勾选即加入上面的名单，保存后才提交</span>
            <label class="ml-auto flex shrink-0 items-center gap-1 text-[11px] text-gray-600 dark:text-gray-400">
              新增权限
              <select
                v-model="draftPermission"
                class="rounded-md border border-gray-300 bg-white px-1 py-0.5 text-[11px] dark:border-gray-600 dark:bg-gray-800"
                aria-label="新加入对象的权限"
              >
                <option value="read">只读</option>
                <option value="write">可编辑</option>
              </select>
            </label>
          </div>

          <div class="mb-2 flex gap-1">
            <button
              v-for="tab in ADD_TABS"
              :key="tab.key"
              type="button"
              class="rounded-md border px-2 py-1 text-[11.5px] font-semibold"
              :class="activeTab === tab.key
                ? 'border-primary/40 bg-primary/5 text-primary dark:border-primary/50 dark:bg-primary/10 dark:text-primary-bright'
                : 'border-gray-200 text-gray-600 dark:border-gray-700 dark:text-gray-400'"
              @click="activeTab = tab.key"
            >{{ tab.label }}</button>
          </div>

          <p v-if="candidatesError" class="mb-1.5 text-[11px] text-red-600 dark:text-red-400">
            {{ candidatesError }}
          </p>

          <!-- 用 v-show 而不是 v-if：搜索框必须一直挂在 DOM 上，否则每次结果刷新都会丢焦点 -->
          <div v-show="activeTab === 'user'">
            <input
              v-model="searchKeyword"
              type="search"
              :placeholder="`搜索成员：账号名 / 姓名（至少 ${MIN_MEMBER_SEARCH_LENGTH} 个字符）`"
              class="w-full rounded-md border border-gray-300 bg-white px-2 py-1 text-[12px] dark:border-gray-600 dark:bg-gray-800"
              @input="scheduleCandidateReload"
            />
            <p v-if="candidatesLoading" class="mt-1.5 text-[11px] text-gray-400">搜索中…</p>
            <div v-else class="mt-1.5 max-h-56 overflow-auto rounded-lg border border-gray-200 dark:border-gray-700">
              <button
                v-for="user in candidates.users"
                :key="`user-${user.id}`"
                type="button"
                class="flex w-full items-center gap-2 border-b border-gray-100 px-2 py-1.5 text-left last:border-b-0 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800"
                :aria-pressed="isSelected('user', user.id)"
                @click="toggleCandidate('user', user.id, user.name)"
              >
                <span
                  class="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border text-[9px] leading-none"
                  :class="isSelected('user', user.id)
                    ? 'border-primary bg-primary text-white'
                    : 'border-gray-300 text-transparent dark:border-gray-600'"
                >✓</span>
                <span class="min-w-0 flex-1 truncate">
                  {{ user.name }}
                  <span class="ml-1 text-[10.5px] text-gray-400">{{ user.user_name }}<template
                    v-if="user.dept_name"
                  > · {{ user.dept_name }}</template></span>
                </span>
                <span
                  v-if="isSelected('user', user.id)"
                  class="shrink-0 text-[10px] font-semibold text-primary"
                >已加入</span>
              </button>
              <p v-if="!candidates.users.length" class="px-2 py-2 text-[11px] text-gray-400">
                <template v-if="memberSearchKeywordLength === 0">
                  输入成员账号名或姓名（至少 {{ MIN_MEMBER_SEARCH_LENGTH }} 个字符）后开始搜索
                </template>
                <template v-else-if="memberSearchKeywordLength < MIN_MEMBER_SEARCH_LENGTH">
                  再输入 {{ MIN_MEMBER_SEARCH_LENGTH - memberSearchKeywordLength }} 个字符即可搜索
                </template>
                <template v-else>
                  没有匹配「{{ searchKeyword.trim() }}」的成员
                </template>
              </p>
            </div>
          </div>

          <div v-show="activeTab === 'dept'">
            <label class="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11.5px] text-gray-600 dark:text-gray-400">
              <input
                v-model="deptIncludeChildren"
                type="checkbox"
                class="h-3.5 w-3.5 shrink-0 rounded border-gray-300 accent-primary"
              />
              含下级部门
              <span class="text-[10.5px] text-gray-400">只作用于之后勾选的部门；已加入的可在上面逐条改</span>
            </label>
            <p v-if="candidatesLoading" class="mt-1.5 text-[11px] text-gray-400">候选加载中…</p>
            <div v-else class="mt-1.5 max-h-56 overflow-auto rounded-lg border border-gray-200 dark:border-gray-700">
              <button
                v-for="dept in candidates.depts"
                :key="`dept-${dept.id}`"
                type="button"
                class="flex w-full items-center gap-2 border-b border-gray-100 py-1.5 pr-2 text-left last:border-b-0 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800"
                :style="deptIndent(dept.depth)"
                :title="dept.path || dept.name"
                :aria-pressed="isSelected('dept', dept.id)"
                @click="toggleCandidate('dept', dept.id, dept.name)"
              >
                <span
                  class="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border text-[9px] leading-none"
                  :class="isSelected('dept', dept.id)
                    ? 'border-primary bg-primary text-white'
                    : 'border-gray-300 text-transparent dark:border-gray-600'"
                >✓</span>
                <span class="min-w-0 flex-1 truncate">{{ dept.name }}</span>
                <span
                  v-if="isSelected('dept', dept.id)"
                  class="shrink-0 text-[10px] font-semibold text-primary"
                >已加入</span>
              </button>
              <p v-if="!candidates.depts.length" class="px-2 py-2 text-[11px] text-gray-400">
                没有可选部门
              </p>
            </div>
          </div>

          <div v-show="activeTab === 'role'">
            <p v-if="candidatesLoading" class="mt-1.5 text-[11px] text-gray-400">候选加载中…</p>
            <div v-else class="mt-1.5 max-h-56 overflow-auto rounded-lg border border-gray-200 dark:border-gray-700">
              <button
                v-for="role in candidates.roles"
                :key="`role-${role.id}`"
                type="button"
                class="flex w-full items-center gap-2 border-b border-gray-100 px-2 py-1.5 text-left last:border-b-0 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-800"
                :aria-pressed="isSelected('role', role.id)"
                @click="toggleCandidate('role', role.id, role.name)"
              >
                <span
                  class="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border text-[9px] leading-none"
                  :class="isSelected('role', role.id)
                    ? 'border-primary bg-primary text-white'
                    : 'border-gray-300 text-transparent dark:border-gray-600'"
                >✓</span>
                <span class="min-w-0 flex-1 truncate">{{ role.name }}</span>
                <span
                  v-if="isSelected('role', role.id)"
                  class="shrink-0 text-[10px] font-semibold text-primary"
                >已加入</span>
              </button>
              <p v-if="!candidates.roles.length" class="px-2 py-2 text-[11px] text-gray-400">
                没有可选角色
              </p>
            </div>
          </div>

          <p class="mt-1.5 text-[10.5px] leading-snug text-gray-400">
            新勾选的对象按右上角「新增权限」计入名单；取消勾选 = 从名单移除，点「保存」才落库。
          </p>
        </div>
      </div>

      <footer class="flex items-center gap-2 border-t border-gray-200 px-4 py-2.5 dark:border-gray-700">
        <span class="text-[11.5px] text-gray-500 dark:text-gray-400">
          <template v-if="!loaded && !loading">名单未加载，暂不能保存</template>
          <template v-else>保存后立即生效（本实例）；其他实例最迟 60 秒</template>
        </span>
        <span class="flex-1"></span>
        <button
          class="rounded-md border border-gray-300 px-3 py-1.5 text-[12px] dark:border-gray-600"
          type="button"
          @click="requestClose"
        >取消</button>
        <button
          class="rounded-md bg-primary px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-primary-hover disabled:opacity-50"
          type="button"
          :disabled="saving || loading || !loaded"
          :title="loaded ? '' : '名单未加载，暂不能保存，避免误清空'"
          @click="save"
        >{{ saving ? '保存中…' : '保存' }}</button>
      </footer>
    </aside>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useConfirm } from '@/composables/useConfirm'
import {
  fetchEffective,
  getGrantCandidates,
  saveGrants,
  updateTeamSpace,
  type EffectiveEntry,
  type GrantCandidateUser,
  type GrantCandidates,
  type GrantItem,
  type TeamPermission,
} from '@/api/fsTeam'

const props = defineProps<{
  open: boolean
  /**
   * 写入目标（空间 / 相对目录）由页面在**打开抽屉时冻结**后传入，抽屉只认这份快照。
   *
   * 抽屉打开的这段时间里用户可能后退 / 导航，「当前空间 + 当前目录」早已不是打开时的
   * 那一对；直接读实时值会把 A 空间的名单写进 B 空间。
   */
  spaceId: string
  spaceName: string
  /** 相对空间根的目录路径；空串 = 空间根。`null` 表示页面没给出有效目标（不可保存）。 */
  relPath: string | null
  /**
   * 空间统计（成员数 / 用量 / 文件数）与负责人信息。
   *
   * 只读展示，**不参与写入目标**（写入目标仍是 spaceId + relPath 的冻结快照），
   * 所以可以安全地随列表刷新而更新。
   */
  memberCount?: number
  usageBytes?: number
  fileCount?: number
  ownerUserId?: number
  ownerUserName?: string | null
  /** 能否变更所有者（后端下发的 `can_assign_owner`，仅平台管理员为真）。 */
  canAssignOwner?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'saved'): void
  /** 保存失败：页面据此 toast，避免用户关掉抽屉后才「感觉哪里不对」。 */
  (e: 'save-failed', message: string): void
  /** 所有者已变更：页面据此重拉空间列表（左栏名字与 can_manage 都要跟着变）。 */
  (e: 'owner-changed'): void
}>()

type GrantTargetType = 'user' | 'dept' | 'role'

/**
 * 显式名单的一行。
 *
 * `include_children` / `target_name` 在这里是必填：模板里的开关直接 `v-model` 到布尔字段，
 * 留 `undefined` 会让「勾上 → 取消」在 `true` 与 `undefined` 之间跳（读出来是假值，
 * 但 `saveGrants` 提交的类型会来回变）。
 */
interface DirectGrant extends GrantItem {
  include_children: boolean
  target_name: string | null
}

/* ---------------- 空间概况与负责人 ---------------- */

/** 无主（0）与「账号已删除」要分开说：前者可指派，后者要先知道人没了。 */
const ownerName = computed(() => String(props.ownerUserName || '').trim())
const ownerLabel = computed(() => {
  if (ownerName.value) return ownerName.value
  if (!props.ownerUserId) return '未指派（无主）'
  return `用户#${props.ownerUserId}（已删除）`
})
const ownerTitle = computed(() => {
  if (ownerName.value) return '空间负责人可以改授权、还原团队回收站、改名与删除空间'
  if (!props.ownerUserId) {
    return '原所有者账号已不存在，空间处于无主状态；管理员可指派新负责人'
  }
  return '所有者账号已被删除；空间处于无主状态，管理员可指派新负责人'
})

const ownerPicking = ref(false)
const ownerKeyword = ref('')
const ownerOptions = ref<GrantCandidateUser[]>([])
const ownerSearched = ref(false)
const ownerAssigning = ref(false)
const ownerError = ref('')
let ownerSearchTimer: ReturnType<typeof setTimeout> | null = null

function formatBytes(bytes: number | undefined): string {
  const value = Number(bytes ?? 0)
  if (!Number.isFinite(value) || value <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${unit === 0 ? Math.round(size) : size.toFixed(1)} ${units[unit]}`
}

function resetOwnerPicker(): void {
  ownerPicking.value = false
  ownerKeyword.value = ''
  ownerOptions.value = []
  ownerSearched.value = false
  ownerAssigning.value = false
  ownerError.value = ''
  if (ownerSearchTimer) {
    clearTimeout(ownerSearchTimer)
    ownerSearchTimer = null
  }
}

function startOwnerPick(): void {
  if (ownerPicking.value) {
    resetOwnerPicker()
    return
  }
  resetOwnerPicker()
  ownerPicking.value = true
}

/** 与授权候选同一口径：后端要求 q >= 2 且前缀匹配，少于 2 字符不发请求。 */
function onOwnerKeywordInput(): void {
  ownerError.value = ''
  ownerSearched.value = false
  if (ownerSearchTimer) clearTimeout(ownerSearchTimer)
  const keyword = ownerKeyword.value.trim()
  if (keyword.length < 2) {
    ownerOptions.value = []
    return
  }
  ownerSearchTimer = setTimeout(() => {
    void searchOwnerCandidates(keyword)
  }, 250)
}

async function searchOwnerCandidates(keyword: string): Promise<void> {
  const spaceId = props.spaceId
  if (!spaceId) return
  try {
    const result = await getGrantCandidates(spaceId, keyword)
    // 关键词或目标空间已经变了就丢弃过期响应
    if (props.spaceId !== spaceId || ownerKeyword.value.trim() !== keyword) return
    if (isUnmounted) return
    ownerOptions.value = result.users.slice(0, 8)
    ownerSearched.value = true
  } catch {
    if (props.spaceId !== spaceId || ownerKeyword.value.trim() !== keyword) return
    if (isUnmounted) return
    ownerOptions.value = []
    ownerSearched.value = true
    ownerError.value = '搜索成员失败，请稍后重试'
  }
}

async function assignOwner(candidate: GrantCandidateUser): Promise<void> {
  if (!props.spaceId || ownerAssigning.value) return
  ownerAssigning.value = true
  ownerError.value = ''
  try {
    await updateTeamSpace(props.spaceId, { owner_user_id: candidate.id })
    if (isUnmounted) return
    resetOwnerPicker()
    // 页面重拉列表后 props.ownerUserName 会更新成新人；emit 让左栏与 can_manage 同步
    emit('owner-changed')
  } catch (err: any) {
    if (isUnmounted) return
    ownerError.value = err?.response?.data?.detail || '指派负责人失败，请稍后重试'
  } finally {
    ownerAssigning.value = false
  }
}

const direct = ref<DirectGrant[]>([])
/** 加载成功那一刻的名单快照，用于判定「有没有未保存改动」。 */
const initialDirect = ref<DirectGrant[]>([])
const inherited = ref<EffectiveEntry[]>([])
const loading = ref(false)
const saving = ref(false)
/**
 * 名单是否**成功加载**过。
 *
 * 保存是整体替换：没加载出来就保存 = 用空名单清空这个目录的授权。所以加载失败 / 未加载
 * 时恒为 false，按钮禁用、`save()` 也直接返回。
 */
const loaded = ref(false)
/** 加载 / 保存失败原因：留在抽屉里显示，不要把空名单伪装成「这个目录没授权」。 */
const errorText = ref('')
/** 关闭确认框还开着时，别让一次 Esc 触发两遍关闭流程。 */
const closing = ref(false)

/** 目标目录的展示文案：空串是空间根，null 说明页面没给出有效目标。 */
const relPathLabel = computed(() =>
  props.relPath === null ? '（未选择目录）' : props.relPath || '（空间根）',
)

/** 有未保存改动。用 JSON 比较：名单是纯数据，够稳且不必手写逐字段对比。 */
const dirty = computed(
  () => JSON.stringify(direct.value) !== JSON.stringify(initialDirect.value),
)

const ADD_TABS: Array<{ key: GrantTargetType; label: string }> = [
  { key: 'user', label: '成员' },
  { key: 'dept', label: '部门' },
  { key: 'role', label: '角色' },
]
const activeTab = ref<GrantTargetType>('user')

const candidates = ref<GrantCandidates>({ users: [], depts: [], roles: [] })
const candidatesLoading = ref(false)
const candidatesError = ref('')
const searchKeyword = ref('')
/** 后端 `grant-candidates` 要求用户搜索词至少 2 个字符（防逐字母枚举全公司账号）。 */
const MIN_MEMBER_SEARCH_LENGTH = 2
const memberSearchKeywordLength = computed(() => searchKeyword.value.trim().length)
/** 新勾选对象的权限；已加入的行各自在自己的下拉里改。 */
const draftPermission = ref<TeamPermission>('read')
/** 「含下级部门」只作用于之后新勾选的部门，默认关；已加入的行在上面逐条切换。 */
const deptIncludeChildren = ref(false)

/** 300ms 内继续输入只算最后一次，避免每敲一个字都打一次候选接口。 */
const SEARCH_DEBOUNCE_MS = 300
let searchTimer: ReturnType<typeof setTimeout> | null = null
/** 慢请求后到会覆盖新结果：只认最后一次请求的响应。 */
let candidateRequestId = 0
/** 同上，作用于 `reload()`：换目标 / 重开后，旧目标的响应必须丢弃。 */
let reloadSeq = 0
/** 组件已卸载：作废所有在途请求，避免卸载后回写状态或 emit。 */
let isUnmounted = false

const TARGET_LABELS: Record<GrantTargetType, string> = {
  user: '成员',
  dept: '部门',
  role: '角色',
}

const targetLabel = (type: string) =>
  TARGET_LABELS[type as GrantTargetType] ?? type

const readableName = (entry: { target_name?: string | null }) =>
  (entry.target_name || '').trim()

/** 有可读名就用名字；后端解析不到（对象已删除）退回「成员 #12」占位，绝不留空行。 */
const nameOf = (entry: { target_type: string; target_id: number; target_name?: string | null }) =>
  readableName(entry) || `${targetLabel(entry.target_type)} #${entry.target_id}`

/** 悬停说明：名字缺失时必须讲清「对象可能已被删除」，否则会被当成渲染故障。 */
const titleOf = (entry: { target_type: string; target_id: number; target_name?: string | null }) =>
  readableName(entry)
    ? `${targetLabel(entry.target_type)}：${readableName(entry)}`
    : `未查到该对象的名称，对象可能已被删除（${targetLabel(entry.target_type)} #${entry.target_id}）`

/** 勾选态直接由名单派生：候选列表和上面的名单必须是同一份真相，不能各存一份。 */
const selectedKeys = computed(
  () => new Set(direct.value.map((entry) => `${entry.target_type}-${entry.target_id}`)),
)
const isSelected = (type: GrantTargetType, id: number) =>
  selectedKeys.value.has(`${type}-${id}`)

/** 部门按 `depth - 1` 缩进；组织树过深时封顶到 8 层，别把右边的「已加入」挤出抽屉。 */
const deptIndent = (depth: number) => ({
  paddingLeft: `${8 + Math.min(Math.max(depth - 1, 0), 8) * 14}px`,
})

/**
 * 拉候选对象（成员按 `q` 搜，部门 / 角色全量）。
 *
 * 失败只清空候选项、不清空已加入的名单：网络抖一下不该让用户以为刚选的人都丢了。
 */
async function loadCandidates(keyword = searchKeyword.value) {
  if (!props.open || !props.spaceId) return
  const trimmed = keyword.trim()
  const requestId = ++candidateRequestId
  // 后端要求 ≥2 字符：1 个字符时发出去只会拿到 400，界面上还会显示成「没有可选成员」，
  // 用户会以为一个成员都搜不到（review H16）。这里只清空成员候选，绝不清空已加载的部门/角色列表。
  if (trimmed.length > 0 && trimmed.length < MIN_MEMBER_SEARCH_LENGTH) {
    candidates.value = { ...candidates.value, users: [] }
    candidatesLoading.value = false
    candidatesError.value = ''
    return
  }
  candidatesLoading.value = true
  candidatesError.value = ''
  try {
    const result = await getGrantCandidates(props.spaceId, trimmed)
    if (requestId !== candidateRequestId || isUnmounted) return
    candidates.value = result
  } catch (err: any) {
    if (requestId !== candidateRequestId || isUnmounted) return
    candidates.value = { users: [], depts: [], roles: [] }
    candidatesError.value = err?.response?.data?.detail || '候选对象加载失败，请稍后重试'
  } finally {
    if (requestId === candidateRequestId && !isUnmounted) candidatesLoading.value = false
  }
}

/**
 * 只在用户真的敲字时排一次防抖搜索。
 *
 * 绑 `@input` 而不是 `watch(searchKeyword)`：换目录 / 重开抽屉时会程序化清空搜索框，
 * 用 watcher 的话这次清空也会再打一次一模一样的请求。
 */
function scheduleCandidateReload() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    searchTimer = null
    void loadCandidates()
  }, SEARCH_DEBOUNCE_MS)
}

/**
 * 拉一次生效链，再派生两个列表。
 *
 * 显式授权 = `inherited === false`（正好落在 `props.relPath` 这一层）的行；
 * 继承 = `inherited === true`（父目录，含「含下级部门」递归下来的）。两者必须来自
 * **同一次**响应，否则中途有人改名单会让两块自相矛盾。
 *
 * `reloadSeq` 丢弃过期响应：抽屉开着时换目标 / 关掉再打开，慢请求回来时已经不是在说
 * 当前这份名单了，回填进去就会把 A 的名单显示（并可能保存）成 B 的。
 */
async function reload() {
  const seq = ++reloadSeq
  // 上一条请求的 finally 已经认不出自己了（seq 变了），loading 必须在这里复位，
  // 否则「加载中被关掉」会让下一次打开永远停在 loading、连保存按钮都点不了。
  loading.value = false
  loaded.value = false
  initialDirect.value = []
  direct.value = []
  inherited.value = []
  errorText.value = ''
  if (!props.open) return
  const spaceId = props.spaceId
  const relPath = props.relPath
  if (!spaceId || relPath === null) {
    errorText.value = '没有有效的授权目标，名单未加载，暂不能保存。请关闭抽屉后从目录重新打开'
    return
  }
  loading.value = true
  try {
    const preview = await fetchEffective(spaceId, relPath)
    if (seq !== reloadSeq) return
    if (isUnmounted) return
    const rows: DirectGrant[] = preview.chain
      .filter((entry) => !entry.inherited)
      .map((entry) => ({
        target_type: entry.target_type,
        target_id: entry.target_id,
        permission: entry.permission,
        include_children: Boolean(entry.include_children),
        // 带上可读名，否则上面那块「显式授权」又退回只能显示「成员 #12」
        target_name: entry.target_name ?? null,
      }))
    direct.value = rows
    inherited.value = preview.chain.filter((entry) => entry.inherited)
    // 只有成功这一次才允许保存，也只有这一次才有「未保存改动」的基准
    initialDirect.value = cloneRows(rows)
    loaded.value = true
  } catch (err: any) {
    if (seq !== reloadSeq) return
    if (isUnmounted) return
    const detail = err?.response?.data?.detail
    errorText.value = detail
      ? `${detail}；名单未加载，暂不能保存，避免误清空。请关闭抽屉后重试`
      : '授权名单加载失败：名单未加载，暂不能保存，避免误清空。请关闭抽屉后重试'
  } finally {
    if (seq === reloadSeq && !isUnmounted) loading.value = false
  }
}

/** 名单是纯数据，浅拷贝一层对象就够：后续的行内编辑不会改到快照上。 */
function cloneRows(rows: DirectGrant[]): DirectGrant[] {
  return rows.map((row) => ({ ...row }))
}

watch(
  () => [props.open, props.spaceId, props.relPath],
  async () => {
    // 换目录 / 重开抽屉时把「添加授权」恢复到默认：上一层的搜索结果不该跟到这里来。
    // 「变更负责人」的选人器同理：A 空间搜出来的人选绝不能出现在 B 空间的确认框里
    // （review P3#10）。
    resetOwnerPicker()
    if (searchTimer) {
      clearTimeout(searchTimer)
      searchTimer = null
    }
    searchKeyword.value = ''
    activeTab.value = 'user'
    deptIncludeChildren.value = false
    draftPermission.value = 'read'
    await reload()
    if (props.open && !isUnmounted) await loadCandidates('')
  },
  { immediate: true },
)

/* ---------------- 关闭（有未保存改动先确认） ---------------- */

const { state: confirmState, confirm } = useConfirm()

/**
 * 点遮罩 / ✕ / 取消 / 按 Esc 都走这里。
 *
 * 有未保存改动时用页面内的 `useConfirm`（`ConfirmHost` 挂在 App.vue）确认一次：
 * 不用原生 `window.confirm`——它在内嵌 WebView 里可能被拦截，样式也和全站两套，
 * 而「丢弃改动」恰恰是最需要让用户看清楚的地方。
 */
async function requestClose() {
  // 选人器是瞬时状态：关掉抽屉时清干净，否则下次打开还挂着上次的关键词与结果
  resetOwnerPicker()
  if (!props.open || closing.value || saving.value) return
  if (!dirty.value) {
    emit('close')
    return
  }
  closing.value = true
  try {
    const confirmed = await confirm({
      title: '放弃未保存的授权改动？',
      message: '这个目录的授权名单还没保存，关闭后本次改动会丢失。',
      confirmText: '放弃并关闭',
      cancelText: '继续编辑',
      danger: true,
    })
    if (isUnmounted) return
    if (confirmed) emit('close')
  } finally {
    closing.value = false
  }
}

/** Esc 与点遮罩同一条路径：有 dirty 一样要确认，不能按一下就没了。 */
function onKeydown(event: KeyboardEvent) {
  if (!props.open || event.key !== 'Escape') return
  if (confirmState.open) return
  event.preventDefault()
  event.stopImmediatePropagation()
  void requestClose()
}

onMounted(() => {
  isUnmounted = false
  document.addEventListener('keydown', onKeydown, true)
})

onBeforeUnmount(() => {
  isUnmounted = true
  // 让所有在途请求的序号校验必然失败，卸载后不再回写 refs / emit
  reloadSeq += 1
  candidateRequestId += 1
  document.removeEventListener('keydown', onKeydown, true)
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = null
  resetOwnerPicker()
})

/**
 * 勾选 / 取消勾选一个候选对象：直接增删上面那份显式名单（草稿，保存才落库）。
 *
 * 同一对象重复点击就是移除再添加，不存在两行同名记录：后端是按
 * `(target_type, target_id)` 去重的，页面上也得是同一份语义。
 */
function toggleCandidate(type: GrantTargetType, id: number, name: string | null) {
  const index = direct.value.findIndex(
    (entry) => entry.target_type === type && entry.target_id === id,
  )
  if (index >= 0) {
    direct.value.splice(index, 1)
    return
  }
  direct.value.push({
    target_type: type,
    target_id: id,
    permission: draftPermission.value,
    include_children: type === 'dept' ? deptIncludeChildren.value : false,
    target_name: name,
  })
}

/**
 * 整体提交这一层的授权集合；失败留在抽屉里让用户重试，不静默丢弃他刚加的名单。
 *
 * 保存是「整体替换」，所以两道闸：名单必须成功加载过（否则空名单 = 清空该目录授权），
 * 目标必须有效（`spaceId` 非空；`relPath` 空串合法 = 空间根，只有 null/undefined 不行）。
 * 目标一律取打开抽屉时页面冻结后传进来的 props，不读任何实时「当前目录」。
 */
async function save() {
  if (saving.value) return
  if (!loaded.value) return
  if (!props.spaceId || (!props.relPath && props.relPath !== '')) return
  const spaceId = props.spaceId
  const relPath = props.relPath
  if (relPath === null) return
  saving.value = true
  errorText.value = ''
  try {
    await saveGrants(spaceId, relPath, direct.value)
    if (isUnmounted) return
    emit('saved')
    emit('close')
  } catch (err: any) {
    if (isUnmounted) return
    const message = err?.response?.data?.detail || '保存失败，请稍后重试'
    errorText.value = message
    // 交给页面 toast：用户关掉抽屉后仍能看到失败原因，不会以为已经保存成功
    emit('save-failed', message)
  } finally {
    saving.value = false
  }
}
</script>
