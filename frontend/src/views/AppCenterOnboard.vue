<script setup lang="ts">
/**
 * 开发者入驻三步向导（对齐 kscc/app-center-proto onboard）。
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useToast } from '../composables/useToast'
import {
  useAppCenterDeveloper,
  type AppCenterOnboardProfile,
} from '../composables/useAppCenterDeveloper'

const STEPS = ['填写信息', '资质认证', '完成'] as const
const DOMAINS = ['办公软件', 'AI 应用', '研发工具', '安全合规', '企业 SaaS'] as const

const router = useRouter()
const { showToast } = useToast()
const { profile, completeOnboard } = useAppCenterDeveloper()

const step = ref(1)
const form = ref<AppCenterOnboardProfile>({ ...profile.value })

const stepLabel = computed(() => STEPS[step.value - 1] || '')

function goDiscover() {
  void router.push({ name: 'AppCenter' })
}

function goReview() {
  void router.push({ name: 'AppCenterAdmin', query: { tab: 'review' } })
}

function goPublish() {
  void router.push({ name: 'AppCenterPublish' })
}

function next() {
  if (step.value === 1) {
    if (!form.value.team.trim() || !form.value.contact.trim() || !form.value.email.trim()) {
      showToast('请填写必填项', 'error')
      return
    }
    if (!/^\S+@\S+\.\S+$/.test(form.value.email.trim())) {
      showToast('邮箱格式不正确', 'error')
      return
    }
  }
  if (step.value === 2) {
    if (!form.value.cert.trim()) {
      showToast('请填写统一社会信用代码', 'error')
      return
    }
    if (!form.value.agree) {
      showToast('请勾选开发者协议', 'error')
      return
    }
    completeOnboard({ ...form.value })
    step.value = 3
    showToast('入驻申请已提交', 'success')
    return
  }
  step.value = Math.min(3, step.value + 1)
}

function prev() {
  step.value = Math.max(1, step.value - 1)
}
</script>

<template>
  <div class="mx-auto max-w-2xl space-y-6">
    <header class="flex items-start justify-between gap-3">
      <div>
        <h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">开发者入驻</h1>
        <p class="mt-1 text-sm text-gray-500">完成入驻后即可提交应用上架审核</p>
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
            class="text-sm"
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
          <label class="mb-1 block text-xs text-gray-500">团队 / 主体名称 *</label>
          <input
            v-model="form.team"
            type="text"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs text-gray-500">联系人 *</label>
            <input
              v-model="form.contact"
              type="text"
              class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs text-gray-500">联系邮箱 *</label>
            <input
              v-model="form.email"
              type="email"
              class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
            />
          </div>
        </div>
        <div>
          <label class="mb-1 block text-xs text-gray-500">所属组织（可选）</label>
          <input
            v-model="form.org"
            type="text"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs text-gray-500">业务领域</label>
          <select
            v-model="form.domain"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 text-sm dark:border-gray-700 dark:bg-gray-900"
          >
            <option v-for="d in DOMAINS" :key="d" :value="d">{{ d }}</option>
          </select>
        </div>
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
          <label class="mb-1 block text-xs text-gray-500">统一社会信用代码 *</label>
          <input
            v-model="form.cert"
            type="text"
            placeholder="91110108XXXXXXXXXX"
            class="w-full rounded-xl border border-gray-200 px-3 py-2.5 font-mono text-sm dark:border-gray-700 dark:bg-gray-900"
          />
        </div>
        <label class="flex items-start gap-2 text-sm text-gray-600 dark:text-gray-300">
          <input v-model="form.agree" type="checkbox" class="mt-1 accent-blue-600" />
          <span>我已阅读并同意《企业应用开发者协议》及平台安全合规要求。</span>
        </label>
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
            提交审核
          </button>
        </div>
      </div>

      <div v-else class="py-8 text-center">
        <div class="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-full bg-emerald-100 text-2xl text-emerald-600">
          ✓
        </div>
        <h3 class="text-lg font-bold text-gray-900 dark:text-gray-100">入驻申请已提交</h3>
        <p class="mt-2 text-sm leading-6 text-gray-500">
          我们将在 1–3 个工作日内完成审核，结果将通过
          <span class="font-medium text-blue-600">{{ form.email || '联系邮箱' }}</span>
          通知你。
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
            @click="goPublish"
          >
            去发布应用
          </button>
          <button
            type="button"
            class="rounded-2xl border border-blue-200 bg-blue-50 px-5 py-2.5 text-sm font-medium text-blue-700 hover:bg-blue-100"
            @click="goReview"
          >
            去管理中心看看
          </button>
        </div>
      </div>
    </section>
  </div>
</template>
