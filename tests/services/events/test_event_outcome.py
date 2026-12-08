from types import SimpleNamespace

from app.services.events.event_outcome import build_event_outcome


def _ev(**kwargs):
    defaults = dict(
        id="evt-1",
        source_key="shop",
        status="queued",
        route_hits=["route-a"],
        dispatch=None,
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_queued_outcome_shape():
    out = build_event_outcome(_ev())
    assert out["event"] == "evt-1"
    assert out["routed"] == ["route-a"]
    assert out["paused"] == []
    assert out["runs"][0]["state"] == "queued"
    assert out["runs"][0]["output"] is None
    assert out["runs"][0]["error"] is None
    assert out["runs"][0]["finishedAt"] is None
    assert out["runs"][0]["events"] is None


def test_done_includes_output():
    out = build_event_outcome(
        _ev(
            status="dispatched",
            dispatch={
                "route_id": "route-a",
                "run_id": "tr-1",
                "output": "整理完了",
                "finished_at": "2026-11-19T04:00:00Z",
                "attempts": 1,
            },
        )
    )
    run = out["runs"][0]
    assert run["state"] == "done"
    assert run["output"] == "整理完了"
    assert run["finishedAt"] == "2026-11-19T04:00:00Z"
    assert run["events"] == []
    assert run["error"] is None
    assert run["attempts"] == 1
    assert run["rule"] == "route-a"
    assert run["run"] == "tr-1"


def test_done_output_prefers_full_content_over_truncated_legacy_summary():
    full = '{"decision":"pass","headline":"' + ("很长" * 1200) + '","source":{"request_id":"1"}}'
    truncated = full[:2000]
    assert len(truncated) < len(full)
    out = build_event_outcome(
        _ev(
            status="dispatched",
            dispatch={
                "route_id": "route-a",
                "run_id": "tr-full",
                "summary": truncated,
                "content": full,
                "finished_at": "2026-11-19T04:00:00Z",
                "attempts": 1,
            },
        )
    )
    output = out["runs"][0]["output"]
    assert output is not None
    assert len(output) >= len(full) - 20  # 可紧凑化，但不得截断丢尾
    assert '"decision":"pass"' in output.replace(" ", "")
    # 门户可直接 json.loads
    import json

    data = json.loads(output)
    assert data["decision"] == "pass"


def test_done_output_strips_markdown_fence_to_pure_json():
    fenced = '说明一下\n```json\n{"decision":"pass","source":{"request_id":"9"}}\n```\n完'
    out = build_event_outcome(
        _ev(
            status="dispatched",
            dispatch={
                "route_id": "route-a",
                "run_id": "tr-fence",
                "summary": fenced,
                "content": fenced,
                "attempts": 1,
            },
        )
    )
    import json

    data = json.loads(out["runs"][0]["output"])
    assert data["decision"] == "pass"
    assert data["source"]["request_id"] == "9"


def test_failed_maps_to_cancelled():
    out = build_event_outcome(
        _ev(
            status="failed",
            dispatch={
                "route_id": "r1",
                "run_id": "t",
                "error": "网络断了",
                "attempts": 3,
                "finished_at": "2026-11-19T05:00:00Z",
            },
        )
    )
    run = out["runs"][0]
    assert run["state"] == "cancelled"
    assert run["error"] == "网络断了"
    assert run["output"] is None


def test_dispatching_maps_to_running_not_queued():
    """执行中对外为 running，禁止伪装成 queued。"""
    out = build_event_outcome(
        _ev(
            status="dispatching",
            dispatch={"route_id": "route-a", "attempts": 1},
        )
    )
    run = out["runs"][0]
    assert run["state"] == "running"
    assert run["output"] is None
    assert run["error"] is None