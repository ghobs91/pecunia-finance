"""Session management: opaque bearer tokens stored hashed, delivered via HTTP-only cookie."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.models.entities import Session, User
from fastapi import Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

SESSION_COOKIE = "pecunia_session"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: DbSession, user: User) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    db.add(Session(user_id=user.id, token_hash=_hash_token(token), expires_at=expires))
    db.commit()
    return token


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=int(timedelta(hours=settings.session_ttl_hours).total_seconds()),
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def get_user_from_request(request: Request, db: DbSession) -> User | None:
    """Resolve the session cookie to an active user, or None."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    session = db.scalar(
        select(Session).where(Session.token_hash == _hash_token(token))
    )
    if session is None:
        return None
    if session.expires_at <= datetime.now(UTC):
        db.delete(session)
        db.commit()
        return None
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        return None
    session.last_seen_at = datetime.now(UTC)
    db.commit()
    return user


def destroy_session(request: Request, db: DbSession) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        session = db.scalar(select(Session).where(Session.token_hash == _hash_token(token)))
        if session:
            db.delete(session)
            db.commit()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def revoke_user_sessions(db: DbSession, user_id) -> int:
    """Delete every session for a user. Returns the number revoked.

    Used when a member is deactivated or removed so their existing cookie
    cannot outlive their access.
    """
    from sqlalchemy import delete

    result = db.execute(delete(Session).where(Session.user_id == user_id))
    db.commit()
    return int(result.rowcount or 0)
