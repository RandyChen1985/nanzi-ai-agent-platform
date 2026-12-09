"""参数设置「登录选项」分组契约。

这个分组把散落在 general / other 的登录配置收拢到一处，并且：
  - 由专用面板整体渲染（原型里「账号处理策略」是一个整块，拆成三行就散了）
  - 枚举值一律下拉、数值一律只能输数字（手打「rjct」「180kk」都不会报错，只会静默走别的分支）
  - 角色用多选下拉（角色几十个时 chip 平铺会把页面撑爆）

这些都是「改回去没人会发现」的行为，用契约钉住。
"""

import re
from pathlib import Path

SYSCONF = Path("frontend/src/views/SystemConfig.vue")
PANEL = Path("frontend/src/components/system/LoginOptionsPanel.vue")


def _src() -> str:
    return SYSCONF.read_text(encoding="utf-8")


def _panel() -> str:
    return PANEL.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# 分组注册与排序
# --------------------------------------------------------------------------- #

def test_login_group_registered_with_label_and_icon():
    src = _src()
    assert "'login':         { short: '登录选项'" in src
    assert "'login':         KeyIcon" in src


def test_login_group_ordered_right_after_general():
    """登录选项紧跟常规设置、排在能力类分组之前（先开门再配功能）。"""
    src = _src()
    start = src.index("const order = ['general'")
    line = src[start:src.index("]", start)]
    assert line.index("'general'") < line.index("'login'") < line.index("'agent_context'")


def test_moved_keys_removed_from_general_order():
    """四个登录相关键已迁到 login 分组，general 的排序里不该再出现。"""
    src = _src()
    start = src.index("if (category === 'general') {")
    end = src.index("if (category === 'login'", start)
    general_block = src[start:end]
    for key in (
        "hide_login_apikey",
        "password_expire_days",
        "user_registration_enabled",
        "miniprogram_enabled",
    ):
        assert key not in general_block


# --------------------------------------------------------------------------- #
# 专用面板
# --------------------------------------------------------------------------- #

def test_login_group_rendered_by_dedicated_panel():
    """登录选项由专用面板整体渲染，不再走通用逐项循环。"""
    src = _src()
    assert "LoginOptionsPanel" in src
    login_block = src[src.index("if (category === 'login'"):][:400]
    assert "return []" in login_block


def test_panel_has_three_sections_without_numbers():
    """三块分组用色块条区分，不用 ①②③ 序号 —— 序号会在增删分组时不断变形。"""
    panel = _panel()
    for marker in ("登录方式", "注册与密码策略", "登录日志"):
        assert marker in panel
    assert not any(ch in panel for ch in "①②③④⑤")
    # 色块条：左竖条 + 淡背景
    assert "border-l-[3px]" in panel


def test_panel_only_keeps_connection_config():
    """「怎么认人、怎么建号」已搬到同步抽屉，参数页只留连得上的部分。"""
    panel = _panel()
    READONLY_REFS = {"ldap_attr_map"}
    rendered_editors = set(re.findall(r"item\('([a-z_]+)'\)", panel)) - READONLY_REFS
    for moved in (
        # 注意：ldap_user_filter 仍留在参数页 —— 预览要用它验证可登录范围，
        # 放抽屉里改完还得跳页面才发现改错了。
        "ldap_attr_map",
        "ldap_provision_mode",
        "ldap_initial_status",
        "ldap_default_business_roles",
        "ldap_protected_users",
    ):
        # 只读引用（如向导读 attr_map 取默认登录名属性）不算渲染 —— 判据看有没有编辑器
        assert moved not in rendered_editors, f"{moved} 应该已经搬到同步抽屉"
    # 连接信息仍在
    for kept in ("ldap_server_url", "ldap_base_dn", "ldap_bind_dn", "ldap_bind_password"):
        assert kept in panel


def test_panel_points_to_sync_drawer_for_account_policy():
    """账号策略搬走后，参数页要给出明确的去处。"""
    panel = _panel()
    assert "同步 LDAP 用户" in panel
    assert "goToSync" in panel


