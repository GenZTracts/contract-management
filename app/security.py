"""Password hashing, form (CSRF) tokens and a failed-login limiter.

Standard library only. Secrets come from environment variables, never from code.
"""

import base64
import hashlib
import hmac
import os
import secrets
import time

# scrypt parameters (memory-hard, salted). Stored with each hash so they can change.
_N, _R, _P = 2**14, 8, 1


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=32,
        )
        return hmac.compare_digest(digest, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


_dummy_hash: str | None = None


def dummy_hash() -> str:
    """A throwaway hash, checked when the email is unknown so timing doesn't leak it."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_urlsafe(16))
    return _dummy_hash


def hash_token(token: str) -> str:
    """SHA-256 of a session token. Only this is stored in the database."""
    return hashlib.sha256(token.encode()).hexdigest()


def _secret_key() -> bytes:
    key = os.environ.get("SECRET_KEY", "")
    if len(key) < 16:
        raise RuntimeError("SECRET_KEY is not set (16+ characters). See .env.example.")
    return key.encode()


def _sign(value: str) -> str:
    return hmac.new(_secret_key(), value.encode(), hashlib.sha256).hexdigest()


def new_csrf_token() -> str:
    nonce = secrets.token_urlsafe(16)
    return f"{nonce}.{_sign(nonce)}"


def csrf_token_is_signed(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    nonce, sig = token.rsplit(".", 1)
    return hmac.compare_digest(sig, _sign(nonce))


def csrf_is_valid(cookie_token: str | None, form_token: str | None) -> bool:
    """The form's token must equal the cookie's, and must be one we signed."""
    if not cookie_token or not form_token:
        return False
    return hmac.compare_digest(cookie_token, form_token) and csrf_token_is_signed(
        cookie_token
    )


class LoginThrottle:
    """Blocks a key (email + address) after too many failures in a time window.

    In memory, so it resets when the app restarts and is per server process.
    """

    def __init__(self, max_failures: int = 5, window_seconds: int = 900):
        self.max_failures = max_failures
        self.window = window_seconds
        self._failures: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        cutoff = time.monotonic() - self.window
        recent = [t for t in self._failures.get(key, []) if t > cutoff]
        self._failures[key] = recent
        return recent

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.max_failures

    def record_failure(self, key: str) -> None:
        self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)
