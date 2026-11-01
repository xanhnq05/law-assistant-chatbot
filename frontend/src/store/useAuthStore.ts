import { create } from "zustand";
import { persist } from "zustand/middleware";
import { authService, type User } from "@/services/authService";

/**
 * useAuthStore - quản lý trạng thái đăng nhập.
 *
 * Guest (chưa đăng nhập) vẫn truy cập được trang chat.
 * Access token được parse từ URL hash (#token=xxx) khi OAuth callback redirect về.
 * RefreshToken được backend set vào HttpOnly cookie → tự động gửi qua axios.
 */
interface AuthState {
  accessToken: string | null;
  user: User | null;
  loading: boolean;
  error: string | null;

  // Actions
  /** Parse #token= từ URL (OAuth callback), lưu token và fetch user info */
  parseOAuthToken: (hash: string) => Promise<void>;
  signOut: () => Promise<void>;
  fetchMe: () => Promise<void>;
  /** Xoá toàn bộ dấu vết đăng nhập khỏi client (token + user + persist store). */
  clearAuth: () => void;
  setAccessToken: (token: string | null) => void;
  clearError: () => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      accessToken: null,
      user: null,
      loading: false,
      error: null,

      async parseOAuthToken(hash: string) {
        // hash dạng #token=xxx hoặc #access_token=xxx
        const params = new URLSearchParams(hash.replace(/^#/, ""));
        const token =
          params.get("token") ||
          params.get("access_token") ||
          params.get("accessToken") ||
          "";

        if (!token) return;

        set({ loading: true, error: null, accessToken: token });
        localStorage.setItem("accessToken", token);

        try {
          // Interceptor tự refresh nếu gặp 401/403 → retry luôn ở đây.
          const user = await authService.getMe();
          set({ user, loading: false });
        } catch {
          // Token không dùng được (hết hạn + refresh fail) → về guest.
          get().clearAuth();
        }
      },

      async signOut() {
        try {
          await authService.signOut();
        } catch {
          // Bỏ qua lỗi từ server
        }
        get().clearAuth();
      },

      async fetchMe() {
        if (!get().accessToken) return;
        set({ loading: true, error: null });
        try {
          // Interceptor của authApi đã tự xử lý 401/403: gọi /auth/refresh
          // rồi retry request này. Nếu refresh fail, interceptor ném lỗi
          // (status 401) và đã tự xoá dấu vết đăng nhập.
          const user = await authService.getMe();
          set({ user, loading: false });
        } catch (err) {
          const status = (err as { response?: { status?: number } })?.response?.status;
          if (status === 401 || status === 403) {
            // Refresh fail → về guest (xoá cả persist store để tránh
            // rehydrate lại user cũ khi reload).
            get().clearAuth();
            return;
          }
          // Lỗi khác → nếu auth service down thì vẫn giữ token, có thể retry sau
          set({ loading: false });
        }
      },

      /**
       * Xoá toàn bộ dấu vết đăng nhập khỏi client.
       *
       * PHẢI xoá cả 3 nơi, nếu không sẽ rơi vào vòng lặp reload:
       *  1. state của zustand  → user=null ⇒ isAuthenticated=false
       *  2. localStorage "accessToken" / "user"  → axios interceptor không gắn
       *     token hỏng nữa
       *  3. localStorage "auth-storage"  → persist middleware sẽ ghi lại
       *     state mới; nếu bỏ qua bước này thì lần reload sau zustand
       *     rehydrate lại user cũ ⇒ isAuthenticated=true ⇒ gọi API lại ⇒ 401 ⇒
       *     reload ⇒ ... (vòng lặp vô hạn)
       */
      clearAuth() {
        set({ accessToken: null, user: null, loading: false, error: null });
        localStorage.removeItem("accessToken");
        localStorage.removeItem("user");
        localStorage.removeItem("auth-storage");
      },

      setAccessToken(token) {
        set({ accessToken: token });
        if (token) localStorage.setItem("accessToken", token);
        else localStorage.removeItem("accessToken");
      },

      clearError() {
        set({ error: null });
      },
    }),
    {
      name: "auth-storage",
      // Persist cả accessToken để sau reload vẫn còn trạng thái đăng nhập.
      // Refresh token vẫn nằm trong HttpOnly cookie (backend tự gửi theo axios).
      // accessToken chỉ dùng để gọi API, không chứa sensitive data.
      partialize: (state) => ({
        accessToken: state.accessToken,
        user: state.user,
      }),
    }
  )
);