def test_ldap_fields_hidden_until_enabled():
    panel = _panel()
    assert "ldapOn" in panel
    assert 'v-if="ldapOn"' in panel


def test_miniprogram_switch_lives_in_login_section():
    """小程序微端也是登录入口，并入「登录方式」段。"""
    panel = _panel()
    assert "miniprogram_enabled" in panel
    login_part = panel[:panel.index("注册与密码策略")]
    assert "miniprogram_enabled" in login_part


# --------------------------------------------------------------------------- #
# 控件形态
# --------------------------------------------------------------------------- #

def test_provision_mode_moved_out_of_param_page():
    """账号处理策略随账号策略一起搬到同步抽屉。"""
    panel = _panel()
    assert "PROVISION_OPTIONS" not in panel
    assert "A · 首次登录自动创建账号（JIT）" not in panel


def test_attr_map_moved_out_of_param_page():
    panel = _panel()
    assert "MAP_FIELDS" not in panel
    assert "probeAttributes" not in panel


def test_business_roles_moved_out_of_param_page():
    panel = _panel()
    assert "rolePickerOpen" not in panel
    assert "toggleRole" not in panel


def test_numeric_fields_are_digit_only():
    panel = _panel()
    assert "blockNonDigit" in panel
    assert "filterDigits" in panel
    # 登录日志保留天数与密码周期都必须是数字输入
    assert panel.count('inputmode="numeric"') >= 2


def test_fixed_behaviors_moved_to_sync_drawer():
    """固定行为说明随账号策略搬走（它们描述的是认人/建号规则）。"""
    panel = _panel()
    assert "以下是固定行为，没有对应的配置键" not in panel


def test_panel_has_diagnostics_entry():
    """面板把「测试 / 预览」都交给抽屉，并带上初始动作。"""
    panel = _panel()
    assert "emit('diagnose', 'test')" in panel
    assert "emit('diagnose', 'preview')" in panel


def test_panel_shows_chinese_labels_not_config_keys():
    """标题必须是中文标签。`ldap_refresh_profile_on_login` 对管理员不是文案，
    键名只留在 title 提示里。"""
    panel = _panel()
    assert "const LABELS" in panel
    for text in ("目录服务地址", "用户与组织根 DN", "连接账号密码", "微信小程序微端"):
        assert text in panel
    assert "labelOf(props2.item?.key)" in panel


def test_switch_state_text_is_behavioral():
    """光看「已开启」不知道开的是什么行为。"""
    panel = _panel()
    assert "SWITCH_TEXT" in panel
    assert "已开启 · 跳过校验" in panel or "已关闭 · 跳过校验" in panel
    assert "已开启 · 登录页展示 API Key 选项卡" in panel


def test_panel_has_why_hints():
    """右列要有「为什么」的补充说明，和左侧「是什么」的后端描述分工。"""
    panel = _panel()
    assert "const HINTS" in panel
    assert "内网自签证书需关闭" in panel


def test_sync_config_not_present_in_param_page():
    """定时同步（含账号策略）全部在「用户管理 › 同步 LDAP 用户」里配。

    参数页连只读摘要都不再展示 —— 整组配置已归到抽屉，
    在两个页面各留一份摘要只会让人分不清哪份是权威。
    """
    panel = _panel()
    assert "ldap_sync_schedule" not in panel
    assert "ldap_sync_scope" not in panel
    # 但要有一句明确去处
    assert "goToSync" in panel
    assert "同步 LDAP 用户" in panel


def test_test_button_sits_after_connection_fields():
    """测试入口在连接信息四项之后，且必填没填齐时禁用。

    放在段标题或卡片头都不对：那时管理员还没填地址，点了只会得到
    「ldap_server_url 未配置」；不放按钮位置，而是禁用 + 提示缺哪几项。
    """
    panel = _panel()
    assert "REQUIRED_KEYS" in panel
    assert "missingRequiredText" in panel
    assert "canTest" in panel
    # 禁用绑定
    assert ':disabled="!canTest"' in panel
    # 按钮出现在连接信息循环之后（CONNECTION_KEYS 的位置在其前面）
    assert panel.index("CONNECTION_KEYS") < panel.index("测试连接")


