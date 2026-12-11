<template>
  <!-- 链接失效卡片：会话页与文件页共用，措辞统一「不区分具体原因」 -->
  <div class="w-full max-w-[460px] overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-sm">
    <div class="border-b border-gray-100 bg-[#fbfcfe]">
      <ShareBrandBar badge="" :hide-brand="hideBrand" />
    </div>

    <div class="px-5 pb-5 pt-6">
      <div class="mb-3 grid h-10 w-10 place-items-center rounded-full bg-gray-100 text-gray-400">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16.5v.5" />
        </svg>
      </div>
      <h1 class="text-[15px] font-extrabold text-gray-900">链接不存在或已失效</h1>
      <p class="mt-1.5 text-[11.5px] leading-relaxed text-gray-500">
        {{ message || '这个分享已经打不开了。出于安全考虑，平台不区分具体原因。' }}
      </p>

      <div
        v-if="reasons.length"
        class="mt-3 rounded-[10px] border border-gray-200 bg-[#fbfcfe] px-3 py-2 text-[11px] leading-relaxed text-gray-500"
      >
        <p v-for="reason in reasons" :key="reason">· {{ reason }}</p>
      </div>

      <div class="mt-3.5 flex gap-2">
        <a
          href="/"
          class="flex-1 rounded-[9px] bg-primary px-3 py-2 text-center text-[12px] font-bold text-white"
        >返回平台首页</a>
        <button
          type="button"
          class="flex-1 rounded-[9px] border border-gray-200 px-3 py-2 text-[12px] font-bold text-gray-600 hover:border-primary hover:text-primary"
          @click="emit('reload')"
        >重新加载</button>
      </div>

      <p v-if="ownerDisplay" class="mt-3 text-[10.5px] leading-relaxed text-gray-400">
        需要这份内容？联系分享人 <b class="font-bold text-gray-600">{{ ownerDisplay }}</b> 重新分享一次。
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * 失效 / 出错卡片。
 *
 * 后端对所有失效场景统一返回 404（不存在 / 已作废 / 已过期不区分，防枚举探测），
 * 所以这里也只能给「可能的原因」而不是结论——文案上必须说清这一点，否则访客会以为
 * 平台在敷衍。
 */
import ShareBrandBar from './ShareBrandBar.vue'

withDefaults(
  defineProps<{
    /** 具体错误文案；为空时用通用说明。 */
    message?: string
    /** 可能原因列表，默认给三种最常见的。 */
    reasons?: string[]
    ownerDisplay?: string
    /** 隐藏平台品牌（文件分享的「纯净页」；失效页同样可能被外部看到）。 */
    hideBrand?: boolean
  }>(),
  {
    message: '',
    reasons: () => ['分享已到达有效期，被自动关闭', '分享人主动作废了这个链接', '链接在转发过程中被截断，不完整'],
    ownerDisplay: '',
    hideBrand: false,
  },
)

const emit = defineEmits<{ (e: 'reload'): void }>()
</script>
