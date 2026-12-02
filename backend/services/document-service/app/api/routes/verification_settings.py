"""Same-origin Admin Portal proxy for the setting owned by rag-service."""
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

router = APIRouter(prefix="/admin/settings", tags=["admin"])
rag_service_url = os.getenv("RAG_SERVICE_URL", "http://localhost:8003").rstrip("/")


@router.get("/verification", operation_id="get_verification_setting")
@router.put("/verification", operation_id="put_verification_setting")
async def proxy_verification(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
) -> Response:
    if credentials is None:
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ.", headers={"WWW-Authenticate": "Bearer"})
    headers = {"Authorization": f"Bearer {credentials.credentials}"}
    body = None
    if request.method == "PUT":
        headers["Content-Type"] = request.headers.get("Content-Type", "application/json")
        body = await request.body()
    try:
        async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
            upstream = await client.request(
                request.method, f"{rag_service_url}/internal/admin/settings/verification",
                headers=headers, content=body,
            )
    except httpx.HTTPError:
        raise HTTPException(503, "Chưa thể kết nối cấu hình xác minh.") from None
    response_headers = {"Cache-Control": "no-store"}
    for name in ("Content-Type", "WWW-Authenticate"):
        if name in upstream.headers:
            response_headers[name] = upstream.headers[name]
    return Response(upstream.content, status_code=upstream.status_code, headers=response_headers)