def test_single_diagnostics_entry_no_duplicate_button():
    """原型只有一个测试入口。

    旧写法是「截取 header 片段再断言不含某字符串」—— 片段取不到时恒为空、
    断言恒真，等于没有守卫（实测那个锚点字符串出现 0 次）。
    改成直接数全文件里真正渲染出来的按钮文案。
    """
    src = _src()
    # 只数「渲染成按钮」的文案（模板里 >测试 LDAP 连接< 这种），注释不算
    assert ">测试 LDAP 连接<" not in src and ">\n                       退出测试 LDAP 连接" not in src
    assert "测试 LDAP 连接\n                     </button>" not in src
    # 抽屉按 mode 打开
    assert "openLdapDiagnostics" in src
    assert "initial-mode" in src


def test_user_filter_lives_in_param_page_with_help():
    """用户过滤器放参数页（预览要用它验证），并带「怎么配」帮助弹层。

    它同时决定登录找人、预览列谁、同步范围；配错只会报「用户名或密码错误」，
    所以必须就地给出详细写法说明。
    """
    panel = _panel()
    assert "ldap_user_filter" in panel
    assert "LdapFilterHelpModal" in panel
    assert "filterHelpOpen" in panel
    # 必须排在测试/预览按钮之前：改完能立刻点预览验证
    assert panel.index("ldap_user_filter") < panel.index("emit('diagnose', 'test')")


def test_filter_help_modal_covers_pitfalls():
    from pathlib import Path

    modal = Path("frontend/src/components/system/LdapFilterHelpModal.vue").read_text(encoding="utf-8")
    for marker in ("它是什么", "{login}", "常用写法", "常见错误与后果", "改完怎么验证"):
        assert marker in modal
    # 最容易踩的两个坑必须在
    assert "用户名或密码错误" in modal
    assert "objectCategory=person" in modal


def test_sync_drawer_shows_filter_readonly():
    """过滤器在抽屉里只读展示 —— 同一份配置只留一个写入口。"""
    from pathlib import Path

    drawer = Path("frontend/src/components/LdapUserSyncDrawer.vue").read_text(encoding="utf-8")
    assert "用户过滤器（只读）" in drawer
    assert "去参数页修改" in drawer
    # 抽屉里不应出现可编辑的过滤器输入
    assert 'v-model="userFilter"' not in drawer


# --------------------------------------------------------------------------- #
# 同步抽屉（对齐「同步第三方用户」骨架）
# --------------------------------------------------------------------------- #

def _drawer() -> str:
    return Path("frontend/src/components/LdapUserSyncDrawer.vue").read_text(encoding="utf-8")


def test_sync_drawer_has_master_switch_hiding_config():
    """总开关关闭时隐藏配置（不是置灰），与「同步第三方用户」一致。"""
    s = _drawer()
    assert "syncEnabled" in s
    assert "启用 LDAP 用户同步" in s
    assert "同步已关闭，配置项已隐藏" in s
    assert "<template v-else>" in s


def test_sync_drawer_has_field_mapping_and_policy():
    s = _drawer()
    assert "LdapFieldMapping" in s
    assert "账号处理策略" in s
    assert "ldap_initial_status" in s
    assert "ldap_default_business_roles" in s


def test_sync_drawer_roles_use_dropdown_not_chips():
    """角色可能有上百个，chip 平铺会把抽屉撑爆 —— 统一用 RolePicker。"""
    s = _drawer()
    assert s.count("<RolePicker") >= 1
    # 不再有平铺的 chip 标签循环
    assert 'v-for="role in businessRoles"' not in s


def test_sync_drawer_has_save_button():
    """原型底部是「保存配置 ｜ 同步选中」，保存必须显式可点。"""
    s = _drawer()
    assert "保存配置" in s
    assert "configDirty()" in s


