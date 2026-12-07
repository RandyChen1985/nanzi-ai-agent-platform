<template>
  <!--
    知识库「功能未开启」时的整页占位（动效版：知识网络）。

    为什么不是空态列表：功能关闭时（knowledge_base_enabled=false）页面原来仍渲染完整工作台——
    四处「新建知识库」、搜索框、配额、筛选器全在，但点了只会弹提示；空态还说「还没有可见的知识库 →
    新建一个」。用户分不清是「我没建」还是「功能没开」。

    设计取舍：
    - 不放任何按钮：普通用户没有系统配置权限，跳过去只会撞权限墙；管理员本来就清楚怎么开。
    - 用一张会动的「知识网络」代替灰骨架：中心是知识库本体，外圈六个节点代表文档 / 链接 / 标签 /
      对话 / 检索 / 目录，虚线缓慢流动 —— 表达「知识是连起来的」，也让空页面不至于像加载失败。
    - 动画只用 transform / opacity / stroke-dashoffset（不触发 layout），并尊重 prefers-reduced-motion。
    原型：prototypes/2026-12-07-knowledge-disabled-state.html（动效 ①）
  -->
  <div class="flex flex-col items-center justify-center px-4 pb-10 pt-8 md:pt-12">
    <div class="kb-net" aria-hidden="true">
      <svg class="kb-net__lines" viewBox="0 0 250 250">
        <circle class="kb-net__ring kb-net__ring--outer" cx="125" cy="125" r="104" />
        <circle class="kb-net__ring kb-net__ring--inner" cx="125" cy="125" r="72" />
        <line
          v-for="(point, index) in LINK_POINTS"
          :key="`link-${index}`"
          class="kb-net__link"
          :style="{ animationDelay: `${(index * 0.4).toFixed(1)}s` }"
          x1="125"
          y1="125"
          :x2="point.x"
          :y2="point.y"
        />
      </svg>

      <div class="kb-net__core">
        <BookOpenIcon class="h-6 w-6 md:h-7 md:w-7" />
      </div>

      <div class="kb-net__orbit">
        <div
          v-for="(node, index) in SATELLITES"
          :key="node.key"
          class="kb-net__sat"
          :style="{ '--a': `${index * 60}deg` }"
        >
          <component :is="node.icon" class="h-3.5 w-3.5" />
        </div>
      </div>
    </div>

    <h3 class="mt-7 text-base font-bold tracking-tight text-gray-900 dark:text-gray-100 md:text-lg">
      知识库功能未开启
    </h3>
    <p class="mt-1.5 max-w-[19rem] text-center text-xs leading-relaxed text-gray-500 dark:text-gray-400 md:max-w-[30em] md:text-[13px]">
      请联系管理员在「系统配置 → 知识库设置」中开启。
    </p>
  </div>
</template>

<script setup lang="ts">
import {
  BookOpenIcon,
  ChatBubbleLeftIcon,
  DocumentTextIcon,
  FolderIcon,
  LinkIcon,
  MagnifyingGlassIcon,
  TagIcon,
} from "@heroicons/vue/24/outline";

/** 六个节点连到中心的坐标（viewBox 250×250，半径 104） */
const ORBIT_RADIUS = 104;
const LINK_POINTS = Array.from({ length: 6 }, (_, index) => {
  const angle = (index * 60 * Math.PI) / 180;
  return {
    x: Number((125 + ORBIT_RADIUS * Math.cos(angle)).toFixed(1)),
    y: Number((125 + ORBIT_RADIUS * Math.sin(angle)).toFixed(1)),
  };
});

/** 外圈节点：文档 / 链接 / 标签 / 对话 / 检索 / 目录 */
const SATELLITES = [
  { key: "doc", icon: DocumentTextIcon },
  { key: "link", icon: LinkIcon },
  { key: "tag", icon: TagIcon },
  { key: "chat", icon: ChatBubbleLeftIcon },
  { key: "search", icon: MagnifyingGlassIcon },
  { key: "folder", icon: FolderIcon },
] as const;
</script>

<style scoped>
/* 舞台尺寸：桌面 276px，手机 208px；卫星轨道半径按同比例缩放，视觉才不变形 */
.kb-net {
  /* 容器与 SVG viewBox(250) 保持 1:1，卫星的 CSS 半径才能和画出来的圆环重合 */
  --orbit-r: 104px;
  position: relative;
  width: 250px;
  height: 250px;
}

