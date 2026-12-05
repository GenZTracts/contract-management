"""Settings read from the environment. Secrets never live in code."""

import os

from dotenv import load_dotenv

load_dotenv()

MIN_SECRET_KEY_LENGTH = 32
SESSION_MAX_AGE_SECONDS = 8 * 60 * 60


def get_secret_key() -> str:
    """The session signing key. The app refuses to start without a usable one."""
    key = os.environ.get("SECRET_KEY", "").strip()
    if not key:
        raise RuntimeError("SECRET_KEY is not set. See .env.example.")
    if len(key) < MIN_SECRET_KEY_LENGTH:
        raise RuntimeError(
            f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters. "
            "See .env.example."
        )
    return key


def demo_auto_login_email() -> str | None:
    """Email of the user every visitor is signed in as, for demos. Development only.

    Set DEMO_AUTO_LOGIN in .env. Ignored unless APP_ENV is exactly "development",
    so it can never take effect on the hospital servers.
    """
    if os.environ.get("APP_ENV") != "development":
        return None
    return os.environ.get("DEMO_AUTO_LOGIN", "").strip() or None


def session_https_only() -> bool:
    """Whether the session cookie is sent only over HTTPS. Default false (development)."""
    return os.environ.get("SESSION_HTTPS_ONLY", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
