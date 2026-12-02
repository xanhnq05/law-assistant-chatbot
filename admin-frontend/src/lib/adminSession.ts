/**
 * FE09 — Admin Authentication Lifecycle, JWT Validation & Error Classification.
 *
 * Pure, testable helpers + lightweight session generation coordinator shared
 * between Axios interceptors (`lib/services.ts`) and `useAdminAuth` store.
 *
 * Design invariants:
 * - Never trusts `localStorage` token presence alone as proof of a valid session.
 * - Tracks monotonic `sessionGeneration` so late HTTP 401 responses from an
 *   older session can NEVER log out a newly established session.
 * - Deduplicates concurrent HTTP 401s so session expiration clears cache,
 *   resets auth state, notifies, and redirects at most ONCE per session.
 * - Strictly distinguishes 401 (expired/invalid session) from 403 (forbidden),
 *   500/502/503/504 (server unavailable), and network errors (offline/timeout).
 * - Never touches theme storage (`tlpl_admin_theme`).
 */

export const ADMIN_TOKEN_STORAGE_KEY = "adminToken";
export const ADMIN_LEGACY_USER_STORAGE_KEY = "adminUser";
export const SESSION_EXPIRED_MESSAGE =
  "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.";

/** Clock-skew safety window (seconds) when checking local JWT `exp`. */
export const DEFAULT_EXP_SKEW_SECONDS = 5;

export interface DecodedJwtPayload {
  sub?: unknown;
  role?: unknown;
  iat?: unknown;
  exp?: unknown;
  [key: string]: unknown;
}

export type AdminApiErrorKind =
  | "unauthorized"
  | "forbidden"
  | "server"
  | "network"
  | "unknown";

export interface AdminApiErrorInfo {
  kind: AdminApiErrorKind;
  status?: number;
  message: string;
}

