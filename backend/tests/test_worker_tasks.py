import pytest

from app.core.database import SessionLocal
from app.models.entities import AuditLog, ParliamentSession, Round, SessionStatus
from app.services.parliament import ParliamentService
from app.workers.celery_app import celery_app
from app.workers.tasks import start_round_task, vote_task


def test_celery_worker_delivery_is_configured_for_recovery():
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.task_track_started is True
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.task_routes["parliament.start_round"]["queue"] == "rounds"
    assert celery_app.conf.task_routes["parliament.vote"]["queue"] == "votes"


def test_stale_worker_round_task_is_rejected_without_writing_round(client):
    created = client.post(
        "/api/sessions",
        json={
            "original_question": "旧 Worker 任务恢复后是否还能写入已经暂停的会议？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "preferences": {},
        },
    )
    session_id = created.json()["id"]
    with SessionLocal() as db:
        session = db.get(ParliamentSession, session_id)
        assert session.workflow_epoch == 0

    paused = client.post(f"/api/sessions/{session_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["status"] == SessionStatus.PAUSED.value
    with SessionLocal() as db:
        assert db.get(ParliamentSession, session_id).workflow_epoch == 1

    result = start_round_task(session_id, 0)
    assert result == f"skipped:{session_id}"

    with SessionLocal() as db:
        session = db.get(ParliamentSession, session_id)
        assert session.status == SessionStatus.PAUSED
        assert session.current_round == 0
        assert db.query(Round).filter(Round.session_id == session_id).count() == 0
        stale_log = (
            db.query(AuditLog)
            .filter(AuditLog.session_id == session_id, AuditLog.action == "task.stale_rejected")
            .one()
        )
        assert stale_log.payload["task"] == "parliament.start_round"
        assert stale_log.payload["workflow_epoch"] == 0
        assert stale_log.payload["current_workflow_epoch"] == 1
        assert stale_log.payload["idempotency_key"].endswith(":epoch:0")


def test_worker_task_records_non_retryable_failure_without_retry(client, monkeypatch):
    async def fail_budget(self, session):
        raise RuntimeError("BUDGET_EXHAUSTED")

    monkeypatch.setattr(ParliamentService, "start_round", fail_budget)

    created = client.post(
        "/api/sessions",
        json={
            "original_question": "预算不足时 Worker 是否会错误重试？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1,
            "preferences": {},
        },
    )
    session_id = created.json()["id"]

    with pytest.raises(RuntimeError, match="BUDGET_EXHAUSTED"):
        start_round_task(session_id, 0)

    with SessionLocal() as db:
        failed_log = (
            db.query(AuditLog)
            .filter(AuditLog.session_id == session_id, AuditLog.action == "task.failed")
            .one()
        )
        assert failed_log.payload["task"] == "parliament.start_round"
        assert failed_log.payload["error_code"] == "BUDGET_EXHAUSTED"
        assert failed_log.payload["retry_count"] == 0
        assert failed_log.payload["retryable"] is False
        assert failed_log.payload["idempotency_key"].endswith(":epoch:0")


def test_worker_task_records_report_validation_failure_without_retry(client, monkeypatch):
    async def fail_report_validation(self, session):
        raise ValueError("REPORT_VALIDATION_FAILED: excluded evidence was referenced")

    monkeypatch.setattr(ParliamentService, "start_vote", fail_report_validation)

    created = client.post(
        "/api/sessions",
        json={
            "original_question": "报告校验失败时 Worker 是否保留失败信息？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "preferences": {},
        },
    )
    session_id = created.json()["id"]

    with pytest.raises(ValueError, match="REPORT_VALIDATION_FAILED"):
        vote_task(session_id, 0)

    with SessionLocal() as db:
        failed_log = (
            db.query(AuditLog)
            .filter(AuditLog.session_id == session_id, AuditLog.action == "task.failed")
            .one()
        )
        assert failed_log.payload["task"] == "parliament.vote"
        assert failed_log.payload["error_code"] == "REPORT_VALIDATION_FAILED"
        assert failed_log.payload["last_error"] == "REPORT_VALIDATION_FAILED: excluded evidence was referenced"
        assert failed_log.payload["retry_count"] == 0
        assert failed_log.payload["retryable"] is False
