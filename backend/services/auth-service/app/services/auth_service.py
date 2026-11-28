"""Authentication orchestrator.

Quy trình xử lý Google login (tách bạch với HTTP & DB):
    handle_google_login(request)
        1. Lấy Google user info từ request (Google OAuth repo)
        2. Tìm user trong MongoDB theo google_id
        3. Nếu chưa có: tạo user + tạo chat_history rỗng
        4. Nếu có rồi: cập nhật last_login
        5. Tạo JWT (access token)
        6. Tạo session + refresh token (lưu hash vào collection `sessions`)
        7. Trả về LoginResponse

Ngoài ra:
    refresh_access_token(refresh_token) : đổi refresh token lấy access token mới
    logout_session(refresh_token)       : thu hồi session (đăng xuất)

Không truy cập trực tiếp MongoDB / Google OAuth / JWT — tất cả qua
repositories layer.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException, Request, status

from app.core.config import log
from app.repositories.google_oauth import get_google_user_info
from app.repositories.jwt_helper import create_access_token
from app.repositories.user_repository import (
    create_user,
    find_user_by_google_id,
    load_user,
    update_last_login,
)
from app.repositories.chat_history_repository import create_initial_chat_history
from app.repositories.session_repository import (
    create_session,
    revoke_session,
    rotate_session,
)


def _client_meta(request: Request) -> Tuple[Optional[str], Optional[str]]:
    """Lấy (user_agent, ip) của client để ghi vào session (chỉ mang tính thông tin).

    Sau nginx, request.client.host là IP của container nginx nên ưu tiên
    X-Forwarded-For (nginx.conf đã set header này).
    """
    user_agent = request.headers.get("user-agent")
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        ip_address = forwarded.split(",")[0].strip() or None
    else:
        ip_address = request.client.host if request.client else None
    return user_agent, ip_address


async def handle_google_login(request: Request) -> Dict[str, Any]:
    """Xử lý toàn bộ luồng Google login → trả dict {user, access_token, ...}."""
    try:
        # 1. Google user info
        google_user = await get_google_user_info(request)
        if not google_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unable to retrieve Google user information",
            )

        google_id = google_user.get("sub")
        if not google_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Google user ID is missing",
            )

        # 2. Find existing user
        user = find_user_by_google_id(google_id)
        is_new_user = False

        # 3. Create if missing
        if user is None:
            user = create_user(google_user)
            # Khởi tạo document chat_history rỗng cho user mới.
            try:
                create_initial_chat_history(user["_id"])
            except Exception as exc:
                log.warning("Không tạo được chat_history ban đầu: %s", exc)
            is_new_user = True
        else:
            updated = update_last_login(user["_id"])
            if updated is not None:
                user = updated

        if not user:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unable to process user information",
            )

        user_id = user.get("_id")
        role = user.get("role", "user")
        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="User ID is missing",
            )

        # 4. JWT
        access_token = create_access_token(user_id=str(user_id), role=role)

        # 5. Refresh token — nếu lỗi thì vẫn cho đăng nhập (chỉ mất tính năng
        #    tự đăng nhập lại ở lần sau), giống cách xử lý chat_history ở trên.
        refresh_token: Optional[str] = None
        try:
            user_agent, ip_address = _client_meta(request)
            refresh_token, _ = create_session(str(user_id), user_agent, ip_address)
        except Exception as exc:
            log.warning("Không tạo được session / refresh token: %s", exc)

        # 6. Safe response
        return {
            "user": {
                "id": str(user_id),
                "google_id": user.get("google_id"),
                "email": user.get("email"),
                "name": user.get("name"),
                "picture": user.get("picture"),
                "email_verified": user.get("email_verified", False),
                "role": role,
            },
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "is_new_user": is_new_user,
        }

    except HTTPException:
        raise
    except Exception as exc:
        log.exception("Google login failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Google login failed. Error: {exc}",
        ) from exc


async def get_current_user(request: Request) -> str:
    """Trích xuất user_id từ JWT trong Authorization header.

    Raises 401 nếu thiếu / sai token, 404 nếu user không tồn tại.
    """
    from app.repositories.jwt_helper import decode_access_token

    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header is missing",
            headers={"WWW-Authenticate": "Bearer"},
        )

    parts = auth_header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(parts[1])
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token is missing subject",
        )

    if load_user(user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return user_id


def refresh_access_token(refresh_token: str) -> Dict[str, Any]:
    """Đổi refresh token lấy access token mới + refresh token mới (rotation).

    Raises:
        HTTPException 401 nếu refresh token không hợp lệ / đã thu hồi / hết hạn
        hoặc user tương ứng không còn tồn tại.
    """
    rotated = rotate_session(refresh_token)
    if rotated is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )
    new_refresh_token, session = rotated

    user = load_user(session["user_id"])
    if user is None:
        # User đã bị xoá: thu hồi luôn session để không dùng lại được.
        revoke_session(new_refresh_token)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )

    # TASK07G4P: a refresh session issued while the demo login was active
    # must NOT survive the demo mode being switched off. Otherwise the
    # fixed demo credential would keep producing valid admin tokens through
    # /auth/refresh, which is exactly the bypass we are closing.
    from app.services.demo_auth import demo_login_enabled, is_demo_user

    if is_demo_user(user) and not demo_login_enabled():
        revoke_session(new_refresh_token)
        log.warning(
            "Revoked a refresh session of the demo account: the demo login "
            "is no longer enabled for this deployment."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    access_token = create_access_token(
        user_id=str(user["_id"]), role=user.get("role", "user")
    )
    return {
        "access_token": access_token,
        "refresh_token": new_refresh_token,
        "token_type": "bearer",
    }


def logout_session(refresh_token: str) -> bool:
    """Thu hồi session ứng với refresh token. True nếu có session bị thu hồi."""
    return revoke_session(refresh_token)
