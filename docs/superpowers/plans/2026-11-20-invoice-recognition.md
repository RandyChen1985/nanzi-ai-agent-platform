# 发票 / Invoice 多模态识别 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地 `recognize_invoice` 系统 Tool + `invoice-recognition` 平台 Skill：多模态抽结构化 JSON，支持 `auto` / `always` / `off` 互验，可用性候选链兜底，冲突不编造，日志挂现有 timeline/traces。

**Architecture:** 纯逻辑模块（schema / 规则 / 合并 / 候选链）与 Tool 编排分离；Tool 复用 `AgentConfigProvider.get_configured_llm` + data URL 识图（对齐 `read_image`）；`invoice_metadata` 挂工具完成事件（对齐 `file_metadata`）；Skill 种子落 `data/skills/invoice-recognition/`。

**Tech Stack:** Python 3.11、FastAPI / AgentScope 工具注册、系统配置 `ConfigService`、Vue 3 思考卡、pytest（`no_infrastructure` 单测 + 前端契约）。

**Spec:** [`docs/superpowers/specs/2026-11-20-invoice-recognition-design.md`](../specs/2026-11-20-invoice-recognition-design.md)

## Global Constraints

- Python 3.11 only；禁止 3.12+ 语法。
- 冲突字段：`fields` 必须为 `null`，意见进 `candidates`，列入 `needs_user_confirm`；禁止平均值 / 猜一侧。
- `verify_mode` 优先级：Tool 入参 > `invoice_verify_mode_default` > `auto`。
- 日志不新建表；禁止 logger / timeline 落 base64 或完整票面原文。
- 不改 `read_image` 对外语义；本 Tool 自管视觉链，与会话主模型 fallback 解耦。
- PDF 首版仅第一页；无渲染能力时返回 `pdf_render_failed`，不得假装成功。
- 功能交付须补测试并更新 `tests/CHECKLIST.md`。

## File Map

| 路径 | 职责 |
|------|------|
| `app/services/ai/invoice/__init__.py` | 包导出 |
| `app/services/ai/invoice/types.py` | 常量、字段名、结果 TypedDict / dataclass |
| `app/services/ai/invoice/schema.py` | 空壳 fields、规范化、JSON 解析 |
| `app/services/ai/invoice/rules.py` | 确定性规则校验 |
| `app/services/ai/invoice/merge.py` | 双源合并 |
| `app/services/ai/invoice/vision_chain.py` | 候选链解析 + 单次 VL 调用 |
| `app/services/ai/invoice/pdf_page.py` | PDF 首页 → 临时 PNG |
| `app/services/ai/invoice/pipeline.py` | `auto`/`always`/`off` 编排 |
| `app/services/ai/tools/invoice_recognition_tool.py` | `@tool recognize_invoice` |
| `app/services/ai/tools/registry.py` | 注册 + `TOOLS_WITH_INTERNAL_LLM` |
| `app/services/ai/runners/assistant_agent_runner.py` | `_build_invoice_tool_metadata` |
| `frontend/src/utils/processTimeline.ts` | `InvoiceToolMetadata` + 摘要文案 |
| `frontend/src/components/chat/ChatExecutionTimeline.vue` | 展示 |
| `data/skills/invoice-recognition/SKILL.md` + `references/*.md` | 平台 Skill |
| `frontend/src/views/SystemConfig.vue` | 配置项文案与键（P0 文本配置即可） |
| `tests/services/ai/invoice/test_*.py` | 纯逻辑单测 |
| `tests/services/ai/test_recognize_invoice_tool.py` | Tool + mock VL |
| `tests/frontend/test_invoice_tool_timeline_contract.py` | 前端契约 |
| `tests/CHECKLIST.md` | 交付登记 |

---

### Task 1: 类型、空壳 schema、规范化与 JSON 解析

**Files:**
- Create: `app/services/ai/invoice/__init__.py`
- Create: `app/services/ai/invoice/types.py`
- Create: `app/services/ai/invoice/schema.py`
- Test: `tests/services/ai/invoice/test_schema.py`

