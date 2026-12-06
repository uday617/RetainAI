import re

from fastapi.testclient import TestClient

from conftest import register


def test_password_reset_is_one_time_and_revokes_refresh_sessions(client: TestClient, monkeypatch):
    sent = {}
    monkeypatch.setattr("app.api.v1.auth.email_is_configured", lambda: True)
    monkeypatch.setattr("app.api.v1.auth.send_email", lambda to, subject, body: sent.update(to=to, subject=subject, body=body))
    registered = register(client, "reset@example.com", "Reset Workspace")
    forgot = client.post("/api/v1/auth/forgot-password", json={"email": "reset@example.com"})
    assert forgot.status_code == 202
    assert forgot.json()["message"].startswith("If the account exists")
    token = re.search(r"token=([A-Za-z0-9_-]+)", sent["body"]).group(1)
    reset = client.post("/api/v1/auth/reset-password", json={"token": token, "password": "new-long-password-789!"})
    assert reset.status_code == 204
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "password": "new-long-password-789!"}).status_code == 400
    old_cookie = registered.headers["set-cookie"].split("retainai_refresh=", 1)[1].split(";", 1)[0]
    client.cookies.set("retainai_refresh", old_cookie, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh").status_code == 401
    login = client.post("/api/v1/auth/login", json={"email": "reset@example.com", "password": "new-long-password-789!"})
    assert login.status_code == 200
