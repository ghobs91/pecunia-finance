"""CSRF protection via double-submit cookie.

The CSRF token is set in a non-HttpOnly cookie at login; state-changing
requests must echo it in the `X-CSRF-Token` header. Because the app is
cookie-authenticated and LAN-hosted, this blocks cross-site form posts.
"""

from app.config import settings
from fastapi import HTTPException, Request

CSRF_COOKIE = "pecunia_csrf"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def set_csrf_cookie(response, token: str) -> None:
    response.set_cookie(
        key=CSRF_COOKIE,
        value=token,
        httponly=False,  # the SPA must read it to echo the header
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=7 * 24 * 3600,
        path="/",
    )


def enforce_csrf(request: Request) -> None:
    """Call for every state-changing route. Raises 403 on mismatch."""
    if request.method in SAFE_METHODS:
        return
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get("X-CSRF-Token")
    if not cookie_token or not header_token or cookie_token != header_token:
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
