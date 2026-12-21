"""Engine/session setup + repository (the only module issuing SQL)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, and_, event, func, or_, select, text, update
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import ConnectionPoolEntry

from research_team.core.context import TraceEvent
from research_team.persistence.models import (
    CreditLedgerRecord,
    ReportVersionRecord,
    RunEventRecord,
    RunRecord,
    UserRecord,
)

ACTIVE_STATUSES = ("pending", "running")
MICRO = 1_000_000  # micro-USD per USD


def to_micro(usd: float) -> int:
    return round(usd * MICRO)


def _mine(owner: str | None, user_id: str | None) -> list[ColumnElement[bool]]:
    """Which runs a caller may see: the one ownership rule for listing, reading and spend (T-44).

    A signed-in person sees the runs recorded under their user id, plus their runs from before the users table
    existed (user_id NULL, matched by their owner fingerprint). A token caller sees only token runs with its own
    fingerprint, never a signed-in person's. Neither given means everyone's (internal use only).
    """
    if user_id is not None:
        return [or_(RunRecord.user_id == user_id, and_(RunRecord.user_id.is_(None), RunRecord.owner == owner))]
    if owner is not None:
        return [RunRecord.owner == owner, RunRecord.user_id.is_(None)]
    return []


def create_engine(database_url: str) -> AsyncEngine:
    if database_url.startswith("sqlite"):
        path = database_url.split("///", 1)[-1]
        if path and path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_async_engine(database_url, connect_args={"timeout": 30})

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn: DBAPIConnection, _: ConnectionPoolEntry) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    return create_async_engine(database_url, pool_pre_ping=True, pool_size=10, max_overflow=10)


class RunRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def ping(self) -> bool:
        async with self._engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True

    async def create(self, run: RunRecord) -> RunRecord:
        async with self._sessions.begin() as session:
            session.add(run)
        return run

    async def touch_user(self, user_id: str, login: str | None) -> None:
        """Record that a signed-in person is active: create their row, or refresh their login and last-seen time."""
        now = datetime.now(UTC)
        for attempt in range(2):  # a concurrent first insert from another process loses the race once, then updates
            try:
                async with self._sessions.begin() as session:
                    user = await session.get(UserRecord, user_id)
                    if user is None:
                        session.add(UserRecord(id=user_id, login=login, created_at=now, last_seen_at=now))
                    else:
                        user.last_seen_at = now
                        if login is not None:
                            user.login = login
                return
            except IntegrityError:
                if attempt:
                    raise

    async def get_user(self, user_id: str) -> UserRecord | None:
        async with self._sessions() as session:
            return await session.get(UserRecord, user_id)

    async def get(self, run_id: str) -> RunRecord | None:
        async with self._sessions() as session:
            return await session.get(RunRecord, run_id)

    async def get_owned(self, run_id: str, owner: str, user_id: str | None) -> RunRecord | None:
        """The run, only if this caller may see it (same rule as `list`)."""
        async with self._sessions() as session:
            return await session.scalar(select(RunRecord).where(RunRecord.id == run_id, *_mine(owner, user_id)))

    async def list(
        self, limit: int, offset: int, owner: str | None = None, user_id: str | None = None
    ) -> tuple[Sequence[RunRecord], int]:
        """Newest first, restricted to what the caller may see (see `_mine`); no caller means everyone's."""
        mine = _mine(owner, user_id)
        async with self._sessions() as session:
            total = await session.scalar(select(func.count()).select_from(RunRecord).where(*mine)) or 0
            rows = await session.scalars(
                select(RunRecord).where(*mine).order_by(RunRecord.created_at.desc()).limit(limit).offset(offset)
            )
            return rows.all(), total

    async def update(self, run_id: str, **fields: Any) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                update(RunRecord).where(RunRecord.id == run_id)
                .values(**fields, updated_at=datetime.now(UTC))
            )

    async def append_event(self, run_id: str, seq: int, ev: TraceEvent) -> RunEventRecord:
        record = RunEventRecord(
            run_id=run_id, seq=seq, type=ev.type, agent=ev.agent, payload=ev.payload,
            tokens_in=ev.tokens_in, tokens_out=ev.tokens_out, cost_usd=ev.cost_usd, created_at=ev.ts,
        )
        async with self._sessions.begin() as session:
            session.add(record)
        return record

    async def events_after(self, run_id: str, after_seq: int) -> Sequence[RunEventRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(RunEventRecord)
                .where(RunEventRecord.run_id == run_id, RunEventRecord.seq > after_seq)
                .order_by(RunEventRecord.seq)
            )
            return rows.all()

    async def last_event(self, run_id: str, event_type: str) -> RunEventRecord | None:
        async with self._sessions() as session:
            return await session.scalar(
                select(RunEventRecord).where(RunEventRecord.run_id == run_id, RunEventRecord.type == event_type)
                .order_by(RunEventRecord.seq.desc()).limit(1))

    async def count_events(self, run_id: str, event_type: str) -> int:
        async with self._sessions() as session:
            value = await session.scalar(select(func.count()).select_from(RunEventRecord).where(
                RunEventRecord.run_id == run_id, RunEventRecord.type == event_type))
            return int(value or 0)

    async def ids_with_status(self, status: str) -> Sequence[str]:
        async with self._sessions() as session:
            return (await session.scalars(select(RunRecord.id).where(RunRecord.status == status))).all()

    async def update_if_status(self, run_id: str, expected: str, **fields: Any) -> bool:
        """Compare-and-set on the status: False if the run moved on in the meantime (for example, it was approved)."""
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(RunRecord).where(RunRecord.id == run_id, RunRecord.status == expected)
                .values(**fields, updated_at=datetime.now(UTC)))
            return bool(getattr(result, "rowcount", 0))

    async def add_version(self, version: ReportVersionRecord) -> ReportVersionRecord:
        """Save a report version. The caller numbers it (one run writes at a time; the unique key is the backstop)."""
        async with self._sessions.begin() as session:
            session.add(version)
        return version

    async def versions(self, run_id: str) -> Sequence[ReportVersionRecord]:
        """A run's report versions, oldest first."""
        async with self._sessions() as session:
            rows = await session.scalars(select(ReportVersionRecord).where(ReportVersionRecord.run_id == run_id)
                                         .order_by(ReportVersionRecord.version))
            return rows.all()

    async def get_version(self, run_id: str, version: int) -> ReportVersionRecord | None:
        async with self._sessions() as session:
            return await session.scalar(select(ReportVersionRecord).where(
                ReportVersionRecord.run_id == run_id, ReportVersionRecord.version == version))

    async def max_seq(self, run_id: str) -> int:
        async with self._sessions() as session:
            value = await session.scalar(
                select(func.max(RunEventRecord.seq)).where(RunEventRecord.run_id == run_id))
            return int(value or 0)

    async def committed_cost(self, since: datetime, owner: str | None = None, user_id: str | None = None) -> float:
        """Spend to count against an aggregate ceiling (T-19), or against one caller's ceiling when given (the runs
        that caller may see, so a signed-in person is counted by user id).

        Finished runs created since `since` count at their actual cost. Runs still in flight count at their
        per-run cap (their real cost is only written when they end), whatever their age.
        """
        mine = _mine(owner, user_id)
        async with self._sessions() as session:
            finished = await session.scalar(
                select(func.coalesce(func.sum(RunRecord.cost_usd), 0.0)).where(
                    RunRecord.created_at >= since, RunRecord.status.not_in(ACTIVE_STATUSES), *mine)
            )
            in_flight = await session.scalars(
                select(RunRecord.limits).where(RunRecord.status.in_(ACTIVE_STATUSES), *mine))
            caps = sum(float(limits.get("max_cost_usd", 0.0)) for limits in in_flight)
        return float(finished or 0.0) + caps

    async def mark_orphaned_runs_interrupted(self) -> int:
        """On startup, runs left 'running' by a crashed process become resumable (FR-08)."""
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(RunRecord).where(RunRecord.status.in_(ACTIVE_STATUSES))
                .values(status="interrupted", updated_at=datetime.now(UTC))
            )
            return int(getattr(result, "rowcount", 0) or 0)

    # --- credits (ADR-011) -------------------------------------------------------------------

    async def add_credit(self, user_id: str, kind: str, amount_micro: int, key: str, *, run_id: str | None = None,
                         actor: str | None = None, note: str | None = None) -> bool:
        """Write one ledger entry. False if an entry with this idempotency key already exists (nothing is written)."""
        try:
            async with self._sessions.begin() as session:
                session.add(CreditLedgerRecord(user_id=user_id, kind=kind, amount_micro=amount_micro, run_id=run_id,
                                               actor=actor, note=note, idempotency_key=key))
            return True
        except IntegrityError:
            return False

    async def credit_balance(self, user_id: str) -> int:
        async with self._sessions() as session:
            value = await session.scalar(select(func.coalesce(func.sum(CreditLedgerRecord.amount_micro), 0))
                                         .where(CreditLedgerRecord.user_id == user_id))
            return int(value or 0)

    async def credits_reserved(self, user_id: str) -> int:
        """What a person's runs in flight may still spend: each paid run's cap minus what was already debited for it."""
        async with self._sessions() as session:
            rows = await session.execute(select(RunRecord.limits, RunRecord.credits_settled_micro).where(
                RunRecord.user_id == user_id, RunRecord.status.in_(ACTIVE_STATUSES),
                RunRecord.credits_settled_micro.is_not(None)))
            return sum(max(0, to_micro(float(limits.get("max_cost_usd", 0.0))) - int(settled))
                       for limits, settled in rows.all())

    async def find_user(self, who: str) -> UserRecord | None:
        """A person by id (`gh:<id>`) or by GitHub login (case-insensitive)."""
        async with self._sessions() as session:
            if who.startswith("gh:"):
                return await session.get(UserRecord, who)
            return await session.scalar(select(UserRecord).where(func.lower(UserRecord.login) == who.lower()))

    async def list_users(self) -> Sequence[UserRecord]:
        async with self._sessions() as session:
            return (await session.scalars(select(UserRecord).order_by(UserRecord.created_at))).all()

    async def credit_entries(self, user_id: str, limit: int = 50) -> Sequence[CreditLedgerRecord]:
        async with self._sessions() as session:
            rows = await session.scalars(select(CreditLedgerRecord).where(CreditLedgerRecord.user_id == user_id)
                                         .order_by(CreditLedgerRecord.id.desc()).limit(limit))
            return rows.all()

    async def settle_run_credits(self, run_id: str, refund: bool) -> None:
        """Debit a paid run for what it spent since the last settle, in one transaction with moving its marker.

        The balance never goes below zero: an overshoot past it is written off (the house absorbs it). With `refund`
        (a failed run, our fault), everything debited for the run is handed back. Idempotent per amount.
        """
        try:
            await self._settle(run_id, refund)
        except IntegrityError:  # a concurrent settle of the same amount already wrote it
            return

    async def _settle(self, run_id: str, refund: bool) -> None:
        async with self._sessions.begin() as session:
            run = await session.get(RunRecord, run_id, with_for_update=True)
            if run is None or run.user_id is None or run.credits_settled_micro is None:
                return
            spent, settled = to_micro(run.cost_usd), int(run.credits_settled_micro)
            delta = spent - settled
            if delta > 0:
                balance = int(await session.scalar(
                    select(func.coalesce(func.sum(CreditLedgerRecord.amount_micro), 0))
                    .where(CreditLedgerRecord.user_id == run.user_id)) or 0)
                session.add(CreditLedgerRecord(user_id=run.user_id, kind="run_debit", amount_micro=-delta,
                                               run_id=run_id, idempotency_key=f"debit:{run_id}:{spent}"))
                if (short := delta - max(0, balance)) > 0:
                    session.add(CreditLedgerRecord(user_id=run.user_id, kind="write_off",
                                                   amount_micro=min(short, delta), run_id=run_id,
                                                   idempotency_key=f"writeoff:{run_id}:{spent}"))
                run.credits_settled_micro = spent
            if refund:
                debited = -int(await session.scalar(
                    select(func.coalesce(func.sum(CreditLedgerRecord.amount_micro), 0)).where(
                        CreditLedgerRecord.run_id == run_id,
                        CreditLedgerRecord.kind.in_(("run_debit", "write_off", "refund")))) or 0)
                if debited > 0:
                    session.add(CreditLedgerRecord(user_id=run.user_id, kind="refund", amount_micro=debited,
                                                   run_id=run_id, idempotency_key=f"refund:{run_id}:{spent}"))