def test_connection_fields_are_visually_grouped():
    """连接信息 6 项要包成一个卡片 —— 它和「用户过滤器」是两件事
    （怎么连上目录 vs 连上之后怎么认人），平铺在一起分不清边界。"""
    panel = _panel()
    assert "连接信息" in panel
    # 容器：圆角 + 边框 + 淡背景
    assert "rounded-xl border border-gray-200 bg-gray-50/60" in panel
    # 用户过滤器单独一组（点线框）
    assert "border-dashed border-primary/30" in panel


def test_sync_drawer_has_no_duplicate_role_picker():
    """角色只在「账号处理策略」里选一次。

    底部再放一个「本次额外分配角色」会让管理员分不清哪个生效 ——
    手动同步统一用默认业务角色。
    """
    s = _drawer()
    assert s.count("<RolePicker") == 1, "只应剩账号策略里的那个 RolePicker"
    assert "本次额外分配角色" not in s
    assert "pickedRoleIds" not in s


def test_sync_all_requires_confirmation():
    """「同步全部」一次影响整个目录，必须先弹确认。"""
    s = _drawer()
    assert "同步全部 ({{ currentList.length }})" in s
    assert "confirmAllOpen" in s
    assert "askSyncAll" in s
    assert "确认同步全部" in s
    # 确认后才真正执行，且显式传全部名单（不是空数组触发全量）
    assert "currentList.value.map((u) => u.user_name)" in s


def test_sync_error_text_not_double_prefixed():
    """后端 detail 已自带「读取目录失败（dir_unreachable）」，前端不要再加前缀。"""
    s = _drawer()
    assert "读取目录失败：{{" not in s


def test_connection_chips_are_labelled():
    """chips 要带标签，否则测试时填的 1/2/3 完全看不出是哪一项。"""
    s = _drawer()
    assert "地址：" in s
    assert "根 DN：" in s
    assert "连接账号：" in s


def test_param_search_still_finds_login_items():
    """参数页全局搜索要能搜到「登录选项」里的键。

    `getVisibleItems('login')` 返回 [] 是给渲染循环用的（面板整体接管），
    但搜索复用它就会让这 20 多个键全部搜不到 —— 而面板里专门挂了
    `config-item-<key>` 锚点，就是为了搜索能跳过去。
    """
    src = _src()
    assert "forRender = true" in src
    assert "getVisibleItems(items, cat, false)" in src
    assert "category === 'login' && forRender" in src


def test_config_load_failure_blocks_save():
    """配置读失败时禁止保存 —— 否则界面上的默认值会把真实配置覆盖掉。

    触发面：5xx / 网络抖动 / 权限变更。此时各处显示的是 ref 默认值
    （周期「关闭」、角色「未选择」、映射 `{}`），一点保存就把已配好的
    定时同步、默认角色、字段映射全部清空。
    """
    s = _drawer()
    assert "configLoadFailed" in s
    assert 'configLoadFailed.value' in s
    assert ":disabled=\"busy.submit || busy.save || configLoadFailed\"" in s


def test_save_config_reports_failure():
    """保存必须有自己的 try/catch 与忙碌态，否则失败是一条未处理的 rejection。"""
    s = _drawer()
    assert "busy.value.save = true" in s
    assert '"保存失败，请稍后重试"' in s


def test_sync_result_shown_not_only_in_console():
    """同步结果要落在界面上：失败明细只写 console 等于没提示。"""
    s = _drawer()
    assert "lastResult" in s
    assert "查看失败明细" in s


def test_drawer_navigates_to_real_route():
    """「去参数页修改」必须用真实存在的路由名（System），写 SystemConfig 是死链。"""
    s = _drawer()
    assert "name: \"System\"" in s or "name: 'System'" in s
    assert "SystemConfig'" not in s


