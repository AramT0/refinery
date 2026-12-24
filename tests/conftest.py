import pytest

@pytest.fixture(autouse=True)
def test_token(monkeypatch):
    # No test ever uses the user's real token.
    monkeypatch.setenv("SONAR_TOKEN", "test-token")
