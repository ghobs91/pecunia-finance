"""Auth schemas."""

from pydantic import BaseModel, EmailStr, Field

from app.schemas.common import UserOut


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)
    # Only used when bootstrapping the very first household.
    household_name: str | None = Field(default=None, max_length=120)
    # Only honored when an authenticated owner/member creates another user.
    role: str | None = Field(default=None, pattern="^(member|viewer)$")


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginResponse(BaseModel):
    user: UserOut
    csrf_token: str
    detail: str = "logged in"


class InviteResponse(BaseModel):
    """Returned when an authenticated owner/member invites another user.

    Deliberately carries no session token: the inviter's session must not be
    replaced by the invitee's.
    """

    user: UserOut
    detail: str = "member created"


class BootstrapStatus(BaseModel):
    has_household: bool
    allow_open_registration: bool
