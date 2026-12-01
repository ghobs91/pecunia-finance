"""Authentication: register, login (rate-limited), logout, session info."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.logging_conf import get_logger
from app.models.entities import Household, User
from app.schemas.auth import (
    BootstrapStatus,
    InviteResponse,
    LoginRequest,
    LoginResponse,
    RegisterRequest,
)
from app.schemas.common import Message, UserOut
from app.services.categories import ensure_default_categories
from app.security.deps import get_current_user
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import login_rate_limiter
from app.security.sessions import (
    clear_session_cookie,
    create_session,
    destroy_session,
    new_csrf_token,
    set_session_cookie,
)

log = get_logger("pecunia.auth")
router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.headers.get("x-forwarded-for", request.client.host if request.client else "unknown").split(",")[0].strip()


def _optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    from app.security.sessions import get_user_from_request

    return get_user_from_request(request, db)


@router.get("/bootstrap-status", response_model=BootstrapStatus)
def bootstrap_status(db: Session = Depends(get_db)) -> BootstrapStatus:
    from app.config import settings as s

    count = db.scalar(select(func.count()).select_from(Household)) or 0
    return BootstrapStatus(
        has_household=count > 0,
        allow_open_registration=s.allow_open_registration,
    )


@router.post("/register", response_model=LoginResponse | InviteResponse, status_code=201)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current: User | None = Depends(_optional_user),
) -> LoginResponse | InviteResponse:
    """Create a user.

    Two very different flows share this endpoint and they must not be conflated:

    * **Anonymous** (no valid session): bootstrap the first household, or — when
      open registration is enabled — create a brand new household. The caller is
      authenticated as the new user.
    * **Authenticated owner/member**: add a member to *their own* household. The
      inviter's session is left untouched and no session is minted for the
      invitee — otherwise the inviter's browser would silently become the
      invitee's session.
    """
    household_count = db.scalar(select(func.count()).select_from(Household)) or 0
    inviting = current is not None

    if inviting:
        # Authenticated member/owner creating a household member.
        if current.role.value not in {"owner", "member"}:
            raise HTTPException(403, "Only owners and members can invite users")
        household_id = current.household_id
        role = payload.role or "viewer"
    elif household_count == 0 or settings.allow_open_registration:
        # Bootstrap the first household, or (with open registration enabled)
        # let a new user create their own household.
        household = Household(name=payload.household_name or "My Household")
        db.add(household)
        db.flush()
        household_id = household.id
        # A household with no categories makes spending, imports and rules unusable.
        ensure_default_categories(db, household.id)
        role = "owner"
    else:
        raise HTTPException(403, "Registration is closed; ask a household owner to invite you")

    if db.scalar(select(User).where(User.email == payload.email.lower())):
        raise HTTPException(409, "Email already registered")

    user = User(
        household_id=household_id,
        email=payload.email.lower(),
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        role=role,
    )
    db.add(user)
    db.commit()

    if inviting:
        log.info("user_invited", user=str(user.id), role=role, by=str(current.id))
        return InviteResponse(user=UserOut.model_validate(user))

    token = create_session(db, user)
    csrf = new_csrf_token()
    set_session_cookie(response, token)
    from app.security.csrf import set_csrf_cookie

    set_csrf_cookie(response, csrf)
    log.info("user_registered", user=str(user.id), role=role)
    return LoginResponse(user=UserOut.model_validate(user), csrf_token=csrf)


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    ip = _client_ip(request)
    if login_rate_limiter.is_blocked(ip, payload.email.lower()):
        raise HTTPException(429, "Too many login attempts; try again later")

    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        login_rate_limiter.record_failure(ip, payload.email.lower())
        log.warning("login_failed", ip=ip, email_ok=user is not None)
        raise HTTPException(401, "Invalid email or password")

    if not user.is_active:
        raise HTTPException(403, "Account disabled")

    login_rate_limiter.record_success(ip, payload.email.lower())
    user.last_login_at = datetime.now(UTC)
    token = create_session(db, user)
    csrf = new_csrf_token()
    set_session_cookie(response, token)
    from app.security.csrf import set_csrf_cookie

    set_csrf_cookie(response, csrf)
    log.info("login_ok", user=str(user.id))
    return LoginResponse(user=UserOut.model_validate(user), csrf_token=csrf)


@router.post("/logout", response_model=Message)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Message:
    destroy_session(request, db)
    clear_session_cookie(response)
    response.delete_cookie("pecunia_csrf", path="/")
    return Message(detail="logged out")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


@router.post("/change-password", response_model=Message)
def change_password(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Message:
    from app.security.csrf import enforce_csrf

    enforce_csrf(request)
    if not verify_password(payload.get("current_password", ""), user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(payload["new_password"])
    db.commit()
    return Message(detail="password updated")