def test_hide_apikey_switch_shows_positive_semantics():
    """「隐藏 API Key」语义是反的，界面要按「显示」呈现。

    键名不动（避免迁移），只在展示层取反：开关 checked = !hide_login_apikey，
    toggle 公式不用变 —— 两次取反互相抵消，写回库里的仍是 hide 语义。
    """
    panel = _panel()
    assert "显示 API Key 登录入口" in panel
    assert "隐藏 API Key 登录入口" not in panel
    assert "inverted" in panel
    assert "inverted ? !raw : raw" in panel


def test_sync_hint_is_one_line():
    """参数页的「去同步抽屉」提示要一行放得下，不要折成两三行。

    长文案里还提到过已删除的「保护账号」，一并收掉。
    """
    panel = _panel()
    assert "账号策略" in panel
    assert "同步 LDAP 用户" in panel
    # 旧的长文案不能回来
    assert "怎么认人、怎么建号" not in panel
    assert "保护账号" not in panel


def test_inverted_switch_uses_explicit_boolean():
    """反向开关必须显式绑 `:inverted="true"`。

    `<SwitchField inverted />` 这种无值写法，Vue 传进来的是空字符串 `""`（falsy），
    `props2.inverted ? ...` 会让取反静默失效 —— 现象是「界面显示已开启、
    库里存的仍是隐藏，登录页不展示 API Key 选项卡」，两端怎么都对不上。
    """
    panel = _panel()
    assert ':inverted="true"' in panel
    # 不允许再出现裸的 inverted 属性
    assert "\n          inverted\n" not in panel
    # 组件侧也要兼容无值写法，防止将来又踩
    assert "props2.inverted === ''" in panel


def test_extra_data_mapping_supports_add_and_remove():
    """扩展字段映射要能自由增删，与「同步第三方用户」一致。

    之前写死了 mobile / title / department / employee_id 四行 ——
    管理员想把别的 AD 属性（如 extensionAttribute1）塞进 extra_data 时没地方加。
    """
    from pathlib import Path

    comp = Path("frontend/src/components/system/LdapFieldMapping.vue").read_text(encoding="utf-8")
    assert "extraRows" in comp
    assert "addExtraRow" in comp and "+ 添加映射" in comp
    assert "removeExtraRow" in comp
    assert "v-for=\"(row, index) in extraRows\"" in comp
    # 固定四行的常量必须已经删掉
    assert "const EXTRA_FIELDS" not in comp


def test_searched_login_keys_have_render_anchor():
    """能搜到的键必须在界面上有落点，否则点进去静默无反应。

    登录分组现在用 forRender=false 参与搜索（否则整组搜不到），
    但其中 attr_map / sync_* 等 6 个键的编辑入口在同步抽屉里，
    参数页面板里没有对应的 config-item-* 锚点。
    """
    from pathlib import Path

    panel = Path("frontend/src/components/system/LoginOptionsPanel.vue").read_text(encoding="utf-8")
    # 面板必须给每个它渲染的键挂锚点（搜索靠它滚动定位）
    assert "config-item-${props2.item.key}" in panel


def test_login_log_reason_options_cover_backend_codes():
    """前端「失败原因」下拉必须覆盖后端会写出的 reason。

    后端会写 bad_credential / not_provisioned / account_disabled /
    too_many_requests / 2fa_failed 等；下拉里缺哪个，那个筛选项就永远空。
    """
    from pathlib import Path

    panel = Path("frontend/src/components/LoginLogPanel.vue").read_text(encoding="utf-8")
    for code in ("bad_credential", "not_provisioned", "account_disabled", "2fa_failed",
                 "too_many_requests", "dir_unreachable", "bad_config"):
        assert f'value: "{code}"' in panel, f"登录日志筛选缺少 {code}"


