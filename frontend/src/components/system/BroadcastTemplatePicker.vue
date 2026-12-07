<script setup lang="ts">
/**
 * 群发内容的模板选取器（站内信 / 邮件共用，放在向导第 2 步）。
 *
 * 管理员高频动作是「复制一份上次的公告再改几句」，而空白的标题 + 空白正文最难起笔。
 * 这里给一组覆盖常见场景的骨架（升级维护 / 版本更新 / 故障通告 …），点一下填进表单，
 * 之后所有修改只发生在本次草稿里，不会回写模板。
 *
 * 默认折叠：模板是「想用时能找到」的东西，常驻展开会在第 2 步抢占正文的位置。
 */
import { computed, ref } from 'vue'
import { useConfirm } from '../../composables/useConfirm'
import {
  BROADCAST_TEMPLATES,
  groupTemplates,
  type BroadcastTemplate,
} from '../../utils/broadcastTemplates'

const props = defineProps<{
  /** 表单里是否已有内容：有的话插入前要确认，避免手写稿被一键覆盖 */
  hasDraft?: boolean
}>()

const emit = defineEmits<{ (event: 'pick', template: BroadcastTemplate): void }>()

const open = ref(false)
const groups = computed(() => groupTemplates(BROADCAST_TEMPLATES))
// 用全站确认弹层，不用原生 confirm：原生弹窗会被容器宿主拦掉/改名成域名标题，
// 而这里问的恰恰是「要不要覆盖你刚写的东西」这种破坏性操作（全站棘轮测试也禁止新增）
const { confirm } = useConfirm()

const pick = async (template: BroadcastTemplate) => {
  if (props.hasDraft) {
    // 草稿可能是管理员手写了十几分钟的东西，覆盖前必须问一次
    const ok = await confirm({
      title: `插入模板「${template.name}」`,
      message: '会覆盖当前的标题与正文，确定继续？',
      confirmText: '覆盖并插入',
      danger: true,
    })
    if (!ok) return
  }
  emit('pick', template)
  open.value = false
}
</script>

<template>
  <div class="rounded-lg border border-dashed border-gray-200 bg-gray-50/60 px-3 py-2">
    <div class="flex flex-wrap items-center gap-2">
      <button
        type="button"
        class="inline-flex items-center gap-1.5 rounded-lg border border-gray-300 bg-white px-2.5 py-1 text-[11px] font-bold text-gray-600 hover:bg-gray-50"
        :aria-expanded="open"
        @click="open = !open"
      >
        <span aria-hidden="true">📋</span>
        插入模板
        <span class="text-[10px] text-gray-400">{{ open ? '收起' : `${BROADCAST_TEMPLATES.length} 个` }}</span>
      </button>
      <span class="text-[10.5px] leading-relaxed text-gray-400">
        升级维护 / 版本更新 / 故障通告等常见场景，一键填充标题与正文
      </span>
    </div>

    <div v-if="open" class="mt-2 space-y-2 border-t border-dashed border-gray-200 pt-2">
      <div v-for="group in groups" :key="group.category">
        <p class="text-[10px] font-bold uppercase tracking-wide text-gray-400">{{ group.category }}</p>
        <div class="mt-1 flex flex-wrap gap-1.5">
          <button
            v-for="template in group.items"
            :key="template.id"
            type="button"
            class="rounded-full border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-bold text-gray-600 hover:border-primary/40 hover:bg-primary/5 hover:text-primary"
            :title="template.title"
            @click="pick(template)"
          >
            {{ template.name }}
          </button>
        </div>
      </div>
      <p class="text-[10px] leading-relaxed text-amber-600">
        插入后会覆盖当前的标题与正文（选之前会再确认一次）；改完之后记得重新预览，人数口径可能随内容一起变。
      </p>
    </div>
  </div>
</template>
