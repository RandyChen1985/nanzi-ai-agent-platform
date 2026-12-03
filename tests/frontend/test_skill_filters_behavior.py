"""技能高级筛选：前端纯函数的行为契约。

平台技能看发布人 / 绑定 / 有无发布记录 / 更新时间，个人技能看发布状态 / 启用 / 更新时间。
这些判断内联在 `.vue` 里就只能靠手点，所以抽成 `frontend/src/utils/skillFilters.ts` 用 node 跑。
"""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = "frontend/src/utils/skillFilters.ts"

pytestmark = pytest.mark.no_infrastructure

DAY = 24 * 60 * 60 * 1000
NOW = 1_798_000_000_000  # 固定时间，避免用例随真实时间漂移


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


SKILLS = """
const NOW = %d;
const DAY = 86400000;
const make = (over) => Object.assign({
  id: 'x', name: 'x', enabled: true, modifiedAt: NOW - 1 * DAY,
  publisherName: null, bindingCount: 0, publicationStatus: null,
}, over);
const skills = [
  make({ id: 'a', publisherName: '林晓', bindingCount: 2, modifiedAt: NOW - 2 * DAY }),
  make({ id: 'b', publisherName: '林晓', bindingCount: 0, modifiedAt: NOW - 10 * DAY }),
  make({ id: 'c', publisherName: '赵一鸣', bindingCount: 0, enabled: false, modifiedAt: NOW - 40 * DAY }),
  make({ id: 'd', publisherName: '已注销用户', bindingCount: 0, modifiedAt: NOW - 100 * DAY }),
  make({ id: 'e', publisherName: null, bindingCount: 0, modifiedAt: NOW - 200 * DAY }),
];
const personal = [
  make({ id: 'p1', publicationStatus: 'PUBLISHED' }),
  make({ id: 'p2', publicationStatus: 'PENDING' }),
  make({ id: 'p3', publicationStatus: null }),
  make({ id: 'p4', publicationStatus: 'REJECTED', enabled: false }),
];
const f = (over) => Object.assign(api.createAdvancedFilters(), over);
""" % NOW


def test_empty_filters_match_everything():
    result = _run_typescript(
        SKILLS
        + """
const empty = api.createAdvancedFilters();
return {
  platform: skills.filter((s) => api.matchesAdvancedFilters(s, empty, 'platform', NOW)).length,
  personal: personal.filter((s) => api.matchesAdvancedFilters(s, empty, 'personal', NOW)).length,
};
"""
    )
    assert result == {"platform": 5, "personal": 4}


def test_publisher_filter_matches_only_that_author():
    result = _run_typescript(
        SKILLS
        + """
const filters = f({ publishers: ['林晓'] });
return skills.filter((s) => api.matchesAdvancedFilters(s, filters, 'platform', NOW)).map((s) => s.id);
"""
    )
    assert result == ["a", "b"]


def test_lineage_filter_separates_manual_copies():
    """没有发布记录的技能（手工拷进目录）只应落在「无发布记录」里，不能被算成已注销用户。"""
    result = _run_typescript(
        SKILLS
        + """
return {
  has: skills.filter((s) => api.matchesAdvancedFilters(s, f({ lineage: ['has'] }), 'platform', NOW)).map((s) => s.id),
  none: skills.filter((s) => api.matchesAdvancedFilters(s, f({ lineage: ['none'] }), 'platform', NOW)).map((s) => s.id),
};
"""
    )
    assert result["has"] == ["a", "b", "c", "d"]
    assert result["none"] == ["e"]


def test_binding_and_enabled_filters():
    result = _run_typescript(
        SKILLS
        + """
return {
  bound: skills.filter((s) => api.matchesAdvancedFilters(s, f({ bound: ['bound'] }), 'platform', NOW)).map((s) => s.id),
  unbound: skills.filter((s) => api.matchesAdvancedFilters(s, f({ bound: ['unbound'] }), 'platform', NOW)).map((s) => s.id),
  disabled: skills.filter((s) => api.matchesAdvancedFilters(s, f({ enabled: ['off'] }), 'platform', NOW)).map((s) => s.id),
};
"""
    )
    assert result["bound"] == ["a"]
    assert result["unbound"] == ["b", "c", "d", "e"]
    assert result["disabled"] == ["c"]


