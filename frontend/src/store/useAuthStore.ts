import { create } from "zustand";
import { persist } from "zustand/middleware";
import { toast } from "sonner";
import { authService, type User } from "@/services/authService";
import { refreshUserAccessToken } from "@/lib/services";
import {
  USER_ACCESS_TOKEN_KEY,
  USER_AUTH_STORAGE_KEY,
  USER_SESSION_EXPIRED_MESSAGE,
  VALIDATION_THROTTLE_MS,
  advanceUserSessionGeneration,
  clearStoredUserAuth,
  extractTokenSubject,
  getUserSessionGeneration,
  inspectUserToken,
  notifyUserSessionExpired,
  readStoredUserAccessToken,
  registerUserSessionHandlers,
  writeStoredUserAccessToken,
} from "@/lib/userSession";
import { useChatStore } from "@/store/useChatStore";

export type SessionValidationReason =
  | "startup"
  | "visibility"
  | "focus"
  | "manual";

/**
 * useAuthStore — quản lý vòng đời phiên đăng nhập User Frontend (FE11).
 *
 * Nguyên tắc:
 * - Guest (không có accessToken và không có user) KHÔNG bị validate hay logout.
 * - Không bao giờ tin localStorage đơn thuần: kiểm tra JWT `exp`/format và xác
 *   minh với Backend `/auth/me` hoặc làm mới qua single-flight `/auth/refresh`.
 * - Khi phiên thực sự hết hạn (refresh 401 hoặc retry 401): xóa sạch auth state,
 *   xóa private chat sessions (giữ nguyên Guest & theme), hiển thị đúng 1 toast
 *   và điều hướng về `/sign-in` mà không mở confirmation modal.
 * - Lỗi 403/429/500/502/503 hoặc mất kết nối mạng KHÔNG bao giờ đăng xuất người dùng.
 * - Đồng bộ trạng thái đăng nhập/đăng xuất/đổi tài khoản giữa nhiều browser tabs.
 */
interface AuthState {
  accessToken: string | null;
  user: User | null;
  loading: boolean;
  validating: boolean;
  sessionValidated: boolean;
  lastValidatedAt: number;
  error: string | null;
  sessionExpiredNotice: string | null;
  redirectToSignInSeq: number;

  // Actions
  /** Parse #token= từ URL (Google OAuth callback), lưu token và fetch user info */
  parseOAuthToken: (hash: string) => Promise<boolean>;
  /** Ghi nhận lỗi từ Google OAuth callback (?login_error=...) — không nhầm thành hết phiên */
  handleOAuthCallbackError: (message: string) => void;
  /** Xác minh phiên đăng nhập (startup, reload, visibilitychange, focus) */
  validateSession: (reason?: SessionValidationReason) => Promise<boolean>;
  /** Đảm bảo có access token còn hạn trước thao tác quan trọng (vd: POST /chats/) */
  ensureFreshAccessToken: () => Promise<"ok" | "expired" | "transient" | "guest">;
  /** Đăng xuất chủ động (được gọi sau FE02 ConfirmModal) */
  signOut: () => Promise<void>;
  /** Backward-compatible alias for validateSession("manual") */
  fetchMe: () => Promise<void>;
  /** Xoá toàn bộ dấu vết đăng nhập khỏi client (token + user + persist store) */
  clearAuth: () => void;
  setAccessToken: (token: string | null) => void;
  clearError: () => void;
  clearSessionExpiredNotice: () => void;
  /** Đồng bộ auth state khi tab khác đăng xuất, refresh hoặc đổi tài khoản */
  syncFromStorageEvent: (event: StorageEvent) => void;
}

