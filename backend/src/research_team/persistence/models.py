"""ORM models. Portable across SQLite (dev) and PostgreSQL (prod) (NFR-13).

LangGraph checkpoints are stored by LangGraph's own saver; these tables hold the
domain view (runs, trace events, final report) that the API and UI read.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PortableJSON = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class UserRecord(Base):
    """A person signed in through the frontend (GitHub). Token callers (API_TOKENS) have no row here."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # stable provider id, e.g. "gh:12345"
    login: Mapped[str | None] = mapped_column(String(39), nullable=True)  # display name; may change on GitHub
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RunRecord(Base):
    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_user_id_created_at", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    topic: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16))  # multi | single
    llm_provider: Mapped[str | None] = mapped_column(String(16), nullable=True)  # None = failover chain
    allow_domains: Mapped[list[str]] = mapped_column(PortableJSON, default=list)  # empty = any site (ADR-007)
    block_domains: Mapped[list[str]] = mapped_column(PortableJSON, default=list)
    status: Mapped[str] = mapped_column(String(32), index=True)
    owner: Mapped[str] = mapped_column(String(16), index=True)  # caller fingerprint (token, or signed-in person)
    # The signed-in person who started the run; None for token callers and for runs created before users existed.
    user_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("users.id", name="fk_runs_user_id_users"), nullable=True)
    require_plan_approval: Mapped[bool] = mapped_column(default=False)
    # What the report is for and who reads it (ADR-009 part C, FR-19). Stored now; used once intent is built (T-89).
    intent: Mapped[str] = mapped_column(String(24), default="general", server_default="general")
    audience: Mapped[str | None] = mapped_column(Text, nullable=True)
    writer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    limits: Mapped[dict[str, Any]] = mapped_column(PortableJSON)
    plan: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)
    report_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)  # sources, verdicts
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Credits (ADR-011): what has been debited for this run so far, in micro-USD. None = the run is not paid in
    # credits (an admin's or a token caller's, and every run from before credits existed).
    credits_settled_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RunEventRecord(Base):
    __tablename__ = "run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_run_events_run_seq"),
        Index("ix_run_events_run_seq", "run_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(48))
    agent: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(PortableJSON)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReportVersionRecord(Base):
    """Every report a run has produced (ADR-009): the first, then one per follow-up round. `runs.report_markdown` and
    `runs.result` keep holding the latest, so the run list and detail read one row."""

    __tablename__ = "report_versions"
    __table_args__ = (UniqueConstraint("run_id", "version", name="uq_report_versions_run_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(16))  # initial | followup
    request: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)  # the screened request
    report_markdown: Mapped[str] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(PortableJSON)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)  # the run's spend when this version was saved
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CreditLedgerRecord(Base):
    """Credits (ADR-011, T-113): an append-only ledger, never updated. A person's balance is the sum of their entries.
    Amounts are integer micro-USD (1 credit = 1 US cent = 10,000 micro-USD), so sums never drift."""

    __tablename__ = "credit_ledger"
    __table_args__ = (
        Index("ix_credit_ledger_user_id_created_at", "user_id", "created_at"),
        UniqueConstraint("idempotency_key", name="uq_credit_ledger_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id", name="fk_credit_ledger_user_id_users",
                                                                  ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))  # welcome, admin_load, admin_adjust, run_debit, refund, write_off
    amount_micro: Mapped[int] = mapped_column(BigInteger)  # grants positive, debits negative
    # A debit outlives its run: deleting a run (T-20) must never hand the credit back.
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("runs.id", name="fk_credit_ledger_run_id_runs", ondelete="SET NULL"), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(64), nullable=True)  # who made a manual entry; None = system
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)  # the admin's reason; never shown to users
    idempotency_key: Mapped[str] = mapped_column(String(96))  # unique: a retried settle or load writes once
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
