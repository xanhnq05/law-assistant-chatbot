import { useAuthStore } from "@/store/useAuthStore";

/**
 * Custom hook để dễ dàng truy cập auth state và vòng đời phiên đăng nhập (FE11).
 */
export const useAuth = () => {
  const {
    accessToken,
    user,
    loading,
    validating,
    sessionValidated,
    error,
    sessionExpiredNotice,
    signOut,
    fetchMe,
    validateSession,
    ensureFreshAccessToken,
    parseOAuthToken,
    handleOAuthCallbackError,
    setAccessToken,
    clearAuth,
    clearError,
    clearSessionExpiredNotice,
  } = useAuthStore();

  // Authenticated khi CẢ accessToken VÀ user đều có.
  // Trạng thái thực tế luôn được xác minh bởi `validateSession` khi startup/reload/focus.
  const isAuthenticated = !!(accessToken && user);

  return {
    accessToken,
    user,
    loading,
    validating,
    sessionValidated,
    error,
    sessionExpiredNotice,
    isAuthenticated,
    signOut,
    fetchMe,
    validateSession,
    ensureFreshAccessToken,
    parseOAuthToken,
    handleOAuthCallbackError,
    setAccessToken,
    clearAuth,
    clearError,
    clearSessionExpiredNotice,
  };
};
