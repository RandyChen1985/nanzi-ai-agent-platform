# 输入框「优化表达」星星 Implementation Plan

**Goal:** 桌面端 Embed Chat 输入框右上角浮标加一颗 AI 星星，点击调用模型把输入整理清楚，确认后替换输入框、可撤销；移动端不做。

**Architecture:** 前端新增纯逻辑 `utils/inputPolish.ts` 与展示组件 `InputPolishPanel.vue`，ChatInput 负责状态、请求序号 / AbortController、替换与撤销；后端新增只调用一次模型的 `input_polish_service` 与 `POST /api/v1/chat/input-polish`，不建会话、不写历史。

**Tech Stack:** Vue 3 + TypeScript + Tailwind CSS 3；FastAPI + Pydantic 2；pytest + Node 行为探针 + vue-tsc。

**范围确认（用户）:** 原型确认「先看，再换」；落地时确认「移动端下空间太小了，可以不搞」→ 星星在 `isMobileViewport`（< 640px）时不渲染，原有 `textareaPaddingRightClass` 枚举保持不变，另包一层 `sm:pr-[30px]`。

---

## Task 1: 后端服务

**Files:** Create `app/services/ai/input_polish_service.py`；Test `tests/services/ai/test_input_polish_service.py`

1. `build_input_polish_prompt(text, variant)`：原文显式标注为不可信素材，含「待补充」规则与 JSON 字段说明；`variant > 0` 追加换一版的措辞提示。
2. `normalize_input_polish_result(raw)`：剥 ```json 围栏 → json.loads → `suggestion` 必填；`changes` ≤3、`questions` ≤2，去空去重、限长。
3. `polish_input_text(text, *, variant=0, model_override=None)`：校验 1–2000 字 → `AgentConfigProvider.get_configured_llm(streaming=False, model_override=...)` → `generate_text(system_user_prompt_messages(...))` → `asyncio.wait_for(..., 25s)` → 归一化并回填 variant。
4. 先写测试并确认失败（模块不存在），再实现到全绿。

## Task 2: 后端接口

**Files:** Modify `app/api/v1/endpoints/chat.py`；Test `tests/api/v1/test_chat_input_polish.py`

1. `InputPolishRequest{text, model?, variant 0..20}` / `InputPolishResponse{suggestion, changes, questions, variant}`。
2. `POST /api/v1/chat/input-polish`：`_require_chat_user_id` → 复校验 text 400 → `hit_rate_limit("chat:input-polish:<uid>", 30)` 429 → `_enforce_chat_model_whitelist` ({"model": ...}) → `polish_input_text`；Timeout → 504，ValueError → 502，其他 → 503（不透传内部错误）、返回 `StandardResponse(data=...)`。
3. 测试直调 endpoint 函数：成功入参透传、空/超长 400、限流 429、白名单入参、超时 504、坏 JSON 502、异常细节不外泄 503、缺身份 401。

## Task 3: 前端纯逻辑

**Files:** Create `frontend/src/utils/inputPolish.ts`；Test `tests/frontend/input_polish.mjs`

1. `INPUT_POLISH_UNDO_MS=8000`、`INPUT_POLISH_MAX_CHARS=2000`。
2. `shouldShowInputPolishTrigger(mobile, locked)`、`canPolishInput(text, mobile, locked)`、`isInputPolishTooLong(text)`。
3. `shouldRestoreInputPolish(before, after, current)`：仅当前值仍等于刚替换的 after 才允许撤销。
4. `parseInputPolishResponse(raw)`（兼容 StandardResponse 包裹/裸 payload）、`inputPolishErrorMessage(error)`（detail 优先 → 超时/429/网络/兜底）。
5. 先跑 Node 行为测试确认 `inputPolish.ts` 不存在而失败，再落实现。

## Task 4: 展示组件与 ChatInput 集成

**Files:** Create `frontend/src/components/embed/InputPolishPanel.vue`；Modify `frontend/src/components/embed/ChatInput.vue`、`frontend/src/views/EmbedChat.vue`、`frontend/src/views/AgentDebug.vue`；Test `tests/frontend/test_chat_input_polish_contract.py`

1. Panel（`data-testid="composer-input-polish-panel"`，`role="dialog"`）：loading / error(重试) / success(原稿、可编辑建议 textarea、changes、questions、换一版、取消、替换输入框、8 秒内可撤销文案)。
2. ChatInput 状态非持久：`inputPolishPhase/Original/Draft/Changes/Questions/Variant/Error`；`requestInputPolish` 带 `AbortController` + `seq`，await 后再次验 seq；`toggleInputPolish`；`anotherInputPolish`；`applyInputPolish` 只 `emit("update:modelValue", next)`。
3. 撤销：`inputPolishUndo{ before, after }`，`showInputPolishUndo`，`setTimeout(hideInputPolishUndo, INPUT_POLISH_UNDO_MS)`；`undoInputPolish` 先 `shouldRestoreInputPolish` 判定；`data-testid="composer-input-polish-undo"`。
4. 关闭：Esc 优先关优化浮层、点外（排除 panel/星星）、再点星星；`Ctrl/Cmd+Shift+E`；`watch(modelValue)` 变更作废、`watch(isInteractionLocked)` 作废、清空作废、`discardInputPolish` 暴露给 EmbedChat/AgentDebug 切会话调用。
5. 星星在 `composer-pills` 尾部，`v-if="showInputPolishTrigger"`（桌面端且非锁定），空输入 `:disabled`；入口图标为 `SparklesIcon`。
6. textarea 外包 `<div class="relative sm:pr-[30px]">`，不动 `textareaPaddingRightClass`。
7. 契约测试对结构 / 端点 / 竞态 / 不发送 / 撤销守卫 / 移动端不做逐条断言。

## 验证命令

- `.venv/bin/pytest tests/api/v1/test_chat_input_polish.py tests/services/ai/test_input_polish_service.py -q`
- `node tests/frontend/input_polish.mjs`
- `.venv/bin/pytest tests/frontend/test_chat_input_polish_contract.py -q`
- `.venv/bin/pytest tests/frontend -k "chat_input or embed_chat or embedchat or composer or chat_context_usage" -q`
- `node tests/frontend/compile_vue_templates.cjs`
- `cd frontend && node --max-old-space-size=8192 ./node_modules/vue-tsc/bin/vue-tsc.js -b`
- 不跑全量；不执行 `./dev.sh`。


## 后续调整（同日，用户再次确认）

看到桌面端加了星星后右上角更挤，用户圈出「40k / 512k」文字胶囊，确认桌面端也换成移动端那枚环形指示器：

- `ChatInput.vue`：删除 `context-usage-pill`，`context-usage-ring` 去掉 `sm:hidden`，补 `sm:h-[22px] sm:w-[22px]`；按钮 `sm:w-auto` → `sm:w-[22px]`。
- `textareaPaddingRightClass` 桌面留白按圆环收窄：仅上下文 `sm:pr-28 → sm:pr-10`（带 × `sm:pr-36 → sm:pr-16`）、反幻觉+圆环 `sm:pr-48 → sm:pr-40`（带 × `sm:pr-60 → sm:pr-48`）、仅反幻觉 `pr-28 → pr-32`（带 × `pr-36 → pr-44 sm:pr-40`）；星星外层 `sm:pr-[30px]` 不变。
- 审查中用真实 Tailwind 样式在 Chrome 量了各浮标宽度（反幻觉 123.5、圆环/清空/星星各 22、gap 6）：留白补足到 `浮标总宽 - 34`（星星 wrapper 已占 30 + 输入框内边距 12 − 容器右偏移 8），修正了之前按估算收窄导致 1.5–13.5px 压字的几个分档。
- 更新 `test_chat_context_usage_mobile_ring_contract.py`、`test_chat_context_usage_contract.py`、`test_chat_input_clear_contract.py`、`test_chat_input_polish_contract.py` 四条契约：桌面保留文字胶囊的旧口径作废。
- 验证：4 个直接相关契约 22 passed；直接引用 ChatInput 的 49 个前端测试文件 426 passed；`vue-tsc -b` exit 0；`compile_vue_templates.cjs` 406 SFC / 0 problems。
