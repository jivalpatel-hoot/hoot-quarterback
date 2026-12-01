"""HTTP Basic auth for the audit API and dashboard, plus a CSRF token for its forms.

The dashboard shows PHI, so it is disabled (503) until AUDIT_USERNAME and AUDIT_PASSWORD are set.
Put it behind the practice's VPN or SSO proxy in production as well.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from quarterback.config import Settings

basic = HTTPBasic(auto_error=False)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def require_user(
    request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)
) -> str:
    settings = _settings(request)
    if not settings.audit_username or not settings.audit_password:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "audit login not configured")
    ok = credentials is not None and (
        secrets.compare_digest(credentials.username.encode(), settings.audit_username.encode())
        & secrets.compare_digest(credentials.password.encode(), settings.audit_password.encode())
    )
    if not ok:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "login required", {"WWW-Authenticate": "Basic"}
        )
    return credentials.username  # type: ignore[union-attr]


def csrf_token(settings: Settings, user: str) -> str:
    key = hashlib.sha256(f"csrf:{settings.audit_password}".encode()).digest()
    return hmac.new(key, user.encode(), hashlib.sha256).hexdigest()


def check_csrf(settings: Settings, user: str, token: str) -> None:
    if not hmac.compare_digest(csrf_token(settings, user), token or ""):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "bad form token")