**Interfaces:**
- Produces:
  - `VERIFY_MODES = frozenset({"auto", "always", "off"})`
  - `CRITICAL_FIELDS = frozenset({"amount_total", "invoice_number", "invoice_code", "invoice_no", "invoice_date", "seller_tax_id", "vendor_vat", "vendor_name"})`
  - `empty_fields() -> dict[str, Any]`
  - `normalize_fields(raw: dict) -> dict[str, Any]`
  - `parse_model_json(text: str) -> dict[str, Any] | None`
  - `build_result_shell(**kwargs) -> dict[str, Any]`（含 spec 顶层键）

- [ ] **Step 1: 写失败单测**

```python
# tests/services/ai/invoice/test_schema.py
import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.invoice.schema import empty_fields, normalize_fields, parse_model_json


def test_empty_fields_has_cn_and_overseas_keys():
    f = empty_fields()
    assert f["invoice_code"] is None
    assert f["invoice_no"] is None
    assert f["amount_total"] is None
    assert f["currency"] is None


def test_normalize_amount_and_blank_string():
    out = normalize_fields({"amount_total": "113.00", "buyer_name": "  ", "invoice_date": "2026/11/01"})
    assert out["amount_total"] == 113.0
    assert out["buyer_name"] is None
    assert out["invoice_date"] == "2026-11-01"


def test_parse_model_json_fenced_and_plain():
    assert parse_model_json('{"amount_total": 1}')["amount_total"] == 1
    assert parse_model_json("```json\n{\"amount_total\": 2}\n```")["amount_total"] == 2
    assert parse_model_json("not json") is None
```

- [ ] **Step 2: 运行确认失败**

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/test_schema.py -q
```

Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `types.py` / `schema.py` / `__init__.py`**

实现要点：`normalize_fields` 只处理已知键；金额用 `Decimal` 再转 `float`；日期接受 `YYYY-MM-DD` / `YYYY/MM/DD` / `YYYY年M月D日`；`parse_model_json` 先直接 `json.loads`，再尝试抽取首个 `{...}` 块。

- [ ] **Step 4: 跑通单测**

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/test_schema.py -q
```

Expected: PASS

- [ ] **Step 5: Commit**（仅当用户要求提交时执行）

```bash
git add app/services/ai/invoice tests/services/ai/invoice/test_schema.py
git commit -m "$(cat <<'EOF'
feat(invoice): add schema normalize and JSON parse helpers

EOF
)"
```

---

### Task 2: 确定性规则校验

**Files:**
- Create: `app/services/ai/invoice/rules.py`
- Test: `tests/services/ai/invoice/test_rules.py`

**Interfaces:**
- Consumes: `normalize_fields` 后的 `fields`、`region: str`
- Produces: `validate_invoice_fields(fields: dict, region: str) -> RuleResult`  
  其中 `RuleResult = NamedTuple("RuleResult", [("ok", bool), ("failures", list[str]), ("low_confidence_fields", list[str])])`  
  `failures` 为人类可读规则名；缺关键字段也记入 `low_confidence_fields`。

- [ ] **Step 1: 写失败单测**

```python
pytestmark = pytest.mark.no_infrastructure
from app.services.ai.invoice.rules import validate_invoice_fields

def test_amount_mismatch_fails():
    r = validate_invoice_fields(
        {"amount_net": 100.0, "tax_amount": 13.0, "amount_total": 120.0, "invoice_date": "2026-11-01",
         "invoice_number": "123", "seller_tax_id": "91110000MA01234567"},
        "cn",
    )
    assert r.ok is False
    assert any("amount" in f.lower() or "价税" in f for f in r.failures)


def test_consistent_amounts_pass():
    r = validate_invoice_fields(
        {"amount_net": 100.0, "tax_amount": 13.0, "amount_total": 113.0, "invoice_date": "2026-11-01",
         "invoice_number": "123", "seller_tax_id": "91110000MA01234567"},
        "cn",
    )
    assert r.ok is True
```

- [ ] **Step 2: 跑测应红 → 实现 → 应绿**

容差常量：`AMOUNT_TOLERANCE = 0.05`。CN 缺 `invoice_number` 或 `amount_total` → 记入 `low_confidence_fields`。Overseas 缺 `invoice_no` 或 `amount_total` 同理。税号仅字符集/长度启发式，不做验真。

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/test_rules.py -q
```

---

### Task 3: 双源合并（冲突不编造）

**Files:**
- Create: `app/services/ai/invoice/merge.py`
- Test: `tests/services/ai/invoice/test_merge.py`

