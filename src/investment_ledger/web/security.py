"""Session auth, CSRF and HTTP security baseline (docs/web-design.md §11)."""
from __future__ import annotations

import hashlib
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from itsdangerous import BadSignature, SignatureExpired, TimestampSigner

SESSION_COOKIE = "ledger_session"
CSRF_COOKIE = "ledger_csrf"
SESSION_MAX_AGE_SECONDS = 12 * 3600

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
    "Cache-Control": "no-store",
}


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TokenFile:
    path: Path

    def ensure(self) -> str:
        """Load or create the bootstrap token (file mode 0600, printed once)."""
        if self.path.exists():
            token = self.path.read_text(encoding="utf-8").strip()
            if token:
                return token
        token = secrets.token_urlsafe(32)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(token + "\n")
        except BaseException:
            self.path.unlink(missing_ok=True)
            raise
        return token

    def rotate(self) -> str:
        if self.path.exists():
            self.path.unlink()
        return self.ensure()


def load_signing_key(secret_path: Path, *, env_value: str | None) -> bytes:
    if env_value:
        return env_value.encode("utf-8")
    if secret_path.exists():
        return secret_path.read_text(encoding="utf-8").strip().encode("utf-8")
    key = secrets.token_urlsafe(48)
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(key + "\n")
    return key.encode("utf-8")


class SessionManager:
    def __init__(self, signing_key: bytes) -> None:
        self._signer = TimestampSigner(signing_key, salt="ledger-session")

    def issue(self, actor: str) -> tuple[str, str]:
        """Return ``(session_cookie_value, csrf_token)``."""
        csrf = secrets.token_urlsafe(24)
        payload = f"{actor}|{hash_token(csrf)}"
        return self._signer.sign(payload).decode("utf-8"), csrf

    def verify(self, cookie_value: str, csrf_header: str) -> str | None:
        """Return the actor name when session and CSRF token match."""
        try:
            payload = self._signer.unsign(
                cookie_value, max_age=SESSION_MAX_AGE_SECONDS
            ).decode("utf-8")
        except (BadSignature, SignatureExpired):
            return None
        actor, _, csrf_hash = payload.partition("|")
        if not actor or hash_token(csrf_header) != csrf_hash:
            return None
        return actor


def host_allowed(host_header: str, allowed_hosts: frozenset[str]) -> bool:
    return host_header in allowed_hosts