function decodeBase64UrlToUtf8(segment: string): string | null {
  if (!segment || !/^[A-Za-z0-9_-]+$/.test(segment)) return null;
  try {
    const padded = segment
      .replace(/-/g, "+")
      .replace(/_/g, "/")
      .padEnd(Math.ceil(segment.length / 4) * 4, "=");

    if (typeof atob === "function") {
      const binary = atob(padded);
      const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
      if (typeof TextDecoder !== "undefined") {
        return new TextDecoder("utf-8").decode(bytes);
      }
      return binary;
    }

    if (typeof Buffer !== "undefined") {
      return Buffer.from(padded, "base64").toString("utf8");
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Safely decode the payload of a 3-segment JWT without verifying its signature
 * (signature verification always happens server-side on Backend).
 * Returns `null` if the token is malformed or not valid JSON.
 */
export function decodeJwtPayload(token: string | null | undefined): DecodedJwtPayload | null {
  if (typeof token !== "string") return null;
  const trimmed = token.trim();
  if (!trimmed) return null;
  const parts = trimmed.split(".");
  if (parts.length !== 3 || !parts[0] || !parts[1] || !parts[2]) return null;

  const headerText = decodeBase64UrlToUtf8(parts[0]);
  const payloadText = decodeBase64UrlToUtf8(parts[1]);
  if (!headerText || !payloadText) return null;

  try {
    const header = JSON.parse(headerText);
    const payload = JSON.parse(payloadText);
    if (
      !header ||
      typeof header !== "object" ||
      Array.isArray(header) ||
      !payload ||
      typeof payload !== "object" ||
      Array.isArray(payload)
    ) {
      return null;
    }
    return payload as DecodedJwtPayload;
  } catch {
    return null;
  }
}

export type TokenCheckResult =
  | { valid: true; payload: DecodedJwtPayload }
  | { valid: false; reason: "missing" | "malformed" | "expired" };

/**
 * Inspect an admin JWT locally before trusting persisted session state.
 * Per Backend contract (`auth-service/app/repositories/jwt_helper.py` &
 * `document-service/app/repositories/auth_guard.py`), valid access tokens
 * carry `sub`, `role`, `iat`, and `exp` (Unix seconds).
 */
export function inspectAdminToken(
  token: string | null | undefined,
  nowMs: number = Date.now(),
  skewSeconds: number = DEFAULT_EXP_SKEW_SECONDS
): TokenCheckResult {
  if (typeof token !== "string" || token.trim().length === 0) {
    return { valid: false, reason: "missing" };
  }
  const payload = decodeJwtPayload(token);
  if (!payload) {
    return { valid: false, reason: "malformed" };
  }
  if (typeof payload.sub !== "string" || payload.sub.trim().length === 0) {
    return { valid: false, reason: "malformed" };
  }
  if (typeof payload.exp !== "number" || !Number.isFinite(payload.exp)) {
    return { valid: false, reason: "malformed" };
  }
  if (payload.exp * 1000 <= nowMs + skewSeconds * 1000) {
    return { valid: false, reason: "expired" };
  }
  return { valid: true, payload };
}

/**
 * Determine whether a request URL is an auth endpoint whose HTTP 401 should
 * NOT be treated as an expired active session (e.g., wrong credentials on
 * `/auth/demo/login`, or logout/refresh calls).
 */
export function isNonSessionAuthEndpoint(url: string | undefined): boolean {
  if (!url) return false;
  return (
    /\/auth\/demo\/login(?:[?#]|$)/i.test(url) ||
    /\/auth\/logout(?:[?#]|$)/i.test(url) ||
    /\/auth\/refresh(?:[?#]|$)/i.test(url)
  );
}

/**
 * Classify Axios / HTTP / network errors from Admin APIs so callers can
 * cleanly distinguish 401 (expired session), 403 (forbidden), 5xx (server
 * unavailable), and network errors without misreporting API failures as empty
 * lists or triggering accidental logouts.
 */
export function classifyAdminApiError(
  err: unknown,
  fallbackMessage = "Đã xảy ra lỗi khi kết nối máy chủ. Vui lòng thử lại."
): AdminApiErrorInfo {
  const axiosLike = err as {
    response?: {
      status?: number;
      data?: { detail?: unknown; message?: unknown };
    };
    isAxiosError?: boolean;
    code?: string;
    message?: string;
  } | null;

  const status = axiosLike?.response?.status;
  const rawDetail =
    typeof axiosLike?.response?.data?.detail === "string"
      ? axiosLike.response.data.detail.trim()
      : typeof axiosLike?.response?.data?.message === "string"
        ? axiosLike.response.data.message.trim()
        : "";

  if (status === 401) {
    return {
      kind: "unauthorized",
      status,
      message: SESSION_EXPIRED_MESSAGE,
    };
  }

  if (status === 403) {
    return {
      kind: "forbidden",
      status,
      message:
        rawDetail ||
        "Bạn không có quyền truy cập chức năng quản trị này.",
    };
  }

  if (status === 500 || status === 502 || status === 503 || status === 504) {
    return {
      kind: "server",
      status,
      message:
        "Hệ thống hoặc máy chủ dữ liệu đang tạm thời không khả dụng. Vui lòng thử lại sau.",
    };
  }

  if (axiosLike && !axiosLike.response) {
    const isNetworkLike =
      Boolean(axiosLike.isAxiosError) ||
      axiosLike.code === "ERR_NETWORK" ||
      axiosLike.code === "ECONNABORTED" ||
      axiosLike.code === "ETIMEDOUT" ||
      /network error|failed to fetch|load failed/i.test(
        String(axiosLike.message ?? "")
      );
    if (isNetworkLike) {
      return {
        kind: "network",
        message:
          "Không thể kết nối tới máy chủ. Vui lòng kiểm tra kết nối mạng và thử lại.",
      };
    }
  }

  return {
    kind: "unknown",
    status,
    message: rawDetail || fallbackMessage,
  };
}

// ---------------------------------------------------------------------------
// Session generation & centralized 401 handler registry
// ---------------------------------------------------------------------------

export interface SessionExpiryContext {
  requestGeneration: number;
  url?: string;
}

type SessionExpiryHandler = (ctx: SessionExpiryContext) => boolean;

let currentSessionGeneration = 1;
let registeredExpiryHandler: SessionExpiryHandler | null = null;

export function getAdminSessionGeneration(): number {
  return currentSessionGeneration;
}

/**
 * Advance session generation whenever a session is established, explicitly
 * signed out, or expired. Any in-flight request carrying an older generation
 * is ignored if it later returns HTTP 401.
 */
export function advanceAdminSessionGeneration(): number {
  currentSessionGeneration += 1;
  return currentSessionGeneration;
}

export function registerAdminSessionExpiryHandler(
  handler: SessionExpiryHandler | null
): void {
  registeredExpiryHandler = handler;
}

/**
 * Notify the active auth store that a protected request for `requestGeneration`
 * returned HTTP 401. Returns `true` only if the current session was actually
 * terminated (false if stale or already expired).
 */
export function notifyAdminUnauthorized(ctx: SessionExpiryContext): boolean {
  if (ctx.requestGeneration !== currentSessionGeneration) {
    return false;
  }
  if (!registeredExpiryHandler) {
    return false;
  }
  return registeredExpiryHandler(ctx);
}

/**
 * Reset coordinator state (intended for deterministic unit tests only).
 */
export function __resetAdminSessionCoordinatorForTests(): void {
  currentSessionGeneration = 1;
  registeredExpiryHandler = null;
}

/**
 * Safe localStorage helpers (never throws in restricted storage environments).
 */
export function readStoredAdminToken(): string | null {
  try {
    const raw = localStorage.getItem(ADMIN_TOKEN_STORAGE_KEY);
    return raw && raw.trim().length > 0 ? raw.trim() : null;
  } catch {
    return null;
  }
}

export function writeStoredAdminToken(token: string): void {
  try {
    localStorage.setItem(ADMIN_TOKEN_STORAGE_KEY, token);
  } catch {
    /* ignore storage quota/privacy errors */
  }
}

export function clearStoredAdminToken(): void {
  try {
    localStorage.removeItem(ADMIN_TOKEN_STORAGE_KEY);
    localStorage.removeItem(ADMIN_LEGACY_USER_STORAGE_KEY);
  } catch {
    /* ignore */
  }
}
