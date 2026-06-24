import asyncio

from app.core.database import SessionLocal
from app.models.entities import ParliamentSession, SessionStatus
from app.services.parliament import ParliamentService, load_session
from app.workers.celery_app import celery_app


@celery_app.task(
    name="parliament.start_round",
    bind=True,
    max_retries=3,
)
def start_round_task(self, session_id: str, workflow_epoch: int | None = None) -> str:
    with SessionLocal() as db:
        service = ParliamentService(db)
        session = load_session(db, session_id)
        if not _task_can_write(db, service, session, "parliament.start_round", self.request.id, workflow_epoch):
            return f"skipped:{session_id}"
        payload = _task_payload("parliament.start_round", self.request.id, session.workflow_epoch, self.request.retries)
        service.audit(
            session_id,
            "task.started",
            payload,
        )
        db.commit()
        try:
            asyncio.run(service.start_round(session))
        except Exception as exc:
            _audit_task_failure(db, service, session_id, payload, exc)
            if _task_error_is_retryable(exc):
                raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries)) from exc
            raise
    return session_id


@celery_app.task(
    name="parliament.vote",
    bind=True,
    max_retries=3,
)
def vote_task(self, session_id: str, workflow_epoch: int | None = None) -> str:
    with SessionLocal() as db:
        service = ParliamentService(db)
        session = load_session(db, session_id)
        if not _task_can_write(db, service, session, "parliament.vote", self.request.id, workflow_epoch):
            return f"skipped:{session_id}"
        payload = _task_payload("parliament.vote", self.request.id, session.workflow_epoch, self.request.retries)
        service.audit(
            session_id,
            "task.started",
            payload,
        )
        db.commit()
        try:
            asyncio.run(service.start_vote(session))
        except Exception as exc:
            _audit_task_failure(db, service, session_id, payload, exc)
            if _task_error_is_retryable(exc):
                raise self.retry(exc=exc, countdown=_retry_countdown(self.request.retries)) from exc
            raise
    return session_id


def _task_payload(
    task_name: str,
    task_id: str | None,
    workflow_epoch: int,
    retry_count: int = 0,
) -> dict[str, str | int | None]:
    return {
        "task": task_name,
        "task_id": task_id,
        "workflow_epoch": workflow_epoch,
        "retry_count": retry_count,
        "idempotency_key": f"{task_name}:{task_id or 'manual'}:epoch:{workflow_epoch}",
    }


def _task_can_write(
    db,
    service: ParliamentService,
    session: ParliamentSession,
    task_name: str,
    task_id: str | None,
    workflow_epoch: int | None,
) -> bool:
    if workflow_epoch is not None and session.workflow_epoch != workflow_epoch:
        service.audit(
            session.id,
            "task.stale_rejected",
            {
                **_task_payload(task_name, task_id, workflow_epoch),
                "current_workflow_epoch": session.workflow_epoch,
            },
        )
        db.commit()
        return False
    if session.status == SessionStatus.PAUSED:
        service.audit(
            session.id,
            "task.paused_rejected",
            _task_payload(task_name, task_id, session.workflow_epoch),
        )
        db.commit()
        return False
    return True


def _audit_task_failure(
    db,
    service: ParliamentService,
    session_id: str,
    payload: dict[str, str | int | None],
    exc: Exception,
) -> None:
    service.audit(
        session_id,
        "task.failed",
        {
            **payload,
            "error_code": _task_error_code(exc),
            "last_error": str(exc),
            "retryable": _task_error_is_retryable(exc),
        },
    )
    db.commit()


def _task_error_code(exc: Exception) -> str:
    message = str(exc)
    if ":" in message:
        return message.split(":", 1)[0]
    return message or exc.__class__.__name__


def _task_error_is_retryable(exc: Exception) -> bool:
    code = _task_error_code(exc)
    if code in {
        "BUDGET_EXHAUSTED",
        "MODEL_CONNECTION_REQUIRED",
        "MODEL_CONNECTION_UNAVAILABLE",
        "MODEL_SCHEMA_ERROR",
        "REPORT_VALIDATION_FAILED",
        "SESSION_PAUSED",
        "STALE_WORKFLOW_EPOCH",
    }:
        return False
    return code in {"MODEL_PROVIDER_ERROR", "MODEL_TIMEOUT"} or "timeout" in str(exc).lower()


def _retry_countdown(retry_count: int) -> int:
    return min(60, 2 ** retry_count)
