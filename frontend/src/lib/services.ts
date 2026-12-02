/**
 * =============================================================
 * Multi-service axios — mỗi service có 1 axios instance riêng
 * =============================================================
 *
 * Luồng hoạt động:
 * - AUTH_SERVICE_URL: gọi /auth/me, /auth/refresh, /auth/logout
 * - CHAT_SERVICE_URL: gọi /chats/* (yêu cầu JWT)
 * - RAG_SERVICE_URL:  gọi /api/chat trực tiếp (guest mode, không JWT)
 *
 * FE11 — Centralized HTTP 401 & Single-Flight Refresh Recovery:
 * - Chỉ HTTP 401 mới kích hoạt luồng refresh/recovery (403/429/5xx/network
 *   KHÔNG bao giờ trigger refresh hay logout).
 * - Single-flight refresh với generation fencing: mọi request đồng thời dùng
 *   chung 1 POST /auth/refresh (tránh rotation race làm thu hồi cookie).
 * - Chỉ auto-retry sau refresh khi an toàn theo Backend contract (GET/PATCH/
 *   DELETE hoặc POST /chats/{id}/messages có `message_id` idempotency key) và
 *   cùng session generation + cùng user `sub`.
 * - Refresh thất bại do 401 (refresh token hết hạn/thu hồi) → kết thúc phiên
 *   tập trung duy nhất 1 lần (xóa auth + private cache + toast + redirect).
 * - Refresh thất bại do lỗi mạng hoặc 500/502/503 → giữ phiên, báo lỗi tạm thời.
 */

import axios, {
  AxiosError,
  type AxiosInstance,
  type InternalAxiosRequestConfig,
} from "axios";
import {
  canSafelyRetryAfterRefresh,
  coordinateTokenRefresh,
  extractTokenSubject,
  getUserSessionGeneration,
  isNonSessionAuthEndpoint,
  notifyUserSessionExpired,
  readStoredUserAccessToken,
  type RefreshOutcome,
} from "@/lib/userSession";

export const USE_GATEWAY = import.meta.env.VITE_USE_GATEWAY === "true";

function resolveDevUrl(envValue: string | undefined, fallback: string): string {
  if (envValue !== undefined) return envValue.trim().replace(/\/+$/, "");
  return fallback;
}

export const AUTH_SERVICE_URL =
  import.meta.env.VITE_USE_GATEWAY === "true"
    ? ""
    : resolveDevUrl(
        import.meta.env.VITE_AUTH_SERVICE_URL,
        import.meta.env.DEV ? "http://localhost:8001" : ""
      );
export const CHAT_SERVICE_URL =
  import.meta.env.VITE_USE_GATEWAY === "true"
    ? ""
    : resolveDevUrl(
        import.meta.env.VITE_CHAT_SERVICE_URL,
        import.meta.env.DEV ? "http://localhost:8002" : ""
      );
export const RAG_SERVICE_URL =
  import.meta.env.VITE_USE_GATEWAY === "true"
    ? ""
    : resolveDevUrl(
        import.meta.env.VITE_RAG_SERVICE_URL,
        import.meta.env.DEV ? "http://localhost:8003" : ""
      );

export interface UserAxiosRequestConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
  _sessionGeneration?: number;
  _requestSub?: string | null;
  _skipSessionExpiry?: boolean;
}

export interface SessionRefreshedNoRetryError extends AxiosError {
  _sessionRefreshedNoRetry?: boolean;
}

export function isSessionRefreshedNoRetryError(err: unknown): boolean {
  return Boolean(
    err &&
      typeof err === "object" &&
      (err as { _sessionRefreshedNoRetry?: boolean })._sessionRefreshedNoRetry ===
        true
  );
}

// =====================================================================
// Helper: tạo axios instance cơ bản
// =====================================================================
function createInstance(baseURL: string) {
  return axios.create({
    baseURL,
    withCredentials: true, // refreshToken HttpOnly cookie từ auth-service
    headers: { "Content-Type": "application/json" },
    timeout: 30000,
  });
}

// =====================================================================
// Single-flight refresh helper dùng chung cho authApi, chatApi & useAuthStore
// =====================================================================

/**
 * Đổi refresh token (HttpOnly cookie) lấy access token mới.
 *
 * LƯU Ý: KHÔNG gửi body `{}` — backend khai báo `refresh_token` optional nên
 * gửi `{}` khiến Pydantic validate body rỗng và trả 422 thay vì đọc cookie.
 * Gửi `null` ⇒ không có body ⇒ server đọc cookie `tlpl_refresh`.
 */
async function requestNewAccessToken(): Promise<string> {
  const refreshRes = await axios.post(
    `${AUTH_SERVICE_URL}/auth/refresh`,
    null,
    {
      withCredentials: true,
      timeout: 15000,
    }
  );
  const newToken: string | undefined =
    refreshRes.data?.accessToken || refreshRes.data?.access_token;
  if (!newToken) {
    throw new Error("No access token from refresh");
  }
  return newToken;
}

/**
 * Thực thi single-flight, cross-tab-safe refresh gắn chặt với `requestGeneration`
 * và `expectedSubject` (FE11R). Mọi caller đồng thời chờ cùng 1 promise để bảo vệ
 * cơ chế rotation 1-shot và chặn commit token sai tài khoản.
 */
