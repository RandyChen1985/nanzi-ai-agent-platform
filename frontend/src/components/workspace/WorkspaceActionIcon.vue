<!--
  菜单动作图标（渲染 `WorkspaceActionIconName` → heroicons SVG）。

  与 `WorkspaceTreeIcon` 分开：导航图标和动作图标是两套语义，混在一个组件里会让
  「加一个菜单项」误改到左栏导航。两者都基于 `@heroicons/vue/24/outline`，视觉一致。

  默认尺寸 1rem，颜色交给调用方（父级 `text-red-600` 会让危险项连图标一起变红，
  emoji 做不到这一点）。
-->
<template>
  <component :is="iconComponent" class="h-4 w-4 shrink-0" aria-hidden="true" />
</template>

<script setup lang="ts">
import { computed } from "vue"
import { QuestionMarkCircleIcon } from "@heroicons/vue/24/outline"
import { resolveActionIcon } from "@/utils/workspaceActionIcons"

const props = defineProps<{ name: string }>()

/**
 * 未登记的图标名不留空白：渲染一个问号，用 `title` 写明是哪个名字没登记。
 * 空白会让人以为「这个动作本来就没图标」，问题会一直藏着。
 */
const iconComponent = computed(() => resolveActionIcon(props.name) ?? QuestionMarkCircleIcon)
</script>
