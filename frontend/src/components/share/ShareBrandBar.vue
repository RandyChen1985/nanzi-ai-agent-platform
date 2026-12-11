<template>
  <!--
    公开分享页的通用品牌条。

    为什么单独抽出来：会话分享页（`/share/:id`）与文件分享页（`/s/:id`）都要在首屏告诉
    访客「这是哪个系统发出的链接」。各写一份的后果已经出现过——两页的密码卡片文案
    分叉（「查看会话」vs「打开文件」），改一处永远会漏另一处。
  -->
  <div class="flex min-w-0 items-center gap-2" :class="padless ? '' : 'px-4 py-2.5'">
    <!-- 文件分享支持「隐藏平台品牌」：分享给外部客户时，链接里不该出现我们平台的名字。
         只隐藏 logo 与产品名，右侧动作槽（复制链接等）照常保留。 -->
    <template v-if="!hideBrand">
      <img v-if="iconUrl" :src="iconUrl" alt="" class="h-4 w-4 shrink-0 rounded-[5px]" />
      <span v-else class="h-4 w-4 shrink-0 rounded-[5px] bg-primary/15" aria-hidden="true"></span>
      <!--
        产品名必须可省略：品牌行在窄屏只拿到 ~100px，中文会在任意字间断行，
        一个「晋景·智能体中心」就能把顶栏撑成两行竖排（用户反馈的截图）。
        min-w-0 + truncate 让它单行收尾，而不是把整行顶高。
      -->
      <span class="min-w-0 truncate text-[11.5px] font-extrabold text-gray-700">{{ productName }}</span>
    </template>
    <span
      v-if="badge"
      class="shrink-0 whitespace-nowrap rounded-full bg-primary/10 px-1.5 py-px text-[9.5px] font-extrabold tracking-wide text-primary"
    >{{ badge }}</span>
    <slot name="meta" />
    <span v-if="$slots.actions" class="ml-auto flex shrink-0 items-center gap-1.5">
      <slot name="actions" />
    </span>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'

import { useBranding } from '@/composables/useBranding'

withDefaults(
  defineProps<{
    /** 徽标文案；传空串则不显示。 */
    badge?: string
    /** 由调用方自带内边距（会话页的品牌行嵌在 sticky header 的 760px 列里）。 */
    padless?: boolean
    /**
     * 隐藏 logo 与产品名（文件分享的「纯净页」）。
     *
     * 默认 false：会话分享与密码卡片仍然需要让访客知道链接来自哪个系统，
     * 只有文件分享的分享人显式开了 `hide_brand` 才隐藏。
     */
    hideBrand?: boolean
  }>(),
  { badge: '只读分享', padless: false, hideBrand: false },
)

const { branding, brandingReady } = useBranding()

const productName = computed(() => branding.value.product_name || 'NanZi AI Agent')
/** 品牌未就绪时先画占位方块，避免「默认 logo 闪一下再跳成管理员的」。 */
const iconUrl = computed(() => (brandingReady.value ? branding.value.icon_url || '' : ''))
</script>
