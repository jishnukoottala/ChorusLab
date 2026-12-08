"""Aggregate spend ceilings: accounting rules (pure) and the SQL that feeds them (real SQLite)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from research_team.core.spend import SpendStatus, SpendWindow
from research_team.persistence.models import RunRecord
from research_team.persistence.repository import RunRepository, create_engine
from tests.migrations_util import migrate

NOW = datetime.now(UTC)


def window(committed: float, ceiling: float = 10.0) -> SpendWindow:
    return SpendWindow("test", committed_usd=committed, ceiling_usd=ceiling)


# --- pure accounting ---------------------------------------------------------------------


def test_a_run_is_admitted_only_if_committed_plus_its_cap_fits() -> None:
    assert window(9.5).admits(0.5)
    assert not window(9.51).admits(0.5)
    assert window(0.0, ceiling=0.3).admits(0.3)


def test_float_noise_does_not_trip_the_ceiling() -> None:
    assert window(0.1 + 0.2, ceiling=0.6).admits(0.3)  # 0.1 + 0.2 + 0.3 is 0.6000000000000001 in floats


def test_remaining_never_goes_negative() -> None:
    assert window(12.0).remaining_usd == 0.0
    assert window(4.0).remaining_usd == pytest.approx(6.0)


def test_the_tighter_window_is_reported_first() -> None:
    status = SpendStatus(daily=window(1.0, ceiling=1.2), monthly=window(1.0, ceiling=1.2))
    blocked = status.blocking_window(0.5)
    assert blocked is status.daily, "daily is checked first, so its message is the one the user sees"
    assert SpendStatus(daily=window(0.0), monthly=window(0.0)).blocking_window(0.5) is None
    only_monthly = SpendStatus(daily=window(0.0), monthly=window(9.9))
    assert only_monthly.blocking_window(0.5) is only_monthly.monthly


# --- repository SQL ----------------------------------------------------------------------


@pytest.fixture
async def repo(tmp_path: Path) -> AsyncIterator[RunRepository]:
    url = f"sqlite+aiosqlite:///{tmp_path}/spend.db"
    await asyncio.to_thread(migrate, url)
    engine = create_engine(url)
    yield RunRepository(engine)
    await engine.dispose()


async def add_run(repo: RunRepository, run_id: str, *, status: str, cost: float, cap: float = 0.5,
                  age: timedelta = timedelta(0)) -> None:
    await repo.create(RunRecord(
        id=run_id, topic="t", mode="multi", status=status, owner="o", require_plan_approval=False,
        limits={"max_cost_usd": cap}, steps=0, tokens_in=0, tokens_out=0, cost_usd=cost,
        created_at=NOW - age,
    ))


async def test_finished_runs_count_at_actual_cost_inside_the_window_only(repo: RunRepository) -> None:
    await add_run(repo, "recent", status="completed", cost=1.25, age=timedelta(hours=1))
    await add_run(repo, "failed", status="failed", cost=0.25, age=timedelta(hours=2))
    await add_run(repo, "old", status="completed", cost=100.0, age=timedelta(hours=30))
    assert await repo.committed_cost(NOW - timedelta(hours=24)) == pytest.approx(1.5)
    assert await repo.committed_cost(NOW - timedelta(days=30)) == pytest.approx(101.5)


async def test_in_flight_runs_count_at_their_cap_not_their_recorded_cost(repo: RunRepository) -> None:
    await add_run(repo, "pending", status="pending", cost=0.0, cap=0.5)
    await add_run(repo, "running", status="running", cost=0.1, cap=0.4)  # e.g. a resumed run with partial spend
    assert await repo.committed_cost(NOW - timedelta(hours=24)) == pytest.approx(0.9)


async def test_in_flight_runs_count_even_when_older_than_the_window(repo: RunRepository) -> None:
    await add_run(repo, "stuck", status="running", cost=0.0, cap=0.5, age=timedelta(days=45))
    assert await repo.committed_cost(NOW - timedelta(hours=24)) == pytest.approx(0.5)


async def test_an_empty_database_commits_nothing(repo: RunRepository) -> None:
    assert await repo.committed_cost(NOW - timedelta(days=30)) == 0.0
