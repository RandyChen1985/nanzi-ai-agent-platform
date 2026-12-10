<script setup lang="ts">
// 纯展示组件：骨架屏没有任何逻辑，这里保留空 setup 是为了满足 build 级的
// SFC 结构检查（`vue_sfc_build_check.cjs` 要求每个 .vue 都有 script 段）。
</script>

<template>
  <!--
    MessageRenderer 懒加载占位（defineAsyncComponent.loadingComponent）。
    接口返回后进入 ready 态、渲染内核 chunk 仍在下载的短暂窗口内展示，
    避免 AI 气泡出现一片空白后再突然撑开。
  -->
  <div class="share-ai-inline-sk" role="status" aria-label="正在加载正文渲染组件">
    <div class="share-sk-line" style="width: 62%; height: 13px" />
    <div class="share-sk-line" style="width: 94%; height: 12px" />
    <div class="share-sk-line" style="width: 86%; height: 12px" />
    <div class="share-sk-line" style="width: 48%; height: 12px" />
    <div class="share-ai-sk-hint">
      <span class="share-ai-sk-dot" aria-hidden="true" />
      <span>正在加载正文…</span>
    </div>
  </div>
</template>

<script setup lang="ts">
// 纯展示骨架（MessageRenderer 懒加载占位），无运行时逻辑
</script>

<style scoped>
.share-ai-inline-sk {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 2px 0;
}

.share-sk-line {
  border-radius: 6px;
  background: linear-gradient(
    110deg,
    var(--share-sk-base, #e9edf3) 25%,
    var(--share-sk-shine, #f5f7fb) 42%,
    var(--share-sk-base, #e9edf3) 60%
  );
  background-size: 240% 100%;
  animation: shareSkShimmer 1.6s ease-in-out infinite;
}

.share-ai-sk-hint {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 2px;
  font-size: 11px;
  color: #9ca3af;
}

.share-ai-sk-dot {
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background: #60a5fa;
  animation: shareSkPulse 1.2s ease-in-out infinite;
}

@keyframes shareSkShimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}

@keyframes shareSkPulse {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.85);
  }
  50% {
    opacity: 1;
    transform: scale(1.1);
  }
}

@media (prefers-reduced-motion: reduce) {
  .share-sk-line,
  .share-ai-sk-dot {
    animation: none;
  }
}
</style>
