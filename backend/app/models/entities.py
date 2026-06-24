from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.core.database import Base


JsonType = JSON().with_variant(JSONB, "postgresql")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def utcnow() -> datetime:
    return datetime.now(UTC)


class SessionStatus(StrEnum):
    CREATED = "CREATED"
    MOTION_FRAMED = "MOTION_FRAMED"
    MOTION_CONFIRMED = "MOTION_CONFIRMED"
    EVIDENCE_READY = "EVIDENCE_READY"
    ROSTER_CREATED = "ROSTER_CREATED"
    ROUND_RUNNING = "ROUND_RUNNING"
    ROUND_REVIEW = "ROUND_REVIEW"
    USER_DECISION = "USER_DECISION"
    VOTING = "VOTING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_FINAL = "FAILED_FINAL"


class Camp(StrEnum):
    SUPPORT = "support"
    OPPOSITION = "opposition"
    CHAIR = "chair"


class VoteChoice(StrEnum):
    SUPPORT = "support"
    OPPOSE = "oppose"


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("user"))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(120))
    organization: Mapped[str] = mapped_column(String(120), default="default")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelConnection(Base):
    __tablename__ = "model_connections"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("modelconn"))
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(40), ForeignKey("users.id"), nullable=True)
    provider_type: Mapped[str] = mapped_column(String(80), default="openai_compatible")
    display_name: Mapped[str] = mapped_column(String(160))
    base_url: Mapped[str] = mapped_column(Text)
    encrypted_api_key: Mapped[str] = mapped_column(Text)
    key_last_four: Mapped[str] = mapped_column(String(8))
    encryption_version: Mapped[str] = mapped_column(String(40), default="local-fernet-v1")
    is_temporary: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(40), default="untested")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    default_model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    models: Mapped[list["ModelDefinition"]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )


class ModelDefinition(Base):
    __tablename__ = "model_definitions"
    __table_args__ = (
        UniqueConstraint(
            "model_connection_id", "provider_model_id", name="uq_model_definition_connection_model"
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("modeldef"))
    model_connection_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("model_connections.id"), index=True
    )
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    provider_model_id: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(200))
    supports_stream: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_json_schema: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_json_object: Mapped[bool] = mapped_column(Boolean, default=True)
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_thinking: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_temperature: Mapped[bool] = mapped_column(Boolean, default=True)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    capability_probe_result: Mapped[dict] = mapped_column(JsonType, default=dict)
    capability_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    connection: Mapped[ModelConnection] = relationship(back_populates="models")


