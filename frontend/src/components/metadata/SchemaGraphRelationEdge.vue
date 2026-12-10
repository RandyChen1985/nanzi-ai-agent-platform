<script setup lang="ts">
import { computed } from 'vue'
import { BaseEdge, EdgeLabelRenderer, getBezierPath, Position } from '@vue-flow/core'
import type { SchemaGraphEdgeData } from './schemaGraphModel'
import { shortJoinLabel } from './schemaGraphModel'

// EdgeProps 结构内联（不 import type @vue-flow/core：compiler-sfc 的 imported-types
// 解析在 pnpm 布局下找不到 TS peer，纯检查期问题；Position 用值导入取枚举类型）
const props = defineProps<{
  id: string
  selected: boolean
  markerEnd?: string
  sourceX: number
  sourceY: number
  targetX: number
  targetY: number
  sourcePosition: Position
  targetPosition: Position
  data?: SchemaGraphEdgeData
}>()

const pathData = computed(() => {
  const [path, labelX, labelY] = getBezierPath({
    sourceX: props.sourceX,
    sourceY: props.sourceY,
    targetX: props.targetX,
    targetY: props.targetY,
    sourcePosition: props.sourcePosition,
    targetPosition: props.targetPosition,
  })
  return { path, labelX, labelY }
})

const gradientId = computed(() => `sg-edge-grad-${String(props.id).replace(/[^a-zA-Z0-9_-]/g, '_')}`)
const sourceColor = computed(() => props.data?.sourceColor || '#94a3b8')
const targetColor = computed(() => props.data?.targetColor || '#059669')
const label = computed(() => shortJoinLabel(props.data?.relationship?.join_type || props.data?.joinLabel))
</script>

<template>
  <g>
    <defs>
      <linearGradient
        :id="gradientId"
        gradientUnits="userSpaceOnUse"
        :x1="sourceX"
        :y1="sourceY"
        :x2="targetX"
        :y2="targetY"
      >
        <stop offset="0%" :stop-color="sourceColor" stop-opacity="0.35" />
        <stop offset="100%" :stop-color="targetColor" stop-opacity="0.85" />
      </linearGradient>
    </defs>

    <!-- Wide hit area -->
    <path
      :d="pathData.path"
      fill="none"
      stroke="transparent"
      stroke-width="16"
      class="sg-edge-hit"
    />

    <BaseEdge
      v-if="selected"
      :id="`${id}-glow`"
      :path="pathData.path"
      :style="{
        stroke: targetColor,
        strokeWidth: 8,
        opacity: 0.16,
        pointerEvents: 'none',
      }"
    />

    <BaseEdge
      :id="id"
      :path="pathData.path"
      :marker-end="markerEnd"
      :style="{
        stroke: `url(#${gradientId})`,
        strokeWidth: selected ? 3.2 : 2.4,
        opacity: selected ? 0.95 : 0.82,
        pointerEvents: 'none',
      }"
    />

    <circle
      :cx="targetX"
      :cy="targetY"
      r="4.2"
      :fill="targetColor"
      :opacity="selected ? 0.95 : 0.78"
    />

    <EdgeLabelRenderer>
      <div
        class="sg-edge-label"
        :class="{ 'is-selected': selected }"
        :style="{
          transform: `translate(-50%, -50%) translate(${pathData.labelX}px, ${pathData.labelY}px)`,
        }"
      >
        {{ label }}
      </div>
    </EdgeLabelRenderer>
  </g>
</template>

<style scoped>
.sg-edge-hit {
  cursor: pointer;
}

.sg-edge-label {
  position: absolute;
  pointer-events: all;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: #4b5563;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  padding: 2px 8px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
  white-space: nowrap;
}

.sg-edge-label.is-selected {
  color: #6b21a8;
  border-color: #e9d5ff;
  background: #faf5ff;
}
</style>
