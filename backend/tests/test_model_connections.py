import pytest
import httpx

from app.core.database import SessionLocal
from app.models.entities import AuditLog, ModelCall, ModelConnection
from app.schemas.model_connections import ModelConnectionTestResult
from app.services.keyring import decrypt_secret
from app.services.model_gateway import ModelGateway
from app.services.model_connections import ModelConnectionService


@pytest.mark.asyncio
async def test_model_connection_lifecycle(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        assert provider_type == "openai_compatible"
        assert api_key == "fake-test-secret"
        return ModelConnectionTestResult(
            ok=True,
            status="active",
            models=["model-a", "model-b"],
        )

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)

    created = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "测试连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-test-secret",
            "is_temporary": False,
            "default_model_id": "model-b",
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["key_last_four"] == "cret"
    assert body["status"] == "active"
    assert body["default_model_id"] == "model-b"
    assert "api_key" not in body
    assert "encrypted_api_key" not in body
    assert [item["provider_model_id"] for item in body["models"]] == ["model-a", "model-b"]

    listed = client.get("/api/model-connections")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    session = client.post(
        "/api/sessions",
        json={
            "original_question": "是否应该引入用户自有模型连接来运行多代理审议？",
            "agent_count": 7,
            "planned_rounds": 3,
            "budget_cents": 1200,
            "model_connection_id": body["id"],
            "delegate_model_id": "model-a",
            "chair_model_id": "model-b",
            "preferences": {},
        },
    )
    assert session.status_code == 200
    assert session.json()["model_connection_id"] == body["id"]
    assert session.json()["delegate_model_id"] == "model-a"
    assert session.json()["chair_model_id"] == "model-b"

    deleted = client.delete(f"/api/model-connections/{body['id']}")
    assert deleted.status_code == 204
    assert client.get("/api/model-connections").json() == []


@pytest.mark.asyncio
async def test_refresh_model_connection_replaces_existing_models_without_duplicate_error(client, monkeypatch):
    calls = 0

    async def fake_fetch_models(self, provider_type, base_url, api_key):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelConnectionTestResult(ok=True, status="active", models=["model-a", "model-b"])
        return ModelConnectionTestResult(ok=True, status="active", models=["model-b", "model-c", "model-c"])

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)

    created = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "刷新测试",
            "base_url": "https://example.com/v1",
            "api_key": "fake-test-secret",
            "is_temporary": False,
            "default_model_id": "model-b",
        },
    )
    assert created.status_code == 200

    refreshed = client.post(f"/api/model-connections/{created.json()['id']}/refresh-models")
    assert refreshed.status_code == 200
    assert [item["provider_model_id"] for item in refreshed.json()["models"]] == ["model-b", "model-c"]


