import { create } from "zustand";
import { persist } from "zustand/middleware";
import { toast } from "sonner";
import {
  SESSION_EXPIRED_MESSAGE,
  advanceAdminSessionGeneration,
  classifyAdminApiError,
  clearStoredAdminToken,
  getAdminSessionGeneration,
  inspectAdminToken,
  readStoredAdminToken,
  registerAdminSessionExpiryHandler,
  writeStoredAdminToken,
} from "@/lib/adminSession";
import { authService, type AdminUser } from "@/services/authService";
import { clearDocumentDetailCache } from "@/services/documentService";

export type AdminSessionStatus =
  | "idle"
  | "checking"
  | "authenticated"
  | "unauthenticated";

const SESSION_EXPIRED_TOAST_ID = "admin-session-expired";

/**
 * Admin auth store (FE09 — validated session lifecycle & recovery).
 *
 * - Lưu token riêng (`adminToken`) và persist `{ token, user }` trong
 *   `admin-auth-storage`, nhưng KHÔNG coi việc có token trong localStorage
 *   là đủ để mở protected routes.
 * - Khi mở/reload Admin Portal, `validateSession()` kiểm tra JWT `exp` cục bộ
 *   và xác thực lại với Backend `GET /auth/me`.
 * - Khi protected API trả HTTP 401 cho đúng `sessionGeneration` hiện tại,
 *   `expireSession()` chỉ chạy ĐÚNG MỘT LẦN: xóa token/auth state, xóa
 *   document cache, đặt thông báo hết phiên và chuyển về `/login`.
 * - Không đụng tới theme preference (`tlpl_admin_theme`).
 */
interface AuthState {
  token: string | null;
  user: AdminUser | null;
  sessionStatus: AdminSessionStatus;
  loading: boolean;
  error: string | null;
  sessionNotice: string | null;
  connectionError: string | null;

  demoLogin: (username: string, password: string) => Promise<boolean>;
  signOut: () => Promise<void>;
  validateSession: (options?: { force?: boolean }) => Promise<void>;
  fetchMe: () => Promise<void>;
  expireSession: (
    requestGeneration: number,
    options?: { message?: string; showToast?: boolean }
  ) => boolean;
  clearError: () => void;
  clearSessionNotice: () => void;
  isAdmin: () => boolean;
}

// Single-flight deduplication for concurrent startup/reload session validation calls
let activeValidationPromise: Promise<void> | null = null;