**Interfaces:**
- Produces: `merge_field_maps(primary: dict, secondary: dict | None, *, contested: set[str] | None = None) -> MergeOutcome`  
  `MergeOutcome` 含 `fields`, `field_status`, `candidates`, `needs_user_confirm`, `warnings`。

- [ ] **Step 1: 写失败单测（覆盖硬约束）**

```python
pytestmark = pytest.mark.no_infrastructure
from app.services.ai.invoice.merge import merge_field_maps

def test_conflict_nulls_field_and_lists_confirm():
    out = merge_field_maps(
        {"amount_total": 113.0, "invoice_number": "A"},
        {"amount_total": 112.0, "invoice_number": "A"},
        contested={"amount_total", "invoice_number"},
    )
    assert out.fields["amount_total"] is None
    assert out.candidates["amount_total"] == [113.0, 112.0]
    assert "amount_total" in out.needs_user_confirm
    assert out.fields["invoice_number"] == "A"
    assert out.field_status["invoice_number"]["source"] == "agreed"


def test_single_source_keeps_value_with_warning_on_critical():
    out = merge_field_maps({"amount_total": 10.0}, None)
    assert out.fields["amount_total"] == 10.0
    assert out.field_status["amount_total"]["source"] == "single_source"
```

- [ ] **Step 2: 实现并跑绿**

规范化后比较：`None` 与 `""` 视为空；数字用容差 `0.05` 比相等。仅 `contested` 内字段（若传入）参与 secondary 覆盖逻辑；`always` 模式传入 `contested=None` 表示全字段对齐。

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/test_merge.py -q
```

---

### Task 4: 视觉候选链 + 配置解析

**Files:**
- Create: `app/services/ai/invoice/vision_chain.py`
- Test: `tests/services/ai/invoice/test_vision_chain.py`
- Modify: `frontend/src/views/SystemConfig.vue`（增加键说明；与 `multimodal_model_name` 同组展示）
- Modify: 配置种子/默认字典（若项目有 `DEFAULT_CONFIGS` / 系统配置初始化列表，把下列键加进去；无迁移表变更）

**配置键（字符串）：**
- `invoice_vision_primary`
- `invoice_vision_secondary`
- `invoice_vision_fallbacks`（逗号分隔）
- `invoice_verify_mode_default`（`auto`）

**Interfaces:**
- Produces:
  - `async def resolve_invoice_vision_chain() -> list[str]`
  - `def resolve_verify_mode(arg: str | None, default_from_config: str | None) -> str`
  - `async def invoke_vision_json(*, model: str, image_data_url: str, prompt: str) -> str`  
    （内部：`AgentConfigProvider.get_configured_llm(streaming=False, model_override=model, temp_override=0.0)` + `HumanMessage` 图文，对齐 `read_image`）

- [ ] **Step 1: 单测候选链去重与 verify_mode 优先级（mock ConfigService / model_supports_multimodal）**

```python
@pytest.mark.asyncio
async def test_chain_dedupes_and_skips_primary_dup(monkeypatch):
    async def fake_get(key):
        return {
            "invoice_vision_primary": "vl-a",
            "invoice_vision_secondary": "vl-a",
            "invoice_vision_fallbacks": "vl-b, vl-a, vl-c",
            "multimodal_model_name": "vl-default",
        }.get(key)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)
    async def supports(name):
        return True
    monkeypatch.setattr(
        "app.services.ai.multimodal_support.model_supports_multimodal", supports
    )
    from app.services.ai.invoice.vision_chain import resolve_invoice_vision_chain
    assert await resolve_invoice_vision_chain() == ["vl-a", "vl-b", "vl-c"]


def test_verify_mode_priority():
    from app.services.ai.invoice.vision_chain import resolve_verify_mode
    assert resolve_verify_mode("always", "off") == "always"
    assert resolve_verify_mode(None, "off") == "off"
    assert resolve_verify_mode(None, None) == "auto"
    assert resolve_verify_mode("nope", "auto") == "auto"
```

- [ ] **Step 2: 实现；primary 空时回退 `multimodal_model_name`；非多模态项跳过**

- [ ] **Step 3: SystemConfig 增加四键的中文说明与输入框（文本即可，P2 再做模型下拉）**

- [ ] **Step 4: 跑测**

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/test_vision_chain.py -q
```

