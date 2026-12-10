"""MCP「其他 Header」行状态机的**行为**测试。

背景：这些判定决定了"保存时会不会删掉用户配置"，但以前内联在 5000 行的
`McpServerRegistry.vue` 里，只能写源码文本断言——把 `v-else-if` 改回 `v-else`、
把解绑后的 `changed` 去掉、把插入语义从"替换"改回"追加"，测试全是绿的。

现在状态机在 `frontend/src/utils/mcpHeaderRows.ts`（纯函数），用 node 直跑真实模块，
断言的是返回值而不是源码字符串。最后一条把两个模块串起来，覆盖
「解绑凭据 → 保存」这条曾经会静默删除 Header 的完整链路。
"""

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]

HARNESS = """
(async () => {
  const fs = require('fs');
  const path = require('path');
  const ts = require('./frontend/node_modules/typescript');
  const load = (rel) => {
    const source = fs.readFileSync(path.resolve(rel), 'utf8');
    const code = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
    }).outputText;
    const moduleRef = { exports: {} };
    new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, require);
    return moduleRef.exports;
  };
  const rows = load('frontend/src/utils/mcpHeaderRows.ts');
  const auth = load('frontend/src/utils/mcpAuthHeaders.ts');
  const result = await (async () => { __EXPRESSION__ })();
  process.stdout.write(JSON.stringify(result));
})().catch(error => { console.error(error); process.exit(1); });
"""


def _run(expression: str):
    script = HARNESS.replace("__EXPRESSION__", expression)
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


# ── 来源判定 ─────────────────────────────────────────────────────────────


def test_source_prefers_credential_then_expression():
    result = _run(
        """
        const row = (patch) => Object.assign({ key: 'X', value: '' }, patch);
        return [
          rows.headerSourceOf(row({ value: '{user.dept_code}' }), true),
          rows.headerSourceOf(row({ value: '{user.dept_code}' }), false),
          rows.headerSourceOf(row({ value: 'nanzi:{user.id}' }), false),
          rows.headerSourceOf(row({ value: 'prod' }), false),
          rows.headerSourceOf(row({ value: '', maskedValue: '{user.email}' }), false),
        ];
        """
    )
    # 绑了凭据就以凭据为准（配置里残留的表达式不会生效）
    assert result == ["cred", "context", "context", "manual", "context"]


# ── 解锁编辑 ─────────────────────────────────────────────────────────────


def test_unlock_prefills_pure_expression_only():
    result = _run(
        """
        const row = (patch) => Object.assign(
          { key: 'X', value: '', existing: true, editing: false }, patch);
        return [
          rows.planHeaderUnlock(row({ maskedValue: '{user.user_name}' }), false),
          rows.planHeaderUnlock(row({ maskedValue: '********{user.id}' }), false),
          rows.planHeaderUnlock(row({ maskedValue: '********' }), false),
          rows.planHeaderUnlock(row({ maskedValue: '{user.id}' }), true),
          rows.planHeaderUnlock(row({ maskedValue: '{user.id}', editing: true }), false),
          rows.planHeaderUnlock(row({ maskedValue: '{user.id}', value: 'keep' }), false),
        ];
        """
    )
    assert result[0] == {"prefill": "{user.user_name}"}   # 纯表达式：预填
    assert result[1] == {"prefill": None}                 # 含掩码段：留空重填
    assert result[2] == {"prefill": None}
    assert result[3] is None                              # 凭据态不解锁
    assert result[4] is None                              # 已解锁不重复动作
    assert result[5] == {"prefill": None}                 # 已有值不覆盖


# ── 插入属性 ─────────────────────────────────────────────────────────────


def test_insert_replaces_when_value_is_only_placeholders():
    result = _run(
        """
        return [
          rows.planContextInsertion('{user.user_name}', '{user.email}', null),
          rows.planContextInsertion('{user.a}{user.b}', '{user.email}', null),
          rows.planContextInsertion('  {user.a}  ', '{user.email}', null),
        ];
        """
    )
    for item in result:
        assert item["value"] == "{user.email}"
        assert item["replaced"] is True
        assert item["caret"] == len("{user.email}")


def test_insert_keeps_fixed_text_and_inserts_at_caret():
    result = _run(
        """
        return [
          rows.planContextInsertion('nanzi:', '{user.id}', { start: 6, end: 6 }),
          rows.planContextInsertion('nanzi:', '{user.id}', null),
          rows.planContextInsertion('a-b', '{user.id}', { start: 1, end: 3 }),
        ];
        """
    )
    # 有固定文本 → 插到光标处，保留拼接能力
    assert result[0] == {"value": "nanzi:{user.id}", "caret": 15, "replaced": False}
    # 拿不到光标 → 追加
    assert result[1] == {"value": "nanzi:{user.id}", "caret": 15, "replaced": False}
    # 选中一段 → 替换选区
    assert result[2] == {"value": "a{user.id}", "caret": 10, "replaced": False}


