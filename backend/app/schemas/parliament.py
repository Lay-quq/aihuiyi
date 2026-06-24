from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class SessionCreate(BaseModel):
    original_question: str = Field(min_length=8, max_length=8000)
    agent_count: int = 7
    planned_rounds: int = 3
    budget_cents: int = 1200
    model_connection_id: str | None = None
    delegate_model_id: str | None = None
    chair_model_id: str | None = None
    preferences: dict[str, Any] = Field(default_factory=dict)

    @field_validator("agent_count")
    @classmethod
    def validate_agent_count(cls, value: int) -> int:
        if value < 4 or value > 21:
            raise ValueError("agent_count must be between 4 and 21")
        return value

    @field_validator("planned_rounds")
    @classmethod
    def validate_rounds(cls, value: int) -> int:
        if value < 1 or value > 9:
            raise ValueError("planned_rounds must be between 1 and 9")
        return value


class MotionConfirm(BaseModel):
    motion: str = Field(min_length=8, max_length=2000)
    preferences: dict[str, Any] = Field(default_factory=dict)


class EvidenceCreate(BaseModel):
    source_type: Literal["url", "text"]
    source_name: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=50000)
    source_url: str | None = None


class InterventionCreate(BaseModel):
    action_type: Literal[
        "continue",
        "add_question",
        "target_agent",
        "request_evidence",
        "fix_fact",
        "exclude_evidence",
        "extend_round",
        "pause",
        "resume",
        "early_vote",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


class SessionOut(BaseModel):
    id: str
    original_question: str
    motion: str | None
    status: str
    agent_count: int
    planned_rounds: int
    current_round: int
    budget_cents: int
    spent_cents: int
    model_connection_id: str | None
    delegate_model_id: str | None
    chair_model_id: str | None
    preferences: dict[str, Any]
    structured_motion: dict[str, Any]
    cost_by_stage: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class AgentOut(BaseModel):
    id: str
    name: str
    camp: str
    domain: str
    objective: str
    bias_to_avoid: list[str]
    evidence_standard: str
    initial_stance: str
    current_stance: str
    confidence: int
    status: str
    replacement_for_id: str | None
    avatar_key: str
    persona: dict[str, Any]
    skill_prompt: str

    model_config = {"from_attributes": True}


class EvidenceOut(BaseModel):
    id: str
    source_type: str
    source_name: str
    source_url: str | None
    evidence_code: str
    locator: dict[str, Any]
    content_hash: str
    content_summary: str
    credibility: int
    injection_risk: bool
    excluded: bool

    model_config = {"from_attributes": True}


class RoundOut(BaseModel):
    id: str
    number: int
    objective: str
    status: str
    idempotency_key: str
    workflow_epoch: int
    error_code: str | None
    last_error: str | None
    retry_count: int
    summary: dict[str, Any]

    model_config = {"from_attributes": True}


class VoteOut(BaseModel):
    agent_id: str
    vote: str
    confidence: int
    top_reasons: list[str]
    largest_uncertainty: str
    conditions_to_reverse_vote: list[str]
    sealed: bool

    model_config = {"from_attributes": True}


class ReportOut(BaseModel):
    id: str
    version: int
    first_paragraph: str
    markdown: str
    pdf_path: str | None

    model_config = {"from_attributes": True}


class ReplayOut(BaseModel):
    session: SessionOut
    agents: list[AgentOut]
    evidence: list[EvidenceOut]
    rounds: list[dict[str, Any]]
    votes: list[VoteOut]
    report: ReportOut | None


class SessionReviewOut(BaseModel):
    id: str
    original_question: str
    motion: str | None
    status: str
    agent_count: int
    planned_rounds: int
    current_round: int
    created_at: str
    report_id: str
    report_created_at: str
    first_paragraph: str