---

### Task 5: PDF 首页渲染

**Files:**
- Create: `app/services/ai/invoice/pdf_page.py`
- Test: `tests/services/ai/invoice/test_pdf_page.py`

**Interfaces:**
- Produces: `render_pdf_first_page_to_png(pdf_path: str, dest_png_path: str) -> None`  
  失败抛 `PdfRenderError`（pipeline 转 `error_code=pdf_render_failed`）。

实现策略（按序尝试，均无则失败）：

1. 若环境可 `import pypdfium2`：渲染第一页为 PNG 写入 `dest_png_path`。
2. 否则尝试 `pdftoppm -f 1 -l 1 -png`（poppler）子进程。
3. 否则 `PdfRenderError("当前环境无法渲染 PDF 首页，请改传图片或安装 pypdfium2/poppler")`。

**依赖：** 优先把 `pypdfium2` 写入项目实际依赖清单（`requirements*.txt` / `pyproject.toml` 中与运行时一致的那份）；若团队暂不接受新依赖，则仅 poppler 路径 + 明确错误，**不得**静默跳过 PDF。

- [ ] **Step 1: 用最小合法 PDF 字节夹具测成功路径（若 CI 无渲染器则 skip 成功用例，保留「无渲染器必抛 PdfRenderError」用例）**

```python
def test_missing_renderer_raises(monkeypatch, tmp_path):
    monkeypatch.setitem(__import__("sys").modules, "pypdfium2", None)
    # 再 mock shutil.which("pdftoppm") -> None
    from app.services.ai.invoice.pdf_page import render_pdf_first_page_to_png, PdfRenderError
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 minimal")
    with pytest.raises(PdfRenderError):
        render_pdf_first_page_to_png(str(pdf), str(tmp_path / "out.png"))
```

---

### Task 6: Pipeline 编排（auto / always / off）

**Files:**
- Create: `app/services/ai/invoice/pipeline.py`
- Create: `app/services/ai/invoice/prompts.py`（主抽 / 复核 / region 判定 prompt 文本）
- Test: `tests/services/ai/invoice/test_pipeline.py`

**Interfaces:**
- Produces: `async def run_invoice_recognition(*, image_path: str, region: str, verify_mode: str, vision_invoke, chain: list[str]) -> dict`  
  `vision_invoke(model, data_url, prompt) -> str` 可注入，便于单测。

行为（对照 spec）：

1. 读图 → data URL（复用 read_image 同款 base64 逻辑，可抽小函数 `image_path_to_data_url`）。
2. 沿 `chain` 主抽：解析失败 / 空 → 换下一台；全失败 → `ok=false, error_code=all_models_failed`。
3. `normalize` + `validate`。
4. `auto`：规则失败或关键字段低置信 → 用下一台只复核争议字段；`region=auto` 且 region 不确定 → 第二台只判 region，仍不确定则 `needs_user_confirm` 含 `"region"`。
5. `always`：下一台全量再抽；仅一台可用 → `single_source` + warning「仅单模型，无法互验」。
6. `off`：不调第二台；失败/低置信直接 `needs_user_confirm`。
7. `merge` → `build_result_shell`；填 `models_used` / `verify_mode_applied` / `timing_ms`。

- [ ] **Step 1: 单测（全部 mock vision_invoke）**

```python
@pytest.mark.asyncio
async def test_auto_triggers_secondary_on_amount_mismatch():
    calls = []
    async def vision(model, data_url, prompt):
        calls.append(model)
        if model == "m1":
            return json.dumps({"region": "cn", "amount_net": 100, "tax_amount": 13, "amount_total": 120,
                               "invoice_number": "1", "invoice_date": "2026-11-01", "seller_tax_id": "91110000MA01234567"})
        return json.dumps({"amount_total": 113})

    out = await run_invoice_recognition(
        image_path="/tmp/x.png", region="cn", verify_mode="auto",
        vision_invoke=vision, chain=["m1", "m2"],
    )
    # pipeline 测试里把读文件 mock 掉，或接受 image_path_to_data_url 的 monkeypatch
    assert "m2" in calls
    assert out["verify_mode_applied"] == "auto"


@pytest.mark.asyncio
async def test_always_conflict_nulls_amount():
    async def vision(model, data_url, prompt):
        if model == "m1":
            return json.dumps({"region": "cn", "amount_total": 100, "invoice_number": "1", "invoice_date": "2026-11-01"})
        return json.dumps({"region": "cn", "amount_total": 200, "invoice_number": "1", "invoice_date": "2026-11-01"})

    out = await run_invoice_recognition(..., verify_mode="always", chain=["m1", "m2"])
    assert out["fields"]["amount_total"] is None
    assert "amount_total" in out["needs_user_confirm"]
    assert out["candidates"]["amount_total"] == [100.0, 200.0]
```

