"""Demo authentication and role-based authorization.

Tokens map to fictional users with roles:
  - customer: may submit complaints and view own cases
  - analyst: may view the review queue and record dispositions
  - admin:   may view the full audit log

This is a demonstration control, not production auth. It exists so that the
human-in-the-loop gate is enforced by an authorized identity rather than by
convention.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status

from . import config


@dataclass
class User:
    user_id: str
    role: str


def get_current_user(authorization: str | None = Header(default=None)) -> User:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )
    token = parts[1].strip()
    record = config.API_TOKENS.get(token)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )
    return User(user_id=record["user_id"], role=record["role"])


def require_role(*roles: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' not permitted; requires one of {roles}",
            )
        return user

    return dep
