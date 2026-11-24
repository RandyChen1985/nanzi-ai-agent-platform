<script setup lang="ts">
/**
 * 发布应用四步向导（对齐原型 publish：地址→资料→分发→完成）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { appCenterApi } from '../api/appCenter'
import { useAppCenterDeveloper } from '../composables/useAppCenterDeveloper'
import { useToast } from '../composables/useToast'

const STEPS = ['应用地址', '基本资料', '分发设置', '完成'] as const
const CATEGORIES = ['审批协作', '数据分析', '消息通知', '运维工具', 'AI 应用', '企业应用'] as const

const router = useRouter()
const { showToast } = useToast()
const { isOnboarded, profile } = useAppCenterDeveloper()

const step = ref(1)
const submitting = ref(false)
const submittedName = ref('')

const form = ref({
  url: '',
  name: '',
  cat: 'AI 应用',
  ver: '',
  openMode: 'tab' as 'tab' | 'iframe' | 'route',
  brief: '',
  desc: '',
  visi: 'all' as 'all' | 'dept' | 'role',
  visiScope: '',
  sso: true,
  agree: false,
})

const stepLabel = computed(() => STEPS[step.value - 1] || '')

onMounted(() => {
  if (!isOnboarded.value) {
    showToast('请先完成开发者入驻', 'error')
    void router.replace({ name: 'AppCenterOnboard' })
  }
})

function goDiscover() {
  void router.push({ name: 'AppCenter' })
}

function goReview() {
  void router.push({ name: 'AppCenterAdmin', query: { tab: 'review' } })
}

async function submitPublish() {
  submitting.value = true
  try {
    const row = await appCenterApi.publishApp({
      name: form.value.name.trim(),
      external_url: form.value.url.trim(),
      description: form.value.brief.trim() || undefined,
      full_description: form.value.desc.trim() || form.value.brief.trim() || undefined,
      category: form.value.cat || undefined,
      publisher: profile.value.team || undefined,
      version_label: form.value.ver.trim() || undefined,
      open_mode: form.value.openMode,
      visibility_mode: form.value.visi,
      visibility_scope: form.value.visi === 'all' ? undefined : form.value.visiScope.trim() || undefined,
      sso_enabled: form.value.sso,
    })
    submittedName.value = row.name
    step.value = 4
    showToast('已提交上架审核', 'success')
  } catch (e: unknown) {
    const err = e as { response?: { data?: { detail?: { message?: string } | string } } }
    const detail = err?.response?.data?.detail
    const msg =
      detail && typeof detail === 'object' && detail.message
        ? String(detail.message)
        : typeof detail === 'string'
          ? detail
          : '提交失败'
    showToast(msg, 'error')
  } finally {
    submitting.value = false
  }
}

function next() {
  if (step.value === 1) {
    if (!/^https?:\/\/.+/.test(form.value.url.trim())) {
      showToast('请填写合法的应用地址（以 http:// 或 https:// 开头）', 'error')
      return
    }
  }
  if (step.value === 2) {
    if (!form.value.name.trim()) {
      showToast('请填写应用名称', 'error')
      return
    }
    if (!form.value.brief.trim()) {
      showToast('请填写一句话简介', 'error')
      return
    }
  }
  if (step.value === 3) {
    if (form.value.visi !== 'all' && !form.value.visiScope.trim()) {
      showToast('请填写可见范围明细', 'error')
      return
    }
    if (!form.value.agree) {
      showToast('请勾选上架声明', 'error')
      return
    }
    void submitPublish()
    return
  }
  step.value = Math.min(4, step.value + 1)
}

function prev() {
  step.value = Math.max(1, step.value - 1)
}
</script>

<template>
  <div class="mx-auto max-w-2xl space-y-6">
    <header class="flex items-start justify-between gap-3">
      <div>
        <h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">发布应用</h1>
        <p class="mt-1 text-sm text-gray-500">
          开发者默认为「{{ profile.team || '当前账号' }}」，提交后进入待审核
        </p>
      </div>
      <button
        type="button"
        class="shrink-0 rounded-lg border border-gray-200 px-3 py-1.5 text-sm text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300"
        @click="goDiscover"
      >
        返回发现
      </button>
    </header>

    <nav class="flex items-center gap-2">
      <template v-for="(label, idx) in STEPS" :key="label">
        <div class="flex items-center gap-2">
          <span
            class="flex h-8 w-8 items-center justify-center rounded-full text-sm font-semibold"
            :class="
              step > idx + 1
                ? 'bg-emerald-500 text-white'
                : step === idx + 1
                  ? 'bg-blue-600 text-white'
                  : 'bg-gray-200 text-gray-500 dark:bg-gray-700'
            "
          >
            <span v-if="step > idx + 1">✓</span>
            <span v-else>{{ idx + 1 }}</span>
          </span>
          <span
            class="hidden text-sm sm:inline"
            :class="step === idx + 1 ? 'font-semibold text-gray-900 dark:text-gray-100' : 'text-gray-500'"
          >
            {{ label }}
          </span>
        </div>
        <div
          v-if="idx < STEPS.length - 1"
          class="mx-1 h-px flex-1"
          :class="step > idx + 1 ? 'bg-emerald-400' : 'bg-gray-200 dark:bg-gray-700'"
        />
      </template>
    </nav>

    <section class="rounded-2xl border border-gray-200 bg-white p-6 shadow-sm dark:border-gray-700 dark:bg-gray-950/40">
      <h2 class="mb-4 text-sm font-semibold text-gray-800 dark:text-gray-200">{{ stepLabel }}</h2>

      <div v-if="step === 1" class="space-y-3">
        <div>
          <label class="mb-1 block text-xs text-gray-500">应用访问地址 *</label>
          <input
            v-model="form.url"
            type="url"
            placeholder="https://apps.example.com/my-app"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 font-mono text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <p class="text-xs text-gray-400">外链应用将通过一次性 ticket 打开；站内能力仍在管理配置页绑定。</p>
        <div class="flex justify-end pt-2">
          <button
            type="button"
            class="rounded-2xl bg-blue-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-blue-700"
            @click="next"
          >
            下一步
          </button>
        </div>
      </div>

      <div v-else-if="step === 2" class="space-y-3">
        <div>
          <label class="mb-1 block text-xs text-gray-500">应用名称 *</label>
          <input
            v-model="form.name"
            type="text"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs text-gray-500">分类</label>
            <select
              v-model="form.cat"
              class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
            >
              <option v-for="c in CATEGORIES" :key="c" :value="c">{{ c }}</option>
            </select>
          </div>
          <div>
            <label class="mb-1 block text-xs text-gray-500">版本号</label>
            <input
              v-model="form.ver"
              type="text"
              placeholder="v1.0.0"
              class="w-full rounded-xl border border-gray-200 px-3 py-2.5 font-mono text-sm dark:border-gray-700 dark:bg-gray-900"
            />
          </div>
        </div>
        <div>
          <label class="mb-1 block text-xs text-gray-500">一句话简介 *</label>
          <input
            v-model="form.brief"
            type="text"
            maxlength="80"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs text-gray-500">详细描述</label>
          <textarea
            v-model="form.desc"
            rows="3"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <div class="flex justify-between gap-2 pt-2">
          <button
            type="button"
            class="rounded-2xl border border-gray-200 px-5 py-2.5 text-sm hover:bg-gray-50 dark:border-gray-700"
            @click="prev"
          >
            上一步
          </button>
          <button
            type="button"
            class="rounded-2xl bg-blue-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-blue-700"
            @click="next"
          >
            下一步
          </button>
        </div>
      </div>

      <div v-else-if="step === 3" class="space-y-4">
        <div>
          <label class="mb-2 block text-xs text-gray-500">打开方式</label>
          <div class="flex flex-wrap gap-2">
            <button
              v-for="opt in [
                { id: 'tab', label: '新标签页' },
                { id: 'iframe', label: '内嵌 iframe' },
                { id: 'route', label: '站内路由' },
              ]"
              :key="opt.id"
              type="button"
              class="h-11 flex-1 rounded-xl border text-sm transition"
              :class="
                form.openMode === opt.id
                  ? 'border-transparent bg-blue-600 text-white'
                  : 'border-gray-200 bg-white hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900'
              "
              @click="form.openMode = opt.id as typeof form.openMode"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>
        <div>
          <label class="mb-2 block text-xs text-gray-500">可见范围</label>
          <div class="flex flex-wrap gap-2">
            <button
              v-for="opt in [
                { id: 'all', label: '全员可见' },
                { id: 'dept', label: '指定部门' },
                { id: 'role', label: '指定角色' },
              ]"
              :key="opt.id"
              type="button"
              class="h-11 flex-1 rounded-xl border text-sm transition"
              :class="
                form.visi === opt.id
                  ? 'border-transparent bg-blue-600 text-white'
                  : 'border-gray-200 bg-white hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900'
              "
              @click="form.visi = opt.id as typeof form.visi"
            >
              {{ opt.label }}
            </button>
          </div>
          <input
            v-if="form.visi !== 'all'"
            v-model="form.visiScope"
            type="text"
            :placeholder="form.visi === 'dept' ? '部门编码或名称' : '角色名'"
            class="mt-2 w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <div>
          <label class="mb-2 block text-xs text-gray-500">登录方式</label>
          <div class="flex gap-2">
            <button
              type="button"
              class="flex h-11 flex-1 items-center justify-center gap-2 rounded-xl border text-sm transition"
              :class="
                form.sso
                  ? 'border-transparent bg-blue-600 text-white'
                  : 'border-gray-200 bg-white hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900'
              "
              @click="form.sso = true"
            >
              SSO 免登
            </button>
            <button
              type="button"
              class="flex h-11 flex-1 items-center justify-center gap-2 rounded-xl border text-sm transition"
              :class="
                !form.sso
                  ? 'border-transparent bg-blue-600 text-white'
                  : 'border-gray-200 bg-white hover:border-blue-300 dark:border-gray-700 dark:bg-gray-900'
              "
              @click="form.sso = false"
            >
              需二次登录
            </button>
          </div>
        </div>
        <label class="flex items-start gap-2 text-sm text-gray-600 dark:text-gray-300">
          <input v-model="form.agree" type="checkbox" class="mt-1 accent-blue-600" />
          <span>我确认应用内容合法合规，并授权平台进行安全扫描与上架审核。</span>
        </label>
        <div class="flex justify-between gap-2 pt-2">
          <button
            type="button"
            class="rounded-2xl border border-gray-200 px-5 py-2.5 text-sm hover:bg-gray-50 dark:border-gray-700"
            :disabled="submitting"
            @click="prev"
          >
            上一步
          </button>
          <button
            type="button"
            class="rounded-2xl bg-blue-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            :disabled="submitting"
            @click="next"
          >
            {{ submitting ? '提交中…' : '提交审核' }}
          </button>
        </div>
      </div>

      <div v-else class="py-8 text-center">
        <div class="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-full bg-emerald-100 text-2xl text-emerald-600">
          ✓
        </div>
        <h3 class="text-lg font-bold text-gray-900 dark:text-gray-100">已提交审核</h3>
        <p class="mt-2 text-sm text-gray-500">
          「{{ submittedName || form.name }}」已进入待审核队列，管理员通过后会出现在发现目录。
        </p>
        <div class="mt-6 flex flex-wrap justify-center gap-2">
          <button
            type="button"
            class="rounded-2xl border border-gray-200 px-5 py-2.5 text-sm hover:bg-gray-50 dark:border-gray-700"
            @click="goDiscover"
          >
            返回发现
          </button>
          <button
            type="button"
            class="rounded-2xl bg-blue-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-blue-700"
            @click="goReview"
          >
            去管理中心跟踪
          </button>
        </div>
      </div>
    </section>
  </div>
</template>
