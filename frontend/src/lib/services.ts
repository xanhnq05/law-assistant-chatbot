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
 * Mỗi instance có retry/refresh riêng và KHÔNG ảnh hưởng lẫn nhau:
 *  - auth fail → caller xử lý (vd: xóa token, set isAuthenticated=false)
 *  - chat fail → caller xử lý (vd: ẩn sidebar history, vẫn dùng guest)
 *  - rag fail → caller xử lý (vd: show "hệ thống bận")
 *
 * Auth-service có retry/refresh logic:
 * - accessToken hết hạn (401/403) → tự gọi /auth/refresh → retry
 * - Refresh fail → caller xử lý (thường là xóa token)
 *
 * Chat-service KHÔNG có refresh (vì cùng JWT_SECRET_KEY với auth-service
 * nên cùng verify được — khi auth refresh xong, chat sẽ pass).
 * Nhưng nếu chat trả 401, ta clear token + chuyển về guest.
 */

import axios, {
  AxiosError,
  type AxiosInstance,
  type InternalAxiosRequestConfig,
} from "axios";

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

// =====================================================================
// Helper: tạo axios instance cơ bản
// =====================================================================
function createInstance(baseURL: string) {
  return axios.create({
    baseURL,
    withCredentials: true, // refreshToken cookie từ auth-service
    headers: { "Content-Type": "application/json" },
    timeout: 30000,
  });
}

// =====================================================================
// AUTH INSTANCE — chỉ dùng cho auth endpoints, có refresh
// =====================================================================
const authInstance = createInstance(AUTH_SERVICE_URL);

authInstance.interceptors.request.use((config) => {
  const accessToken = localStorage.getItem("accessToken");
  if (accessToken && config.headers) {
    config.headers.Authorization = `Bearer ${accessToken}`;
  }
  return config;
});

// =====================================================================
// Refresh token — dùng chung cho authInstance VÀ chatInstance
// =====================================================================

/** Khoá tránh nhiều request refresh chạy song song (rotation là 1-shot). */
let refreshPromise: Promise<string> | null = null;

/**
 * Đổi refresh token lấy access token mới.
 *
 * LƯU Ý: KHÔNG gửi body `{}` — backend khai báo `refresh_token` optional nên
 * nhận được cả 2 trường hợp, nhưng gửi `{}` khiến Pydantic validate body rỗng
 * và trả 422 (thay vì 401 "Refresh token is missing") khiến luồng refresh
 * luôn thất bại. Gửi `null` ⇒ không có body ⇒ server đọc cookie.
 */
async function requestNewAccessToken(): Promise<string> {
  const refreshRes = await axios.post(
    `${AUTH_SERVICE_URL}/auth/refresh`,
    null,
    { withCredentials: true }
  );
  const newToken: string | undefined =
    refreshRes.data?.accessToken || refreshRes.data?.access_token;
  if (!newToken) throw new Error("No access token from refresh");
  localStorage.setItem("accessToken", newToken);
  return newToken;
}

/**
 * Refresh dùng chung: nếu đang có refresh in-flight thì chờ nó thay vì gọi
 * thêm (tránh rotation race làm mất session).
 */
function refreshAccessToken(): Promise<string> {
  if (!refreshPromise) {
    refreshPromise = requestNewAccessToken().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

/** Xoá toàn bộ dấu vết đăng nhập khi refresh thất bại. */
function clearAuthArtifacts() {
  localStorage.removeItem("accessToken");
  localStorage.removeItem("user");
  localStorage.removeItem("auth-storage");
}

/**
 * Interceptor 401/403 dùng chung.
 *
 * Khi access token hết hạn → gọi /auth/refresh (cookie HttpOnly tự đi kèm)
 * → lấy token mới → retry request gốc. Nếu refresh fail → coi như hết phiên.
 *
 * Endpoint `/auth/refresh` và `/auth/logout` được loại trừ: refresh không
 * được tự refresh (vô hạn), logout thì cũng không cần.
 */
function attachAuthRefreshInterceptor(instance: AxiosInstance) {
  instance.interceptors.response.use(
    (r) => r,
    async (error: AxiosError) => {
      const original = error.config as InternalAxiosRequestConfig & {
        _retry?: boolean;
      };
      if (!original) throw error;

      const url = original.url ?? "";
      const isAuthEndpoint =
        url.includes("/auth/refresh") || url.includes("/auth/logout");
      const isUnauthorized =
        error.response?.status === 401 || error.response?.status === 403;

      if (isUnauthorized && !isAuthEndpoint && !original._retry) {
        original._retry = true;
        try {
          const newToken = await refreshAccessToken();
          if (original.headers) {
            original.headers.Authorization = `Bearer ${newToken}`;
          }
          return instance(original);
        } catch (e) {
          // Refresh fail → hết phiên thật sự: xoá cả persist store để lần
          // reload sau không rehydrate lại user cũ (tránh vòng lặp reload).
          clearAuthArtifacts();
          throw e;
        }
      }
      throw error;
    }
  );
}

// Refresh interceptor dùng chung cho mọi service cần JWT.
attachAuthRefreshInterceptor(authInstance);

// =====================================================================
// CHAT INSTANCE — gọi chat-service:8002 (yêu cầu JWT)
// =====================================================================
const chatInstance = createInstance(CHAT_SERVICE_URL);

chatInstance.interceptors.request.use((config) => {
  const accessToken = localStorage.getItem("accessToken");
  if (accessToken && config.headers) {
    config.headers.Authorization = `Bearer ${accessToken}`;
  }
  return config;
});

// Chat-service dùng CHUNG JWT_SECRET_KEY với auth-service nên access token
// hết hạn ở đây cũng phải refresh được, nếu không mọi lần gọi /chats/* sau
// khi token hết hạn đều trả 401 → app hiện "Phiên đăng nhập hết hạn".
attachAuthRefreshInterceptor(chatInstance);

// =====================================================================
// Service exports
// =====================================================================
export const authApi = authInstance;
export const chatApi = chatInstance;
