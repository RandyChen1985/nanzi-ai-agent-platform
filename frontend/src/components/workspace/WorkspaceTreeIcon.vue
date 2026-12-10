<!--
  工作空间左栏的导航图标。

  为什么不用 emoji：`📁 📄 ⬆ 🗑 📚 🗂` 在不同系统/字体里形状、大小、基线都不一样
  （macOS 是彩色贴纸，Windows 是另一套，Linux 可能落到单色字形），和平台其余
  基于 `@heroicons/vue` 的图标对不上；emoji 也无法跟随 `currentColor` 变色，选中态
  只能靠文字颜色表达。这里统一换成 heroicons 24px outline，颜色与尺寸交给调用方。

  一份图标映射两处用：目录树（`TeamSpaceTree`）与左栏收起后的窄条快捷入口
  （`WorkspaceManage` 的 `railShortcuts`）。两处必须长得一样，各写一份必然走样。
-->
<template>
  <component :is="iconComponent" class="h-4 w-4 shrink-0" aria-hidden="true" />
</template>

<script setup lang="ts">
import { computed, type Component } from "vue"
import {
  ArrowUpTrayIcon,
  BookOpenIcon,
  BriefcaseIcon,
  DocumentTextIcon,
  FolderIcon,
  RectangleStackIcon,
  TrashIcon,
  UserGroupIcon,
} from "@heroicons/vue/24/outline"

/** 左栏用到的全部语义图标；新增一项就加在这里，模板侧只写名字。 */
export type WorkspaceTreeIconName =
  | "folder"
  | "briefcase"
  | "document"
  | "upload"
  | "trash"
  | "public"
  | "team"

const ICONS: Record<WorkspaceTreeIconName, Component> = {
  folder: FolderIcon,
  document: DocumentTextIcon,
  upload: ArrowUpTrayIcon,
  trash: TrashIcon,
  /** 公共资源：整组只读的平台资料，用「书」表达「查阅」而不是「可改」。 */
  public: BookOpenIcon,
  /** 团队空间：协作空间，用一组人而不是公文包（公文包更像「项目」）。 */
  team: UserGroupIcon,
  /** 我的项目：成套工程/代码项目，用公文包（与上面 team 的取舍呼应）。 */
  briefcase: BriefcaseIcon,
}

const props = defineProps<{ name: WorkspaceTreeIconName }>()

/** 兜底用 `RectangleStackIcon`：未知名字不该让整行图标消失。 */
const iconComponent = computed<Component>(() => ICONS[props.name] ?? RectangleStackIcon)
</script>
