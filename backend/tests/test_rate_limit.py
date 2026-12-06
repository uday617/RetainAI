from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from app.services.rate_limit import InMemoryRateLimiter
from conftest import register


def make_request(client_ip: str, forwarded_for: str | None = None) -> Request:
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode("ascii")))
    return Request({
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/auth/login",
        "raw_path": b"/api/v1/auth/login",
        "query_string": b"",
        "headers": headers,
        "client": (client_ip, 12345),
        "server": ("retainai", 8000),
        "http_version": "1.1",
    })


def test_rate_limiter_limits_identity_without_retaining_raw_email():
    limiter = InMemoryRateLimiter()
    request = make_request("198.51.100.10")
    limiter.enforce(
        request,
        "auth:login",
        ip_limit=10,
        ip_window_seconds=60,
        identity="Person@Example.com",
        identity_limit=1,
        identity_window_seconds=900,
    )

    with pytest.raises(HTTPException) as error:
        limiter.enforce(
            request,
            "auth:login",
            ip_limit=10,
            ip_window_seconds=60,
            identity="person@example.com",
            identity_limit=1,
            identity_window_seconds=900,
        )

    assert error.value.status_code == 429
    assert int(error.value.headers["Retry-After"]) > 0
    assert all("person@example.com" not in key for key in limiter._buckets)


def test_production_rate_limit_uses_proxy_appended_client_address(monkeypatch):
    monkeypatch.setattr(
        "app.services.rate_limit.get_settings",
        lambda: SimpleNamespace(app_env="production"),
    )
    limiter = InMemoryRateLimiter()
    limiter.enforce(
        make_request("172.20.0.4", "203.0.113.90, 198.51.100.8"),
        "auth:login",
        ip_limit=1,
        ip_window_seconds=60,
    )

    with pytest.raises(HTTPException) as error:
        limiter.enforce(
            make_request("172.20.0.4", "192.0.2.55, 198.51.100.8"),
            "auth:login",
            ip_limit=1,
            ip_window_seconds=60,
        )
    assert error.value.status_code == 429


def test_login_attempts_are_limited_per_email(client):
    payload = {"email": "rate-limited@example.com", "password": "incorrect-password"}
    for _ in range(10):
        response = client.post("/api/v1/auth/login", json=payload)
        assert response.status_code == 401

    limited = client.post("/api/v1/auth/login", json=payload)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0


def test_password_reset_requests_are_limited_per_email(client, monkeypatch):
    monkeypatch.setattr("app.api.v1.auth.email_is_configured", lambda: True)
    payload = {"email": "reset-rate-limit@example.com"}
    for _ in range(3):
        response = client.post("/api/v1/auth/forgot-password", json=payload)
        assert response.status_code == 202

    limited = client.post("/api/v1/auth/forgot-password", json=payload)
    assert limited.status_code == 429


def test_public_marketing_opt_in_requests_are_limited_per_tenant_and_email(client, monkeypatch):
    monkeypatch.setattr("app.api.v1.customer_consent.email_is_configured", lambda: True)
    auth = register(client, "rate-limit-owner@example.com", "Rate Limit Workspace").json()
    organization_id = auth["organizations"][0]["id"]
    payload = {"email": "unknown-subscriber@example.com", "agree_to_marketing": True}

    for _ in range(3):
        response = client.post(
            f"/api/v1/public/organizations/{organization_id}/marketing-opt-in",
            json=payload,
        )
        assert response.status_code == 202

    limited = client.post(
        f"/api/v1/public/organizations/{organization_id}/marketing-opt-in",
        json=payload,
    )
    assert limited.status_code == 429