let inFlightValidation: {
  generation: number;
  promise: Promise<boolean>;
} | null = null;

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      accessToken: null,
      user: null,
      loading: false,
      validating: false,
      sessionValidated: false,
      lastValidatedAt: 0,
      error: null,
      sessionExpiredNotice: null,
      redirectToSignInSeq: 0,

      async parseOAuthToken(hash: string): Promise<boolean> {
        const params = new URLSearchParams(hash.replace(/^#/, ""));
        const token =
          params.get("token") ||
          params.get("access_token") ||
          params.get("accessToken") ||
          "";

        if (!token) return false;

        // Always start a fresh session generation & clear previous account's private cache
        const gen = advanceUserSessionGeneration();
        useChatStore.getState().clearPrivateSessions();

        const inspected = inspectUserToken(token);
        if (!inspected.valid) {
          clearStoredUserAuth();
          set({
            accessToken: null,
            user: null,
            loading: false,
            validating: false,
            sessionValidated: false,
            error: "Đăng nhập Google thất bại: mã xác thực không hợp lệ hoặc đã hết hạn.",
            sessionExpiredNotice: null,
          });
          return false;
        }

        writeStoredUserAccessToken(token);
        set({
          loading: true,
          validating: true,
          error: null,
          sessionExpiredNotice: null,
          accessToken: token,
          user: null,
          sessionValidated: false,
        });

        try {
          // OAuth callback failure MUST NOT trigger "Phiên đăng nhập đã hết hạn"
          const user = await authService.getMe({ skipSessionExpiry: true });
          if (gen !== getUserSessionGeneration()) return false;
          set({
            user,
            loading: false,
            validating: false,
            sessionValidated: true,
            lastValidatedAt: Date.now(),
            error: null,
            sessionExpiredNotice: null,
          });
          return true;
        } catch {
          if (gen !== getUserSessionGeneration()) return false;
          clearStoredUserAuth();
          set({
            accessToken: null,
            user: null,
            loading: false,
            validating: false,
            sessionValidated: false,
            error: "Không thể xác thực tài khoản Google. Vui lòng thử lại.",
            sessionExpiredNotice: null,
          });
          return false;
        }
      },

      handleOAuthCallbackError(message: string) {
        advanceUserSessionGeneration();
        clearStoredUserAuth();
        useChatStore.getState().clearPrivateSessions();
        const cleaned = message.trim();
        set({
          accessToken: null,
          user: null,
          loading: false,
          validating: false,
          sessionValidated: false,
          error:
            cleaned ||
            "Đăng nhập Google không thành công. Vui lòng thử lại.",
          sessionExpiredNotice: null,
        });
      },

      async validateSession(
        reason: SessionValidationReason = "startup"
      ): Promise<boolean> {
        const state = get();
        const storedToken = readStoredUserAccessToken();
        const currentToken = state.accessToken || storedToken;

        // Pure Guest (no token & no persisted user) → NEVER validate or logout!
        if (!currentToken && !state.user) {
          return false;
        }

        // Synchronize store accessToken if localStorage had a newer value
        if (currentToken && currentToken !== state.accessToken) {
          set({ accessToken: currentToken });
        }

        // Throttle background focus/visibility rechecks when JWT is still locally valid
        const inspected = inspectUserToken(currentToken);
        if (
          inspected.valid &&
          (reason === "focus" || reason === "visibility") &&
          state.user &&
          state.sessionValidated &&
          Date.now() - state.lastValidatedAt < VALIDATION_THROTTLE_MS
        ) {
          return true;
        }

        const gen = getUserSessionGeneration();
        if (inFlightValidation && inFlightValidation.generation === gen) {
          return inFlightValidation.promise;
        }

        const expectedSubject =
          extractTokenSubject(currentToken) || state.user?.id || null;

        const run = (async (): Promise<boolean> => {
          set({ validating: true, loading: !get().user });

          try {
            // If access token is missing / expired / malformed locally, attempt
            // single-flight refresh via HttpOnly cookie before calling /auth/me.
            if (!inspected.valid) {
              const refreshOutcome = await refreshUserAccessToken(
                gen,
                expectedSubject
              );
              if (gen !== getUserSessionGeneration()) {
                return false;
              }
              if (!refreshOutcome.ok) {
                if (
                  refreshOutcome.kind === "unauthorized" ||
                  refreshOutcome.kind === "subject_mismatch"
                ) {
                  notifyUserSessionExpired({
                    requestGeneration: gen,
                    url: "/auth/refresh",
                  });
                  return false;
                }
                if (refreshOutcome.kind === "transient") {
                  // Network / 5xx during refresh: do NOT log out!
                  set({ validating: false, loading: false });
                  return Boolean(get().user && get().accessToken);
                }
                // Stale (e.g. signed out while refresh pending)
                return false;
              }
            }

            // Validate session with Backend `/auth/me` (interceptor handles 401 -> refresh)
            const fetchedUser = await authService.getMe();
            if (gen !== getUserSessionGeneration()) {
              return false;
            }

            // FE11R: Never silently swap Account A's active session to Account B!
            if (
              expectedSubject &&
              fetchedUser.id &&
              fetchedUser.id !== expectedSubject
            ) {
              notifyUserSessionExpired({
                requestGeneration: gen,
                url: "/auth/me",
              });
              return false;
            }

            set({
              user: fetchedUser,
              loading: false,
              validating: false,
              sessionValidated: true,
              lastValidatedAt: Date.now(),
              error: null,
              sessionExpiredNotice: null,
            });
            return true;
          } catch (err) {
            if (gen !== getUserSessionGeneration()) {
              return false;
            }
            const status = (err as { response?: { status?: number } })?.response
              ?.status;
            // Backend GET /auth/me returns 404 when JWT's user no longer exists in DB
            if (status === 404) {
              notifyUserSessionExpired({
                requestGeneration: gen,
                url: "/auth/me",
              });
              return false;
            }
            // 401 was already handled centrally by the Axios interceptor.
            // 403 / 429 / 500 / 502 / 503 / network error → NEVER log out!
            set({ validating: false, loading: false });
            return Boolean(get().user && get().accessToken);
          }
        })().finally(() => {
          if (inFlightValidation && inFlightValidation.generation === gen) {
            inFlightValidation = null;
          }
          if (gen === getUserSessionGeneration() && get().validating) {
            set({ validating: false, loading: false });
          }
        });

        inFlightValidation = { generation: gen, promise: run };
        return run;
      },

      async ensureFreshAccessToken(): Promise<
        "ok" | "expired" | "transient" | "guest"
      > {
        const state = get();
        const token = state.accessToken || readStoredUserAccessToken();
        if (!token && !state.user) return "guest";

        const inspected = inspectUserToken(token);
        if (inspected.valid) return "ok";

        const gen = getUserSessionGeneration();
        const expectedSubject =
          extractTokenSubject(token) || state.user?.id || null;
        const outcome = await refreshUserAccessToken(gen, expectedSubject);
        if (outcome.ok) return "ok";
        if (
          outcome.kind === "unauthorized" ||
          outcome.kind === "subject_mismatch"
        ) {
          notifyUserSessionExpired({
            requestGeneration: gen,
            url: "/auth/refresh",
          });
          return "expired";
        }
        if (outcome.kind === "transient") return "transient";
        return "expired";
      },

      async signOut() {
        // FE11R: Advance generation AND clear local auth + private cache
        // IMMEDIATELY before awaiting network. If a new session starts while
        // POST /auth/logout is pending, the late logout completion performs
        // ZERO client state mutations and cannot wipe the new session.
        advanceUserSessionGeneration();
        get().clearAuth();
        useChatStore.getState().clearPrivateSessions();
        try {
          await authService.signOut();
        } catch {
          // Best-effort backend session revoke
        }
      },

      async fetchMe() {
        await get().validateSession("manual");
      },

      clearAuth() {
        set({
          accessToken: null,
          user: null,
          loading: false,
          validating: false,
          sessionValidated: false,
          lastValidatedAt: 0,
          error: null,
        });
        // Remove persisted keys AFTER Zustand set() so persist middleware does not leave an empty shell
        clearStoredUserAuth();
      },

      setAccessToken(token) {
        if (token) {
          writeStoredUserAccessToken(token);
        } else {
          try {
            localStorage.removeItem(USER_ACCESS_TOKEN_KEY);
          } catch {
            /* ignore */
          }
        }
        set({ accessToken: token });
      },

      clearError() {
        set({ error: null });
      },

      clearSessionExpiredNotice() {
        set({ sessionExpiredNotice: null });
      },

      syncFromStorageEvent(event: StorageEvent) {
        if (
          event.key !== null &&
          event.key !== USER_ACCESS_TOKEN_KEY &&
          event.key !== USER_AUTH_STORAGE_KEY
        ) {
          return;
        }

        const state = get();
        const nextToken = readStoredUserAccessToken();
        const hadSession = Boolean(state.accessToken || state.user);

        // Another tab logged out or expired the session
        if (!nextToken) {
          if (hadSession) {
            advanceUserSessionGeneration();
            useChatStore.getState().clearPrivateSessions();
            set({
              accessToken: null,
              user: null,
              loading: false,
              validating: false,
              sessionValidated: false,
              lastValidatedAt: 0,
              error: null,
            });
          }
          return;
        }

        // Same token already active
        if (nextToken === state.accessToken) {
          return;
        }

        const prevSub =
          extractTokenSubject(state.accessToken) || state.user?.id || null;
        const nextSub = extractTokenSubject(nextToken);

        // Another tab refreshed the SAME account's access token
        if (prevSub && nextSub && prevSub === nextSub && state.user) {
          set({ accessToken: nextToken });
          return;
        }

        // Another tab logged in (from guest) or switched to a DIFFERENT account
        advanceUserSessionGeneration();
        useChatStore.getState().clearPrivateSessions();
        set({
          accessToken: nextToken,
          user: null,
          sessionValidated: false,
          lastValidatedAt: 0,
          error: null,
          sessionExpiredNotice: null,
        });
        void get().validateSession("startup");
      },
    }),
    {
      name: USER_AUTH_STORAGE_KEY,
      // Only persist accessToken & user for hydration; runtime validation always
      // verifies freshness via `validateSession("startup")` before trusting.
      partialize: (state) => ({
        accessToken: state.accessToken,
        user: state.user,
      }),
    }
  )
);

