# Metadata Schema Graph Vue Flow Implementation Plan

> **For agentic workers:** Implement task-by-task. Steps use checkbox syntax.

**Goal:** Replace ECharts `SchemaGraph` with a Vue Flow canvas aligned to UnifiedModel relationship display.

**Architecture:** Keep RelationshipList untouched. Rebuild visualization tab only: model helper + custom node/edge + SchemaGraph shell + parent tab jump.

**Tech Stack:** Vue 3, `@vue-flow/core` / background / controls / minimap, `@dagrejs/dagre`, existing `metadataApi`.

## Global Constraints

- Scope: visualization tab only; no RelationshipList UX rewrite.
- No backend API changes.
- No in-graph create/delete edges.
- Do not run `./dev.sh`.
- Do not commit unless user asks.

---

### Task 1: Dependencies + model helper

**Files:**
- Modify: `frontend/package.json` (via npm install)
- Create: `frontend/src/components/metadata/schemaGraphModel.ts`

- [x] Install `@vue-flow/core` `@vue-flow/background` `@vue-flow/controls` `@vue-flow/minimap` `@dagrejs/dagre`
- [x] Implement colorForTable, fieldSummaries, buildFlowElements, layoutWithDagre

### Task 2: Custom node + edge

**Files:**
- Create: `frontend/src/components/metadata/SchemaGraphTableNode.vue`
- Create: `frontend/src/components/metadata/SchemaGraphRelationEdge.vue`

- [x] Medium card with stripe, term, physical name, PK/FK rows
- [x] Gradient bezier edge + join label + selection emphasis

### Task 3: Rewrite SchemaGraph + wire parent

**Files:**
- Modify: `frontend/src/components/metadata/SchemaGraph.vue`
- Modify: `frontend/src/views/MetadataTables.vue`

- [x] Vue Flow canvas, toolbar, side panel, search, fit/reset
- [x] Emit `go-relationships`; parent sets `activeTab = 'relationships'`

### Task 4: Verify

- [x] `vue-tsc -b` — no errors in SchemaGraph* files (pre-existing errors elsewhere)
- [ ] Manual: open visualization tab with tables + relationships
