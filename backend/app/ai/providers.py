import json
import os
from http.client import HTTPException
from typing import Literal
from urllib.error import URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field, ValidationError


class Intent(BaseModel):
    name: Literal["churn_summary", "high_risk", "inactive_customers", "campaign_performance", "high_value", "unknown"]
    inactivity_days: int | None = Field(default=None, ge=30, le=365)


class IntentProviderUnavailable(Exception):
    pass


def classify_intent(message: str) -> Intent:
    """Classify intent only; user text can never become a database query."""
    provider = os.environ.get("AI_PROVIDER", "disabled").lower()
    if provider == "ollama":
        model = os.environ.get("OLLAMA_MODEL", "llama3.2")
        endpoint = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/chat").rstrip("/")
        if endpoint not in {"http://localhost:11434/api/chat", "http://127.0.0.1:11434/api/chat", "http://ollama:11434/api/chat"}:
            raise IntentProviderUnavailable("OLLAMA_URL must use the configured local Ollama service")
        prompt = "Choose one intent: churn_summary, high_risk, inactive_customers, campaign_performance, high_value, unknown. Return JSON with name and optional inactivity_days (30-365). Never return SQL. User question: " + message[:1000]
        req = Request(endpoint, data=json.dumps({"model": model, "stream": False, "format": "json", "messages": [{"role": "user", "content": prompt}]}).encode(), headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=5) as response:
                payload = json.loads(response.read(64_000))
        except (URLError, TimeoutError, OSError, HTTPException, json.JSONDecodeError) as exc:
            raise IntentProviderUnavailable("The local intent provider did not return a valid response") from exc
        try:
            return Intent.model_validate_json(payload["message"]["content"])
        except (KeyError, ValidationError, TypeError):
            return Intent(name="unknown")
    return classify_keyword_intent(message)


def classify_keyword_intent(message: str) -> Intent:
    text = message.lower()
    if any(term in text for term in ("campaign", "conversion", "redemption")):
        return Intent(name="campaign_performance")
    if any(term in text for term in ("inactive", "not purchased", "haven't purchased", "have not purchased", "no purchase")):
        import re
        match = re.search(r"\b(\d{1,3})\s+days?\b", text)
        return Intent(name="inactive_customers", inactivity_days=int(match.group(1)) if match else 60)
    if any(term in text for term in ("highest risk", "high risk", "at risk", "churn risk")):
        return Intent(name="high_risk")
    if any(term in text for term in ("highest revenue", "high value", "top spend", "most valuable")):
        return Intent(name="high_value")
    if any(term in text for term in ("churn rate", "retention rate", "churn", "retention")):
        return Intent(name="churn_summary")
    return Intent(name="unknown")