- [ ] **Step 2: 实现 prompts（强制「只输出 JSON」）与 pipeline → 跑绿**

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/test_pipeline.py -q
```

---

### Task 7: `recognize_invoice` Tool 注册

**Files:**
- Create: `app/services/ai/tools/invoice_recognition_tool.py`
- Modify: `app/services/ai/tools/registry.py`（import、工具 map、`TOOLS_WITH_INTERNAL_LLM` 加入 `recognize_invoice`）
- Modify: `app/services/ai/tool_policy.py`（若有默认放行 / 描述表，按 `read_image` 同级只读工具处理）
- Test: `tests/services/ai/test_recognize_invoice_tool.py`
- Test: 扩展现有 registry 契约（若有 `test_registry` / 工具名列表断言）

**Interfaces:**
- Produces: `@tool async def recognize_invoice(path: str, region: str = "auto", verify_mode: str = "") -> str`  
  返回 **JSON 字符串**（`json.dumps(result, ensure_ascii=False)`）。

工具内流程：

1. `validate_safe_path(path)`；不存在 → `path_invalid`。
2. 扩展名检查；PDF → 临时 PNG（工作区 tmp）→ 识完删除。
3. `resolve_verify_mode` / `resolve_invoice_vision_chain`；空链 → `no_vision_model`。
4. `run_invoice_recognition(...)`。
5. 异常记 `logger.warning`（无票面内容）后返回 `ok=false`。

- [ ] **Step 1: 写 Tool 级测试（mock pipeline 或 vision）**

```python
@pytest.mark.asyncio
async def test_recognize_invoice_returns_json_string(monkeypatch, tmp_path):
    img = tmp_path / "i.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)  # 或用最小 PNG fixture
    async def fake_run(**kwargs):
        return {"ok": True, "fields": {"amount_total": 1.0}, "needs_user_confirm": [], "models_used": ["m"]}
    monkeypatch.setattr("app.services.ai.invoice.pipeline.run_invoice_recognition", fake_run)
    # 再 mock validate_safe_path / chain
    from app.services.ai.tools.invoice_recognition_tool import recognize_invoice
    raw = await recognize_invoice.ainvoke({"path": str(img), "region": "cn", "verify_mode": "off"})
    data = json.loads(raw)
    assert data["ok"] is True
