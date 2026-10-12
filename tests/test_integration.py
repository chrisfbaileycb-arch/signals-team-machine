"""End-to-end FastAPI test client suite for the Custom CrewAI Platform."""

import os
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".packages"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from starlette.testclient import TestClient
from server.main import app
from server.core.config import APP_PASSWORD

client = TestClient(app)


def test_health_endpoint():
    """Verify health check returns healthy status for Render."""
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "healthy"
    assert res.json()["service"] == "signals-team"


def test_auth_flow():
    """Verify login and unauthorized route protection."""
    # Test unauthorized access to schedules
    unauth_res = client.get("/api/schedules")
    assert unauth_res.status_code == 401

    # Login with incorrect password
    bad_login = client.post("/api/auth/login", json={"password": "wrong-password"})
    assert bad_login.status_code == 401

    # Login with valid password
    good_login = client.post("/api/auth/login", json={"password": APP_PASSWORD})
    assert good_login.status_code == 200
    token = good_login.json()["token"]
    assert token

    # Check status endpoint
    status_res = client.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert status_res.status_code == 200
    assert status_res.json()["authenticated"] is True


def test_api_routes_with_auth():
    """Verify core API endpoints respond cleanly when authenticated."""
    login_res = client.post("/api/auth/login", json={"password": APP_PASSWORD})
    token = login_res.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Schedules
    sched_res = client.get("/api/schedules", headers=headers)
    assert sched_res.status_code == 200

    # 2. Skill Repositories
    skills_res = client.get("/api/skills/repositories", headers=headers)
    assert skills_res.status_code == 200

    # 3. Multi-Repo Skill Comparative Recommender
    rec_res = client.post(
        "/api/skills/compare-and-recommend",
        headers=headers,
        json={"workflow_prompt": "Browser agent to parse CSV files from one screen to another"},
    )
    assert rec_res.status_code == 200
    rec_data = rec_res.json()
    assert "target_workflow" in rec_data

    # 4. MCP Servers
    mcp_res = client.get("/api/mcp/servers", headers=headers)
    assert mcp_res.status_code == 200

    # 5. Dev Previews
    preview_res = client.get("/api/preview/list", headers=headers)
    assert preview_res.status_code == 200

    # 6. Ephemeral Key Task Execution (Local mode test)
    exec_res = client.post(
        "/api/execute/run",
        headers=headers,
        json={
            "prompt": "Test local workflow run",
            "model_mode": "local",
            "local_endpoint": "http://localhost:11434/v1",
            "local_model_name": "llama3.2",
            "selected_skills": ["csv-browser-sync"],
        },
    )
    assert exec_res.status_code == 200
    exec_data = exec_res.json()
    assert exec_data["status"] == "success"
    assert "Local" in exec_data["model_used"]

    # 7. Antigravity Native Execution Test
    agy_res = client.post(
        "/api/execute",
        headers=headers,
        json={
            "provider": "antigravity",
            "antigravity_key": "agy_secret_token_12345",
            "instructions": "Execute automated CSV parse across screens via MCP",
        },
    )
    assert agy_res.status_code == 200
    agy_data = agy_res.json()
    assert agy_data["status"] == "success"
    assert "Antigravity" in agy_data["model_used"]
    assert "ANTIGRAVITY_API_KEY" not in os.environ
    assert "AGY_SESSION_TOKEN" not in os.environ