@pytest.mark.asyncio
async def test_model_connection_can_probe_manual_model_when_model_list_fails(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=False, status="provider_error", error_code="MODEL_PROVIDER_ERROR")

    async def fake_probe_model(self, provider_type, base_url, api_key, model_id):
        assert provider_type == "moonshot"
        assert model_id == "manual-model"
        return ModelConnectionTestResult(ok=True, status="active", models=[model_id])

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    monkeypatch.setattr(ModelConnectionService, "_probe_model", fake_probe_model)

    created = client.post(
        "/api/model-connections",
        json={
            "provider_type": "moonshot",
            "display_name": "手动模型",
            "base_url": "https://api.moonshot.cn/v1",
            "api_key": "fake-test-secret",
            "is_temporary": False,
            "default_model_id": "manual-model",
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["provider_type"] == "moonshot"
    assert body["models"][0]["provider_model_id"] == "manual-model"


@pytest.mark.asyncio
async def test_model_connections_and_sessions_are_organization_scoped(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["secure-model"])

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)

    owner = client.post(
        "/api/auth/register",
        json={
            "email": "owner-a@example.com",
            "password": "strong-password",
            "display_name": "Owner A",
            "organization": "org-a",
        },
    ).json()["access_token"]
    outsider = client.post(
        "/api/auth/register",
        json={
            "email": "owner-b@example.com",
            "password": "strong-password",
            "display_name": "Owner B",
            "organization": "org-b",
        },
    ).json()["access_token"]
    owner_headers = {"Authorization": f"Bearer {owner}"}
    outsider_headers = {"Authorization": f"Bearer {outsider}"}

    created_connection = client.post(
        "/api/model-connections",
        headers=owner_headers,
        json={
            "provider_type": "openai_compatible",
            "display_name": "组织 A 连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-org-a-secret",
            "is_temporary": False,
            "default_model_id": "secure-model",
        },
    )
    assert created_connection.status_code == 200
    connection_id = created_connection.json()["id"]
    assert client.get("/api/model-connections", headers=outsider_headers).json() == []
    assert client.get(f"/api/model-connections/{connection_id}", headers=outsider_headers).status_code == 404

    forbidden_session = client.post(
        "/api/sessions",
        headers=outsider_headers,
        json={
            "original_question": "另一个组织是否能复用不属于自己的模型连接？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection_id,
            "preferences": {},
        },
    )
    assert forbidden_session.status_code == 400

    owner_session = client.post(
        "/api/sessions",
        headers=owner_headers,
        json={
            "original_question": "组织 A 是否应该用自有模型运行审议会议？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection_id,
            "delegate_model_id": "secure-model",
            "chair_model_id": "secure-model",
            "preferences": {},
        },
    )
    assert owner_session.status_code == 200
    session_id = owner_session.json()["id"]
    assert client.get(f"/api/sessions/{session_id}", headers=outsider_headers).status_code == 403
    assert client.get(f"/api/sessions/{session_id}").status_code == 401
    assert client.get(f"/api/sessions/{session_id}/report/markdown", headers=outsider_headers).status_code == 403
    assert client.get(f"/api/sessions/{session_id}/report/pdf", headers=outsider_headers).status_code == 403
    assert client.get(f"/api/sessions/{session_id}/replay", headers=outsider_headers).status_code == 403
    assert client.get(f"/api/sessions/{session_id}/votes", headers=outsider_headers).status_code == 403
    assert client.delete(f"/api/sessions/{session_id}", headers=outsider_headers).status_code == 403
    assert client.get(f"/api/sessions/{session_id}/events?heartbeat_limit=0").status_code == 401
    assert client.get(
        f"/api/sessions/{session_id}/events?heartbeat_limit=0",
        headers=outsider_headers,
    ).status_code == 403


@pytest.mark.asyncio
async def test_deleted_model_connection_cannot_continue_session_calls(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["model-a"])

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    connection = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "待删除连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-delete-secret",
            "is_temporary": False,
            "default_model_id": "model-a",
        },
    ).json()
    session = client.post(
        "/api/sessions",
        json={
            "original_question": "删除模型连接后，已有会议是否还会继续调用？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection["id"],
            "preferences": {},
        },
    ).json()
    assert client.delete(f"/api/model-connections/{connection['id']}").status_code == 204
    response = client.post(f"/api/sessions/{session['id']}/frame-motion")
    assert response.status_code == 424
    assert "模型连接不可用" in response.json()["detail"]


@pytest.mark.asyncio
async def test_model_provider_errors_do_not_leak_api_key(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["model-a"])

    async def leaking_complete_json(self, purpose, payload):
        raise RuntimeError("MODEL_PROVIDER_ERROR: upstream rejected fake-leaky-secret in Authorization header")

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    monkeypatch.setattr(ModelGateway, "complete_json", leaking_complete_json)
    connection = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "脱敏连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-leaky-secret",
            "is_temporary": False,
            "default_model_id": "model-a",
        },
    ).json()
    session = client.post(
        "/api/sessions",
        json={
            "original_question": "模型错误是否会泄露用户 Key？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection["id"],
            "preferences": {},
        },
    ).json()

    response = client.post(f"/api/sessions/{session['id']}/frame-motion")
    detail = response.json()["detail"]
    assert response.status_code == 502
    assert detail == "模型供应商调用失败，请稍后重试或更换模型连接"
    assert "fake-leaky-secret" not in detail
    assert "Authorization" not in detail
    assert "upstream rejected" not in detail


@pytest.mark.asyncio
async def test_gateway_records_standard_auth_error_without_secret(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["model-a"])

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, headers, json):
            request = httpx.Request("POST", url, headers=headers)
            response = httpx.Response(401, request=request, json={"error": "invalid fake-auth-secret"})
            raise httpx.HTTPStatusError("invalid fake-auth-secret", request=request, response=response)

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    connection = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "认证错误连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-auth-secret",
            "is_temporary": False,
            "default_model_id": "model-a",
        },
    ).json()
    session = client.post(
        "/api/sessions",
        json={
            "original_question": "认证失败时是否只保存标准错误码？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection["id"],
            "preferences": {},
        },
    ).json()

    response = client.post(f"/api/sessions/{session['id']}/frame-motion")
    assert response.status_code == 424
    assert "API Key 无效" in response.json()["detail"]
    assert "fake-auth-secret" not in response.json()["detail"]
    with SessionLocal() as db:
        call = db.query(ModelCall).filter(ModelCall.session_id == session["id"]).one()
        assert call.error == "MODEL_AUTH_FAILED"
        assert "fake-auth-secret" not in str(call.error)


