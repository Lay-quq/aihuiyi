from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.api.deps import get_optional_current_user
from app.core.database import get_db
from app.models.entities import User
from app.schemas.model_connections import (
    ModelConnectionCreate,
    ModelConnectionOut,
    ModelConnectionTestRequest,
    ModelConnectionTestResult,
    ModelConnectionUpdate,
)
from app.services.model_connections import ModelConnectionService

router = APIRouter(prefix="/api/model-connections", tags=["model-connections"])


def service(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
) -> ModelConnectionService:
    return ModelConnectionService(db, organization_id=user.organization if user else "default")


def get_connection_or_404(connection_id: str, svc: ModelConnectionService):
    try:
        return svc.get_connection(connection_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/test", response_model=ModelConnectionTestResult)
async def test_connection(
    payload: ModelConnectionTestRequest, svc: ModelConnectionService = Depends(service)
):
    return await svc.test_connection(payload)


@router.post("", response_model=ModelConnectionOut)
async def create_connection(
    payload: ModelConnectionCreate, svc: ModelConnectionService = Depends(service)
):
    try:
        return await svc.create_connection(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("", response_model=list[ModelConnectionOut])
def list_connections(svc: ModelConnectionService = Depends(service)):
    return svc.list_connections()


@router.get("/{connection_id}", response_model=ModelConnectionOut)
def read_connection(connection_id: str, svc: ModelConnectionService = Depends(service)):
    return get_connection_or_404(connection_id, svc)


@router.patch("/{connection_id}", response_model=ModelConnectionOut)
async def update_connection(
    connection_id: str,
    payload: ModelConnectionUpdate,
    svc: ModelConnectionService = Depends(service),
):
    connection = get_connection_or_404(connection_id, svc)
    return await svc.update_connection(connection, payload)


@router.delete("/{connection_id}", status_code=204)
def delete_connection(connection_id: str, svc: ModelConnectionService = Depends(service)):
    connection = get_connection_or_404(connection_id, svc)
    svc.delete_connection(connection)
    return Response(status_code=204)


@router.post("/{connection_id}/refresh-models", response_model=ModelConnectionOut)
async def refresh_models(connection_id: str, svc: ModelConnectionService = Depends(service)):
    connection = get_connection_or_404(connection_id, svc)
    return await svc.refresh_models(connection)

@router.post("/{connection_id}/probe", response_model=ModelConnectionOut)
async def probe(connection_id: str, svc: ModelConnectionService = Depends(service)):
    connection = get_connection_or_404(connection_id, svc)
    return await svc.refresh_models(connection)