// Wire centralized coordinator handlers once at module load
registerUserSessionHandlers({
  getExpectedSubject() {
    const state = useAuthStore.getState();
    return state.user?.id || extractTokenSubject(state.accessToken);
  },
  onTokenRefreshed(newToken, generation) {
    if (generation !== getUserSessionGeneration()) return;
    const state = useAuthStore.getState();
    const expectedSub =
      state.user?.id || extractTokenSubject(state.accessToken);
    const actualSub = extractTokenSubject(newToken);
    if (expectedSub && actualSub && expectedSub !== actualSub) {
      return;
    }
    useAuthStore.setState({
      accessToken: newToken,
      sessionExpiredNotice: null,
    });
  },
  onSessionExpired() {
    const state = useAuthStore.getState();
    const hadAuth = Boolean(state.accessToken || state.user);

    // FE11R2 defense-in-depth: if another tab has ALREADY written a different
    // account's token to shared localStorage before this tab processed `storage`,
    // never wipe the new account's shared storage keys.
    const currentSub =
      state.user?.id || extractTokenSubject(state.accessToken);
    const sharedToken = readStoredUserAccessToken();
    const sharedSub = extractTokenSubject(sharedToken);
    const sharedBelongsToOtherAccount = Boolean(
      currentSub && sharedSub && sharedSub !== currentSub
    );

    let preservedAuthStorage: string | null = null;
    if (sharedBelongsToOtherAccount) {
      try {
        preservedAuthStorage = localStorage.getItem(USER_AUTH_STORAGE_KEY);
      } catch {
        preservedAuthStorage = null;
      }
    }

    useChatStore.getState().clearPrivateSessions();
    useAuthStore.setState((prev) => ({
      accessToken: null,
      user: null,
      loading: false,
      validating: false,
      sessionValidated: false,
      lastValidatedAt: 0,
      error: null,
      sessionExpiredNotice: sharedBelongsToOtherAccount
        ? prev.sessionExpiredNotice
        : USER_SESSION_EXPIRED_MESSAGE,
      redirectToSignInSeq: sharedBelongsToOtherAccount
        ? prev.redirectToSignInSeq
        : prev.redirectToSignInSeq + 1,
    }));

    if (sharedBelongsToOtherAccount) {
      // Restore the other account's persisted auth-storage if Zustand persist touched it
      if (preservedAuthStorage !== null) {
        try {
          localStorage.setItem(USER_AUTH_STORAGE_KEY, preservedAuthStorage);
        } catch {
          /* ignore */
        }
      }
      return false;
    }

    // Clear localStorage AFTER setState so Zustand persist leaves zero auth-storage remnants
    clearStoredUserAuth();

    if (hadAuth) {
      toast.error(USER_SESSION_EXPIRED_MESSAGE, {
        id: "user-session-expired",
      });
    }
    return hadAuth;
  },
});
