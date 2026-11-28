"""Auth dependencies for Document Service.

Protected routes verify auth-service access tokens and recheck the current role.
"""
from __future__ import annotations

from bson import ObjectId
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from pymongo.errors import PyMongoError

from app.core.config import JWT_ALGORITHM, JWT_SECRET_KEY
from app.db import get_database


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
) -> dict:
    """Verify the auth-service access token and the caller's current admin role."""
    def unauthorized():
        return HTTPException(401, "Phiên đăng nhập không hợp lệ.", headers={"WWW-Authenticate": "Bearer"})

    if credentials is None:
        raise unauthorized()
    if not JWT_SECRET_KEY:
        raise HTTPException(503, "Xác thực JWT chưa được cấu hình.")
    try:
        claims = jwt.decode(
            credentials.credentials, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "iat", "exp", "role"]},
        )
    except jwt.InvalidTokenError:
        raise unauthorized() from None
    subject = claims["sub"]
    if not isinstance(subject, str) or not ObjectId.is_valid(subject):
        raise unauthorized()
    try:
        admin = get_database()["users"].find_one({"_id": ObjectId(subject)}, {"role": 1, "name": 1, "email": 1})
    except PyMongoError:
        raise HTTPException(503, "Chưa thể xác minh quyền admin.") from None
    if not admin or admin.get("role") != claims["role"]:
        raise HTTPException(403, "Yêu cầu quyền admin.")
    return {"id": str(ObjectId(subject)), "role": admin["role"], "name": admin.get("name"),
            "email": admin.get("email") or ""}


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Yêu cầu quyền admin.")
    return user


def require_original_download_admin(user: dict = Depends(require_admin)) -> str:
    return user["id"]