def test_param_search_does_not_hit_drawer_only_keys():
    """搜索只能命中「参数页渲染得出来」的键。

    login 分组的 6 个键（attr_map / sync_* / initial_status /
    default_business_roles）编辑入口在同步抽屉里，参数页没有锚点 ——
    让它们出现在搜索结果里就是「点了没反应」。
    """
    from pathlib import Path

    src = Path("frontend/src/views/SystemConfig.vue").read_text(encoding="utf-8")
    assert "LOGIN_PARAM_PAGE_KEYS" in src
    assert "cat === 'login' && !LOGIN_PARAM_PAGE_KEYS.has(item.key)" in src

    panel = Path("frontend/src/components/system/LoginOptionsPanel.vue").read_text(encoding="utf-8")
    import re

    # 统计面板里出现过的键。连接信息 6 项走 v-for 循环（item(key)），
    # 用 CONNECTION_KEYS 补回来；`ldap_attr_map` 是向导读它取默认登录名属性，
    # 属于**只读引用**不是渲染，要排除。
    READONLY_REFS = {"ldap_attr_map"}
    rendered = set(re.findall(r"item\('([a-z_]+)'\)", panel)) - READONLY_REFS
    conn = re.search(r"CONNECTION_KEYS = \[(.*?)\]", panel, re.S)
    if conn:
        rendered |= set(re.findall(r"'([a-z_]+)'", conn.group(1)))

    block = src[src.index("const LOGIN_PARAM_PAGE_KEYS") :]
    block = block[: block.index("])")]
    allowed = set(re.findall(r"'([a-z_]+)'", block))

    assert allowed == rendered, f"白名单与面板渲染不一致：多 {allowed - rendered}，少 {rendered - allowed}"

    # 面板里有 7 个连接项随 ldap_enabled 显隐（v-if="ldapOn"）。
    # 总开关关闭时它们不渲染，搜索必须跟着排除，否则命中后滚不到具体行。
    assert "LDAP_CONDITIONAL_KEYS" in src
    assert "!ldapLoginOnInConfig.value && LDAP_CONDITIONAL_KEYS.has(item.key)" in src
    cond_block = src[src.index("const LDAP_CONDITIONAL_KEYS") :]
    cond_block = cond_block[: cond_block.index("])")]
    conditional = set(re.findall(r"'([a-z_]+)'", cond_block))
    # 这 7 个必须是白名单的子集（不能排除掉根本不存在的键）
    assert conditional <= allowed, f"条件键不在白名单里：{conditional - allowed}"
    # 面板里确实用 v-if 控制这几项
    assert 'v-if="ldapOn"' in panel


def test_login_log_method_vocab_covers_2fa():
    """2FA 会写 auth_method='2fa'，前端标签与筛选必须认这个值。"""
    from pathlib import Path

    panel = Path("frontend/src/components/LoginLogPanel.vue").read_text(encoding="utf-8")
    assert '"2fa": "两步验证"' in panel
    assert '<option value="2fa">' in panel


def test_login_page_default_tab_does_not_depend_on_apikey_switch():
    """默认 Tab 的选择不该看「隐藏 API Key 入口」——那是另一个 Tab 的开关。"""
    from pathlib import Path

    src = Path("frontend/src/views/Login.vue").read_text(encoding="utf-8")
    seg = src[src.index("默认仍停「本地账号」") :][:900]
    assert "if (!ldapLoginAvailable.value && ssoEnabled.value" in seg
    assert "!hideLoginApiKey.value && ssoEnabled" not in seg


def test_filter_wizard_is_wired():
    """用户过滤器要有可视化向导，且不能只留手写输入。"""
    from pathlib import Path

    panel = _panel()
    assert "LdapFilterWizard" in panel
    assert "filterWizardOpen" in panel
    assert "用向导配置" in panel
    # 生成结果要写回同一个配置键（只存最终字符串，不额外加键）
    assert "onWizardApply" in panel
    assert "item('ldap_user_filter')" in panel


def test_filter_wizard_generates_valid_ldap_filter():
    """向导生成的 filter 结构要对：有 {login} 定位、有 objectClass 范围。"""
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    # 登录名占位符由系统插入，不让用户自己写
    assert "(${loginAttr.value}={login})" in wiz
    # AD 场景自动补 objectCategory
    assert "(objectCategory=person)" in wiz
    # 操作符片段
    for frag in ("(!(${attr}=${escapeValue(val)}))", "(${attr}=*${escapeValue(val)}*)", "(${attr}=*)"):
        assert frag in wiz
    # 值必须转义（LDAP filter 注入防护）
    assert "escapeValue" in wiz