```

（若 `@tool` 包装导致调用方式不同，按仓库内其它 tool 测试写法，如 `tests` 里对 `read_image` 的调用方式。）

- [ ] **Step 2: 注册并确认 `TOOLS_WITH_INTERNAL_LLM == frozenset({"read_image", "recognize_invoice"})`**

- [ ] **Step 3: 跑测**

```bash
.venv/bin/python -m pytest tests/services/ai/test_recognize_invoice_tool.py tests/services/ai/invoice/ -q
```

---

### Task 8: `invoice_metadata` 挂时间线

**Files:**
- Modify: `app/services/ai/runners/assistant_agent_runner.py`（在构造 `log_event` 处，对 `recognize_invoice` 解析工具输出 JSON，附加 `invoice_metadata`）
- Modify: `app/services/ai/runners/chatbi/react_stream.py`（若同样写 file_metadata，对称挂载）
- Modify: `frontend/src/utils/processTimeline.ts`
- Modify: `frontend/src/components/chat/ChatExecutionTimeline.vue`（或现有 `fileMetadataSummary` 旁增加 `invoiceMetadataSummary`）
- Modify: `frontend/src/utils/agentscopeSseHandlers.ts` / EmbedChat / AgentDebug 转发字段（对齐 `file_metadata`）
- Test: `tests/ai/runtime/test_tool_result_observability.py`（或新建用例）
- Test: `tests/frontend/test_invoice_tool_timeline_contract.py`

**`invoice_metadata` 形状：**

```json
{
  "verify_mode_applied": "auto",
  "models_used": ["vl-a", "vl-b"],
  "conflict_fields": ["amount_total"],
  "ok": true,
  "error_code": null,
  "timing_ms": 1820,
  "secondary_triggered": true
}
```

从工具返回 JSON 解析；解析失败则不挂字段（不影响工具结果）。

- [ ] **Step 1: 后端观测单测断言 log 含 `invoice_metadata`**
- [ ] **Step 2: 前端契约断言 SSE 转发 + 卡片摘要含「发票识别」与 verify_mode / 冲突字段数**
- [ ] **Step 3: 实现并跑**

```bash
.venv/bin/python -m pytest tests/ai/runtime/test_tool_result_observability.py -k invoice -q
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_invoice_tool_timeline_contract.py -q
```

---

### Task 9: 平台 Skill 种子

**Files:**
- Create: `data/skills/invoice-recognition/SKILL.md`
- Create: `data/skills/invoice-recognition/references/cn-fields.md`
- Create: `data/skills/invoice-recognition/references/overseas-fields.md`
- Test: `tests/services/ai/test_invoice_skill_seed_contract.py`（读文件断言 frontmatter / 必提 `recognize_invoice` / 禁止只靠 `read_image` 编字段）

**SKILL.md frontmatter：**

```yaml
---
name: invoice-recognition
description: 国内增值税发票与海外 Invoice 结构化识别。用户提到发票、invoice、报销识票、票据字段、价税合计时应使用；必须调用 recognize_invoice，再根据 needs_user_confirm 追问。
enabled: true
group: 财务
---
```

正文：强制调 Tool、解读 warnings、`verify_mode` 用户意图映射（严 → `always`，快 → `off`）、确认前不宣称可入账。

- [ ] **Step 1: 写契约测试 → 写 Skill 文件 → 跑绿**

```bash
.venv/bin/python -m pytest tests/services/ai/test_invoice_skill_seed_contract.py -q
```

若运行时 `SKILLS_DIR` 不是仓库 `data/skills`，确认 `dev.sh` / 配置映射仍能扫到该目录（与现有平台技能一致）；必要时在 FAQ 一句说明管理员需启用该技能。

---

### Task 10: Observability span 属性（轻量）+ CHECKLIST

**Files:**
- Modify: `app/services/ai/observability/span_attributes.py` 或 Tool 完成处已有 span 打点（若无现成 hook，则仅保证 `ai_agent_execution_traces.meta_info` / tool_output 含脱敏 JSON，**不**强行新开 exporter）
- Modify: `tests/CHECKLIST.md`（表头下新增一行）

CHECKLIST 行须含：改动文件、需求摘要、验证命令与 passed 数、状态、日期 `2026-11-20`。

- [ ] **Step 1: 定向回归**

```bash
.venv/bin/python -m pytest tests/services/ai/invoice/ tests/services/ai/test_recognize_invoice_tool.py tests/services/ai/test_invoice_skill_seed_contract.py -q
.venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_invoice_tool_timeline_contract.py -q
cd frontend && npx vue-tsc --noEmit
```

- [ ] **Step 2: 更新 CHECKLIST**
- [ ] **Step 3: 需要时 `./dev.sh` 后实机：上传一张发票图，确认 Tool JSON + 思考卡 metadata + Skill 追问**

---

## Spec Coverage（自检）

| Spec 项 | Task |
|---------|------|
| Tool JSON 固定外壳 | 1, 6, 7 |
| `auto` / `always` / `off` | 6, 7 |
| 可用性候选链 | 4, 6 |
| 冲突不编造 | 3, 6 |
| 配置键与优先级 | 4 |
| PDF 首页 | 5, 7 |
| Skill 平台种子 | 9 |
| timeline / traces / 无新表 | 8, 10 |
| 不改 read_image 语义 | 7（独立工具） |
| 非目标：验真 / ERP | 不实现 |

## Placeholder / 一致性自检

- 无 TBD；PDF 渲染失败路径写死错误码。
- `recognize_invoice` / `invoice_metadata` / 配置键名全文一致。
- `CRITICAL_FIELDS` 与 merge / auto 触发共用 `types.py` 常量。
