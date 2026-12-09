import os

import pytest

# Set before app.main is imported: it reads these at import time.
# Development mode lets the test client send the session cookie over plain http.
os.environ["APP_ENV"] = "development"
os.environ["SECRET_KEY"] = "test-only-secret-key-not-used-anywhere-else-0123456789"

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, main  # noqa: E402

# A synthetic logged-in user for page tests that are not about login.
FAKE_USER = {
    "user_id": 1,
    "email": "dev.head@example.test",
    "display_name": "Dev Department Head",
    "role": "Department Head",
    "department_id": 1,
    "department_name": "Synthetic Cardiology",
}


@pytest.fixture
def logged_in_client():
    """A test client that is already logged in as FAKE_USER, with no database."""
    main.app.dependency_overrides[auth.current_user] = lambda: FAKE_USER
    try:
        yield TestClient(main.app)
    finally:
        main.app.dependency_overrides.clear()
