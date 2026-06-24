from collections import Counter

from app.core.database import SessionLocal
from app.models.entities import AgentStatement, ModelCall, ParliamentSession, Round, SessionStatus, Vote


def test_twenty_standard_meetings_complete_without_duplicates(client):
    total_runs = 20
    completed = 0
    failures: list[str] = []

    for index in range(total_runs):
        session_id = _run_standard_meeting(client, index)
        with SessionLocal() as db:
            session = db.get(ParliamentSession, session_id)
            try:
                _assert_completed_standard_meeting(db, client, session)
            except AssertionError as exc:
                failures.append(f"{session_id}: {exc}")
            else:
                completed += 1

    success_rate = completed / total_runs
    assert success_rate >= 0.95, failures
    assert completed == total_runs, failures


def _run_standard_meeting(client, index: int) -> str:
    created = client.post(
        "/api/sessions",
        json={
            "original_question": f"标准验收会议 {index + 1}：是否应该在一个区域试点 AI 辅助运营决策？",
            "agent_count": 7,
            "planned_rounds": 3,
            "budget_cents": 1200,
            "preferences": {"decision_style": "balanced", "soak_index": index},
        },
    )
    assert created.status_code == 200
    session_id = created.json()["id"]

    framed = client.post(f"/api/sessions/{session_id}/frame-motion")
    assert framed.status_code == 200
    confirmed = client.post(
        f"/api/sessions/{session_id}/confirm-motion",
        json={"motion": framed.json()["motion"], "preferences": {"soak_index": index}},
    )
    assert confirmed.status_code == 200
    evidence = client.post(
        f"/api/sessions/{session_id}/evidence",
        json={
            "source_type": "text",
            "source_name": f"标准会议资料 {index + 1}",
            "content": "试点可以降低沟通成本，但必须设置预算、人工复核、停止条件和复盘节点。",
        },
    )
    assert evidence.status_code == 200
    roster = client.post(f"/api/sessions/{session_id}/generate-roster")
    assert roster.status_code == 200
    for _ in range(3):
        round_response = client.post(f"/api/sessions/{session_id}/rounds/start")
        assert round_response.status_code == 200
    vote = client.post(f"/api/sessions/{session_id}/vote")
    assert vote.status_code == 200
    return session_id


def _assert_completed_standard_meeting(db, client, session: ParliamentSession) -> None:
    assert session.status == SessionStatus.COMPLETED
    assert session.agent_count == 7
    assert session.planned_rounds == 3
    assert len([agent for agent in session.agents if agent.status == "active" and agent.camp.value != "chair"]) == 6
    assert len([agent for agent in session.agents if agent.status == "active" and agent.camp.value == "chair"]) == 1
    assert len(session.reports) == 1

    rounds = db.query(Round).filter(Round.session_id == session.id).all()
    assert len(rounds) == 3
    assert sorted(round_item.number for round_item in rounds) == [1, 2, 3]
    assert _duplicates(round_item.number for round_item in rounds) == []

    statements = db.query(AgentStatement).filter(AgentStatement.session_id == session.id).all()
    statement_pairs = [(statement.round_id, statement.agent_id) for statement in statements]
    assert len(statements) == 21
    assert _duplicates(statement_pairs) == []

    votes = db.query(Vote).filter(Vote.session_id == session.id).all()
    voter_ids = [agent.id for agent in session.agents if agent.status == "active" and agent.camp.value != "chair"]
    ordinary_votes = [vote for vote in votes if vote.agent_id in voter_ids]
    assert len(ordinary_votes) == 6
    assert len(votes) in {6, 7}
    assert _duplicates(vote.agent_id for vote in votes) == []
    assert all(vote.sealed is False and vote.revealed_at for vote in votes)

    model_calls = db.query(ModelCall).filter(ModelCall.session_id == session.id).all()
    idempotency_keys = [call.idempotency_key for call in model_calls if call.idempotency_key]
    assert idempotency_keys
    assert _duplicates(idempotency_keys) == []
    assert session.spent_cents == sum(call.cost_cents for call in model_calls)
    assert session.spent_cents <= session.budget_cents

    replay = client.get(f"/api/sessions/{session.id}/replay")
    assert replay.status_code == 200
    assert len(replay.json()["rounds"]) == 3
    markdown = client.get(f"/api/sessions/{session.id}/report/markdown")
    assert markdown.status_code == 200
    pdf = client.get(f"/api/sessions/{session.id}/report/pdf")
    assert pdf.status_code == 200


def _duplicates(values) -> list:
    counts = Counter(values)
    return [value for value, count in counts.items() if count > 1]
