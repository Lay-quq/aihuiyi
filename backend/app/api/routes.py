from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.api.deps import get_optional_current_user
from app.schemas.parliament import (
    EvidenceCreate,
    EvidenceOut,
    InterventionCreate,
    MotionConfirm,
    ReportOut,
    ReplayOut,
    RoundOut,
    SessionCreate,
    SessionReviewOut,
    SessionOut,
    VoteOut,
)
from app.services.evidence import extract_text_and_locator_from_upload, validate_upload_bytes
from app.models.entities import AuditLog, ParliamentSession, SessionStatus, User
from app.services.parliament import ParliamentService, load_session
from app.services.reporting import cost_summary_for_session

router = APIRouter(prefix="/api")


def service(db: Session = Depends(get_db)) -> ParliamentService:
    return ParliamentService(db)


def get_session_or_404(session_id: str, db: Session, user: User | None = None) -> object:
    try:
        session = load_session(db, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if user is not None and session.organization_id != user.organization:
        raise HTTPException(status_code=403, detail="session belongs to another organization")
    if user is None and session.owner_id is not None:
        raise HTTPException(status_code=401, detail="authentication required")
    recover_stale_running_round(db, session)
    return session


def recover_stale_running_round(db: Session, session: ParliamentSession) -> None:
    if session.status != SessionStatus.ROUND_RUNNING:
        return
    running_rounds = [
        item
        for item in session.rounds
        if item.status == "running"
    ]
    if not running_rounds:
        return
    latest = sorted(running_rounds, key=lambda item: item.number)[-1]
    started_at = latest.started_at
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    if datetime.now(UTC) - started_at < timedelta(minutes=3):
        return
    latest.status = "failed"
    latest.error_code = "STALE_ROUND_RUNNING"
    latest.last_error = json.dumps(
        {
            "round": latest.number,
            "round_id": latest.id,
            "stage": "round",
            "error_code": "STALE_ROUND_RUNNING",
            "last_error": "模型发言超过预期时间，已转为可重试状态。",
            "retry_count": latest.retry_count,
            "retryable": True,
        },
        ensure_ascii=False,
    )
    session.previous_status = session.status.value
    session.status = SessionStatus.FAILED_RETRYABLE
    db.add(
        AuditLog(
            session_id=session.id,
            organization_id=session.organization_id,
            action="round.stale_recovered",
            payload={"round": latest.number, "round_id": latest.id},
        )
    )
    db.commit()
    db.refresh(session)


def session_out(session: ParliamentSession, db: Session) -> dict:
    return {
        "id": session.id,
        "original_question": session.original_question,
        "motion": session.motion,
        "status": session.status.value,
        "agent_count": session.agent_count,
        "planned_rounds": session.planned_rounds,
        "current_round": session.current_round,
        "budget_cents": session.budget_cents,
        "spent_cents": session.spent_cents,
        "model_connection_id": session.model_connection_id,
        "delegate_model_id": session.delegate_model_id,
        "chair_model_id": session.chair_model_id,
        "preferences": session.preferences,
        "structured_motion": session.structured_motion,
        "cost_by_stage": cost_summary_for_session(db, session.id)["by_stage"],
    }


def model_error(exc: RuntimeError) -> HTTPException:
    message = str(exc)
    if message == "MODEL_CONNECTION_REQUIRED":
        return HTTPException(
            status_code=424,
            detail="需要先配置真实模型 API Key 或选择一个可用的模型连接",
        )
    if message == "MODEL_CONNECTION_UNAVAILABLE":
        return HTTPException(
            status_code=424,
            detail="当前模型连接不可用，可能已被删除、禁用或不属于本组织",
        )
    if message == "MODEL_AUTH_FAILED":
        return HTTPException(
            status_code=424,
            detail="模型 API Key 无效、权限不足或供应商拒绝访问；请检查后重新测试连接",
        )
    if message == "MODEL_TIMEOUT" or "MODEL_TIMEOUT" in message:
        return HTTPException(
            status_code=504,
            detail="模型供应商响应超时，请稍后重试或更换模型连接",
        )
    if message == "BUDGET_EXHAUSTED":
        return HTTPException(
            status_code=402,
            detail="会议预算不足，系统已暂停本局；请降低代理数量、减少轮次或提高预算后再继续",
        )
    if message.startswith("MODEL_PROVIDER_ERROR") or "MODEL_PROVIDER_ERROR" in message:
        return HTTPException(status_code=502, detail="模型供应商调用失败，请稍后重试或更换模型连接")
    return HTTPException(status_code=500, detail=message)


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@router.post("/sessions", response_model=SessionOut)
def create_session(
    payload: SessionCreate,
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    try:
        session = svc.create_session(
            payload,
            owner_id=user.id if user else None,
            organization_id=user.organization if user else "default",
        )
        return session_out(session, svc.db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sessions/reviews", response_model=list[SessionReviewOut])
def session_reviews(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    cleanup_unfinished_sessions(db)
    query = (
        db.query(ParliamentSession)
        .filter(ParliamentSession.status == SessionStatus.COMPLETED)
    )
    if user is not None:
        query = query.filter(ParliamentSession.organization_id == user.organization)
    else:
        query = query.filter(ParliamentSession.owner_id.is_(None))
    sessions = query.order_by(ParliamentSession.created_at.desc()).limit(30).all()
    items = []
    for session in sessions:
        if not session.reports:
            continue
        report_item = session.reports[-1]
        items.append(
            {
                "id": session.id,
                "original_question": session.original_question,
                "motion": session.motion,
                "status": session.status.value,
                "agent_count": session.agent_count,
                "planned_rounds": session.planned_rounds,
                "current_round": session.current_round,
                "created_at": session.created_at.isoformat(),
                "report_id": report_item.id,
                "report_created_at": report_item.created_at.isoformat(),
                "first_paragraph": report_item.first_paragraph,
            }
        )
    return items


def cleanup_unfinished_sessions(db: Session) -> None:
    cutoff = datetime.now(UTC) - timedelta(days=7)
    old_sessions = (
        db.query(ParliamentSession)
        .filter(ParliamentSession.status != SessionStatus.COMPLETED)
        .filter(ParliamentSession.created_at < cutoff)
        .all()
    )
    svc = ParliamentService(db)
    for session in old_sessions:
        svc.delete_session(session)


@router.get("/sessions/{session_id}", response_model=SessionOut)
def read_session(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    return session_out(get_session_or_404(session_id, db, user), db)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    svc.delete_session(session)
    return Response(status_code=204)


@router.post("/sessions/{session_id}/frame-motion", response_model=SessionOut)
async def frame_motion(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    try:
        session = await svc.frame_motion(get_session_or_404(session_id, db, user))
        return session_out(session, db)
    except RuntimeError as exc:
        raise model_error(exc) from exc


@router.post("/sessions/{session_id}/confirm-motion", response_model=SessionOut)
def confirm_motion(
    session_id: str,
    payload: MotionConfirm,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    session = svc.confirm_motion(get_session_or_404(session_id, db, user), payload.motion, payload.preferences)
    return session_out(session, db)


@router.post("/sessions/{session_id}/evidence", response_model=EvidenceOut)
def add_evidence(
    session_id: str,
    payload: EvidenceCreate,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    try:
        return svc.add_evidence(
            get_session_or_404(session_id, db, user),
            payload.source_type,
            payload.source_name,
            payload.content,
            payload.source_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/evidence/upload", response_model=EvidenceOut)
async def upload_evidence(
    session_id: str,
    upload: UploadFile = File(...),
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    settings = get_settings()
    target = settings.uploads_dir / f"{session_id}_{Path(upload.filename or 'upload.txt').name}"
    content = await upload.read()
    try:
        validate_upload_bytes(upload.filename or target.name, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    target.write_bytes(content)
    try:
        text, locator_extra = extract_text_and_locator_from_upload(target, upload.filename or target.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return svc.add_evidence(
        get_session_or_404(session_id, db, user),
        "file",
        upload.filename or target.name,
        text,
        locator_extra=locator_extra,
    )


@router.post("/sessions/{session_id}/generate-roster")
async def generate_roster(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    try:
        return await svc.generate_roster(get_session_or_404(session_id, db, user))
    except RuntimeError as exc:
        raise model_error(exc) from exc


@router.get("/sessions/{session_id}/roster")
def roster(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    return get_session_or_404(session_id, db, user).agents


@router.post("/sessions/{session_id}/rounds/start", response_model=RoundOut)
async def start_round(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    try:
        return await svc.start_round(get_session_or_404(session_id, db, user))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise model_error(exc) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=409, detail="本地数据库正在处理上一轮写入，请稍后重试") from exc


@router.get("/sessions/{session_id}/rounds/{round_number}")
def read_round(
    session_id: str,
    round_number: int,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    for round_item in session.rounds:
        if round_item.number == round_number:
            return round_item
    raise HTTPException(status_code=404, detail="round not found")


@router.post("/sessions/{session_id}/interventions")
def intervene(
    session_id: str,
    payload: InterventionCreate,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    return svc.add_intervention(get_session_or_404(session_id, db, user), payload.action_type, payload.payload)


@router.post("/sessions/{session_id}/pause", response_model=SessionOut)
def pause(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    svc.add_intervention(session, "pause", {})
    return session_out(get_session_or_404(session_id, db, user), db)


@router.post("/sessions/{session_id}/resume", response_model=SessionOut)
def resume(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    svc.add_intervention(session, "resume", {})
    return session_out(get_session_or_404(session_id, db, user), db)


@router.post("/sessions/{session_id}/close-debate", response_model=SessionOut)
def close_debate(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    svc.add_intervention(session, "early_vote", {})
    return session_out(get_session_or_404(session_id, db, user), db)


@router.post("/sessions/{session_id}/vote")
async def vote(
    session_id: str,
    db: Session = Depends(get_db),
    svc: ParliamentService = Depends(service),
    user: User | None = Depends(get_optional_current_user),
):
    try:
        return await svc.start_vote(get_session_or_404(session_id, db, user))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise model_error(exc) from exc


@router.get("/sessions/{session_id}/votes", response_model=list[VoteOut])
def votes(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    if session.status.value not in {"COMPLETED", "REPORTING"}:
        raise HTTPException(status_code=403, detail="votes are sealed until voting completes")
    return session.votes


@router.get("/sessions/{session_id}/report", response_model=ReportOut)
def report(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    if not session.reports:
        raise HTTPException(status_code=404, detail="report not generated")
    return session.reports[-1]


@router.get("/sessions/{session_id}/report/markdown")
def report_markdown(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    if not session.reports:
        raise HTTPException(status_code=404, detail="report not generated")
    report_item = session.reports[-1]
    filename = f"{session_id}_report_v{report_item.version}.md"
    return Response(
        content=report_item.markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/sessions/{session_id}/report/pdf")
def report_pdf(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    if not session.reports or not session.reports[-1].pdf_path:
        raise HTTPException(status_code=404, detail="pdf report not generated")
    path = Path(session.reports[-1].pdf_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="pdf file not found")
    return FileResponse(path, media_type="application/pdf", filename=f"{session_id}_report.pdf")


@router.get("/sessions/{session_id}/replay", response_model=ReplayOut)
def replay(
    session_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    session = get_session_or_404(session_id, db, user)
    rounds = []
    for item in sorted(session.rounds, key=lambda r: r.number):
        ordered_statements = sorted(
            item.statements,
            key=lambda statement: int((statement.structured_output or {}).get("speaking_order_index", 0)),
        )
        rounds.append(
            {
                "id": item.id,
                "number": item.number,
                "objective": item.objective,
                "summary": item.summary,
                "statements": [
                    {
                        "agent_id": statement.agent_id,
                        "camp": statement.camp.value,
                        "public_statement": statement.public_statement,
                        "structured_output": statement.structured_output,
                    }
                    for statement in ordered_statements
                ],
            }
        )
    return {
        "session": session_out(session, db),
        "agents": session.agents,
        "evidence": session.evidence_items,
        "rounds": rounds,
        "votes": session.votes if session.status.value in {"COMPLETED", "REPORTING"} else [],
        "report": session.reports[-1] if session.reports else None,
    }


@router.get("/sessions/{session_id}/events")
async def events(
    session_id: str,
    heartbeat_limit: int = 30,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
):
    get_session_or_404(session_id, db, user)
    replay_query = db.query(AuditLog).filter(AuditLog.session_id == session_id)
    if last_event_id:
        try:
            cursor_created_at, cursor_audit_id = last_event_id.split("|", 1)
            replay_cursor = datetime.fromisoformat(cursor_created_at)
            replay_query = replay_query.filter(
                or_(
                    AuditLog.created_at > replay_cursor,
                    (AuditLog.created_at == replay_cursor) & (AuditLog.id > cursor_audit_id),
                )
            )
        except ValueError:
            pass
    replay_events = replay_query.order_by(AuditLog.created_at.asc(), AuditLog.id.asc()).limit(100).all()

    async def event_stream():
        for item in replay_events:
            payload = {
                "session_id": session_id,
                "action": item.action,
                "payload": item.payload,
                "created_at": item.created_at.isoformat(),
            }
            event_id = f"{item.created_at.isoformat()}|{item.id}"
            yield f"id: {event_id}\nevent: audit\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        for index in range(max(0, min(300, heartbeat_limit))):
            yield f"event: heartbeat\ndata: {json.dumps({'session_id': session_id, 'tick': index}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
