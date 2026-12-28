from app.services.task_execution_options import (
    execution_options_from_task_config,
    knowledge_dataset_ids_from_scope,
    merge_execution_options_into_config,
    metadata_dataset_ids_from_scope,
    normalize_approval_mode,
    normalize_temperature,
    permission_options_from_task_config,
    resource_scope_from_task_config,
)


def test_normalize_approval_mode_defaults_to_unattended():
    class _BlankStrObject:
        def __str__(self) -> str:
            return "   "

    assert normalize_approval_mode(None) == "unattended"
    assert normalize_approval_mode("ASK") == "ask"
    assert normalize_approval_mode("  Allow  ") == "allow"
    assert normalize_approval_mode("unattended") == "unattended"
    assert normalize_approval_mode("") == "unattended"
    assert normalize_approval_mode("   ") == "unattended"
    assert normalize_approval_mode(None, default="allow") == "allow"
    assert normalize_approval_mode("   ", default="allow") == "allow"
    # 有值但非法（含所有非字符串脏值）不能落到最松的新默认值，显式回退到更安全的 ask。
    assert normalize_approval_mode("bogus") == "ask"
    assert normalize_approval_mode(False) == "ask"
    assert normalize_approval_mode(0) == "ask"
    assert normalize_approval_mode([]) == "ask"
    assert normalize_approval_mode({}) == "ask"
    assert normalize_approval_mode(_BlankStrObject()) == "ask"


def test_permission_options_from_task_config():
    assert permission_options_from_task_config({}) == {"approval_mode": "unattended"}
    assert permission_options_from_task_config({"approval_mode": "ask"}) == {"approval_mode": "ask"}
    assert permission_options_from_task_config(
        {"approval_mode": "unattended"}
    ) == {"approval_mode": "unattended"}


def test_resource_scope_and_dataset_ids_from_task_config():
    config = {
        "model": "deepseek-v3",
        "resource_scope": {
            "datasets": [{"id": "ds1", "name": "销售库"}],
            "knowledge_bases": [{"id": "kb1", "name": "制度库"}],
            "skills": [{"id": "skill-a", "name": "巡检", "scope": "personal"}],
            "mcp_tools": [{"id": "t1", "name": "search_x", "scope": "personal"}],
        },
    }
    scope = resource_scope_from_task_config(config)
    assert scope["datasets"][0]["id"] == "ds1"
    assert scope["skills"][0]["scope"] == "personal"
    assert knowledge_dataset_ids_from_scope(scope) == ["kb1"]
    assert metadata_dataset_ids_from_scope(scope) == ["ds1"]
    options = execution_options_from_task_config(config)
    assert options["model"] == "deepseek-v3"
    assert options["resource_scope"]["mcp_tools"][0]["name"] == "search_x"


def test_execution_options_from_task_config_includes_explicit_reasoning_overrides():
    options = execution_options_from_task_config(
        {
            "thinking_enable": False,
            "reasoning_effort": "high",
        }
    )

    assert options["thinking_enable"] is False
    assert "reasoning_effort" not in options

    enabled_options = execution_options_from_task_config(
        {
            "thinking_enable": True,
            "reasoning_effort": "high",
        }
    )
    assert enabled_options["thinking_enable"] is True
    assert enabled_options["reasoning_effort"] == "high"


def test_execution_options_from_task_config_ignores_invalid_reasoning_overrides():
    options = execution_options_from_task_config(
        {
            "thinking_enable": "false",
            "reasoning_effort": "turbo",
        }
    )

    assert "thinking_enable" not in options
    assert "reasoning_effort" not in options


def test_merge_execution_options_into_config_clears_empty_scope():
    merged = merge_execution_options_into_config(
        {"notification_channels": ["portal"], "resource_scope": {"datasets": [{"id": "x", "name": "x"}]}},
        approval_mode="allow",
        model="",
        resource_scope={"datasets": [], "knowledge_bases": [], "skills": [], "mcp_tools": []},
    )
    assert merged["approval_mode"] == "allow"
    assert "model" not in merged
    assert "resource_scope" not in merged
    assert merged["notification_channels"] == ["portal"]


def test_normalize_temperature_bounds_and_rounding():
    assert normalize_temperature(None) is None
    assert normalize_temperature("") is None
    assert normalize_temperature("invalid") is None
    assert normalize_temperature(0.7) == 0.7
    assert normalize_temperature("0.25") == 0.25
    assert normalize_temperature(-0.5) == 0.0
    assert normalize_temperature(2.5) == 2.0
    assert normalize_temperature(1.054) == 1.05


def test_execution_options_from_task_config_includes_temperature():
    options = execution_options_from_task_config({"model": "qwen3.6", "temperature": 0.2})
    assert options["model"] == "qwen3.6"
    assert options["temperature"] == 0.2

    # 非法温度不注入
    invalid_options = execution_options_from_task_config({"model": "qwen3.6", "temperature": "not_a_number"})
    assert "temperature" not in invalid_options


def test_merge_execution_options_into_config_supports_temperature():
    merged = merge_execution_options_into_config(
        {"model": "gpt-4o"},
        temperature=0.75,
    )
    assert merged["temperature"] == 0.75

    # 传入 None 清空
    cleared = merge_execution_options_into_config(
        {"model": "gpt-4o", "temperature": 0.75},
        temperature=None,
    )
    # 当 temperature 未传（None）时保留原有值或不变更
    assert cleared["temperature"] == 0.75
