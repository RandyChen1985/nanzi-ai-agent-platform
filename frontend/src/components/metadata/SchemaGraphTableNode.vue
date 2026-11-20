<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core'
import type { SchemaGraphNodeData } from './schemaGraphModel'

defineProps<{
  data: SchemaGraphNodeData
  selected?: boolean
}>()
</script>

<template>
  <div
    class="sg-table-node"
    :class="{
      'is-selected': selected,
      'is-dimmed': data.dimmed,
    }"
    :style="{ '--sg-accent': data.color.color }"
  >
    <div class="sg-stripe" />
    <div class="sg-header">
      <span class="sg-kind" :style="{ background: data.color.bg, color: data.color.text }">
        {{ data.color.label }}
      </span>
      <code class="sg-physical" :title="data.physicalName">{{ data.physicalName }}</code>
    </div>
    <strong class="sg-title" :title="data.title">{{ data.title }}</strong>

    <div v-if="data.fields.length" class="sg-fields">
      <div
        v-for="field in data.fields"
        :key="`${field.role}-${field.name}`"
        class="sg-field"
      >
        <span class="sg-role" :class="field.role">{{ field.role === 'pk' ? 'PK' : 'FK' }}</span>
        <span class="sg-field-name" :title="field.term || field.name">{{ field.name }}</span>
      </div>
      <div v-if="data.hiddenFieldCount > 0" class="sg-more">+{{ data.hiddenFieldCount }}</div>
    </div>
    <div v-else class="sg-empty-fields">暂无主键/关联字段摘要</div>

    <Handle id="target" type="target" :position="Position.Left" class="sg-handle sg-handle-target" />
    <Handle id="source" type="source" :position="Position.Right" class="sg-handle sg-handle-source" />
  </div>
</template>

<style scoped>
.sg-table-node {
  width: 260px;
  border-radius: 12px;
  background: #fff;
  border: 1px solid #e5e7eb;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04), 0 8px 20px rgba(15, 23, 42, 0.04);
  overflow: hidden;
  transition: box-shadow 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
}

.sg-table-node.is-selected {
  border-color: var(--sg-accent);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--sg-accent) 28%, transparent),
    0 10px 24px rgba(15, 23, 42, 0.08);
}

.sg-table-node.is-dimmed {
  opacity: 0.38;
}

.sg-stripe {
  height: 4px;
  background: var(--sg-accent);
}

.sg-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px 0;
}

.sg-kind {
  flex-shrink: 0;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 999px;
  letter-spacing: 0.02em;
}

.sg-physical {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  color: #6b7280;
  background: transparent;
}

.sg-title {
  display: block;
  padding: 6px 12px 8px;
  font-size: 13px;
  line-height: 1.3;
  color: #111827;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sg-fields {
  border-top: 1px solid #f3f4f6;
  padding: 6px 10px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sg-field {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.sg-role {
  flex-shrink: 0;
  width: 22px;
  text-align: center;
  font-size: 9px;
  font-weight: 800;
  border-radius: 4px;
  padding: 1px 0;
}

.sg-role.pk {
  background: #fef3c7;
  color: #92400e;
}

.sg-role.fk {
  background: #f3e8ff;
  color: #6b21a8;
}

.sg-field-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: #374151;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.sg-more,
.sg-empty-fields {
  font-size: 10px;
  color: #9ca3af;
  padding: 2px 0 0;
}

.sg-empty-fields {
  padding: 0 12px 10px;
}

.sg-handle {
  width: 8px !important;
  height: 8px !important;
  border: 2px solid #fff !important;
  background: var(--sg-accent) !important;
}

.sg-handle-source {
  right: -4px !important;
}

.sg-handle-target {
  left: -4px !important;
}
</style>
