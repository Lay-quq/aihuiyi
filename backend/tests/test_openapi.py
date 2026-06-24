def test_openapi_documents_core_api_surface(client):
    response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"]
    assert schema["openapi"].startswith("3.")

    paths = schema["paths"]
    expected_paths = {
        "/api/sessions",
        "/api/sessions/{session_id}",
        "/api/sessions/{session_id}/evidence",
        "/api/sessions/{session_id}/evidence/upload",
        "/api/sessions/{session_id}/generate-roster",
        "/api/sessions/{session_id}/rounds/start",
        "/api/sessions/{session_id}/vote",
        "/api/sessions/{session_id}/votes",
        "/api/sessions/{session_id}/report",
        "/api/sessions/{session_id}/replay",
        "/api/sessions/{session_id}/events",
        "/api/model-connections",
        "/api/model-connections/test",
    }

    assert expected_paths.issubset(paths.keys())
    assert "post" in paths["/api/sessions"]
    assert "get" in paths["/api/sessions/{session_id}/events"]
    assert "post" in paths["/api/model-connections/test"]
