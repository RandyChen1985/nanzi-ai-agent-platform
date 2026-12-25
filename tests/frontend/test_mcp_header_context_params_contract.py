"""MCP 服务「其他 Header」上下文属性注入的前后端契约。

校验点：

1. 后端 ``mcp_auth_policy`` 提供 Header 展开与「依赖上下文属性的 Header 名」查询，
   并且列表回显时保留表达式、掩码其余字面文本；
2. 保存期校验只在 ``validate_mcp_header_pair`` 一处（Header 值走它即自动生效）；
3. ``/verify`` 回传 ``context_headers_skipped``，后台巡检也给出同样口径的标注；
4. 前端 ``McpContextAttrPicker`` 支持 ``insert`` 模式（值可拼接固定文本）；
5. ``McpServerRegistry`` 的 header 行接入插入式选择器、表达式高亮、与凭据绑定互斥，
   并把探测跳过情况提示给用户。
"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_auth_policy_exports_header_context_helpers():
    src = _read("app/services/mcp/mcp_auth_policy.py")
    assert "def apply_header_context_params(" in src
    assert "def mcp_context_header_names(" in src
    assert "def mask_header_value_for_display(" in src
    # 展开出来的值不进脱敏池：用户名/部门码出现在业务输出里是常态
    assert "不注册脱敏" in src or "不注册进脱敏池" in src


def test_build_mcp_headers_expands_context_and_reports_skipped():
    src = _read("app/services/mcp/mcp_auth_policy.py")
    assert "skipped_context_headers: list[str] | None = None" in src
    assert "headers = apply_header_context_params(" in src


def test_validation_centralized_in_header_pair():
    src = _read("app/services/mcp/mcp_auth_policy.py")
    assert "def _check_header_context_placeholders(" in src
    assert "_check_header_context_placeholders(normalized_key, text_value)" in src
    # 属性名是否存在刻意不校验（扩展字段各用户不同），只校验语法与敏感键
    assert "is_sensitive_key" in src
    assert "不支持上下文属性" in src


def test_verify_endpoint_returns_skipped_context_headers():
    src = _read("app/api/portal/endpoints/mcp.py")
    assert "context_headers_skipped" in src
    assert "apply_header_context_params(" in src
    assert "from app.services.mcp.mcp_auth_policy import (" in src


def test_definition_probe_marks_context_skipped_without_operator():
    src = _read("app/services/mcp/definition_probe.py")
    assert '"auth_headers": getattr(server, "auth_headers", None)' in src
    assert "mcp_context_header_names(server.get(\"auth_headers\"))" in src
    assert 'result["context_headers_skipped"] = context_skipped' in src
    # 失败文案要归因，别让「缺个头导致 401」看起来像服务挂了
    assert "结果仅供参考" in src


def test_context_attr_picker_supports_insert_mode():
    src = _read("frontend/src/components/mcp/McpContextAttrPicker.vue")
    assert "mode?: 'select' | 'insert'" in src
    assert "(e: 'insert', value: string): void" in src
    assert "props.mode === 'insert'" in src
    assert "{{ '{ }' }}" in src
    # insert 模式仍然复用同一套搜索 / 预览 / 敏感键过滤浮层
    assert "<Teleport to=\"body\">" in src
    assert "extra_data 扩展字段" in src


def test_registry_header_row_wires_insert_picker_and_highlights_expression():
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    # 判定与拆分在 utils（有行为测试）；组件只负责接线
    assert "from '@/utils/mcpHeaderRows'" in src
    assert "headerDisplayParts," in src and "headerHasContextExpr," in src
    assert "const insertHeaderContextVar" in src
    assert 'mode="insert"' in src
    assert '@insert="(expr: string) => insertHeaderContextVar(index, expr)"' in src
    assert 'data-header-value-index' in src
    # 展示态：表达式渲染成芯片，其余字面文本仍是掩码
    assert "上下文注入" in src
    assert "headerDisplayParts(pair.maskedValue)" in src


def test_registry_header_context_mutually_exclusive_with_credential_binding():
    """同一个 Header 只能有一个值来源：凭据优先，切到上下文属性必须先解绑。"""
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    utils = _read("frontend/src/utils/mcpHeaderRows.ts")
    assert "if (bound) return 'cred'" in utils
    assert "resolveHeaderSource(pair, Boolean(bindingOfHeader(pair.key)))" in src
    # 插入属性时若还绑着凭据，先解绑再打开属性选择器
    assert "void unbindHeaderCredential(index).then(() => openHeaderContextPicker(index))" in src
    # 绑了凭据的行名不许改：改了槽位就对不上，绑定会静默失效
    assert ':readonly="pair.existing || Boolean(bindingOfHeader(pair.key))"' in src


def test_registry_surfaces_verify_context_skipped():
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "const verifyContextSkipped = ref<string[]>([])" in src
    assert "res.data?.context_headers_skipped" in src
    assert "v-if=\"verifyContextSkipped.length\"" in src
    assert "真实调用会按每位登录用户的属性分别注入" in src


def test_unlock_delegates_to_the_state_machine():
    """解锁预填规则在纯函数里（行为见 test_mcp_header_row_state_machine.py）。"""
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "planHeaderUnlock(pair, Boolean(bindingOfHeader(pair.key)))" in src
    assert "plan.prefill" in src


def test_header_source_menu_collects_actions_in_a_dropdown():
    """切换来源、插入属性、清空、解绑、删除全部收进来源下拉，行内不再平铺图标。"""
    menu = _read("frontend/src/components/mcp/McpHeaderSourceMenu.vue")
    for action in ("'manual'", "'insert-context'", "'bind-credential'", "'change-credential'",
                   "'clear'", "'unbind'", "'remove'"):
        assert action in menu
    # 不适用的项置灰而不是消失：位置不跳动、也不容易误点
    assert ':disabled="source === \'cred\' || !hasValue"' in menu
    assert '清空值' in menu and '解绑凭据' in menu and '删除该行' in menu
    # 触发器只有来源与箭头，不再是三个图标
    assert '{{ sourceLabel }}' in menu

    registry = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "<McpHeaderSourceMenu" in registry
    assert '@unbind="unbindHeaderCredential(index)"' in registry
    assert '@clear="clearHeaderValue(index)"' in registry


def test_header_source_menu_measures_actual_height_for_positioning():
    """菜单上展开时要贴住触发器，不能按过大的估算高度留下大段空白。"""
    menu = _read("frontend/src/components/mcp/McpHeaderSourceMenu.vue")
    block = menu[menu.index("function updatePosition()"):menu.index("function toggleMenu()")]

    assert "menuRef.value?.offsetHeight" in block
    assert "menuRef.value?.offsetWidth" in block
    assert "rect.top - height - 6" in block
    assert "void nextTick(updatePosition)" in menu, "菜单已 v-if 渲染后要按实测高度再定位一次"


def test_switching_source_stashes_the_previous_value():
    """切到凭据时原值进 stash，解绑后还原——不再直接丢。"""
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "stashValue?: string" in src
    assert "const stashHeaderValueForBinding" in src
    assert "pair.stashValue = plan.stashValue" in src
    assert "planHeaderUnbind(pair)" in src
    assert "planHeaderBindingStash(pair)" in src
    # 没有 stash（存量绑定）时不能标 changed：否则保存会把库里还在的 Header 删掉
    assert "库里的原值保持不变" in src
    assert "plan.restored" in src
    assert "已暂存" in src


def test_context_picker_can_be_opened_without_its_own_trigger():
    """属性选择器要能从下拉菜单里打开：不渲染触发器、挂载即展开、按值区定位。"""
    picker = _read("frontend/src/components/mcp/McpContextAttrPicker.vue")
    assert "hideTrigger?: boolean" in picker
    assert "defaultOpen?: boolean" in picker
    assert "props.defaultOpen" in picker
    assert "function resolveAnchor()" in picker
    assert "(e: 'close'): void" in picker

    registry = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "hide-trigger" in registry
    assert "default-open" in registry


def test_session_pool_is_scoped_by_context_header_values():
    """含 {user.xxx} 的服务必须按展开值分池，否则 SSE 连接会把第一个用户的头发给所有人。"""
    client = _read("app/services/ai/tools/mcp_client.py")
    policy = _read("app/services/mcp/mcp_auth_policy.py")
    assert "def context_headers_fingerprint(" in policy
    assert client.count("context_headers_fingerprint(server") == 2
    assert 'f"{server_id}:ctxhdr:{ctx_fingerprint}"' in client
    # 属性变了指纹要变：不能只用用户 ID 做 key
    assert 'lowered.get(str(name).casefold(), "")' in policy


def test_credential_binding_side_rejects_context_headers():
    secrets_src = _read("app/api/portal/endpoints/secrets.py")
    assert "async def _reject_context_header_binding(" in secrets_src
    # 单条与批量两个入口都要过这道闸
    assert secrets_src.count("await _reject_context_header_binding(") == 2
    # 面板候选槽位也不再列出这些头
    assert "name.casefold() not in context_header_names" in secrets_src


def test_verify_failure_also_explains_skipped_headers():
    src = _read("app/api/portal/endpoints/mcp.py")
    assert "这可能是认证失败的原因" in src
    # Token 里写占位符会变成「无认证请求」，保存期就要拦
    assert '_check_header_context_placeholders("Authorization", token)' in src


def test_header_copy_moves_into_the_help_dialog():
    """「其他 Header」的长说明收进问号弹框，复用的是「开启用户身份传递」那套 authHelp。

    规则太多（值来源、注入时机、中文编码、互斥、巡检、安全边界），全铺在表单里会把
    输入区挤到看不见；但删掉又会让新用户完全不知道 {user.属性} 能用。
    """
    src = _read("frontend/src/components/system/McpServerRegistry.vue")
    assert "const MCP_HEADER_HELP = [" in src
    assert "openAuthHelp('其他 Header 怎么配？', MCP_HEADER_HELP)" in src
    # 表单里不再铺那段长文案
    assert "运行时按各自用户自动替换" not in src
    # 帮助里必须写清楚这些规则
    for phrase in ("percent-encoding", "URL-decode", "与凭据绑定互斥", "extra_data", "跳过这个 Header"):
        assert phrase in src, f"帮助文案缺了：{phrase}"
    # 弹框内容区独立滚动：长文案不能把「知道了」顶出屏幕
    assert "max-h-[85vh]" in src and "overflow-y-auto whitespace-pre-line" in src


def test_header_row_hints_render_on_a_single_line():
    """行内提示必须单行：折行会把行高撑开，与相邻行错位。"""
    src = _read("frontend/src/components/system/McpServerRegistry.vue")

    assert "按当前用户取值 · 缺失则跳过" in src
    # 完整规则走 title（悬停可见），行内只留短句
    assert 'title="运行时按每位登录用户各自的属性取值；取不到值时跳过这个 Header，不会发送占位符原文"' in src
    # 两个提示行都要 truncate，长变量名也不能把行撑开
    assert src.count("ml-[132px] mt-1 truncate text-[10px] text-gray-400") == 2
    # 旧的长文案已经不在行内
    assert "取不到就跳过这个 Header（不会发占位符原文）" not in src


def test_binding_declares_replace_intent_for_context_headers():
    """从「上下文属性」改用凭据时，绑定请求要带上 replace_context_header。

    不带的后果就是死锁：界面里清空只是草稿、库里还是 {user.xxx}，
    绑定接口按库里状态拒绝，用户清空重选也一样过不去。
    """
    src = _read("frontend/src/components/system/McpServerRegistry.vue")

    assert "replaceContextHeader = false," in src
    assert "replace_context_header: replaceContextHeader," in src
    assert "headerSourceOf(bindTarget) === 'context'" in src
    assert "replaceContextHeader && Boolean(picked)" in src


def test_header_source_menu_icons_stay_on_one_line():
    """菜单图标位不能把图标挤成两行。

    `{ }` 三个字符放不进 12px 的图标位，会变成上 `{` 下 `}` 的竖排——
    菜单里其他项都是单字符所以看不出来，只有这一项会破相。
    """
    menu = _read("frontend/src/components/mcp/McpHeaderSourceMenu.vue")

    # 紧凑写法 + 图标位放宽到 16px 并禁止换行
    assert 'text-gray-500">{}</span>' in menu
    assert 'class="w-3 shrink-0 text-center' not in menu
    assert menu.count("w-4 shrink-0 whitespace-nowrap") == 6


def test_hidden_trigger_does_not_fall_back_to_select_layout():
    """insert + hide-trigger 时不能画出 select 模式的下拉触发器。

    `v-else` 挂在一个含 `&& !hideTrigger` 的 v-if 上，从下拉菜单打开时条件为假，
    会落进 select 分支——行里凭空多出一个「选择上下文属性…」下拉框，把整行撑乱。
    """
    picker = _read("frontend/src/components/mcp/McpContextAttrPicker.vue")

    assert '<template v-else-if="mode !== \'insert\'">' in picker
    # 不能再用裸 v-else 接住这个分支
    assert "    </button>\n\n    <template v-else>" not in picker


def test_reinserting_context_attribute_replaces_instead_of_appending():
    """整值只有占位符时，重新选属性必须替换。

    早期插入是「往光标处追加」，于是重新选一次就变成 `{user.user_name}{user.email}`：
    头部只能有一个身份，这不是拼接也不是替换，是最难解释的那种值。
    """
    src = _read("frontend/src/components/system/McpServerRegistry.vue")

    assert "planContextInsertion(" in src
    # 「只由占位符组成就算替换」的规则连同历史脏值一起由状态机测试覆盖
    utils = _read("frontend/src/utils/mcpHeaderRows.ts")
    assert "isPureHeaderContextValue(current)" in utils
    # 未解锁的行先预填原表达式，否则插入等于新建
    assert "unlockHeaderValue(index)\n  openHeaderContextPicker(index)" in src


def test_header_value_cell_keeps_a_constant_height_across_sources():
    """三种值来源的行高要一致：切到「凭据」时整行不能矮一截。

    输入框约 29px，而凭据标识只是一行 inline 文字；不固定 min-height 时，
    切来源会看到控件「缩水」，像是布局坏了。
    """
    src = _read("frontend/src/components/system/McpServerRegistry.vue")

    assert "flex min-h-[32px] min-w-0 flex-1 items-stretch overflow-hidden rounded border" in src
    # 凭据标识在值区里要占满并垂直居中
    assert 'class="flex min-w-0 items-center px-2.5"' in src
