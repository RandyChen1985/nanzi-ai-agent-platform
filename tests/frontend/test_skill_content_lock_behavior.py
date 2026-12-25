"""技能工作台公共技能「内容锁罩」的纯函数行为。

普通用户遇到「已禁用」或「无权限」的公共技能时，只保留识别信息并整卡锁定；
管理员仍要能进入管理，个人技能则永远不走公共技能锁罩。判定只在
``frontend/src/utils/skillContentLock.ts`` 一处收敛，组件只消费这份结果。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = "frontend/src/utils/skillContentLock.ts"
pytestmark = pytest.mark.no_infrastructure


def _run_typescript(expression: str):
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
function load(rel, customRequire) {{
  const source = fs.readFileSync(rel, 'utf8');
  const code = ts.transpileModule(source, {{
    compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
  }}).outputText;
  const moduleRef = {{ exports: {{}} }};
  new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, customRequire);
  return moduleRef.exports;
}}
const enabledApi = load('frontend/src/utils/skillEnabled.ts', require);
const api = load({json.dumps(MODULE)}, (name) => {{
  if (name === './skillEnabled') return enabledApi;
  return require(name);
}});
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


def test_lock_only_applies_to_public_skills_for_non_managers():
    result = _run_typescript(
        """
return {
  active: api.getSkillContentLockInfo({ id: 'ok', scope: 'global', enabled: 'true', forbidden: false }),
  missingEnabled: api.getSkillContentLockInfo({ id: 'old', scope: 'global' }),
  forbidden: api.getSkillContentLockInfo({ id: 'f', scope: 'global', enabled: 'true', forbidden: true }),
  disabled: api.getSkillContentLockInfo({ id: 'd', scope: 'global', enabled: 'false' }),
  disabledBool: api.getSkillContentLockInfo({ id: 'd2', scope: 'global', enabled: false }),
  disabledMixedCase: api.getSkillContentLockInfo({ id: 'd3', scope: 'global', enabled: 'False' }),
  both: api.getSkillContentLockInfo({ id: 'b', scope: 'global', enabled: 'false', forbidden: true }),
  managedDisabled: api.getSkillContentLockInfo({ id: 'm1', scope: 'global', enabled: 'false' }, true),
  managedForbidden: api.getSkillContentLockInfo({ id: 'm2', scope: 'global', enabled: 'true', forbidden: true }, true),
  personalDisabled: api.getSkillContentLockInfo({ id: 'p1', scope: 'personal', enabled: 'false' }),
  personalForbidden: api.getSkillContentLockInfo({ id: 'p2', scope: 'personal', forbidden: true }),
  missingSkill: api.getSkillContentLockInfo(null),
  boolForbidden: api.isSkillContentLocked({ scope: 'global', enabled: 'true', forbidden: true }),
  boolManaged: api.isSkillContentLocked({ scope: 'global', enabled: 'false' }, true),
  boolActive: api.isSkillContentLocked({ scope: 'global', enabled: 'true' }),
};
"""
    )

    assert result["active"] is None
    assert result["missingEnabled"] is None
    assert result["forbidden"]["code"] == "forbidden"
    assert result["forbidden"]["badge"] == "无权限"
    assert result["disabled"]["code"] == "disabled"
    assert result["disabled"]["badge"] == "已禁用"
    assert result["disabledBool"]["code"] == "disabled"
    assert result["disabledMixedCase"]["code"] == "disabled"
    assert result["both"]["code"] == "both"
    assert "无权限" in result["both"]["badge"] and "已禁用" in result["both"]["badge"]
    for key in ("managedDisabled", "managedForbidden", "personalDisabled", "personalForbidden", "missingSkill"):
        assert result[key] is None, f"{key} 不应被锁罩挡住"
    assert result["boolForbidden"] is True
    assert result["boolManaged"] is False
    assert result["boolActive"] is False


def test_copy_explains_the_two_different_reasons_and_how_to_resolve_them():
    result = _run_typescript(
        """
return {
  forbidden: api.getSkillContentLockInfo({ scope: 'global', enabled: 'true', forbidden: true }),
  disabled: api.getSkillContentLockInfo({ scope: 'global', enabled: 'false' }),
  both: api.getSkillContentLockInfo({ scope: 'global', enabled: 'false', forbidden: true }),
};
"""
    )

    forbidden = result["forbidden"]
    assert "使用权限" in forbidden["reason"]
    assert "解除限制" in forbidden["hint"]
    assert forbidden["need"] == "需管理员解除限制"

    disabled = result["disabled"]
    assert "已被管理员禁用" in disabled["reason"]
    assert "重新启用" in disabled["hint"]
    assert disabled["need"] == "需管理员重新启用"

    both = result["both"]
    assert "使用权限" in both["reason"] and "禁用" in both["reason"]
    assert both["need"] == "需解除限制并重新启用"


def test_locked_skills_do_not_match_hidden_advanced_filter_buckets():
    script = f"""
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync('frontend/src/utils/skillFilters.ts', 'utf8');
const code = ts.transpileModule(source, {{
  compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
}}).outputText;
const mod = {{ exports: {{}} }};
new Function('exports', 'module', 'require', code)(mod.exports, mod, require);
const {{ matchesAdvancedFilters, createAdvancedFilters }} = mod.exports;
const lockedSkill = {{
  id: 'locked-1',
  name: 'locked-1',
  enabled: false,
  modifiedAt: 0,
  publisherName: null,
  bindingCount: 0,
  publicationStatus: null,
  locked: true,
}};
const now = Date.now();
console.log(JSON.stringify({{
  older: matchesAdvancedFilters(lockedSkill, {{ ...createAdvancedFilters(), recent: ['older'] }}, 'platform', now),
  unbound: matchesAdvancedFilters(lockedSkill, {{ ...createAdvancedFilters(), bound: ['unbound'] }}, 'platform', now),
  noLineage: matchesAdvancedFilters(lockedSkill, {{ ...createAdvancedFilters(), lineage: ['none'] }}, 'platform', now),
  disabledStillMatches: matchesAdvancedFilters(lockedSkill, {{ ...createAdvancedFilters(), enabled: ['off'] }}, 'platform', now),
}}));
"""
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["older"] is False
    assert data["unbound"] is False
    assert data["noLineage"] is False
    assert data["disabledStillMatches"] is True
