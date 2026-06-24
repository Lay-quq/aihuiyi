from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy.orm import Session, selectinload

from app.models.entities import AuditLog, ModelConnection, ModelDefinition
from app.schemas.model_connections import (
    ModelConnectionCreate,
    ModelConnectionTestRequest,
    ModelConnectionTestResult,
    ModelConnectionUpdate,
)
from app.services.keyring import encrypt_secret, secret_last_four


ERROR_AUTH = "MODEL_AUTH_FAILED"
ERROR_PROVIDER = "MODEL_PROVIDER_ERROR"
ERROR_TIMEOUT = "MODEL_TIMEOUT"


PROVIDER_DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "openai_compatible": "",
    "deepseek": "https://api.deepseek.com",
    "qwen_dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "moonshot": "https://api.moonshot.cn/v1",
    "zhipu": "https://api.z.ai/api/paas/v4",
    "anthropic": "https://api.anthropic.com/v1",
}


class ModelConnectionService:
    def __init__(self, db: Session, organization_id: str = "default"):
        self.db = db
        self.organization_id = organization_id

    async def test_connection(self, payload: ModelConnectionTestRequest) -> ModelConnectionTestResult:
        return await self._fetch_models(payload.provider_type, str(payload.base_url), payload.api_key)

    async def create_connection(self, payload: ModelConnectionCreate) -> ModelConnection:
        result = await self.test_connection(payload)
        if not result.ok and payload.default_model_id:
            result = await self._probe_model(
                payload.provider_type,
                str(payload.base_url),
                payload.api_key,
                payload.default_model_id,
            )
        if not result.ok:
            raise ValueError(result.error_code or ERROR_PROVIDER)
        connection = ModelConnection(
            organization_id=self.organization_id,
            provider_type=payload.provider_type,
            display_name=payload.display_name,
            base_url=str(payload.base_url).rstrip("/"),
            encrypted_api_key=encrypt_secret(payload.api_key),
            key_last_four=secret_last_four(payload.api_key),
            is_temporary=payload.is_temporary,
            status="active" if result.ok else "test_failed",
            last_tested_at=datetime.now(UTC),
            last_test_error_code=result.error_code,
            default_model_id=payload.default_model_id or (result.models[0] if result.models else None),
        )
        self.db.add(connection)
        self.db.flush()
        self._replace_models(connection, result.models)
        self.db.flush()
        self._audit(
            "model_connection.created",
            {
                "connection_id": connection.id,
                "provider_type": connection.provider_type,
                "base_url": connection.base_url,
                "status": connection.status,
                "model_count": len(result.models),
            },
        )
        self.db.commit()
        self.db.expire_all()
        return self.get_connection(connection.id)

    def list_connections(self) -> list[ModelConnection]:
        return (
            self.db.query(ModelConnection)
            .options(selectinload(ModelConnection.models))
            .filter(
                ModelConnection.organization_id == self.organization_id,
                ModelConnection.deleted_at.is_(None),
            )
            .order_by(ModelConnection.created_at.desc())
            .all()
        )

    def get_connection(self, connection_id: str) -> ModelConnection:
        connection = (
            self.db.query(ModelConnection)
            .options(selectinload(ModelConnection.models))
            .filter(
                ModelConnection.id == connection_id,
                ModelConnection.organization_id == self.organization_id,
                ModelConnection.deleted_at.is_(None),
            )
            .one_or_none()
        )
        if connection is None:
            raise ValueError("model connection not found")
        return connection

    async def refresh_models(self, connection: ModelConnection, api_key: str | None = None) -> ModelConnection:
        if api_key is None:
            from app.services.keyring import decrypt_secret

            api_key = decrypt_secret(connection.encrypted_api_key)
        result = await self._fetch_models(connection.provider_type, connection.base_url, api_key)
        connection.status = "active" if result.ok else "test_failed"
        connection.last_tested_at = datetime.now(UTC)
        connection.last_test_error_code = result.error_code
        if result.ok:
            self._replace_models(connection, result.models)
            if connection.default_model_id not in result.models:
                connection.default_model_id = result.models[0] if result.models else None
        self._audit(
            "model_connection.refreshed",
            {"connection_id": connection.id, "status": connection.status, "model_count": len(result.models)},
        )
        self.db.commit()
        self.db.expire_all()
        return self.get_connection(connection.id)

    async def update_connection(
        self, connection: ModelConnection, payload: ModelConnectionUpdate
    ) -> ModelConnection:
        if payload.display_name is not None:
            connection.display_name = payload.display_name
        if payload.base_url is not None:
            connection.base_url = str(payload.base_url).rstrip("/")
        if payload.api_key is not None:
            connection.encrypted_api_key = encrypt_secret(payload.api_key)
            connection.key_last_four = secret_last_four(payload.api_key)
        if payload.default_model_id is not None:
            connection.default_model_id = payload.default_model_id
        if payload.status is not None:
            connection.status = payload.status
        self._audit("model_connection.updated", {"connection_id": connection.id, "status": connection.status})
        self.db.commit()
        self.db.expire_all()
        return self.get_connection(connection.id)

    def delete_connection(self, connection: ModelConnection) -> None:
        connection.deleted_at = datetime.now(UTC)
        connection.status = "deleted"
        self._audit("model_connection.deleted", {"connection_id": connection.id})
        self.db.commit()

    def _replace_models(self, connection: ModelConnection, model_ids: list[str]) -> None:
        for existing in list(connection.models):
            self.db.delete(existing)
        self.db.flush()
        unique_model_ids = list(dict.fromkeys(model_ids))
        for model_id in unique_model_ids:
            self.db.add(
                ModelDefinition(
                    model_connection_id=connection.id,
                    organization_id=self.organization_id,
                    provider_model_id=model_id,
                    display_name=model_id,
                    supports_json_object=True,
                    supports_temperature=True,
                    capability_probe_result={"models_endpoint": "ok"},
                    capability_checked_at=datetime.now(UTC),
                )
            )

    async def _fetch_models(self, provider_type: str, base_url: str, api_key: str) -> ModelConnectionTestResult:
        clean_base = base_url.rstrip("/")
        try:
            if provider_type == "anthropic":
                return await self._fetch_anthropic_models(clean_base, api_key)
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(
                    f"{clean_base}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            if response.status_code in {401, 403}:
                return ModelConnectionTestResult(ok=False, status="auth_failed", error_code=ERROR_AUTH)
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            models = [
                item.get("id")
                for item in data.get("data", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            ]
            return ModelConnectionTestResult(ok=True, status="active", models=models)
        except httpx.TimeoutException:
            return ModelConnectionTestResult(ok=False, status="timeout", error_code=ERROR_TIMEOUT)
        except Exception:
            return ModelConnectionTestResult(ok=False, status="provider_error", error_code=ERROR_PROVIDER)

    async def _fetch_anthropic_models(self, base_url: str, api_key: str) -> ModelConnectionTestResult:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(
                f"{base_url}/models",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
            )
        if response.status_code in {401, 403}:
            return ModelConnectionTestResult(ok=False, status="auth_failed", error_code=ERROR_AUTH)
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        models = [
            item.get("id")
            for item in data.get("data", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        return ModelConnectionTestResult(ok=True, status="active", models=models)

    async def _probe_model(
        self, provider_type: str, base_url: str, api_key: str, model_id: str
    ) -> ModelConnectionTestResult:
        clean_base = base_url.rstrip("/")
        try:
            if provider_type == "anthropic":
                async with httpx.AsyncClient(timeout=20) as client:
                    response = await client.post(
                        f"{clean_base}/messages",
                        headers={
                            "x-api-key": api_key,
                            "anthropic-version": "2023-06-01",
                            "content-type": "application/json",
                        },
                        json={
                            "model": model_id,
                            "max_tokens": 80,
                            "system": "Return only JSON.",
                            "messages": [{"role": "user", "content": "{\"ok\": true}"}],
                        },
                    )
            else:
                async with httpx.AsyncClient(timeout=20) as client:
                    response = await client.post(
                        f"{clean_base}/chat/completions",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json={
                            "model": model_id,
                            "response_format": {"type": "json_object"},
                            "messages": [
                                {"role": "system", "content": "Return only JSON."},
                                {"role": "user", "content": "{\"ok\": true}"},
                            ],
                        },
                    )
            if response.status_code in {401, 403}:
                return ModelConnectionTestResult(ok=False, status="auth_failed", error_code=ERROR_AUTH)
            response.raise_for_status()
            return ModelConnectionTestResult(ok=True, status="active", models=[model_id])
        except httpx.TimeoutException:
            return ModelConnectionTestResult(ok=False, status="timeout", error_code=ERROR_TIMEOUT)
        except Exception:
            return ModelConnectionTestResult(ok=False, status="provider_error", error_code=ERROR_PROVIDER)

    def _audit(self, action: str, payload: dict[str, Any]) -> None:
        self.db.add(
            AuditLog(
                organization_id=self.organization_id,
                action=action,
                payload={**payload, "organization_id": self.organization_id},
            )
        )
