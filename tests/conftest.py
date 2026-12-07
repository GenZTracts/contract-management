import os

# Must be set before app.main is imported: the app refuses to start without it.
os.environ["SECRET_KEY"] = "test-only-secret-key-not-for-real-use-0123456789"
os.environ.pop("SESSION_HTTPS_ONLY", None)
# Present but empty, so load_dotenv() cannot pull a demo bypass in from a local .env.
os.environ["DEMO_AUTO_LOGIN"] = ""

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_database(monkeypatch):
    """Tests never reach a real database, even when a local .env has one configured.

    Tests that need data install a fake connection (tests/helpers.py) over this.
    The dashboard's review-queue count defaults to 0 unless a test sets it.
    """
    from app import main
    from db import queries

    def refuse():
        raise RuntimeError("Tests must not connect to a real database.")

    monkeypatch.setattr(queries, "get_connection", refuse)
    monkeypatch.setattr(main, "count_uploads_awaiting_review", lambda user: 0)
    monkeypatch.setattr(main, "count_my_uploads_awaiting_review", lambda user: 0)
    from tests.helpers import empty_dashboard

    monkeypatch.setattr(main, "get_dashboard", lambda user, department_id=None: empty_dashboard())
    monkeypatch.setattr(main, "list_departments", lambda user: [])
    monkeypatch.setattr(main, "list_department_summaries", lambda user: [])
    monkeypatch.setattr(main, "list_contract_types", lambda user: [])
    monkeypatch.setattr(main, "list_contract_changes", lambda user, contract_id: [])
    monkeypatch.setattr(main, "log_export", lambda user, row_count, filters: None)
    monkeypatch.setattr(main, "export_contracts", lambda user, category=None, **kw: [])
    monkeypatch.setattr(main, "count_contracts", lambda user, category=None, **kw: 0)
