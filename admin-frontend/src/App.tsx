import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { Toaster } from "sonner";

import LoginPage from "@/pages/LoginPage";
import UploadPage from "@/pages/UploadPage";
import { useTheme } from "@/lib/theme";
import { useAdminAuth } from "@/store/useAdminAuth";

function RequireAdmin({ children }: { children: React.ReactNode }) {
  const token = useAdminAuth((s) => s.token);
  const user = useAdminAuth((s) => s.user);
  const sessionStatus = useAdminAuth((s) => s.sessionStatus);
  const connectionError = useAdminAuth((s) => s.connectionError);
  const validateSession = useAdminAuth((s) => s.validateSession);

  useEffect(() => {
    if (sessionStatus === "idle" && !connectionError) {
      void validateSession();
    }
  }, [sessionStatus, connectionError, validateSession]);

  if (connectionError) {
    return (
      <div className="min-h-screen flex items-center justify-center px-4 bg-[var(--bg)]">
        <div
          role="alert"
          className="w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-6 text-center space-y-4 shadow-sm"
        >
          <AlertTriangle
            className="w-8 h-8 mx-auto text-[var(--accent)]"
            aria-hidden="true"
          />
          <div className="space-y-1">
            <h1 className="text-base font-semibold text-[var(--ink)]">
              Chưa thể xác minh phiên đăng nhập
            </h1>
            <p className="text-sm text-[var(--muted)]">{connectionError}</p>
          </div>
          <div className="flex items-center justify-center gap-2">
            <button
              type="button"
              onClick={() => void validateSession({ force: true })}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-medium transition"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
              Thử lại
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (sessionStatus === "idle" || sessionStatus === "checking") {
    return (
      <div
        role="status"
        aria-live="polite"
        className="min-h-screen flex items-center justify-center px-4 bg-[var(--bg)]"
      >
        <div className="inline-flex items-center gap-2.5 text-sm text-[var(--muted)]">
          <RefreshCw className="w-4 h-4 animate-spin" aria-hidden="true" />
          <span>Đang kiểm tra phiên đăng nhập...</span>
        </div>
      </div>
    );
  }

  if (sessionStatus !== "authenticated" || !token || user?.role !== "admin") {
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
}

function App() {
  const { theme } = useTheme();
  const sessionStatus = useAdminAuth((s) => s.sessionStatus);
  const connectionError = useAdminAuth((s) => s.connectionError);
  const validateSession = useAdminAuth((s) => s.validateSession);

  // Luôn xác thực lại phiên khi khởi động / reload (không tin mù localStorage).
  useEffect(() => {
    if (sessionStatus === "idle" && !connectionError) {
      void validateSession();
    }
  }, [sessionStatus, connectionError, validateSession]);

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/upload"
          element={
            <RequireAdmin>
              <UploadPage section="documents" />
            </RequireAdmin>
          }
        />
        <Route
          path="/settings"
          element={
            <RequireAdmin>
              <UploadPage section="settings" />
            </RequireAdmin>
          }
        />
        <Route path="*" element={<Navigate to="/upload" replace />} />
      </Routes>
      <Toaster
        theme={theme === "light" ? "light" : "dark"}
        position="top-right"
        richColors
        closeButton
        toastOptions={{ duration: 4000 }}
      />
    </BrowserRouter>
  );
}

export default App;
