"""技能发布历史：前端纯函数的行为契约。

抽屉里的时间线要按自然日分组、动作要有统一文案、顶部汇总要跟谱系事实一致。
这些如果只在组件里内联，边界（同日多事件、跨年日期、从未提交、未知动作）只能靠手点，
所以抽成 `frontend/src/utils/skillPublicationHistory.ts` 用 node 直接跑。
"""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = "frontend/src/utils/skillPublicationHistory.ts"

pytestmark = pytest.mark.no_infrastructure


def _run_typescript(expression: str):
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync({json.dumps(MODULE)}, 'utf8');
const code = ts.transpileModule(source, {{
  compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
}}).outputText;
const moduleRef = {{ exports: {{}} }};
new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, require);
const api = moduleRef.exports;
const result = await (async () => {{ {expression} }})();
process.stdout.write(JSON.stringify(result));
}})().catch(error => {{ console.error(error); process.exit(1); }});
"""
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def test_action_labels_cover_every_state_with_a_safe_fallback():
    """五种动作都要有中文文案；后端将来新增状态时不能渲染成空白。"""
    result = _run_typescript(
        """
return {
  submitted: api.historyActionLabel('SUBMITTED'),
  approved: api.historyActionLabel('APPROVED'),
  rejected: api.historyActionLabel('REJECTED'),
  withdrawn: api.historyActionLabel('WITHDRAWN'),
  revoked: api.historyActionLabel('REVOKED'),
  unknown: api.historyActionLabel('SOMETHING_ELSE'),
};
"""
    )

    assert result["submitted"] == "提交审核"
    assert result["approved"] == "审核通过并发布"
    assert result["rejected"] == "审核驳回"
    assert result["withdrawn"] == "撤销提交"
    assert result["revoked"] == "下架已发布版本"
    assert result["unknown"]


def test_filter_buckets_map_actions_to_the_five_chips():
    result = _run_typescript(
        """
return {
  submitted: api.historyFilterOf('SUBMITTED'),
  approved: api.historyFilterOf('APPROVED'),
  rejected: api.historyFilterOf('REJECTED'),
  withdrawn: api.historyFilterOf('WITHDRAWN'),
  revoked: api.historyFilterOf('REVOKED'),
};
"""
    )

    assert result == {
        "submitted": "submit",
        "approved": "approve",
        "rejected": "reject",
        "withdrawn": "withdraw",
        "revoked": "revoke",
    }


def test_groups_are_desc_by_day_and_keep_intra_day_order():
    """同一天的多条事件保持倒序（下架在下、通过在上会让人读反因果）。"""
    result = _run_typescript(
        """
const now = new Date('2026-11-28T18:00:00');
const groups = api.groupHistoryByDay([
  { action: 'SUBMITTED', at: '2026-11-20T10:05:00', version_number: 4 },
  { action: 'REVOKED', at: '2026-11-28T16:42:00', version_number: 3 },
  { action: 'APPROVED', at: '2026-11-28T09:30:00', version_number: 3 },
], now);
return groups.map(g => ({ label: g.label, actions: g.items.map(i => i.action) }));
"""
    )

    assert [group["label"] for group in result] == ["今天", "11月20日"]
    assert result[0]["actions"] == ["REVOKED", "APPROVED"]


def test_day_label_keeps_year_when_crossing_years():
    result = _run_typescript(
        """
const now = new Date('2027-01-05T10:00:00');
const groups = api.groupHistoryByDay([
  { action: 'SUBMITTED', at: '2026-12-30T10:05:00', version_number: 1 },
  { action: 'REVOKED', at: '2027-01-04T16:42:00', version_number: 2 },
], now);
return groups.map(g => g.label);
"""
    )

    assert result == ["昨天", "2026年12月30日"]


def test_events_without_time_fall_into_an_unknown_group():
    """历史数据可能缺时间戳（人工改库 / 老数据），不能因此丢事件或抛错。"""
    result = _run_typescript(
        """
const now = new Date('2026-11-28T18:00:00');
const groups = api.groupHistoryByDay([
  { action: 'SUBMITTED', at: null, version_number: 2 },
  { action: 'APPROVED', at: '2026-11-28T09:30:00', version_number: 1 },
], now);
return groups.map(g => ({ label: g.label, actions: g.items.map(i => i.action) }));
"""
    )

    assert result[0]["label"] == "今天"
    assert result[-1]["label"] == "时间未知"
    assert result[-1]["actions"] == ["SUBMITTED"]


def test_summary_reports_online_pending_and_last_conclusion():
    result = _run_typescript(
        """
return api.summarizeHistory({
  current_version: 2,
  pending_version: 3,
  events: [
    { action: 'SUBMITTED', at: '2026-11-20T10:05:00', version_number: 3 },
    { action: 'APPROVED', at: '2026-11-12T09:30:00', version_number: 2 },
    { action: 'SUBMITTED', at: '2026-11-10T18:12:00', version_number: 2 },
  ],
});
"""
    )

    assert result["online"] == "v2"
    assert result["pending"] == "v3"
    assert result["submits"] == 2
    assert result["last"] == "提交审核"


def test_summary_handles_empty_lineage():
    result = _run_typescript(
        """
return api.summarizeHistory({ current_version: null, pending_version: null, events: [] });
"""
    )

    assert result == {"online": "无", "pending": "无", "submits": 0, "last": "—"}


def test_file_size_and_sha_are_human_readable():
    result = _run_typescript(
        """
return {
  small: api.formatFileSize(0),
  bytes: api.formatFileSize(900),
  kb: api.formatFileSize(12700),
  mb: api.formatFileSize(3_355_443),
  sha: api.shortSha('a3f9c1d0beef'),
  shaMissing: api.shortSha(null),
};
"""
    )

    assert result["small"] == "—"
    assert result["bytes"] == "900 B"
    assert result["kb"] == "12.4 KB"
    assert result["mb"] == "3.2 MB"
    assert result["sha"] == "a3f9c1d"
    assert result["shaMissing"] == ""