def test_filter_wizard_reverse_parses_existing_filter():
    """打开向导要能把已保存的过滤器还原成条件，否则每次都得重配。"""
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    assert "parseExisting" in wiz
    assert "value === '{login}'" in wiz
    # 解不出来的情况要放弃而不是瞎猜
    assert "part.startsWith('(!')) return" in wiz


def test_wizard_headcount_uses_probe_fields():
    """向导第 1 步读的字段必须与后端返回的一致（base_dn / user_count）。"""
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    assert "data.base_dn" in wiz
    assert "data.user_count" in wiz


def test_wizard_reverse_parse_is_case_insensitive():
    """LDAP 属性名大小写不敏感：`objectclass` 与 `objectClass` 是同一个。

    按精确大小写比较会让小写那条变成普通附加条件，生成的过滤器里出现
    两条 objectClass（一条自动加的、一条还原出来的）。
    """
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    assert "const lower = attr.toLowerCase()" in wiz
    assert "lower === 'objectclass'" in wiz
    # 不能再用精确比较
    assert "if (attr === 'objectClass')" not in wiz


def test_param_page_has_scope_count_preview():
    """过滤器行要能试算「当前范围多少人可登录」。"""
    panel = _panel()
    assert "refreshScopeCount" in panel
    assert "scope-count" in panel
    assert "人可登录" in panel


def test_wizard_apply_syncs_field_mapping():
    """向导应用时必须把 user_name 映射一起改掉。

    过滤器里的 {login} 条件与字段映射的 user_name 指向不同属性，会出现
    「按 uid 找得到人、按 sAMAccountName 取不出登录名」——预览 0 人、同步空转，
    而界面上两处看起来都"配了"。
    """
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    assert "(e: 'apply', filter: string, loginAttr: string): void" in wiz
    assert "emit('apply', generated.value, loginAttr.value)" in wiz

    panel = _panel()
    assert "onWizardApply = (filter: string, loginAttr: string)" in panel
    # 两个键都要写
    assert "item('ldap_user_filter')" in panel
    assert "item('ldap_attr_map')" in panel
    assert "map.user_name = loginAttr" in panel


def test_wizard_attr_dropdown_shows_samples_and_marks_missing():
    """向导的属性下拉要带样例值，并标注「本目录无此属性」。

    只列属性名时，管理员不知道 uid 和 sAMAccountName 该选哪个 ——
    而选错会让所有人都登不进来。
    """
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    assert "probedSample" in wiz
    assert "attrOptionLabel" in wiz
    assert "本目录无此属性" in wiz
    # 存在的属性排前面
    assert "probedAttrs.value.includes(a) ? 0 : 1" in wiz


def test_wizard_separates_probe_and_count_errors():
    """试算失败不能显示成「探测目录失败」——两个动作两个错误。"""
    from pathlib import Path

    wiz = Path("frontend/src/components/system/LdapFilterWizard.vue").read_text(encoding="utf-8")
    assert "countError" in wiz
    assert "countError.value =" in wiz


def test_login_log_long_cells_use_detail_modal():
    """IP / 客户端太长要在表格里省略，点开用弹层看全文。"""
    from pathlib import Path

    panel = Path("frontend/src/components/LoginLogPanel.vue").read_text(encoding="utf-8")
    assert "openCellDetail" in panel
    assert "cellDetail" in panel
    # 两列都走弹层
    assert "openCellDetail('IP 地址'" in panel
    assert "openCellDetail('客户端'" in panel
    # 截断宽度
    assert "max-w-[130px] truncate" in panel


def test_param_page_shows_sync_status_summary():
    """参数页要显示「同步开没开 / 会不会自己跑 / 上次结果」，不只是「去哪配」。"""
    panel = _panel()
    assert "ldap-sync-status" in panel
    assert "syncStatus" in panel
    # 三种状态的文案与配色都要有
    assert "仅手动" in panel and "未启用" in panel
    assert "syncStatusLabel" in panel
    # 上次结果
    assert "上次同步" in panel
    # 下次运行时间只在真的会跑时显示
    assert "next_run_at" in panel