@media (max-width: 767px) {
  .kb-net {
    --orbit-r: 78px;
    width: 188px;
    height: 188px;
  }
}

.kb-net__lines {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: visible;
}

.kb-net__ring {
  fill: none;
  stroke: #cddffa;
  stroke-width: 1;
  opacity: 0.7;
  transform-box: fill-box;
  transform-origin: center;
  animation: kb-breathe 5.2s ease-in-out infinite;
}

.kb-net__ring--inner {
  animation-delay: 0.9s;
}

.kb-net__link {
  stroke: #bcd4fb;
  stroke-width: 1.2;
  stroke-linecap: round;
  stroke-dasharray: 3 7;
  animation: kb-dash 2.6s linear infinite;
}

/* 中心：知识库本体 + 向外扩散的光晕 */
.kb-net__core {
  position: absolute;
  left: 50%;
  top: 50%;
  display: flex;
  width: 64px;
  height: 64px;
  margin: -32px 0 0 -32px;
  align-items: center;
  justify-content: center;
  border: 1px solid #cfe0ff;
  border-radius: 20px;
  background: linear-gradient(160deg, #ffffff, #eaf2ff);
  color: #1677ff;
  box-shadow:
    0 8px 22px -10px rgba(22, 119, 255, 0.45),
    inset 0 1px 0 #fff;
}

.kb-net__core::after {
  content: "";
  position: absolute;
  inset: -9px;
  border: 1.5px solid #cfe0ff;
  border-radius: 26px;
  animation: kb-halo 3.4s ease-out infinite;
}

/* 公转容器：整体慢转，节点各自反向自转，图标始终正向 */
.kb-net__orbit {
  position: absolute;
  inset: 0;
  animation: kb-orbit 30s linear infinite;
}

.kb-net__sat {
  position: absolute;
  left: 50%;
  top: 50%;
  display: flex;
  width: 28px;
  height: 28px;
  margin: -14px 0 0 -14px;
  align-items: center;
  justify-content: center;
  border: 1px solid #dbe7fb;
  border-radius: 9px;
  background: #fff;
  color: #7ba4ea;
  box-shadow: 0 4px 12px -6px rgba(15, 23, 42, 0.25);
  /* 与 <line> 用的是同一个角度：rotate 到该方向后沿 x 轴推出半径距离 */
  transform: rotate(var(--a)) translateX(var(--orbit-r)) rotate(calc(-1 * var(--a)));
}

.kb-net__sat > svg {
  animation: kb-orbit-rev 30s linear infinite;
}

/* 深色模式：线条与节点降到低饱和，避免在深底上发光刺眼 */
:global(.dark) .kb-net__ring,
:global(.dark) .kb-net__link {
  stroke: #33507c;
}
:global(.dark) .kb-net__core {
  border-color: #2c466f;
  background: linear-gradient(160deg, #1b2c47, #152238);
  color: #8ec5ff;
  box-shadow:
    0 8px 22px -10px rgba(0, 0, 0, 0.55),
    inset 0 1px 0 rgba(255, 255, 255, 0.06);
}
:global(.dark) .kb-net__core::after {
  border-color: #2c466f;
}
:global(.dark) .kb-net__sat {
  border-color: #2c466f;
  background: #16233a;
  color: #7ba4ea;
  box-shadow: 0 4px 12px -6px rgba(0, 0, 0, 0.6);
}

@keyframes kb-breathe {
  0%,
  100% {
    transform: scale(1);
    opacity: 0.55;
  }
  50% {
    transform: scale(1.09);
    opacity: 1;
  }
}

@keyframes kb-halo {
  0% {
    transform: scale(1);
    opacity: 0.55;
  }
  70%,
  100% {
    transform: scale(1.42);
    opacity: 0;
  }
}

@keyframes kb-orbit {
  to {
    transform: rotate(360deg);
  }
}

@keyframes kb-orbit-rev {
  to {
    transform: rotate(-360deg);
  }
}

@keyframes kb-dash {
  to {
    stroke-dashoffset: -60;
  }
}

/* 系统开了「减少动态效果」就只留静态构图，页面依然完整可读 */
@media (prefers-reduced-motion: reduce) {
  .kb-net__ring,
  .kb-net__link,
  .kb-net__core::after,
  .kb-net__orbit,
  .kb-net__sat > svg {
    animation: none;
  }
}
</style>