export function refreshUserAccessToken(
  requestGeneration: number = getUserSessionGeneration(),
  expectedSubject?: string | null
): Promise<RefreshOutcome> {
  return coordinateTokenRefresh(requestGeneration, requestNewAccessToken, {
    expectedSubject,
  });
}

// =====================================================================
// Shared request + response interceptors cho mọi service yêu cầu JWT
// =====================================================================

function attachAuthRequestInterceptor(instance: AxiosInstance) {
  instance.interceptors.request.use((config) => {
    const reqConfig = config as UserAxiosRequestConfig;
    const accessToken = readStoredUserAccessToken();
    if (reqConfig._sessionGeneration === undefined) {
      reqConfig._sessionGeneration = getUserSessionGeneration();
    }
    if (reqConfig._requestSub === undefined) {
      reqConfig._requestSub = extractTokenSubject(accessToken);
    }
    if (accessToken && reqConfig.headers && !reqConfig.headers.Authorization) {
      reqConfig.headers.Authorization = `Bearer ${accessToken}`;
    }
    return reqConfig;
  });
}

/**
 * Centralized HTTP 401 recovery interceptor (FE11-B & FE11-C):
 * - Chỉ xử lý HTTP 401 (403/429/5xx/network KHÔNG chạm tới phiên đăng nhập).
 * - Loại trừ các auth endpoint (/auth/refresh, /auth/logout, OAuth login/callback)
 *   và request gắn `_skipSessionExpiry` (OAuth callback `/auth/me`).
 * - Khi gặp 401 lần đầu: gọi single-flight refresh cho đúng `requestGeneration`.
 *   - Refresh OK + cùng generation + cùng `sub` + method an toàn → retry 1 lần.
 *   - Refresh OK nhưng POST không idempotent → giữ phiên, không auto-replay.
 *   - Refresh 401 → kết thúc phiên tập trung 1 lần (`notifyUserSessionExpired`).
 *   - Refresh network/5xx → KHÔNG logout, ném lỗi transient để caller hiển thị retry.
 * - Khi retry vẫn trả 401 (`_retry === true`): kết thúc phiên, không lặp vô hạn.
 */
function attachAuthRefreshInterceptor(instance: AxiosInstance) {
  instance.interceptors.response.use(
    (response) => response,
    async (error: AxiosError) => {
      const original = error.config as UserAxiosRequestConfig | undefined;
      if (!original) throw error;

      const status = error.response?.status;
      if (status !== 401) {
        throw error;
      }

      const url = original.url ?? "";
      if (isNonSessionAuthEndpoint(url) || original._skipSessionExpiry) {
        throw error;
      }

      const requestGeneration =
        original._sessionGeneration ?? getUserSessionGeneration();

      // Late 401 từ phiên cũ đã kết thúc/chuyển tài khoản → bỏ qua hoàn toàn
      if (requestGeneration !== getUserSessionGeneration()) {
        throw error;
      }

      // Đã retry 1 lần sau refresh nhưng vẫn 401 → phiên thực sự hết hiệu lực
      if (original._retry) {
        notifyUserSessionExpired({ requestGeneration, url });
        throw error;
      }

      original._retry = true;

      const outcome = await refreshUserAccessToken(
        requestGeneration,
        original._requestSub
      );

      if (outcome.ok) {
        // Kiểm tra lại generation và subject (tránh ghi đè giữa 2 tài khoản khác nhau)
        if (requestGeneration !== getUserSessionGeneration()) {
          throw error;
        }
        const newSub = extractTokenSubject(outcome.accessToken);
        if (original._requestSub && newSub && original._requestSub !== newSub) {
          notifyUserSessionExpired({ requestGeneration, url });
          throw error;
        }

        if (canSafelyRetryAfterRefresh(original)) {
          if (original.headers) {
            original.headers.Authorization = `Bearer ${outcome.accessToken}`;
          }
          return instance(original);
        }

        // Non-idempotent POST (ví dụ POST /chats/ không có idempotency key):
        // phiên đã được làm mới thành công, nhưng KHÔNG tự replay mù quáng.
        const noReplayErr = error as SessionRefreshedNoRetryError;
        noReplayErr._sessionRefreshedNoRetry = true;
        throw noReplayErr;
      }

      if (
        outcome.kind === "unauthorized" ||
        outcome.kind === "subject_mismatch"
      ) {
        notifyUserSessionExpired({ requestGeneration, url });
        throw error;
      }

      if (outcome.kind === "transient") {
        // Lỗi mạng hoặc Backend 500/502/503 khi refresh: KHÔNG xóa token/logout.
        throw outcome.error ?? error;
      }

      // outcome.kind === "stale" (user đã chủ động đăng xuất trong lúc refresh pending)
      throw error;
    }
  );
}

// =====================================================================
// AUTH INSTANCE — /auth/me, /auth/refresh, /auth/logout
// =====================================================================
const authInstance = createInstance(AUTH_SERVICE_URL);
attachAuthRequestInterceptor(authInstance);
attachAuthRefreshInterceptor(authInstance);

// =====================================================================
// CHAT INSTANCE — /chats/* (cùng JWT_SECRET_KEY với auth-service)
// =====================================================================
const chatInstance = createInstance(CHAT_SERVICE_URL);
attachAuthRequestInterceptor(chatInstance);
attachAuthRefreshInterceptor(chatInstance);

// =====================================================================
// Service exports
// =====================================================================
export const authApi = authInstance;
export const chatApi = chatInstance;
