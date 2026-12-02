import { useEffect, useRef } from "react";
import {
  BrowserRouter,
  Routes,
  Route,
  Navigate,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { Toaster } from "sonner";

import SignInPage from "@/pages/auth/SignInPage";
import ChatPage from "@/pages/chat/ChatPage";
import { useTheme } from "@/lib/theme";
import { useAuthStore } from "@/store/useAuthStore";

/**
 * AppContent — điều phối vòng đời authentication User Frontend (FE11):
 * - `/`        → ChatPage (Guest dùng thử tối đa 3 lượt; User đăng nhập đầy đủ lịch sử)
 * - `/sign-in` → Trang đăng nhập Google OAuth
 * - `/sign-up` → Redirect về `/sign-in`
 *
 * Vòng đời xác minh phiên:
 * 1) Google OAuth callback (`#token=` hoặc `?login_error=`): xử lý một lần và dọn URL.
 * 2) Khởi động / reload: luôn gọi `validateSession("startup")` nếu có persisted session
 *    (không bỏ qua chỉ vì `user` còn trong localStorage; bỏ qua hoàn toàn cho Guest).
 * 3) Quay lại tab (`visibilitychange`) hoặc focus (`window.focus`): xác minh phiên
 *    có throttle (refresh ngay nếu JWT đã hết hạn).
 * 4) Đồng bộ nhiều tab (`storage` event): đăng xuất / refresh / đổi tài khoản.
 * 5) Hết phiên tập trung (`redirectToSignInSeq`): điều hướng về `/sign-in` không reload lặp.
 */
function AppContent() {
  const { theme } = useTheme();
  const navigate = useNavigate();
  const location = useLocation();

  const parseOAuthToken = useAuthStore((s) => s.parseOAuthToken);
  const handleOAuthCallbackError = useAuthStore(
    (s) => s.handleOAuthCallbackError
  );
  const validateSession = useAuthStore((s) => s.validateSession);
  const syncFromStorageEvent = useAuthStore((s) => s.syncFromStorageEvent);
  const redirectToSignInSeq = useAuthStore((s) => s.redirectToSignInSeq);

  const lastRedirectSeqRef = useRef(redirectToSignInSeq);
  const startupHandledRef = useRef(false);

  // 1) Startup: OAuth callback (?login_error= / #token=) hoặc xác minh phiên hiện tại
  useEffect(() => {
    if (startupHandledRef.current) return;
    startupHandledRef.current = true;

    const searchParams = new URLSearchParams(window.location.search);
    const loginError = searchParams.get("login_error");
    if (loginError) {
      searchParams.delete("login_error");
      const remainingSearch = searchParams.toString();
      const nextUrl =
        window.location.pathname + (remainingSearch ? `?${remainingSearch}` : "");
      window.history.replaceState(null, "", nextUrl);
      handleOAuthCallbackError(loginError);
      navigate("/sign-in", { replace: true });
      return;
    }

    const rawHash = window.location.hash;
    const hashParams = new URLSearchParams(rawHash.replace(/^#/, ""));
    const hasOAuthToken = Boolean(
      hashParams.get("token") ||
        hashParams.get("access_token") ||
        hashParams.get("accessToken")
    );
    if (hasOAuthToken) {
      window.history.replaceState(
        null,
        "",
        window.location.pathname + window.location.search
      );
      void parseOAuthToken(rawHash).then((ok) => {
        if (ok) {
          navigate("/", { replace: true });
        } else {
          navigate("/sign-in", { replace: true });
        }
      });
      return;
    }

    // Normal startup / reload: validate persisted session (no-op for Guest)
    void validateSession("startup");
  }, [
    handleOAuthCallbackError,
    navigate,
    parseOAuthToken,
    validateSession,
  ]);

  // 2) Revalidate on tab visibility return, window focus, and cross-tab storage changes
  useEffect(() => {
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void validateSession("visibility");
      }
    };
    const onFocus = () => {
      void validateSession("focus");
    };
    const onStorage = (event: StorageEvent) => {
      syncFromStorageEvent(event);
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("focus", onFocus);
    window.addEventListener("storage", onStorage);
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("storage", onStorage);
    };
  }, [syncFromStorageEvent, validateSession]);

  // 3) Centralized redirect to /sign-in on automatic session expiration (no loop)
  useEffect(() => {
    if (redirectToSignInSeq <= lastRedirectSeqRef.current) return;
    lastRedirectSeqRef.current = redirectToSignInSeq;
    if (location.pathname !== "/sign-in") {
      navigate("/sign-in", { replace: true });
    }
  }, [location.pathname, navigate, redirectToSignInSeq]);

  return (
    <>
      <Routes>
        <Route path="/" element={<ChatPage />} />
        <Route path="/sign-in" element={<SignInPage />} />
        <Route path="/sign-up" element={<Navigate to="/sign-in" replace />} />
        <Route path="*" element={<Navigate to="/sign-in" replace />} />
      </Routes>

      {/* Sonner Toaster - đặt ở root để mọi trang đều dùng được */}
      <Toaster
        theme={theme === "light" ? "light" : "dark"}
        position="top-right"
        richColors
        closeButton
        toastOptions={{
          duration: 4000,
        }}
      />
    </>
  );
}

function App() {
  return (
    <BrowserRouter>
      <AppContent />
    </BrowserRouter>
  );
}

export default App;
