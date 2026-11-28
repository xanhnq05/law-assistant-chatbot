import { create } from "zustand";
import { persist } from "zustand/middleware";
import { authService, type AdminUser } from "@/services/authService";

/**
 * Admin auth store.
 *
 * Lưu token riêng (`adminToken`) để không lẫn với user SPA.
 * Chỉ user có role="admin" mới vào được /upload.
 *
 * TASK07G4P2: luồng Admin chỉ dùng tài khoản demo cố định. Vì vậy
 * `parseOAuthToken` (parse `#token=` từ URL) bị gỡ khỏi luồng Admin.
 * Việc xác thực diễn ra ở auth-service (backend); store chỉ lưu token
 * trả về và nạp lại user qua /auth/me.
 */
interface AuthState {
  token: string | null;
  user: AdminUser | null;
  loading: boolean;
  error: string | null;

  demoLogin: (username: string, password: string) => Promise<boolean>;
  signOut: () => Promise<void>;
  fetchMe: () => Promise<void>;
  clearError: () => void;
  isAdmin: () => boolean;
}

export const useAdminAuth = create<AuthState>()(
  persist(
    (set, get) => ({
      token: null,
      user: null,
      loading: false,
      error: null,

      isAdmin: () => get().user?.role === "admin",

      /**
       * TASK07G4O - đăng nhập tài khoản demo cố định.
       *
       * Returns true when the session is established. On failure the error
       * message is stored in the store and the browser keeps NO token, so a
       * rejected login can never leave a usable session behind.
       */
      async demoLogin(username: string, password: string) {
        set({ loading: true, error: null });
        try {
          const result = await authService.demoLogin(username, password);
          const token = result.access_token;
          if (!token) {
            set({
              loading: false,
              error: "Không nhận được token đăng nhập.",
            });
            return false;
          }
          localStorage.setItem("adminToken", token);
          set({ token, loading: false });

          // Nạp user từ backend để role luôn là nguồn sự thật.
          const user = await authService.getMe();
          if (user.role !== "admin") {
            set({
              error: `Tài khoản ${user.email} không có quyền admin (role=${user.role}).`,
              token: null,
              user: null,
              loading: false,
            });
            localStorage.removeItem("adminToken");
            return false;
          }
          set({ user, loading: false, error: null });
          return true;
        } catch (err) {
          const status = (err as { response?: { status?: number } })?.response
            ?.status;
          const detail = (err as { response?: { data?: { detail?: string } } })
            ?.response?.data?.detail;
          let message: string;
          if (status === 404) {
            message =
              "Đăng nhập quản trị chưa được bật trên môi trường này.";
          } else if (status === 401) {
            message = detail || "Sai tên đăng nhập hoặc mật khẩu.";
          } else {
            message = detail || "Không đăng nhập được. Vui lòng thử lại.";
          }
          set({ loading: false, error: message, token: null, user: null });
          localStorage.removeItem("adminToken");
          return false;
        }
      },

      async signOut() {
        try {
          await authService.signOut();
        } catch {
          /* ignore */
        }
        set({ token: null, user: null, error: null });
        localStorage.removeItem("adminToken");
        localStorage.removeItem("adminUser");
      },

      async fetchMe() {
        if (!get().token) return;
        set({ loading: true, error: null });
        try {
          const user = await authService.getMe();
          if (user.role !== "admin") {
            set({
              error: `Tài khoản không có quyền admin (role=${user.role}).`,
              token: null,
              user: null,
              loading: false,
            });
            localStorage.removeItem("adminToken");
            return;
          }
          set({ user, loading: false });
        } catch (err) {
          const status = (err as { response?: { status?: number } })?.response
            ?.status;
          if (status === 401 || status === 403) {
            // thử refresh
            try {
              const refreshed = await authService.refreshToken();
              localStorage.setItem("adminToken", refreshed.accessToken);
              set({ token: refreshed.accessToken });
              const user = await authService.getMe();
              if (user.role !== "admin") {
                set({ token: null, user: null, loading: false });
                localStorage.removeItem("adminToken");
                return;
              }
              set({ user, loading: false });
            } catch {
              set({ token: null, user: null, loading: false });
              localStorage.removeItem("adminToken");
            }
          } else {
            set({ loading: false });
          }
        }
      },

      clearError() {
        set({ error: null });
      },
    }),
    {
      name: "admin-auth-storage",
      partialize: (state) => ({ token: state.token, user: state.user }),
    }
  )
);