class ParliamentSession(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("session"))
    owner_id: Mapped[str | None] = mapped_column(String(40), ForeignKey("users.id"), nullable=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    original_question: Mapped[str] = mapped_column(Text)
    motion: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[SessionStatus] = mapped_column(Enum(SessionStatus), default=SessionStatus.CREATED)
    previous_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    agent_count: Mapped[int] = mapped_column(Integer, default=7)
    planned_rounds: Mapped[int] = mapped_column(Integer, default=3)
    current_round: Mapped[int] = mapped_column(Integer, default=0)
    workflow_epoch: Mapped[int] = mapped_column(Integer, default=0)
    max_rounds: Mapped[int] = mapped_column(Integer, default=9)
    budget_cents: Mapped[int] = mapped_column(Integer, default=1200)
    spent_cents: Mapped[int] = mapped_column(Integer, default=0)
    model_connection_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("model_connections.id"), nullable=True
    )
    delegate_model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    chair_model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    preferences: Mapped[dict] = mapped_column(JsonType, default=dict)
    structured_motion: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    agents: Mapped[list["Agent"]] = relationship(back_populates="session", cascade="all, delete-orphan")
    evidence_items: Mapped[list["EvidenceItem"]] = relationship(back_populates="session", cascade="all, delete-orphan")
    rounds: Mapped[list["Round"]] = relationship(back_populates="session", cascade="all, delete-orphan")
    votes: Mapped[list["Vote"]] = relationship(back_populates="session", cascade="all, delete-orphan")
    reports: Mapped[list["Report"]] = relationship(back_populates="session", cascade="all, delete-orphan")


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("agent"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    name: Mapped[str] = mapped_column(String(120))
    camp: Mapped[Camp] = mapped_column(Enum(Camp))
    domain: Mapped[str] = mapped_column(String(120))
    objective: Mapped[str] = mapped_column(Text)
    bias_to_avoid: Mapped[list[str]] = mapped_column(JsonType, default=list)
    evidence_standard: Mapped[str] = mapped_column(Text)
    initial_stance: Mapped[str] = mapped_column(String(40))
    current_stance: Mapped[str] = mapped_column(String(40))
    confidence: Mapped[int] = mapped_column(Integer, default=60)
    status: Mapped[str] = mapped_column(String(40), default="active")
    replacement_for_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    avatar_key: Mapped[str] = mapped_column(String(80), default="persona-01")
    persona: Mapped[dict] = mapped_column(JsonType, default=dict)
    skill_prompt: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[ParliamentSession] = relationship(back_populates="agents")


class EvidenceItem(Base):
    __tablename__ = "evidence_items"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("evidence"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    source_type: Mapped[str] = mapped_column(String(40))
    source_name: Mapped[str] = mapped_column(String(500))
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_code: Mapped[str] = mapped_column(String(80), index=True, default="")
    locator: Mapped[dict] = mapped_column(JsonType, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    content_summary: Mapped[str] = mapped_column(Text)
    raw_excerpt: Mapped[str] = mapped_column(Text, default="")
    credibility: Mapped[int] = mapped_column(Integer, default=60)
    injection_risk: Mapped[bool] = mapped_column(Boolean, default=False)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[ParliamentSession] = relationship(back_populates="evidence_items")


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (UniqueConstraint("session_id", "number", name="uq_round_session_number"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("round"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    number: Mapped[int] = mapped_column(Integer)
    objective: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), default="completed")
    idempotency_key: Mapped[str] = mapped_column(String(160), index=True, default="")
    workflow_epoch: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[dict] = mapped_column(JsonType, default=dict)

    session: Mapped[ParliamentSession] = relationship(back_populates="rounds")
    statements: Mapped[list["AgentStatement"]] = relationship(back_populates="round", cascade="all, delete-orphan")


class AgentStatement(Base):
    __tablename__ = "agent_statements"
    __table_args__ = (UniqueConstraint("round_id", "agent_id", name="uq_statement_round_agent"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("statement"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    round_id: Mapped[str] = mapped_column(String(40), ForeignKey("rounds.id"), index=True)
    agent_id: Mapped[str] = mapped_column(String(40), ForeignKey("agents.id"), index=True)
    camp: Mapped[Camp] = mapped_column(Enum(Camp))
    context_snapshot_id: Mapped[str] = mapped_column(String(80), index=True, default="")
    context_hash: Mapped[str] = mapped_column(String(64), default="")
    structured_output: Mapped[dict] = mapped_column(JsonType, default=dict)
    public_statement: Mapped[str] = mapped_column(Text)
    stance_changed: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[int] = mapped_column(Integer, default=60)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    round: Mapped[Round] = relationship(back_populates="statements")


class Intervention(Base):
    __tablename__ = "interventions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("intervention"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    action_type: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Vote(Base):
    __tablename__ = "votes"
    __table_args__ = (UniqueConstraint("session_id", "agent_id", name="uq_vote_session_agent"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("vote"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    agent_id: Mapped[str] = mapped_column(String(40), ForeignKey("agents.id"), index=True)
    vote: Mapped[VoteChoice] = mapped_column(Enum(VoteChoice))
    confidence: Mapped[int] = mapped_column(Integer)
    top_reasons: Mapped[list[str]] = mapped_column(JsonType, default=list)
    largest_uncertainty: Mapped[str] = mapped_column(Text)
    conditions_to_reverse_vote: Mapped[list[str]] = mapped_column(JsonType, default=list)
    sealed: Mapped[bool] = mapped_column(Boolean, default=True)
    sealed_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    revealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), index=True, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[ParliamentSession] = relationship(back_populates="votes")


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("report"))
    session_id: Mapped[str] = mapped_column(String(40), ForeignKey("sessions.id"), index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    first_paragraph: Mapped[str] = mapped_column(Text)
    markdown: Mapped[str] = mapped_column(Text)
    pdf_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    generation_log: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped[ParliamentSession] = relationship(back_populates="reports")


class ModelCall(Base):
    __tablename__ = "model_calls"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_model_call_idempotency_key"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("call"))
    session_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    purpose: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(120))
    prompt_version: Mapped[str] = mapped_column(String(80), default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)
    reserved_cents: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), index=True, default="")
    context_snapshot_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    context_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("audit"))
    session_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    organization_id: Mapped[str] = mapped_column(String(120), default="default", index=True)
    actor_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    action: Mapped[str] = mapped_column(String(120))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