def test_recent_window_boundaries():
    """7 天 / 30 天 / 更早：恰好 7 天算「近 7 天」，超过 30 天才算「更早」。"""
    result = _run_typescript(
        SKILLS
        + """
return {
  seven: skills.filter((s) => api.matchesAdvancedFilters(s, f({ recent: ['7'] }), 'platform', NOW)).map((s) => s.id),
  thirty: skills.filter((s) => api.matchesAdvancedFilters(s, f({ recent: ['30'] }), 'platform', NOW)).map((s) => s.id),
  older: skills.filter((s) => api.matchesAdvancedFilters(s, f({ recent: ['older'] }), 'platform', NOW)).map((s) => s.id),
};
"""
    )
    assert result["seven"] == ["a"]
    assert result["thirty"] == ["a", "b"]
    assert result["older"] == ["c", "d", "e"]


def test_personal_status_filter_includes_never_submitted():
    """个人技能：「未发布」是一个可筛的状态（publication_status 为空），不是被排除的。"""
    result = _run_typescript(
        SKILLS
        + """
return {
  none: personal.filter((s) => api.matchesAdvancedFilters(s, f({ status: ['NONE'] }), 'personal', NOW)).map((s) => s.id),
  published: personal.filter((s) => api.matchesAdvancedFilters(s, f({ status: ['PUBLISHED'] }), 'personal', NOW)).map((s) => s.id),
  rejected: personal.filter((s) => api.matchesAdvancedFilters(s, f({ status: ['REJECTED'] }), 'personal', NOW)).map((s) => s.id),
};
"""
    )
    assert result == {"none": ["p3"], "published": ["p1"], "rejected": ["p4"]}


def test_platform_filters_ignore_personal_only_dimensions():
    """平台技能没有发布状态，个人技能没有发布人：串维度不能互相误伤。"""
    result = _run_typescript(
        SKILLS
        + """
return {
  platformWithStatus: skills.filter((s) => api.matchesAdvancedFilters(s, f({ status: ['REVOKED'] }), 'platform', NOW)).length,
  personalWithPublisher: personal.filter((s) => api.matchesAdvancedFilters(s, f({ publishers: ['林晓'] }), 'personal', NOW)).length,
};
"""
    )
    assert result == {"platformWithStatus": 5, "personalWithPublisher": 4}


def test_active_filter_count_and_chips():
    result = _run_typescript(
        SKILLS
        + """
const filters = f({ publishers: ['林晓'], enabled: ['off'], recent: ['7'] });
return {
  count: api.countActiveFilters(filters, 'platform'),
  personalCount: api.countActiveFilters(f({ status: ['PUBLISHED', 'PENDING'] }), 'personal'),
  chips: api.describeActiveFilters(filters, 'platform'),
};
"""
    )
    assert result["count"] == 3
    assert result["personalCount"] == 2
    assert result["chips"] == [
        {"key": "publishers:林晓", "label": "发布人：林晓"},
        {"key": "enabled:off", "label": "已禁用"},
        {"key": "recent:7", "label": "近 7 天更新"},
    ]


def test_option_counts_ignore_their_own_group():
    """选项后面的数量要把本组条件摘掉再算，否则选了一个之后其它选项永远显示 0。"""
    result = _run_typescript(
        SKILLS
        + """
const filters = f({ publishers: ['林晓'] });
return {
  linxiao: api.countForOption(skills, filters, 'platform', 'publishers', '林晓', NOW),
  zhao: api.countForOption(skills, filters, 'platform', 'publishers', '赵一鸣', NOW),
  // 其它维度仍然生效：只看林晓的两个技能里有多少已绑定
  bound: api.countForOption(skills, filters, 'platform', 'bound', 'bound', NOW),
};
"""
    )
    assert result == {"linxiao": 2, "zhao": 1, "bound": 1}


def test_available_publisher_names_are_unique_and_sorted():
    result = _run_typescript(
        SKILLS
        + """
return api.availablePublisherNames(skills);
"""
    )
    # 顺序交给 localeCompare（中文拼音），这里只钉住「去重 + 三者都在」
    assert sorted(result) == sorted(["已注销用户", "林晓", "赵一鸣"])


def test_recent_window_includes_the_exact_boundary():
    """恰好 7 天 / 30 天要算进对应窗口，不能因为 `<=` 写成 `<` 少一格。"""
    result = _run_typescript(
        SKILLS
        + """
const sevenEdge = make({ id: 'edge7', modifiedAt: NOW - 7 * DAY });
const thirtyEdge = make({ id: 'edge30', modifiedAt: NOW - 30 * DAY });
return {
  seven: api.matchesAdvancedFilters(sevenEdge, f({ recent: ['7'] }), 'platform', NOW),
  thirty: api.matchesAdvancedFilters(thirtyEdge, f({ recent: ['30'] }), 'platform', NOW),
  older: api.matchesAdvancedFilters(thirtyEdge, f({ recent: ['older'] }), 'platform', NOW),
};
"""
    )
    assert result == {"seven": True, "thirty": True, "older": False}
