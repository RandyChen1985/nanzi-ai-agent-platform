<template>
  <!--
    浮层目录：从「目录」按钮 / 悬浮胶囊正下方展开，不让鼠标在两个位置之间来回跑。

    抽成组件的原因是它有两个锚点：悬浮档挂在胶囊上，完全收起与窄屏挂在顶栏动作区。
    位置由调用方给类名决定（`.toc-panel-float` / `.toc-panel-header`），这里只管内容。
  -->
  <div class="toc-panel" role="dialog" aria-label="目录">
    <div class="tp-head">
      <span>本次会话 · {{ count }} 轮</span>
      <span class="tp-acts">
        <button v-if="showExpand" type="button" class="tp-link" @click="emit('expand')">展开为侧栏</button>
        <button type="button" class="tp-close" aria-label="关闭目录" @click="emit('close')">✕</button>
      </span>
    </div>
    <ol>
      <li v-for="item in items" :key="item.index">
        <a
          :href="`#turn-${item.index}`"
          class="toc-panel-item"
          :class="{ 'is-active': activeTurn === item.index }"
          :aria-current="activeTurn === item.index ? 'location' : undefined"
          @click.prevent="emit('select', item.index)"
        >
          <b>{{ item.index }}</b><span>{{ item.label }}</span>
        </a>
      </li>
    </ol>
  </div>
</template>

<script setup lang="ts">
export interface ShareTocItem {
  index: number
  label: string
}

withDefaults(
  defineProps<{
    items: ShareTocItem[]
    count: number
    /** 当前视口所在的轮次编号，用于高亮当前阅读位置 */
    activeTurn?: number | null
    /** 窄屏没有侧栏可展开时不显示这个入口 */
    showExpand?: boolean
  }>(),
  { activeTurn: null, showExpand: false },
)

const emit = defineEmits<{
  (e: 'select', index: number): void
  (e: 'close'): void
  (e: 'expand'): void
}>()
</script>

<style scoped>
.toc-panel {
  width: 330px;
  /* 视口很矮/很窄时不能顶出屏幕：浮层是绝对定位，超出滚动容器就再也滚不到 */
  max-height: min(360px, calc(100dvh - 160px));
  max-width: calc(100vw - 24px);
  overflow-y: auto;
  padding: 6px;
  border: 1px solid #e5e9f0;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 20px 44px -18px rgba(16, 24, 40, 0.35);
  z-index: 30;
}
.tp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 8px 7px;
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: #9ca3af;
}
.tp-acts {
  display: flex;
  align-items: center;
  gap: 10px;
}
.tp-link {
  border: 0;
  background: transparent;
  color: #0958d9;
  font-size: 10.5px;
  font-weight: 800;
  letter-spacing: 0;
  text-transform: none;
  cursor: pointer;
  padding: 0;
}
.tp-close {
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid #e5e9f0;
  border-radius: 6px;
  background: #fff;
  color: #9ca3af;
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
}
.tp-close:hover {
  background: #fbfcfe;
  color: #374151;
}
.toc-panel-item {
  display: flex;
  gap: 8px;
  padding: 7px 8px;
  border-radius: 8px;
  color: #374151;
  font-size: 12px;
  line-height: 1.45;
  text-decoration: none;
}
.toc-panel-item b {
  flex: 0 0 18px;
  color: #9ca3af;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.toc-panel-item span {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.toc-panel-item:hover {
  background: rgba(22, 119, 255, 0.08);
  color: #0958d9;
}
.toc-panel-item.is-active {
  background: rgba(22, 119, 255, 0.1);
  color: #0958d9;
  font-weight: 600;
}
.toc-panel-item.is-active b {
  color: #1677ff;
}
</style>