@pytest.mark.asyncio
async def test_agent_statement_provider_error_falls_back_to_local_structured_result(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["model-a"])

    class FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, headers, json):
            request = httpx.Request("POST", url, headers=headers)
            response = httpx.Response(500, request=request, json={"error": "upstream unavailable"})
            raise httpx.HTTPStatusError("upstream unavailable", request=request, response=response)

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    connection = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "降级连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-provider-secret",
            "is_temporary": False,
            "default_model_id": "model-a",
        },
    ).json()
    session = client.post(
        "/api/sessions",
        json={
            "original_question": "供应商临时异常时是否应该继续审议？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection["id"],
            "delegate_model_id": "model-a",
            "chair_model_id": "model-a",
            "preferences": {},
        },
    ).json()
    monkeypatch.setattr(httpx, "AsyncClient", FailingClient)

    with SessionLocal() as db:
        gateway = ModelGateway(db)
        result = await gateway.complete_json(
            "agent_statement",
            {
                "session_id": session["id"],
                "motion": "是否继续",
                "round": 1,
                "phase": "blind_opening",
                "agent": {
                    "id": "agent-test",
                    "name": "测试代理",
                    "camp": "support",
                    "domain": "可靠性",
                },
                "evidence": [],
            },
        )
        assert result["main_claim"]
        call = db.query(ModelCall).filter(ModelCall.session_id == session["id"]).one()
        assert call.success is False
        assert call.error == "MODEL_PROVIDER_ERROR"


@pytest.mark.asyncio
async def test_temporary_model_connection_is_cleared_when_session_completes(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["model-a"])

    async def fake_complete_json(self, purpose, payload):
        return self._mock_response(purpose, payload)

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    monkeypatch.setattr(ModelGateway, "complete_json", fake_complete_json)
    connection = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "临时连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-temporary-secret",
            "is_temporary": True,
            "default_model_id": "model-a",
        },
    ).json()
    session = client.post(
        "/api/sessions",
        json={
            "original_question": "临时 Key 是否会在会话结束后清除？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection["id"],
            "delegate_model_id": "model-a",
            "chair_model_id": "model-a",
            "preferences": {},
        },
    ).json()
    frame = client.post(f"/api/sessions/{session['id']}/frame-motion")
    assert frame.status_code == 200
    client.post(
        f"/api/sessions/{session['id']}/confirm-motion",
        json={"motion": frame.json()["motion"], "preferences": {}},
    )
    assert client.post(f"/api/sessions/{session['id']}/generate-roster").status_code == 200
    assert client.post(f"/api/sessions/{session['id']}/rounds/start").status_code == 200
    assert client.post(f"/api/sessions/{session['id']}/vote").status_code == 200
    assert client.get("/api/model-connections").json() == []
    with SessionLocal() as db:
        stored = db.query(ModelConnection).filter(ModelConnection.id == connection["id"]).one()
        assert stored.status == "deleted"
        assert stored.key_last_four == "****"
        assert decrypt_secret(stored.encrypted_api_key) == "temporary-key-cleared"
        assert decrypt_secret(stored.encrypted_api_key) != "fake-temporary-secret"
        cleared_log = (
            db.query(AuditLog)
            .filter(
                AuditLog.session_id == session["id"],
                AuditLog.action == "model_connection.temporary_cleared",
            )
            .one()
        )
        assert cleared_log.payload["connection_id"] == connection["id"]


@pytest.mark.asyncio
async def test_temporary_model_connection_is_cleared_when_session_is_deleted(client, monkeypatch):
    async def fake_fetch_models(self, provider_type, base_url, api_key):
        return ModelConnectionTestResult(ok=True, status="active", models=["model-a"])

    monkeypatch.setattr(ModelConnectionService, "_fetch_models", fake_fetch_models)
    connection = client.post(
        "/api/model-connections",
        json={
            "provider_type": "openai_compatible",
            "display_name": "待删除临时连接",
            "base_url": "https://example.com/v1",
            "api_key": "fake-temporary-delete-secret",
            "is_temporary": True,
            "default_model_id": "model-a",
        },
    ).json()
    session = client.post(
        "/api/sessions",
        json={
            "original_question": "删除未完成会议时临时 Key 是否会清除？",
            "agent_count": 5,
            "planned_rounds": 1,
            "budget_cents": 1200,
            "model_connection_id": connection["id"],
            "delegate_model_id": "model-a",
            "chair_model_id": "model-a",
            "preferences": {},
        },
    ).json()

    deleted = client.delete(f"/api/sessions/{session['id']}")
    assert deleted.status_code == 204
    assert client.get("/api/model-connections").json() == []
    with SessionLocal() as db:
        stored = db.query(ModelConnection).filter(ModelConnection.id == connection["id"]).one()
        assert stored.status == "deleted"
        assert stored.deleted_at is not None
        assert stored.key_last_four == "****"
        assert decrypt_secret(stored.encrypted_api_key) == "temporary-key-cleared"
        assert decrypt_secret(stored.encrypted_api_key) != "fake-temporary-delete-secret"
        cleared_log = (
            db.query(AuditLog)
            .filter(
                AuditLog.session_id == session["id"],
                AuditLog.action == "model_connection.temporary_cleared",
            )
            .one()
        )
        assert cleared_log.payload["connection_id"] == connection["id"]
