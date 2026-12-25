<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { PlusIcon, TrashIcon } from '@heroicons/vue/24/outline'
import CredentialPicker from '../secrets/CredentialPicker.vue'
import McpContextAttrPicker from '../mcp/McpContextAttrPicker.vue'
import McpHeaderSourceMenu from '../mcp/McpHeaderSourceMenu.vue'
import { useUser } from '../../composables/useUser'
import { isModelCredentialEligible } from '../../utils/modelCredentialSource'
import { resolveCurrentUserVariableValues } from '../../utils/userVariables'
import {
  createCustomHeaderRow,
  customHeaderRowsCount,
  customHeaderSource,
  type ModelCustomHeaderRow,
} from '../../utils/modelCustomHeaders'

const rows = defineModel<ModelCustomHeaderRow[]>({ required: true })
const props = defineProps<{
  credentialParams?: Record<string, string | number | boolean | null | undefined>
  credentialEmptyHint?: string
}>()
const { userInfo } = useUser()
const rootEl = ref<HTMLElement | null>(null)
const pickerRefs = new Map<string, { open?: () => Promise<void> | void }>()

function setPickerRef(key: string, el: unknown) {
  if (el && typeof el === 'object') {
    pickerRefs.set(key, el as { open?: () => Promise<void> | void })
  } else {
    pickerRefs.delete(key)
  }
}

const effectiveCredentialEmptyHint = computed(
  () =>
    props.credentialEmptyHint ||
    '还没有可用于模型的系统共享凭据。请到凭据中心新建并勾选「模型管理」场景。',
)

const currentVariables = computed(() =>
  resolveCurrentUserVariableValues(userInfo.value as Record<string, any> | null),
)
const configuredCount = computed(() => customHeaderRowsCount(rows.value))

function sourceOf(row: ModelCustomHeaderRow) {
  return customHeaderSource(row)
}

function rowHasValue(row: ModelCustomHeaderRow): boolean {
  return Boolean(row.value.trim()) || Boolean(row.credential_id)
}

function contextPreview(value: string): string {
  const raw = String(value || '')
  const regex = /\{user\.([A-Za-z_][A-Za-z0-9_]*)\}/g
  const missing: string[] = []
  let hasMatch = false
  const rendered = raw.replace(regex, (_full, variableKey: string) => {
    hasMatch = true
    const variable = currentVariables.value[variableKey]
    if (variable === undefined || variable === null || String(variable).trim() === '') {
      if (!missing.includes(variableKey)) missing.push(variableKey)
      return `{user.${variableKey}}`
    }
    return typeof variable === 'object' ? JSON.stringify(variable) : String(variable)
  })
  if (!hasMatch) return ''
  if (missing.length) {
    const missingList = missing.map((key) => `{user.${key}}`).join('、')
    return `当前账号未配置 ${missingList}，运行时将跳过该请求头`
  }
  return rendered
}

function headerMetaText(row: ModelCustomHeaderRow): string {
  const source = sourceOf(row)
  if (source === 'cred') return '运行时注入 · 不在配置中落明文'
  if (source === 'context') return `运行时取值：${contextPreview(row.value)}`
  return '固定值 · 非 ASCII 会编码发送'
}

function restoreStash(row: ModelCustomHeaderRow) {
  if (row.stashValue) {
    row.value = row.stashValue
    row.stashValue = ''
  }
}

function setManual(row: ModelCustomHeaderRow) {
  row.contextPickerOpen = false
  row.credentialPickerOpen = false
  row.credential_id = ''
  restoreStash(row)
}

function openContextPicker(row: ModelCustomHeaderRow) {
  if (!row.credential_id && row.credentialPickerOpen && !row.value && row.stashValue) {
    restoreStash(row)
  }
  row.contextPickerOpen = true
  row.credentialPickerOpen = false
}

function insertContext(row: ModelCustomHeaderRow, expression: string) {
  if (row.credential_id) {
    row.credential_id = ''
    row.credentialPickerOpen = false
    row.stashValue = ''
    row.value = expression
  } else {
    row.stashValue = ''
    row.value = `${row.value || ''}${expression}`
  }
  row.contextPickerOpen = false
}

async function beginCredential(row: ModelCustomHeaderRow) {
  row.contextPickerOpen = false
  if (!row.credential_id) {
    if (row.value && !row.stashValue) row.stashValue = row.value
    row.value = ''
  }
  row.credentialPickerOpen = true
  await nextTick()
  void pickerRefs.get(row.key)?.open?.()
}

