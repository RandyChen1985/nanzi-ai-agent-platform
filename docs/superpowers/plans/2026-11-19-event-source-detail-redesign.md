# Event Source Detail Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reorganize event source detail into 接入/映射/路由 tabs with a visual mapping table and AI assist that remembers source config.

**Architecture:** Keep portal APIs; enhance `suggest_mapping` with source context + draft overlay merge. Frontend tabs mirror SystemConfig pills; mapping UI edits `mapping_draft` via a fixed-field table with JSON advanced fold.

**Tech Stack:** Vue 3 + Tailwind (portal), FastAPI + existing `mapping_assist.py`.

## Global Constraints

- Visual language must match SystemConfig pills + EventSources cards; no new theme.
- Platform mapping keys fixed: external_id, type_template, subject, summary, detail, link, ping_when.
- Assist never auto-publishes; webhook/outcome paths unchanged.
- Chinese UI copy.

## File map

| File | Role |
| --- | --- |
| `app/services/events/mapping_assist.py` | Context + merge into suggest |
| `app/api/portal/endpoints/event_ingress.py` | Pass source meta into suggest |
| `tests/services/events/test_mapping_assist.py` | Merge/context tests |
| `frontend/src/utils/eventMappingTable.ts` | Flatten paths + draft ↔ rows |
| `frontend/src/views/EventSourceDetail.vue` | Tabs + table UI |
| `tests/frontend/test_event_mapping_table_contract.py` | Pure util contract |

---

### Task 1: AI assist remembers source + draft

**Files:** `mapping_assist.py`, portal `event_ingress.py`, `test_mapping_assist.py`

- [ ] Extend `suggest_mapping` / `_build_user_prompt` with optional `source_name`, `source_description`, `verify_header`, `verify_prefix`, `current_mapping`.
- [ ] System prompt: revise existing draft; do not drop valid fields without reason.
- [ ] After parse, overlay AI mapping onto validated `current_mapping` (AI keys win when present; omit → keep current).
- [ ] Portal assist passes row name/description/verify + draft/spec.
- [ ] Tests for overlay merge and prompt includes current mapping.
- [ ] Commit.

### Task 2: Mapping table util

**Files:** `frontend/src/utils/eventMappingTable.ts`, `tests/frontend/test_event_mapping_table_contract.py`

- [ ] Export platform field defs (CN labels, required).
- [ ] `flattenSamplePaths(obj)` → `$.a.b` list.
- [ ] `draftToRows` / `rowsToDraft` including ping_when.
- [ ] Contract test.
- [ ] Commit.

### Task 3: Redesign EventSourceDetail UI

**Files:** `EventSourceDetail.vue`

- [ ] Header + SystemConfig-style tabs (`access` / `mapping` / `routes`), sync `?tab=`.
- [ ] Access panel: URL, folded outcome help, basics, secret.
- [ ] Mapping panel: field legend, sample paste, table, AI/试投/保存/发布, dry-run card, folded JSON.
- [ ] Routes panel: existing table/form moved.
- [ ] Wire assist + save from table model.
- [ ] Commit.

### Task 4: Verify

- [ ] Run mapping_assist + frontend contract tests.
- [ ] Smoke: page loads with tabs (manual or existing frontend check).
