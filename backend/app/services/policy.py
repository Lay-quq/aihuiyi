from app.models.entities import ParliamentSession, SessionStatus


ROUND_OBJECTIVES = {
    1: ["opening_rebuttal_closing"],
    2: ["opening_evidence", "rebuttal_closing"],
    3: ["opening", "cross_examination", "closing"],
    4: ["opening", "evidence_review", "cross_examination", "closing"],
    5: ["opening", "evidence_review", "cross_examination", "risk_scenarios", "closing"],
    6: ["opening", "evidence_review", "cross_examination", "risk_scenarios", "alternatives", "closing"],
    7: [
        "opening",
        "evidence_review",
        "cross_examination",
        "assumption_attack",
        "risk_scenarios",
        "strongest_rebuttal",
        "closing",
    ],
    8: [
        "opening",
        "evidence_review",
        "cross_examination",
        "assumption_attack",
        "risk_scenarios",
        "alternatives",
        "stance_revision",
        "closing",
    ],
    9: [
        "opening",
        "evidence_review",
        "cross_examination",
        "assumption_attack",
        "risk_scenarios",
        "alternatives",
        "strongest_rebuttal",
        "stance_revision",
        "closing",
    ],
}


ALLOWED_TRANSITIONS = {
    SessionStatus.CREATED: {SessionStatus.MOTION_FRAMED, SessionStatus.PAUSED},
    SessionStatus.MOTION_FRAMED: {SessionStatus.MOTION_CONFIRMED, SessionStatus.PAUSED},
    SessionStatus.MOTION_CONFIRMED: {
        SessionStatus.EVIDENCE_READY,
        SessionStatus.ROSTER_CREATED,
        SessionStatus.PAUSED,
    },
    SessionStatus.EVIDENCE_READY: {SessionStatus.ROSTER_CREATED, SessionStatus.PAUSED},
    SessionStatus.ROSTER_CREATED: {SessionStatus.ROUND_RUNNING, SessionStatus.PAUSED},
    SessionStatus.ROUND_RUNNING: {SessionStatus.ROUND_REVIEW, SessionStatus.FAILED_RETRYABLE},
    SessionStatus.ROUND_REVIEW: {
        SessionStatus.USER_DECISION,
        SessionStatus.ROUND_RUNNING,
        SessionStatus.VOTING,
        SessionStatus.PAUSED,
    },
    SessionStatus.USER_DECISION: {SessionStatus.ROUND_RUNNING, SessionStatus.VOTING, SessionStatus.PAUSED},
    SessionStatus.VOTING: {SessionStatus.REPORTING, SessionStatus.FAILED_RETRYABLE},
    SessionStatus.REPORTING: {SessionStatus.COMPLETED, SessionStatus.FAILED_RETRYABLE},
    SessionStatus.FAILED_RETRYABLE: {SessionStatus.ROUND_RUNNING, SessionStatus.VOTING, SessionStatus.REPORTING},
    SessionStatus.PAUSED: {
        SessionStatus.CREATED,
        SessionStatus.MOTION_FRAMED,
        SessionStatus.MOTION_CONFIRMED,
        SessionStatus.EVIDENCE_READY,
        SessionStatus.ROSTER_CREATED,
        SessionStatus.ROUND_REVIEW,
        SessionStatus.USER_DECISION,
    },
}


def assert_valid_session_shape(agent_count: int, rounds: int) -> None:
    if agent_count < 4 or agent_count > 21:
        raise ValueError("代理数必须在 4 到 21 之间")
    if rounds < 1 or rounds > 9:
        raise ValueError("轮数必须在 1 到 9 之间")


def transition(session: ParliamentSession, next_status: SessionStatus) -> None:
    allowed = ALLOWED_TRANSITIONS.get(session.status, set())
    if next_status not in allowed and session.status != next_status:
        raise ValueError(f"invalid transition: {session.status} -> {next_status}")
    if next_status == SessionStatus.PAUSED:
        session.previous_status = session.status.value
    session.status = next_status


def round_objective(planned_rounds: int, round_number: int) -> str:
    return ROUND_OBJECTIVES[planned_rounds][round_number - 1]
