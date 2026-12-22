"""Skill 脚本凭据规范扫描体检前后端契约测试。

锁定以下关键回归红线：
1. 后端三个只读体检端点完整存在，且发布快照体检路由必须注册在 `/{skill_id}` 之前；
2. 个人技能端点强制 `include_all_system=False`，避免普通用户越权探测未授权系统级凭据；
3. 前端 `SkillCredentialAuditPanel.vue` 复用 `generateScriptSnippet` 与竞态序号 `requestSeq`；
4. `SkillsManagement.vue` 在技能详情抽屉与发布审核面板两处正确挂载体检面板。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS_API = ROOT / "app/api/portal/endpoints/skills.py"
PERSONAL_SKILLS_API = ROOT / "app/api/portal/endpoints/personal_skills.py"
AUDIT_PANEL = ROOT / "frontend/src/components/skill/SkillCredentialAuditPanel.vue"
SKILLS_VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"


def test_backend_credential_audit_routes_and_order():
    skills_src = SKILLS_API.read_text(encoding="utf-8")
    personal_src = PERSONAL_SKILLS_API.read_text(encoding="utf-8")

    # 1. 发布快照体检路由必须注册在 /{skill_id} 之前，避免被通配吞掉
    pub_audit_marker = '@router.get("/publication-requests/{version_id}/credential-audit"'
    wildcard_marker = '@router.get("/{skill_id}"'
    assert pub_audit_marker in skills_src
    assert wildcard_marker in skills_src
    assert skills_src.index(pub_audit_marker) < skills_src.index(wildcard_marker)

    # 2. 平台技能体检路由与管理员范围控制
    assert '@router.get("/{skill_id}/credential-audit"' in skills_src
    assert 'is_system_admin = str(user.get("role") or "") == "admin"' in skills_src
    assert "include_all_system=is_system_admin" in skills_src

    # 3. 个人技能体检路由且绝不放开全部系统凭据
    assert '@router.get("/{skill_id}/credential-audit"' in personal_src
    assert "include_all_system=False" in personal_src


def test_audit_panel_reuses_snippet_generator_and_guards_race():
    src = AUDIT_PANEL.read_text(encoding="utf-8")
    assert "generateScriptSnippet" in src
    assert "sanitizeVarIdentifier" in src
    assert "requestSeq" in src
    assert "fill-reject-comment" in src
    assert "handleCopyMarkdownReport" in src
    # 对齐后端 snippet_lines 的 line/hit 字段，且切 endpoint 时清空旧报告
    assert "sline.line" in src
    assert "sline.hit" in src
    assert "report.value = null" in src
    assert "targetVarPrefix.endsWith" in src


def test_skills_management_mounts_audit_panel_in_drawer_and_review():
    src = SKILLS_VIEW.read_text(encoding="utf-8")
    assert "SkillCredentialAuditPanel" in src
    assert "drawerMainTab" in src
    assert "drawerCredentialAuditEndpoint" in src
    assert "/credential-audit" in src
    assert "/api/portal/skills/publication-requests/${activePublicationReview.version_id}/credential-audit" in src
    assert '@fill-reject-comment="publicationReviewComment = $event"' in src
    assert '@open-file="openFileFromAudit"' in src
    # 抽屉切 Tab 用 v-show 保留编辑器与右侧 ECharts 实例，切回时重绘 resize，保存时清旧徽标
    assert 'v-show="drawerMainTab === \'code\'"' in src
    assert "watch(drawerMainTab" in src
    assert "drawerAuditSummary.value = null" in src


def test_audit_panel_warns_whenever_any_script_was_not_scanned():
    """边界不是只有「全部被跳过」才算不完整。

    ``truncated`` 现在也包含「单个脚本 >512KB 被跳过」。只要它非空，评分就不
    能显示绿色 100 分，文案也不能错说成「已达单次扫描上限」。之前只处理
    ``scanned_files===0`` 的极端情况，1 个正常 + 1 个超大脚本仍然绿灯。
    """
    src = AUDIT_PANEL.read_text(encoding="utf-8")

    # 两种告警色判断都必须把 truncated 作为独立条件，而不是只跟 scanned_files===0 绑定
    assert "report.summary.error > 0 || report.summary.truncated" in src
    assert "scanned_files === 0 && report.summary.truncated" not in src
    # 计数上限与被跳过超大文件混在同一个布尔里，文案不能只提数量上限
    assert "已达单次扫描上限" not in src
    assert "存在未扫描脚本" in src
    # 评分/复制报告/列表徽标也不能在截断时继续呈「完整合规」
    assert "存在未扫描脚本，结果不完整" in src
    assert "扫描完整性" in src
    skills_src = SKILLS_VIEW.read_text(encoding="utf-8")
    assert "drawerAuditSummary.truncated" in skills_src
    assert "未全量" in skills_src
