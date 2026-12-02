import { AUTH_SERVICE_URL, USE_GATEWAY, authApi } from "@/lib/services";

const CANONICAL_ORIGIN = (
  import.meta.env.VITE_CANONICAL_ORIGIN ?? ""
).trim().replace(/\/+$/, "");

/**
 * Auth service - chỉ xử lý Google OAuth + user info.
 *
 * Backend endpoints (chạy trực tiếp từ browser, không cần Vite proxy):
 * - GET  /auth/google/login        → bắt đầu Google OAuth
 * - GET  /auth/google/callback     → Google redirect về, trả #token=<jwt>
 * - GET  /auth/me                  → lấy thông tin user (cần JWT)
 * - POST /auth/refresh             → đổi refresh token → access token mới
 * - POST /auth/logout              → đăng xuất
 */

// ===== Types =====
export interface User {
  id: string;
  google_id?: string;
  email: string;
  name: string;
  picture?: string;
  email_verified?: boolean;
  role?: string;
  [key: string]: unknown;
}

export interface RefreshResponse {
  accessToken: string;
  token_type?: string;
  access_token?: string;
}

const API = {
  googleLogin: "/auth/google/login",
  me: "/auth/me",
  refresh: "/auth/refresh",
  logout: "/auth/logout",
};

// ===== API calls =====
export const authService = {
  /**
   * Trả về URL Google OAuth của backend.
   * Browser redirect tới đây → Google → callback → redirect về frontend/#token=xxx
   */
  getGoogleOAuthUrl(): string {
    if (USE_GATEWAY) {
      if (
        CANONICAL_ORIGIN &&
        typeof window !== "undefined" &&
        window.location.origin !== CANONICAL_ORIGIN
      ) {
        return `${CANONICAL_ORIGIN}${API.googleLogin}`;
      }
      return API.googleLogin;
    }
    return `${AUTH_SERVICE_URL}${API.googleLogin}`;
  },

  /** Lấy thông tin user hiện tại từ JWT */
  async getMe(options?: { skipSessionExpiry?: boolean }): Promise<User> {
    const config = options?.skipSessionExpiry
      ? ({ _skipSessionExpiry: true } as Record<string, unknown>)
      : undefined;
    const { data } = await authApi.get<User>(API.me, config);
    return data;
  },

  /**
   * Gọi refresh endpoint (cookie HttpOnly tự gửi) để lấy access token mới.
   *
   * KHÔNG gửi body `{}`: backend nhận `refresh_token` optional nên gửi body
   * rỗng sẽ bị Pydantic reject với 422 thay vì đọc cookie.
   */
  async refreshToken(): Promise<RefreshResponse> {
    const { data } = await authApi.post<RefreshResponse>(API.refresh, null);
    return data;
  },

  /** Đăng xuất */
  async signOut(): Promise<void> {
    await authApi.post(API.logout);
  },
};