function setCredentialId(row: ModelCustomHeaderRow, value: string | null) {
  const nextId = String(value || '').trim()
  row.credential_id = nextId
  row.credentialPickerOpen = false
  if (nextId) {
    row.contextPickerOpen = false
    return
  }
  restoreStash(row)
}

function clearValue(row: ModelCustomHeaderRow) {
  row.value = ''
  row.stashValue = ''
}

function unbindCredential(row: ModelCustomHeaderRow) {
  row.credential_id = ''
  row.credentialPickerOpen = false
  restoreStash(row)
}

function removeRow(index: number) {
  rows.value.splice(index, 1)
}

async function addRow() {
  rows.value.push(createCustomHeaderRow())
  await nextTick()
  const inputs = rootEl.value?.querySelectorAll<HTMLInputElement>(
    'input[data-model-header-name]',
  )
  inputs?.[rows.value.length - 1]?.focus()
}
</script>

<template>
  <div ref="rootEl" class="space-y-2.5">
    <div
      v-if="!rows.length"
      class="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-3 py-4 text-[11.5px] leading-relaxed text-slate-500"
    >
      <strong class="block text-slate-700">还没有自定义请求头</strong>
      不配置时，模型请求保持原样。点下方按钮添加第一行。
    </div>

    <div v-for="(row, index) in rows" :key="row.key" class="relative">
      <div class="model-header-row">
        <input
          v-model="row.name"
          data-model-header-name
          maxlength="256"
          class="model-header-name-control"
          placeholder="名称（如 X-Tenant）"
          aria-label="自定义请求头名称"
          autocomplete="off"
        />

        <div class="model-header-shell" :class="`is-${sourceOf(row)}`">
          <McpHeaderSourceMenu
            :source="sourceOf(row)"
            :has-value="rowHasValue(row)"
            :has-stash="Boolean(row.stashValue)"
            @manual="setManual(row)"
            @insert-context="openContextPicker(row)"
            @bind-credential="beginCredential(row)"
            @change-credential="beginCredential(row)"
            @clear="clearValue(row)"
            @unbind="unbindCredential(row)"
            @remove="removeRow(index)"
          />

          <div
            v-if="sourceOf(row) === 'cred' || row.credentialPickerOpen"
            class="model-header-value-wrap model-header-cred-picker"
          >
            <CredentialPicker
              :ref="(el) => setPickerRef(row.key, el)"
              :model-value="row.credential_id"
              scene="model"
              picker-endpoint="/api/portal/models/credential-options"
              :picker-params="credentialParams"
              :item-filter="isModelCredentialEligible"
              placeholder="选择一条系统共享凭据"
              :empty-hint="effectiveCredentialEmptyHint"
              missing-value-label="已绑定凭据（不可用或无权查看）"
              missing-value-title="已绑定的凭据不可用、域名不在白名单内，或当前账号无查看授权，请核查或重新选择"
              @update:model-value="setCredentialId(row, $event)"
            />
            <p class="model-header-preview" title="运行时注入 · 不在配置中落明文">运行时注入 · 不在配置中落明文</p>
          </div>

          <div v-else class="model-header-value-wrap">
            <input
              v-model="row.value"
              maxlength="8192"
              class="model-header-value-input"
              :class="{ 'is-context': sourceOf(row) === 'context' }"
              placeholder="固定值，或用左侧 ▾ 插入 {user.属性}"
              :aria-label="`${row.name || '自定义请求头'}的值`"
              autocomplete="off"
            />
            <p class="model-header-preview" :title="headerMetaText(row)">{{ headerMetaText(row) }}</p>
          </div>
        </div>

        <button
          type="button"
          class="model-header-remove"
          :aria-label="`删除自定义请求头 ${row.name || index + 1}`"
          title="删除该请求头"
          @click="removeRow(index)"
        >
          <TrashIcon class="h-4 w-4" />
        </button>

        <McpContextAttrPicker
          v-if="row.contextPickerOpen"
          mode="insert"
          hide-trigger
          default-open
          @insert="(expression: string) => insertContext(row, expression)"
          @close="row.contextPickerOpen = false"
        />
      </div>

      <p
        v-if="row.stashValue"
        class="mt-1 truncate pl-[156px] text-[10px] text-slate-400"
        :title="`切换来源前的值 ${row.stashValue} 已暂存；选「解绑凭据」或切回「自己填」会自动还原`"
      >
        原值 <b class="text-sky-700">{{ row.stashValue }}</b> 已暂存，解绑后还原
      </p>
    </div>

    <div class="flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <button
        type="button"
        class="inline-flex h-8 items-center gap-1 rounded-lg border border-dashed border-sky-300 px-2.5 text-[11.5px] font-semibold text-primary transition-colors hover:bg-sky-50 cursor-pointer"
        @click="addRow"
      >
        <PlusIcon class="h-3.5 w-3.5" /> 添加请求头
      </button>
      <span class="text-[10.5px] text-slate-400">
        当前 {{ configuredCount }} 个自定义请求头会随测试连接、协议检测和正式模型调用一并发送
      </span>
    </div>

    <p class="text-[10.5px] leading-relaxed text-slate-400">
      凭据只保存绑定引用，不在模型配置中落明文；内置 Authorization 由模型 API Key / 凭据自动生成，请勿用同名 Header 覆盖。
      上下文属性在调用时按当前用户取值，取不到值时跳过该 Header；非 ASCII 值会按 UTF-8 做 percent-encoding 后发送（远端需 decode）。
    </p>
  </div>
