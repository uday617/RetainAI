from datetime import UTC, datetime, timedelta
from urllib.error import URLError

from fastapi.testclient import TestClient
import pytest

from app.ai.providers import Intent, IntentProviderUnavailable, classify_intent
from conftest import register


def test_assistant_uses_tenant_scoped_data_tools_and_saves_history(client: TestClient):
    auth = register(client, "assistant@example.com", "Assistant Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customer = client.post(f"/api/v1/organizations/{organization_id}/customers", json={"name": "Quiet One", "registered_at": (datetime.now(UTC) - timedelta(days=100)).isoformat()}, headers=headers)
    assert customer.status_code == 201
    response = client.post(f"/api/v1/organizations/{organization_id}/ai/chat", json={"message": "Show customers who have not purchased in 60 days"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["intent"] == "inactive_customers"
    assert response.json()["evidence"]["customers"][0]["name"] == "Quiet One"
    conversation_id = response.json()["conversation_id"]
    history = client.get(f"/api/v1/organizations/{organization_id}/ai/conversations/{conversation_id}", headers=headers)
    assert history.status_code == 200
    assert [message["role"] for message in history.json()["messages"]] == ["user", "assistant"]


def test_assistant_does_not_expose_conversations_across_users(client: TestClient):
    owner = register(client, "assistant-owner@example.com", "Owner Org").json()
    other = register(client, "assistant-other@example.com", "Other Org").json()
    owner_org = owner["organizations"][0]["id"]
    owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    conversation = client.post(f"/api/v1/organizations/{owner_org}/ai/conversations", json={}, headers=owner_headers).json()
    response = client.get(f"/api/v1/organizations/{owner_org}/ai/conversations/{conversation['id']}", headers=other_headers)
    assert response.status_code == 404


def test_assistant_falls_back_only_when_intent_provider_is_unavailable(client: TestClient, monkeypatch, caplog):
    auth = register(client, "assistant-fallback@example.com", "Assistant Fallback Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    def unavailable(_message):
        raise IntentProviderUnavailable("provider failure must not be logged")

    monkeypatch.setattr("app.api.v1.assistant.classify_intent", unavailable)
    response = client.post(
        f"/api/v1/organizations/{organization_id}/ai/chat",
        json={"message": "Show customers who have not purchased in 60 days"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["provider"] == "rule_based_fallback"
    assert response.json()["intent"] == "inactive_customers"
    assert "provider failure must not be logged" not in caplog.text


def test_assistant_does_not_retry_data_tools_after_query_failure(client: TestClient, monkeypatch):
    auth = register(client, "assistant-query-error@example.com", "Assistant Query Error Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    calls = []

    monkeypatch.setattr(
        "app.api.v1.assistant.classify_intent",
        lambda _message: Intent(name="unknown"),
    )

    def query_failure(*_args):
        calls.append("called")
        raise RuntimeError("query unavailable")

    monkeypatch.setattr("app.api.v1.assistant.answer_intent", query_failure)
    with pytest.raises(RuntimeError, match="query unavailable"):
        client.post(
            f"/api/v1/organizations/{organization_id}/ai/chat",
            json={"message": "Show customer churn"},
            headers=headers,
        )
    assert calls == ["called"]


def test_ollama_network_failure_uses_typed_provider_error(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "ollama")

    def unavailable(*_args, **_kwargs):
        raise URLError("internal provider details")

    monkeypatch.setattr("app.ai.providers.urlopen", unavailable)
    with pytest.raises(IntentProviderUnavailable):
        classify_intent("show churn")
