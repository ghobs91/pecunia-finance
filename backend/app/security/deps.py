"""FastAPI dependencies for authentication and role enforcement."""

from app.database import get_db
from app.models.entities import User
from app.security.sessions import get_user_from_request
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session as DbSession

Role = str


def get_current_user(request: Request, db: DbSession = Depends(get_db)) -> User:
    user = get_user_from_request(request, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return user


def require_role(minimum: Role):
    """Role ladder: owner > member > viewer."""

    _order = {"viewer": 0, "member": 1, "owner": 2}

    def dependency(user: User = Depends(get_current_user)) -> User:
        if _order.get(user.role.value, -1) < _order.get(minimum, 0):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return user

    return dependency


require_owner = require_role("owner")
require_member = require_role("member")
