from unittest.mock import AsyncMock, MagicMock, patch
from starlette.testclient import TestClient

from app.services.agent_service import AgentResponse, ToolExecutionRecord


# --- 1. End-to-End Companion Chat Flow ---

def test_e2e_companion_chat_command(client: TestClient):
    """Verify sending a text command from companion to the laptop agent executes safely."""
    mock_agent_response = AgentResponse(
        message="System status: Memory 38% utilized, Battery 92% (charging), Available storage 145 GB.",
        tools_executed=[
            ToolExecutionRecord(
                tool_name="get_system_status",
                arguments={},
                success=True,
                output={"battery": "92%", "memory": "38%", "storage": "145 GB"},
            )
        ],
        success=True,
    )

    with patch("app.api.routes.agent_service.chat", new=AsyncMock(return_value=mock_agent_response)):
        # Send system status query
        res = client.post("/api/chat", json={"message": "What is the system status?"})
        assert res.status_code == 200
        data = res.json()

        assert data["success"] is True
        assert "reply" in data
        assert "System status:" in data["reply"]
        assert len(data["tools_executed"]) == 1
        assert data["tools_executed"][0]["tool_name"] == "get_system_status"


# --- 2. End-to-End Chrome Extension Tab Inspection Flow ---

def test_e2e_extension_read_page_grounded_summary(client: TestClient):
    """Verify Chrome extension can inspect active tab text and receive grounded response with disclosure."""
    fictional_page_text = (
        "Project Deep Horizon is an autonomous scientific mission to Jupiter's moon Europa. "
        "Scheduled for launch in October 2032, it will deploy an autonomous cryobot capable of melting "
        "through 15 kilometers of surface ice to explore the subsurface liquid water ocean. "
        "Primary instruments include Deep-Ice Radar Sounder and Sub-Plume Mass Spectrometer."
    )

    mock_gemini_response = MagicMock()
    mock_gemini_response.text = (
        "Project Deep Horizon is an autonomous scientific mission to Europa scheduled to launch in October 2032. "
        "It uses a cryobot to penetrate 15 km of ice and carries Deep-Ice Radar."
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_gemini_response

    with patch("app.services.agent_service.agent_service._get_client", return_value=mock_client):
        res = client.post(
            "/api/extension/read-page",
            json={
                "url": "https://example.com/europa-mission-guide",
                "title": "Deep Horizon: Europa Mission Guide",
                "page_text": fictional_page_text,
                "question": "What is the launch date and how thick is the ice?",
                "mode": "summary",
            },
        )

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["mode"] == "summary"
        assert "2032" in data["reply"]
        assert data["chars_processed"] == len(fictional_page_text)
        assert "Notice: Visible page text was transmitted" in data["disclosure"]


def test_e2e_extension_practice_quiz_help_mode(client: TestClient):
    """Verify non-graded practice quiz help explains questions without submitting answers."""
    quiz_page_text = (
        "Question 1: What is the primary function of the Deep-Ice Radar Sounder (DIRS)? "
        "Option A: Optical photography of surface fractures. "
        "Option B: Probing beneath the ice shell to detect the liquid water ocean boundary. "
        "Option C: Gravitational communication relay with Earth."
    )

    mock_gemini_response = MagicMock()
    mock_gemini_response.text = (
        "Regarding Question 1: Option B is correct because the Deep-Ice Radar Sounder uses radio sounding "
        "to penetrate the ice shell and detect dielectric discontinuities at the ocean boundary. "
        "(Remember: Jarvis does not complete or submit quizzes; select your answer manually)."
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_gemini_response

    with patch("app.services.agent_service.agent_service._get_client", return_value=mock_client):
        res = client.post(
            "/api/extension/read-page",
            json={
                "url": "https://example.com/europa-mission-guide",
                "title": "Europa Mission Study Quiz",
                "page_text": quiz_page_text,
                "question": "Which option is correct for Question 1 and why?",
                "mode": "quiz_help",
            },
        )

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["mode"] == "quiz_help"
        assert "Option B" in data["reply"]
        assert "practice quiz" in data["disclosure"].lower() or "study" in data["disclosure"].lower()


# --- 3. Browser Automation Safe Field Filling ---

def test_e2e_safe_field_fill_workflow(client: TestClient):
    """Verify safe non-sensitive field filling on a local page with confirmation."""
    # 1. Plan field fill on a local page
    res_plan = client.post(
        "/api/browser/plan-action",
        json={
            "action_type": "fill_field",
            "approved_domain": "127.0.0.1",
            "selector": "#searchInput",
            "value": "subsurface thermal vents",
            "field_description": "Search input on local page",
        },
    )
    assert res_plan.status_code == 200
    plan_data = res_plan.json()
    assert plan_data["requires_confirmation"] is True
    conf_id = plan_data["confirmation_id"]
    assert conf_id is not None
    assert "Search input on local page" in plan_data["description"]
    assert plan_data["approved_domain"] == "127.0.0.1"

    # 2. Confirm the planned action
    res_conf = client.post(
        "/api/confirm",
        json={"confirmation_id": conf_id, "approve": True},
    )
    assert res_conf.status_code == 200
    conf_data = res_conf.json()
    assert conf_data["success"] is True
    assert "success" in conf_data["message"].lower()


def test_e2e_sensitive_field_fill_blocked(client: TestClient):
    """Verify password and sensitive fields are strictly blocked even on an approved local domain."""
    # Attempt to plan filling a password field
    res_plan = client.post(
        "/api/browser/plan-action",
        json={
            "action_type": "fill_field",
            "approved_domain": "127.0.0.1",
            "selector": "input[type='password']",
            "value": "mySecretPassword123!",
            "field_description": "Password field",
        },
    )
    assert res_plan.status_code == 400
    assert "refusal" in res_plan.json()["detail"].lower() or "sensitive" in res_plan.json()["detail"].lower()


# --- 4. Mobile Web UI Companion Static Serving Tests ---

def test_mobile_companion_has_no_demo_ui(client: TestClient):
    """The demo section was removed: the Companion must not serve the
    Demo Tour button, demo drawer, or demo seed/reset controls anymore."""
    res = client.get("/mobile/")
    assert res.status_code == 200
    html = res.text

    assert "nav-demo-btn" not in html
    assert "Demo Tour" not in html
    assert "demo-drawer" not in html
    assert "seed-demo-btn" not in html
    assert "reset-demo-btn" not in html
    assert "Guided Demo" not in html
    # The Companion itself still serves.
    assert "Jarvis" in html
