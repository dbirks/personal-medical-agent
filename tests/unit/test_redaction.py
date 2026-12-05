from __future__ import annotations

from health_research.operational.redaction import REDACTED, redact


def test_url_userinfo_redacted():
    text = "model at https://fixture-user:fixture-pass@llm.example.test/v1 ok"  # gitleaks:allow
    out = redact(text)
    assert "fixture-pass" not in out and "fixture-user" not in out
    assert f"https://{REDACTED}@llm.example.test/v1" in out


def test_plain_url_and_email_untouched():
    text = "see https://llm.example.test/v1 or mail testy@example.test"
    assert redact(text) == text


def test_query_secret_and_bearer_still_redacted():
    out = redact({"url": "https://x.test/?api_key=abc123", "h": "Bearer tok123"})
    assert "abc123" not in str(out) and "tok123" not in str(out)
