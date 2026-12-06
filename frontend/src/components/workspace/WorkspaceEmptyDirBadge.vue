<!--
  空目录徽标：列表里「这个文件夹里面什么都没有」的唯一可见信号。

  为什么需要它：目录的 `size` 恒为 0，所以「空目录」和「文件夹不显示大小」在列表里完全同形
  （都是 `—`），用户只能点进去才发现里面是空的。后端列表接口下发 `is_empty`，三态语义是：
  `true` = 空、`false` = 非空、`null` = 读不到或无权限。

  这里只渲染 `true`，调用方也必须判 `=== true`——把 `null` 当成空就等于把「没读到」说成
  「空的」，那比没有标记更糟。
-->
<template>
  <span
    class="inline-flex shrink-0 items-center rounded-full border border-gray-200 bg-gray-50 px-1.5 py-[1px] text-[10px] font-semibold leading-tight text-gray-400 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-500"
    :title="title"
  >空</span>
</template>

<script setup lang="ts">
withDefaults(defineProps<{ title?: string }>(), { title: '空目录：里面还没有文件' })
</script>