# ── 解绑 / 绑定时暂存 ────────────────────────────────────────────────────


def test_unbind_with_stash_restores_and_marks_changed():
    result = _run(
        """
        return rows.planHeaderUnbind(
          { key: 'X', value: '', stashValue: '{user.user_name}', changed: true });
        """
    )
    assert result == {
        "value": "{user.user_name}",
        "stashValue": "",
        "editing": True,
        "changed": True,
        "restored": True,
    }


def test_unbind_without_stash_leaves_the_row_untouched():
    """存量绑定（本次会话没切过来源）解绑后**不能**标 changed。

    标了会让保存走「编辑态 + 空值 → patch 写 null」，把库里还在的 Header 删掉，
    而用户以为自己只是解绑了凭据。
    """
    result = _run(
        """
        return rows.planHeaderUnbind(
          { key: 'X', value: '', maskedValue: '********', existing: true, changed: false });
        """
    )
    assert result["restored"] is False
    assert result["changed"] is False
    assert result["editing"] is False


def test_binding_stash_moves_value_aside():
    result = _run(
        """
        return [
          rows.planHeaderBindingStash({ key: 'X', value: '{user.email}' }),
          rows.planHeaderBindingStash({ key: 'X', value: '' }),
        ];
        """
    )
    assert result[0] == {
        "value": "",
        "stashValue": "{user.email}",
        "changed": True,
        "editing": False,
    }
    assert result[1] == {"value": "", "stashValue": "", "changed": False, "editing": False}


# ── 端到端：解绑 → 保存 ─────────────────────────────────────────────────


def test_unbind_then_save_never_produces_a_delete_patch():
    """完整链路：存量绑定解绑后点保存，不能变成「删除这个 Header」。

    这是审查里抓到的数据丢失场景，串起两个模块一起钉住。
    """
    result = _run(
        """
        const pair = { key: 'X-Api-Key', value: '', maskedValue: '********',
                       existing: true, changed: false, stashValue: '' };
        const plan = rows.planHeaderUnbind(pair);
        const saved = auth.planMcpAuthHeaders(
          [{ key: pair.key, value: plan.value, existing: true,
             changed: plan.changed, cleared: false }],
          () => false,
        );
        return { plan, saved };
        """
    )
    assert result["plan"]["changed"] is False
    assert result["saved"]["patch"] == {}


def test_unbind_with_stash_then_save_writes_the_restored_value():
    """切过来源的行解绑后，保存要把还原的值写回去（不是删除）。"""
    result = _run(
        """
        const pair = { key: 'X-Tenant', value: '', existing: true,
                       changed: true, stashValue: '{user.dept_code}' };
        const plan = rows.planHeaderUnbind(pair);
        const saved = auth.planMcpAuthHeaders(
          [{ key: pair.key, value: plan.value, existing: true,
             changed: plan.changed, cleared: false }],
          () => false,
        );
        return { plan, saved };
        """
    )
    assert result["saved"]["patch"] == {"X-Tenant": "{user.dept_code}"}


# ── 回显拆分 ─────────────────────────────────────────────────────────────


def test_display_parts_split_mask_and_expression():
    result = _run(
        """
        return [
          rows.headerDisplayParts('********{user.id}'),
          rows.headerDisplayParts('{user.dept_code}'),
          rows.headerDisplayParts('********'),
        ];
        """
    )
    assert result[0] == [
        {"kind": "text", "text": "********"},
        {"kind": "expr", "text": "{user.id}"},
    ]
    assert result[1] == [{"kind": "expr", "text": "{user.dept_code}"}]
    assert result[2] == [{"kind": "text", "text": "********"}]


# ── 字面量不能被当成占位符 ───────────────────────────────────────────────


def test_gateway_literals_are_not_context_expressions():
    result = _run(
        """
        return [
          rows.headerHasContextExpr('{username}'),
          rows.headerHasContextExpr('{user_name}'),
          rows.isPureHeaderContextValue('{users.name}'),
          rows.headerHasContextExpr('{user.name}'),
          rows.isPureHeaderContextValue('{user.name}'),
        ];
        """
    )
    assert result == [False, False, False, True, True]
