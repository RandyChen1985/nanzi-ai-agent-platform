"""Pure helpers for event-dispatch dynamic concurrency (no Redis/DB)."""

from __future__ import annotations

import pytest

from app.services.events import dispatch_concurrency as dc

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _default_dispatch_concurrency_env(monkeypatch):
    monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "1")
    monkeypatch.setenv("EVENT_DISPATCH_CONCURRENCY_MAX", "4")
    monkeypatch.setenv("EVENT_DISPATCH_SCALE_STEP", "2")
    monkeypatch.setenv("EVENT_DISPATCH_IDLE_DOWNGRADE_SEC", "30")


class TestDesiredFromQueue:
    @pytest.mark.parametrize(
        "queue_len, in_flight, expected",
        [
            (0, 0, 1),  # 空闲保留取队槽
            (1, 0, 1),  # 仅 1 条排队 → 开 1 路领走
            (1, 1, 2),  # 1 在飞 + 1 排队 → 必须开第 2 路（旧公式错成 1）
            (2, 1, 3),
            (3, 1, 4),
            (10, 2, 4),  # 封顶
            (0, 2, 2),
        ],
    )
    def test_dynamic_covers_queue_plus_in_flight(
        self, queue_len, in_flight, expected
    ):
        assert dc.desired_from_queue(queue_len, in_flight=in_flight) == expected

    def test_dynamic_off_returns_max(self, monkeypatch):
        monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "0")
        assert dc.desired_from_queue(0) == 4
        assert dc.desired_from_queue(100, in_flight=0) == 4

    def test_max_clamped_at_least_one(self, monkeypatch):
        monkeypatch.setenv("EVENT_DISPATCH_CONCURRENCY_MAX", "0")
        assert dc.desired_from_queue(0) >= 1


class TestComputeTargetConcurrency:
    def test_queue_empty_keeps_default(self):
        assert (
            dc.compute_target_concurrency(
                0, current_target=1, in_flight=0, idle_seconds=0
            )
            == 1
        )

    def test_one_running_one_queued_opens_second_slot(self):
        """有空闲上限时，不得把第二条饿在排队里。"""
        assert (
            dc.compute_target_concurrency(
                1, current_target=1, in_flight=1, idle_seconds=0
            )
            == 2
        )

    def test_scale_up_immediately_with_backlog(self):
        assert (
            dc.compute_target_concurrency(
                3, current_target=1, in_flight=0, idle_seconds=0
            )
            == 3
        )

    def test_scale_up_capped_at_max(self):
        assert (
            dc.compute_target_concurrency(
                100, current_target=2, in_flight=0, idle_seconds=0
            )
            == 4
        )

    def test_no_downgrade_when_queue_nonempty(self):
        assert (
            dc.compute_target_concurrency(
                2, current_target=4, in_flight=0, idle_seconds=60
            )
            == 4
        )

    def test_idle_downgrade_at_most_one_per_tick(self):
        assert (
            dc.compute_target_concurrency(
                0, current_target=4, in_flight=0, idle_seconds=30
            )
            == 3
        )

    def test_idle_downgrade_requires_idle_threshold(self):
        assert (
            dc.compute_target_concurrency(
                0, current_target=4, in_flight=0, idle_seconds=29
            )
            == 4
        )

    def test_idle_downgrade_blocked_when_in_flight_fills_target(self):
        assert (
            dc.compute_target_concurrency(
                0, current_target=4, in_flight=4, idle_seconds=60
            )
            == 4
        )

    def test_idle_downgrade_allowed_when_in_flight_below_target(self):
        assert (
            dc.compute_target_concurrency(
                0, current_target=4, in_flight=3, idle_seconds=30
            )
            == 3
        )

    def test_dynamic_off_fixed_max(self, monkeypatch):
        monkeypatch.setenv("EVENT_DISPATCH_DYNAMIC", "off")
        assert (
            dc.compute_target_concurrency(
                0, current_target=1, in_flight=0, idle_seconds=0
            )
            == 4
        )
        assert (
            dc.compute_target_concurrency(
                100, current_target=1, in_flight=0, idle_seconds=0
            )
            == 4
        )