export const useAdminAuth = create<AuthState>()(
  persist(
    (set, get) => ({
      token: null,
      user: null,
      sessionStatus: "idle",
      loading: false,
      error: null,
      sessionNotice: null,
      connectionError: null,

      isAdmin: () =>
        get().sessionStatus === "authenticated" &&
        Boolean(get().token) &&
        get().user?.role === "admin",

      /**
       * Đăng nhập tài khoản demo cố định (`admin` / `admin`) qua Backend `/auth/demo/login`.
       * Sai tài khoản/mật khẩu trả HTTP 401 từ login endpoint và chỉ báo lỗi form,
       * không kích hoạt session-expiration handling.
       */
      async demoLogin(username: string, password: string) {
        // Invalidate any stale in-flight validation/requests from a previous session
        const loginGen = advanceAdminSessionGeneration();
        activeValidationPromise = null;
        toast.dismiss(SESSION_EXPIRED_TOAST_ID);

        set({
          loading: true,
          error: null,
          sessionNotice: null,
          connectionError: null,
        });

        try {
          const result = await authService.demoLogin(username, password);
          const token = result.access_token;
          if (!token) {
            clearStoredAdminToken();
            set({
              loading: false,
              token: null,
              user: null,
              sessionStatus: "unauthenticated",
              error: "Không nhận được token đăng nhập.",
            });
            return false;
          }

          writeStoredAdminToken(token);

          // Nạp user từ backend để role luôn là nguồn sự thật.
          const user = await authService.getMe({ skipSessionExpiryHandling: true });
          if (loginGen !== getAdminSessionGeneration()) {
            return false;
          }

          if (user.role !== "admin") {
            clearDocumentDetailCache();
            clearStoredAdminToken();
            advanceAdminSessionGeneration();
            set({
              error: `Tài khoản ${user.email} không có quyền admin (role=${user.role}).`,
              token: null,
              user: null,
              sessionStatus: "unauthenticated",
              loading: false,
            });
            return false;
          }

          // Fresh authenticated session: ensure no stale cached document details carry over
          clearDocumentDetailCache();
          advanceAdminSessionGeneration();
          set({
            token,
            user,
            sessionStatus: "authenticated",
            loading: false,
            error: null,
            sessionNotice: null,
            connectionError: null,
          });
          return true;
        } catch (err) {
          if (loginGen !== getAdminSessionGeneration()) {
            return false;
          }
          clearStoredAdminToken();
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
          } else if (status === 403) {
            message = detail || "Tài khoản không có quyền truy cập quản trị.";
          } else if (status === 500 || status === 502 || status === 503 || status === 504) {
            message = "Máy chủ xác thực đang tạm thời không khả dụng. Vui lòng thử lại sau.";
          } else if (!(err as { response?: unknown })?.response) {
            message = "Không thể kết nối tới máy chủ xác thực. Vui lòng kiểm tra kết nối mạng.";
          } else {
            message = detail || "Không đăng nhập được. Vui lòng thử lại.";
          }
          set({
            loading: false,
            error: message,
            token: null,
            user: null,
            sessionStatus: "unauthenticated",
          });
          return false;
        }
      },

      /**
       * Đăng xuất chủ động (gọi sau khi admin xác nhận trên ConfirmModal FE02).
       * Tăng sessionGeneration trước để mọi request 401 đang bay dở không báo nhầm hết phiên.
       */
      async signOut() {
        advanceAdminSessionGeneration();
        activeValidationPromise = null;
        toast.dismiss(SESSION_EXPIRED_TOAST_ID);

        try {
          await authService.signOut();
        } catch {
          /* ignore network/logout errors */
        }

        clearDocumentDetailCache();
        clearStoredAdminToken();
        set({
          token: null,
          user: null,
          sessionStatus: "unauthenticated",
          loading: false,
          error: null,
          sessionNotice: null,
          connectionError: null,
        });
      },

      /**
       * Kết thúc phiên bị hết hạn / không hợp lệ (HTTP 401 hoặc token expired).
       * - Không hiển thị confirmation modal.
       * - Chỉ chạy ĐÚNG MỘT LẦN cho mỗi `sessionGeneration`; bỏ qua hoàn toàn 401 muộn từ phiên cũ.
       * - Dọn token, auth state, document cache; giữ nguyên theme preference.
       */
      expireSession(requestGeneration, options) {
        if (requestGeneration !== getAdminSessionGeneration()) {
          return false;
        }

        const state = get();
        const hadSessionState = Boolean(
          state.token ||
            state.user ||
            readStoredAdminToken() ||
            state.sessionStatus === "authenticated" ||
            state.sessionStatus === "checking"
        );

        if (!hadSessionState && state.sessionStatus === "unauthenticated") {
          return false;
        }

        // Advance generation first so concurrent 401 responses become no-ops immediately
        advanceAdminSessionGeneration();
        activeValidationPromise = null;

        clearDocumentDetailCache();
        clearStoredAdminToken();

        const message = options?.message || SESSION_EXPIRED_MESSAGE;
        set({
          token: null,
          user: null,
          sessionStatus: "unauthenticated",
          loading: false,
          error: null,
          connectionError: null,
          sessionNotice: message,
        });

        if (options?.showToast !== false) {
          toast.warning(message, { id: SESSION_EXPIRED_TOAST_ID });
        }
        return true;
      },

      /**
       * Xác thực phiên khi mở/reload Admin Portal (FE09-A).
       * 1. Nếu không có token → `unauthenticated` (không báo lỗi hết phiên).
       * 2. Nếu token malformed hoặc `exp` đã hết hạn → kết thúc phiên ngay, không vào protected page.
       * 3. Nếu token còn hạn cục bộ → gọi `GET /auth/me` xác thực với Backend:
       *    - 200 + role="admin" → `authenticated`.
       *    - 401 → `expireSession()` (xóa state + cache + báo hết phiên).
       *    - 403 → báo không có quyền admin, xóa state.
       *    - 5xx / network error → KHÔNG logout nhầm! Giữ nguyên token hợp lệ để retry.
       */
      async validateSession(options) {
        const force = Boolean(options?.force);
        if (!force && activeValidationPromise) {
          return activeValidationPromise;
        }

        const currentState = get();
        if (!force && currentState.sessionStatus === "authenticated" && currentState.token && currentState.user?.role === "admin") {
          // Still double-check local expiry in case user navigated after token expired
          const localCheck = inspectAdminToken(readStoredAdminToken() ?? currentState.token);
          if (localCheck.valid) {
            return;
          }
        }

        const storedToken = readStoredAdminToken();
        const persistedToken = currentState.token;
        const candidateToken = storedToken ?? persistedToken;

        // Brand-new visitor / signed-out browser: no token anywhere
        if (!candidateToken) {
          clearStoredAdminToken();
          set({
            token: null,
            user: null,
            sessionStatus: "unauthenticated",
            loading: false,
            connectionError: null,
          });
          return;
        }

        // Local JWT shape & expiration check BEFORE allowing protected pages to mount
        const tokenCheck = inspectAdminToken(candidateToken);
        if (!tokenCheck.valid) {
          get().expireSession(getAdminSessionGeneration(), {
            message: SESSION_EXPIRED_MESSAGE,
            showToast: true,
          });
          return;
        }

        // Keep localStorage["adminToken"] synchronized with persisted token
        writeStoredAdminToken(candidateToken);

        const prevUserId = currentState.user?.id ?? null;
        const validationGen = getAdminSessionGeneration();

        set({
          token: candidateToken,
          sessionStatus: "checking",
          loading: true,
          connectionError: null,
        });

        let task: Promise<void> | null = null;
        task = (async () => {
          try {
            const user = await authService.getMe({ skipSessionExpiryHandling: true });
            if (validationGen !== getAdminSessionGeneration()) {
              return;
            }

            if (user.role !== "admin") {
              clearDocumentDetailCache();
              clearStoredAdminToken();
              advanceAdminSessionGeneration();
              set({
                error: `Tài khoản ${user.email || ""} không có quyền admin (role=${user.role}).`.trim(),
                token: null,
                user: null,
                sessionStatus: "unauthenticated",
                sessionNotice: null,
                connectionError: null,
                loading: false,
              });
              return;
            }

            if (prevUserId && prevUserId !== user.id) {
              clearDocumentDetailCache();
            }

            set({
              token: candidateToken,
              user,
              sessionStatus: "authenticated",
              sessionNotice: null,
              error: null,
              connectionError: null,
              loading: false,
            });
          } catch (err) {
            if (validationGen !== getAdminSessionGeneration()) {
              return;
            }

            const classified = classifyAdminApiError(err);

            if (classified.kind === "unauthorized") {
              get().expireSession(validationGen, {
                message: SESSION_EXPIRED_MESSAGE,
                showToast: true,
              });
              return;
            }

            if (classified.kind === "forbidden") {
              clearDocumentDetailCache();
              clearStoredAdminToken();
              advanceAdminSessionGeneration();
              set({
                token: null,
                user: null,
                sessionStatus: "unauthenticated",
                sessionNotice: null,
                connectionError: null,
                error: classified.message,
                loading: false,
              });
              return;
            }

            // 500/502/503/504 or Network error: DO NOT log out a non-expired session!
            const latest = get();
            if (latest.user?.role === "admin") {
              set({
                token: candidateToken,
                sessionStatus: "authenticated",
                connectionError: null,
                loading: false,
              });
            } else {
              set({
                token: candidateToken,
                sessionStatus: "idle",
                connectionError: classified.message,
                loading: false,
              });
            }
          } finally {
            if (activeValidationPromise === task) {
              activeValidationPromise = null;
            }
          }
        })();

        activeValidationPromise = task;
        return task;
      },

      async fetchMe() {
        return get().validateSession({ force: true });
      },

      clearError() {
        set({ error: null });
      },

      clearSessionNotice() {
        set({ sessionNotice: null });
      },
    }),
    {
      name: "admin-auth-storage",
      partialize: (state) => ({ token: state.token, user: state.user }),
    }
  )
);

// Wire centralized Axios 401 handler to the active Zustand auth store
registerAdminSessionExpiryHandler(({ requestGeneration }) =>
  useAdminAuth.getState().expireSession(requestGeneration, {
    message: SESSION_EXPIRED_MESSAGE,
    showToast: true,
  })
);
