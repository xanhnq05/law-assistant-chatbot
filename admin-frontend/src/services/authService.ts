/**
 * Admin auth service - fixed demo admin account (TASK07G4P2).
 *
 * Admin đăng nhập bằng MỘT tài khoản cố định (`admin` / `admin`). Không có
 * Google OAuth trong luồng Admin nữa; Google OAuth vẫn dùng cho User Chat ở
 * `frontend/` và không bị đụng tới.
 *
 * This is a REAL backend authentication: the credentials are sent to the
 * auth-service, which verifies them server-side and returns a normal JWT.
 * Nothing about the credential is checked in the browser.
 */
import { authApi, type AdminRequestConfig } from "@/lib/services";

export interface AdminUser {
  id: string;
  email: string;
  name?: string;
  role: string;
  picture?: string;
}

export interface DemoLoginResponse {
  access_token: string;
  refresh_token?: string | null;
  token_type: string;
  role: string;
  username?: string;
}

const API = {
  demoLogin: "/auth/demo/login",
  me: "/auth/me",
  refresh: "/auth/refresh",
  logout: "/auth/logout",
};

export const authService = {
  /**
   * Đăng nhập bằng tài khoản quản trị cố định (username/password).
   *
   * The credential is verified by the auth-service. When the demo login is
   * disabled (or in production) the endpoint answers 404 and this call
   * rejects.
   */
  async demoLogin(username: string, password: string): Promise<DemoLoginResponse> {
    const config: AdminRequestConfig = {
      _skipSessionExpiryHandling: true,
    };
    const { data } = await authApi.post<DemoLoginResponse>(
      API.demoLogin,
      { username, password },
      config
    );
    return data;
  },

  async getMe(options?: { skipSessionExpiryHandling?: boolean }): Promise<AdminUser> {
    const config: AdminRequestConfig = options?.skipSessionExpiryHandling
      ? { _skipSessionExpiryHandling: true }
      : {};
    const { data } = await authApi.get<AdminUser>(API.me, config);
    return data;
  },

  async refreshToken(): Promise<{ accessToken: string }> {
    const config: AdminRequestConfig = {
      _skipSessionExpiryHandling: true,
    };
    const { data } = await authApi.post<{ access_token: string }>(
      API.refresh,
      undefined,
      config
    );
    return { accessToken: data.access_token };
  },

  async signOut(): Promise<void> {
    const config: AdminRequestConfig = {
      _skipSessionExpiryHandling: true,
    };
    await authApi.post(API.logout, undefined, config);
  },
};
