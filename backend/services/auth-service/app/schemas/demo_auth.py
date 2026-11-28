"""Pydantic schemas cho demo admin login (auth-service).

TASK07G4O. The demo login is a plain username/password exchange that
returns the SAME token shape as the OAuth login, so the existing admin
frontend, the existing refresh flow and the existing document-service
admin guard need no change.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class DemoLoginRequest(BaseModel):
    """Body của POST /auth/demo/login."""

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class DemoLoginResponse(BaseModel):
    """Response của POST /auth/demo/login.

    Mirrors the OAuth login response so the frontend can reuse the same
    token handling. `refresh_token` is normally None because the refresh
    token travels in the HttpOnly cookie.
    """

    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    role: str = "admin"
    username: str = ""