def test_sync_log_panel_is_shared_by_both_drawers():
    """两个同步抽屉共用同一个日志组件，避免筛选项/列行为漂移。"""
    from pathlib import Path

    ldap = Path("frontend/src/components/LdapUserSyncDrawer.vue").read_text(encoding="utf-8")
    third = Path("frontend/src/components/ThirdPartyUserSyncDrawer.vue").read_text(encoding="utf-8")
    assert "SyncLogPanel" in ldap and 'source="ldap"' in ldap
    assert "SyncLogPanel" in third and 'source="third_party"' in third
    # 两个抽屉都要有 tab
    for src in (ldap, third):
        assert "activeTab" in src
        assert "同步日志" in src


def test_sync_log_panel_has_filters_and_detail():
    from pathlib import Path

    panel = Path("frontend/src/components/SyncLogPanel.vue").read_text(encoding="utf-8")
    assert "only_failed" in panel
    assert "trigger" in panel
    assert "SyncLogDetail" in panel
    # 明细单独接口取，列表响应不带 detail
    detail = Path("frontend/src/components/SyncLogDetail.vue").read_text(encoding="utf-8")
    assert "sync-logs/${props.logId}" in detail


def test_both_sync_drawers_hide_config_when_disabled():
    """两个同步抽屉在关闭态都要**隐藏**配置，而不是置灰禁用。

    置灰的产物是「看得见一堆字段却点不动」，用户会当成页面坏了；
    而且 LDAP 那边是隐藏的，两边行为不一致本身就是 bug。
    """
    from pathlib import Path

    ldap = Path("frontend/src/components/LdapUserSyncDrawer.vue").read_text(encoding="utf-8")
    third = Path("frontend/src/components/ThirdPartyUserSyncDrawer.vue").read_text(encoding="utf-8")

    # 两边都要有「关闭态」提示块
    for src in (ldap, third):
        assert "配置项已隐藏" in src
    # LDAP 用 syncEnabled，第三方用 config.enabled
    assert 'v-if="!syncEnabled"' in ldap and "<template v-else>" in ldap
    assert 'v-if="!config.enabled"' in third and '<div v-else class="space-y-6">' in third
    # 不能再用 opacity + pointer-events 的置灰做法
    assert "opacity-50 pointer-events-none" not in third


def test_users_menu_shows_sync_schedule_badge():
    """用户管理「更多」菜单要直接标出定时周期，不用点进抽屉翻。

    只对「已启用 + 定时」显示：关闭或仅手动时菜单保持干净。
    """
    from pathlib import Path

    users = Path("frontend/src/views/Users.vue").read_text(encoding="utf-8")
    assert "sync-statuses" in users
    assert "loadSyncStatuses" in users
    # 两个来源 × 桌面/移动两套菜单 = 4 处
    assert users.count("syncStatuses?.ldap?.state === 'scheduled'") == 2
    assert users.count("syncStatuses?.third_party?.state === 'scheduled'") == 2


def test_sync_menu_badge_does_not_wrap_label():
    """菜单徽章不能把「同步 LDAP 用户」挤成两行。

    徽章用 ml-auto 顶到右侧、文字必须 nowrap，否则菜单宽度不够时
    文字被压缩换行（实测 w-56 时「同步 LDAP 用户」折成「同步 LDAP 用 / 户」）。
    """
    from pathlib import Path

    users = Path("frontend/src/views/Users.vue").read_text(encoding="utf-8")
    # 带徽章的两个菜单项：文字都要 nowrap
    assert '<span class="whitespace-nowrap">同步第三方用户</span>' in users
    assert '<span class="whitespace-nowrap">同步 LDAP 用户</span>' in users
    # 桌面菜单要放得下「文字 + 徽章」
    assert "mt-1.5 w-64 rounded-xl" in users
