import pytest


@pytest.fixture(autouse=True)
def _no_job_summary(monkeypatch):
    # Hosted CI sets GITHUB_STEP_SUMMARY; campaign tests must not append to it.
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
