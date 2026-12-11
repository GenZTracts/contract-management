import pytest

from app import security


def test_password_hash_is_salted_and_verifies():
    h1 = security.hash_password("a long enough password")
    h2 = security.hash_password("a long enough password")
    assert h1 != h2  # random salt
    assert "a long enough password" not in h1
    assert security.verify_password("a long enough password", h1)
    assert not security.verify_password("a different password!", h1)


def test_verify_rejects_garbage_hashes():
    for bad in ("", "plain", "scrypt$x$y", "md5$1$2$3$4$5", "scrypt$a$b$c$d$e"):
        assert security.verify_password("anything", bad) is False


def test_session_token_hash_is_stable_and_not_the_token():
    assert security.hash_token("abc") == security.hash_token("abc")
    assert security.hash_token("abc") != "abc"
    assert len(security.hash_token("abc")) == 64


def test_csrf_token_rules():
    token = security.new_csrf_token()
    assert security.csrf_is_valid(token, token)
    assert not security.csrf_is_valid(token, None)
    assert not security.csrf_is_valid(None, token)
    assert not security.csrf_is_valid(token, security.new_csrf_token())
    forged = "nonce.0000"
    assert not security.csrf_is_valid(forged, forged)


def test_secret_key_is_required(monkeypatch):
    monkeypatch.delenv("SECRET_KEY")
    with pytest.raises(RuntimeError):
        security.new_csrf_token()