</template>

<style scoped>
.model-header-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.model-header-name-control {
  width: 146px;
  height: 34px;
  flex: none;
  border: 1px solid #d5dce5;
  border-radius: 7px;
  background: white;
  padding: 0 10px;
  color: rgb(15 23 42);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  outline: none;
  transition: border-color 140ms, box-shadow 140ms;
}

.model-header-name-control::placeholder,
.model-header-value-input::placeholder {
  color: rgb(148 163 184);
}

.model-header-name-control:hover {
  border-color: #aeb9c9;
}

.model-header-name-control:focus,
.model-header-shell:focus-within {
  border-color: rgb(22 119 255);
  box-shadow: 0 0 0 2.5px rgba(22, 119, 255, 0.14);
}

.model-header-shell {
  display: flex;
  min-width: 0;
  min-height: 51px;
  flex: 1 1 0;
  align-items: stretch;
  overflow: hidden;
  border: 1px solid rgb(226 232 240);
  border-radius: 7px;
  background: white;
  transition: border-color 140ms, box-shadow 140ms;
}

.model-header-shell.is-context {
  border-color: rgb(186 230 253);
}

.model-header-shell.is-cred {
  border-color: rgb(167 243 208);
}

.model-header-value-wrap {
  display: flex;
  min-width: 0;
  flex: 1 1 0;
  flex-direction: column;
  justify-content: center;
  padding: 2px 10px 3px;
}

.model-header-value-input {
  width: 100%;
  border: 0;
  background: transparent;
  padding: 0;
  color: rgb(51 65 85);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 24px;
  outline: none;
}

.model-header-value-input.is-context {
  color: rgb(12 74 110);
  font-weight: 600;
}

.model-header-preview {
  overflow: hidden;
  color: rgb(100 116 139);
  font-size: 10px;
  line-height: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-header-cred-picker :deep(button[role='combobox']) {
  width: 100%;
  min-height: 31px;
  border: 0;
  border-radius: 0;
  background: transparent;
  padding: 0;
  color: rgb(5 150 105);
  font-size: 12px;
}

.model-header-cred-picker :deep(button[role='combobox'] > span:not(.credential-picker-missing-badge)) {
  color: inherit;
}

.model-header-cred-picker :deep(.credential-picker-missing-badge) {
  color: rgb(180 83 9);
}

.model-header-cred-picker :deep(button[role='combobox'] code) {
  color: rgb(5 150 105);
  background: rgb(236 253 245);
}

.model-header-cred-picker :deep(button[role='combobox'] svg) {
  display: none;
}

.model-header-remove {
  display: inline-flex;
  width: 28px;
  height: 28px;
  flex: none;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  color: rgb(148 163 184);
  cursor: pointer;
  transition: color 120ms, background-color 120ms;
}

.model-header-remove:hover {
  background: rgb(254 242 242);
  color: rgb(225 29 72);
}

@media (max-width: 480px) {
  .model-header-name-control {
    width: 116px;
  }

  .model-header-row {
    align-items: flex-start;
  }

  .model-header-remove {
    margin-top: 3px;
  }
}
</style>
