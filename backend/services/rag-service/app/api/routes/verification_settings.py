"""Admin-only access to the verification setting owned by this RAG process."""
import os
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StrictBool

from app.core import verification_settings
from app.core.config import log

router = APIRouter(prefix="/internal/admin/settings", tags=["admin"], include_in_schema=False)
document_service_url = os.getenv("DOCUMENT_SERVICE_URL", "http://localhost:8004").rstrip("/")


async def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
) -> str:
    unauthorized = HTTPException(401, "Phiên đăng nhập không hợp lệ.", headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise unauthorized
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.get(
                f"{document_service_url}/admin/me",
                headers={"Authorization": f"Bearer {credentials.credentials}"},
            )
        if response.status_code == 401:
            raise unauthorized
        if response.status_code == 403:
            raise HTTPException(403, "Yêu cầu quyền admin.")
        response.raise_for_status()
        user = response.json()
        if not isinstance(user, dict) or not isinstance(user.get("id"), str) or not user["id"]:
            raise ValueError("Invalid admin identity")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Chưa thể xác minh quyền admin.") from None
    if user.get("role") != "admin":
        raise HTTPException(403, "Yêu cầu quyền admin.")
    return user["id"]


class VerificationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class VerificationState(BaseModel):
    enabled: bool
    default_enabled: bool
    experimental: Literal[True] = True
    persistence: Literal["process"] = "process"


@router.get("/verification", response_model=VerificationState)
async def get_verification(_admin: str = Depends(require_admin)) -> VerificationState:
    settings = verification_settings.settings
    return VerificationState(enabled=settings.is_enabled(), default_enabled=settings.default_enabled)


@router.put("/verification", response_model=VerificationState)
async def put_verification(update: VerificationUpdate, admin: str = Depends(require_admin)) -> VerificationState:
    settings = verification_settings.settings
    if settings.set_enabled(update.enabled):
        log.info("admin_verification_changed admin_id=%s enabled=%s", admin, update.enabled)
    return VerificationState(enabled=update.enabled, default_enabled=settings.default_enabled)
