import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import {
  Shield,
  LogIn,
  User,
  KeyRound,
  Eye,
  EyeOff,
  AlertCircle,
} from "lucide-react";
import ThemeSelector from "@/components/ThemeSelector";
import { useAdminAuth } from "@/store/useAdminAuth";

/**
 * Trang đăng nhập Admin Console.
 *
 * TASK07G4P2 + FE09:
 *   - Admin dùng tài khoản demo cố định (`admin` / `admin`), xác thực ở
 *     backend qua `POST /auth/demo/login`.
 *   - Chỉ chuyển thẳng vào `/upload` khi `sessionStatus === "authenticated"`
 *     (đã kiểm tra JWT & xác thực `/auth/me`, không tin mù localStorage).
 *   - Hiển thị rõ thông báo hết phiên (`sessionNotice`) tách biệt với lỗi
 *     nhập sai tài khoản/mật khẩu (`error`).
 */
export default function LoginPage() {
  const navigate = useNavigate();
  const user = useAdminAuth((s) => s.user);
  const error = useAdminAuth((s) => s.error);
  const sessionNotice = useAdminAuth((s) => s.sessionNotice);
  const sessionStatus = useAdminAuth((s) => s.sessionStatus);
  const loading = useAdminAuth((s) => s.loading);
  const clearError = useAdminAuth((s) => s.clearError);
  const clearSessionNotice = useAdminAuth((s) => s.clearSessionNotice);
  const token = useAdminAuth((s) => s.token);
  const demoLogin = useAdminAuth((s) => s.demoLogin);

  const [submitting, setSubmitting] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  // Chỉ vào thẳng Dashboard khi phiên đã được xác thực hợp lệ.
  useEffect(() => {
    if (sessionStatus === "authenticated" && user?.role === "admin" && token) {
      navigate("/upload", { replace: true });
    }
  }, [sessionStatus, user, token, navigate]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearError();
    clearSessionNotice();
    setSubmitting(true);
    try {
      const ok = await demoLogin(username.trim(), password);
      if (ok) {
        navigate("/upload", { replace: true });
      }
    } finally {
      setSubmitting(false);
    }
  }

  const busy = submitting || loading;

  return (
    <div className="relative min-h-screen flex items-center justify-center px-4 bg-gradient-to-br from-slate-50 via-white to-blue-50">
      <div className="absolute top-4 right-4 z-10">
        <ThemeSelector variant="compact" />
      </div>
      <div className="w-full max-w-md bg-white rounded-2xl border border-slate-200 shadow-card-lg p-8">
        <div className="flex items-center gap-3 mb-6">
          <div className="w-10 h-10 shrink-0 rounded-lg bg-blue-600 text-white flex items-center justify-center shadow-sm">
            <Shield className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <h1 className="text-2xl font-bold text-slate-900">Admin Console</h1>
            <p className="text-sm text-slate-500">
              Document Management · Trợ lý pháp luật giao thông
            </p>
          </div>
        </div>

        <div className="space-y-4">
          {sessionNotice && !error && (
            <div
              role="alert"
              data-session-expired-notice="true"
              className="flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800"
            >
              <AlertCircle
                className="w-4 h-4 shrink-0 mt-0.5"
                aria-hidden="true"
              />
              <span>{sessionNotice}</span>
            </div>
          )}

          {error && (
            <div
              role="alert"
              data-login-error="true"
              className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
            >
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-3">
            <label className="block text-sm font-medium text-slate-700">
              Tài khoản quản trị
            </label>

            <div className="relative">
              <User
                className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"
                aria-hidden="true"
              />
              <input
                type="text"
                name="username"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="admin"
                aria-label="Tên đăng nhập"
                required
                className="w-full rounded-lg border border-slate-300 py-2.5 pl-9 pr-3 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
              />
            </div>

            <div className="relative">
              <KeyRound
                className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"
                aria-hidden="true"
              />
              <input
                type={showPassword ? "text" : "password"}
                name="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••"
                aria-label="Mật khẩu"
                required
                className="w-full rounded-lg border border-slate-300 py-2.5 pl-9 pr-11 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
              />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
              >
                {showPassword ? (
                  <EyeOff className="w-4 h-4" aria-hidden="true" />
                ) : (
                  <Eye className="w-4 h-4" aria-hidden="true" />
                )}
              </button>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-semibold py-3 shadow-sm disabled:opacity-50 disabled:cursor-not-allowed transition"
            >
              <LogIn className="w-5 h-5" aria-hidden="true" />
              {busy ? "Đang đăng nhập…" : "Đăng nhập"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
