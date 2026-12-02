/**
 * FE11 — User Authentication Lifecycle, JWT Validation, Single-Flight Refresh
 * & Centralized HTTP 401 Recovery Coordinator.
 *
 * Pure, testable helpers + lightweight session-generation coordinator shared
 * between Axios interceptors (`lib/services.ts`), `useAuthStore`, `App.tsx`,
 * and `ChatPage.tsx`.
 *
 * Design invariants:
 * - Never treats localStorage token presence alone as proof of a valid session.
 * - Coordinates single-flight refresh against Backend's atomic refresh-token
 *   rotation (`POST /auth/refresh` using HttpOnly cookie `tlpl_refresh`).
 * - Tracks monotonic `sessionGeneration` so late 401s or late refresh responses
 *   from an older/logged-out session NEVER corrupt or revive a new/logged-out session.
 * - Deduplicates concurrent HTTP 401s so automatic expiration clears auth state,
 *   clears private chat cache, notifies, and redirects at most ONCE per session.
 * - Strictly distinguishes 401 (expired/invalid session) from 403 (forbidden),
 *   429 (rate limit), 500/502/503/504 (server/upstream), and network errors.
 * - Never auto-replays non-idempotent POST requests without an explicit
 *   Backend-supported idempotency key (`message_id` on `/chats/{id}/messages`).
 * - Never touches theme storage (`tlpl_user_theme`) or Guest RAG session storage.
 */

export const USER_ACCESS_TOKEN_KEY = "accessToken";
export const USER_LEGACY_USER_KEY = "user";
export const USER_AUTH_STORAGE_KEY = "auth-storage";

export const USER_SESSION_EXPIRED_MESSAGE =
  "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.";

/** Cross-tab Web Lock name serializing atomic 1-shot refresh rotation across tabs. */
export const CROSS_TAB_REFRESH_LOCK_NAME = "tlpl_user_auth_refresh";

/** Clock-skew safety window (seconds) when checking local JWT `exp`. */
export const DEFAULT_EXP_SKEW_SECONDS = 5;

/** Minimum interval (ms) between background focus/visibility `/auth/me` pings when JWT is locally valid. */
export const VALIDATION_THROTTLE_MS = 30_000;

export interface DecodedJwtPayload {
  sub?: unknown;
  role?: unknown;
  iat?: unknown;
  exp?: unknown;
  [key: string]: unknown;
}

export type UserApiErrorKind =
  | "unauthorized"
  | "forbidden"
  | "rate_limit"
  | "server"
  | "network"
  | "unknown";

export interface UserApiErrorInfo {
  kind: UserApiErrorKind;
  status?: number;
  message: string;
}

export type TokenCheckResult =
  | { valid: true; payload: DecodedJwtPayload; sub: string; expMs: number }
  | {
      valid: false;
      reason: "missing" | "malformed" | "expired";
      sub?: string;
    };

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
 * (signature verification always occurs server-side on auth-service / chat-service).
 */
export function decodeJwtPayload(
  token: string | null | undefined
): DecodedJwtPayload | null {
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

/**
 * Extract `sub` (user ID) from a JWT even if expired, for account-isolation checks.
 */
export function extractTokenSubject(
  token: string | null | undefined
): string | null {
  const payload = decodeJwtPayload(token);
  if (!payload || typeof payload.sub !== "string") return null;
  const sub = payload.sub.trim();
  return sub.length > 0 ? sub : null;
}

/**
 * Inspect a user JWT locally before trusting persisted session state.
 * Matches Backend `auth-service/app/repositories/jwt_helper.py`:
 * valid access tokens carry `sub`, `role`, `iat`, and `exp` (Unix seconds).
 */
export function inspectUserToken(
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
  const sub = payload.sub.trim();
  const expMs = payload.exp * 1000;
  if (expMs <= nowMs + skewSeconds * 1000) {
    return { valid: false, reason: "expired", sub };
  }
  return { valid: true, payload, sub, expMs };
}

/**
 * Determine whether a request URL is an auth endpoint whose HTTP 401 should
 * NOT trigger automatic session-refresh loops or session-expired redirects.
 * `/auth/me` and `/chats/*` are NOT excluded so they participate in recovery.
 */
export function isNonSessionAuthEndpoint(url: string | undefined): boolean {
  if (!url) return false;
  return (
    /\/auth\/refresh(?:[?#]|$)/i.test(url) ||
    /\/auth\/logout(?:[?#]|$)/i.test(url) ||
    /\/auth\/google\/login(?:[?#]|$)/i.test(url) ||
    /\/auth\/google\/callback(?:[?#]|$)/i.test(url) ||
    /\/auth\/demo\/login(?:[?#]|$)/i.test(url)
  );
}

/**
 * Determine whether an intercepted request can be safely retried ONCE after
 * a successful token refresh according to the actual Backend API contract:
 * - GET / HEAD / OPTIONS / PUT / PATCH / DELETE: idempotent / safe to retry.
 * - POST `/chats/{session_id}/messages`: safe ONLY when carrying an explicit
 *   non-empty `message_id` (BUGFIX05 / FE07 idempotency contract via
 *   `ensure_user_turn` + `claim_user_turn`).
 * - Any other POST (e.g. `POST /chats/` without idempotency key, or message
 *   POST without `message_id`): NOT auto-replayed to prevent duplicates.
 */
export function canSafelyRetryAfterRefresh(config: {
  method?: string;
  url?: string;
  data?: unknown;
}): boolean {
  const method = String(config.method ?? "GET").toUpperCase();
  if (
    method === "GET" ||
    method === "HEAD" ||
    method === "OPTIONS" ||
    method === "PUT" ||
    method === "PATCH" ||
    method === "DELETE"
  ) {
    return true;
  }

  if (method === "POST") {
    const url = String(config.url ?? "");
    const isChatMessagePost = /\/chats\/[^/?#]+\/messages(?:[?#]|$)/i.test(url);
    if (!isChatMessagePost) return false;

    let body: Record<string, unknown> | null = null;
    if (typeof config.data === "string") {
      try {
        const parsed = JSON.parse(config.data);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          body = parsed as Record<string, unknown>;
        }
      } catch {
        return false;
      }
    } else if (
      config.data &&
      typeof config.data === "object" &&
      !Array.isArray(config.data)
    ) {
      body = config.data as Record<string, unknown>;
    }

    const messageId = body?.message_id;
    return typeof messageId === "string" && messageId.trim().length > 0;
  }

  return false;
}

/**
 * Backend `POST /auth/refresh` returns HTTP 401 when the refresh token is
 * missing, revoked, expired, or invalid (and clears the HttpOnly cookie).
 * Network failures and 5xx responses are transient and MUST NOT log the user out.
 */
export function isInvalidRefreshError(err: unknown): boolean {
  const status = (err as { response?: { status?: number } } | null)?.response
    ?.status;
  return status === 401;
}

/**
 * Classify HTTP / Axios / network errors strictly per FE11-D semantics:
 * - 401: unauthorized (authentication/session invalid)
 * - 403: forbidden (permission denied, NOT session expiry)
 * - 429: rate_limit (too many requests, NOT session expiry)
 * - 500/502/503/504: server / upstream unavailable (NOT session expiry)
 * - network: offline / timeout / cannot reach backend (NOT session expiry)
 */
export function classifyUserApiError(
  err: unknown,
  fallbackMessage = "Đã xảy ra lỗi khi kết nối máy chủ. Vui lòng thử lại."
): UserApiErrorInfo {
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
  const rawDetailObj = axiosLike?.response?.data?.detail;
  const rawDetail =
    typeof rawDetailObj === "string"
      ? rawDetailObj.trim()
      : rawDetailObj &&
          typeof rawDetailObj === "object" &&
          "message" in rawDetailObj &&
          typeof (rawDetailObj as { message?: unknown }).message === "string"
        ? ((rawDetailObj as { message: string }).message).trim()
        : typeof axiosLike?.response?.data?.message === "string"
          ? axiosLike.response.data.message.trim()
          : "";

  if (status === 401) {
    return {
      kind: "unauthorized",
      status,
      message: USER_SESSION_EXPIRED_MESSAGE,
    };
  }

  if (status === 403) {
    return {
      kind: "forbidden",
      status,
      message: rawDetail || "Bạn không có quyền truy cập nội dung này.",
    };
  }

  if (status === 429) {
    return {
      kind: "rate_limit",
      status,
      message:
        rawDetail || "Bạn đang thao tác quá nhanh. Vui lòng đợi một lát rồi thử lại.",
    };
  }

  if (status === 500 || status === 502 || status === 503 || status === 504) {
    return {
      kind: "server",
      status,
      message:
        rawDetail ||
        "Hệ thống đang tạm thời không khả dụng. Vui lòng thử lại sau.",
    };
  }

  if (axiosLike && !axiosLike.response) {
    const isNetworkLike =
      Boolean(axiosLike.isAxiosError) ||
      axiosLike.code === "ERR_NETWORK" ||
      axiosLike.code === "ECONNABORTED" ||
      axiosLike.code === "ETIMEDOUT" ||
      /network error|failed to fetch|load failed|timeout/i.test(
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
// Session generation, single-flight refresh & centralized 401 coordinator
// ---------------------------------------------------------------------------

export interface UserSessionExpiryContext {
  requestGeneration: number;
  url?: string;
}

export interface CoordinateRefreshOptions {
  /**
   * Expected JWT `sub` (user ID) for the session being refreshed.
   * When omitted, automatically inferred from `getExpectedSubject` or the
   * currently stored access token so subject mismatch is ALWAYS blocked before
   * committing any token to storage or store.
   */
  expectedSubject?: string | null;
  /** Optional cross-tab lock wrapper (defaults to `navigator.locks.request` when available). */
  withCrossTabLock?: <T>(fn: () => Promise<T>) => Promise<T>;
}

export type RefreshOutcome =
  | {
      ok: true;
      accessToken: string;
      generation: number;
      reusedCrossTab?: boolean;
    }
  | {
      ok: false;
      kind: "unauthorized" | "subject_mismatch" | "transient" | "stale";
      error?: unknown;
      expectedSubject?: string | null;
      actualSubject?: string | null;
    };

interface RegisteredHandlers {
  getExpectedSubject?: () => string | null;
  onTokenRefreshed?: (newToken: string, generation: number) => void;
  onSessionExpired?: (ctx: UserSessionExpiryContext) => boolean;
}

let currentSessionGeneration = 1;
let expiredGeneration = 0;
let handlers: RegisteredHandlers = {};
let inFlightRefresh: {
  generation: number;
  expectedSubject: string | null;
  promise: Promise<RefreshOutcome>;
} | null = null;

function runWithDefaultCrossTabLock<T>(fn: () => Promise<T>): Promise<T> {
  try {
    const nav =
      typeof navigator !== "undefined"
        ? (navigator as Navigator & {
            locks?: {
              request: <R>(
                name: string,
                callback: () => Promise<R> | R
              ) => Promise<R>;
            };
          })
        : null;
    if (nav?.locks && typeof nav.locks.request === "function") {
      return nav.locks.request(CROSS_TAB_REFRESH_LOCK_NAME, () => fn());
    }
  } catch {
    // Fallback when Web Locks API is unavailable or restricted
  }
  return fn();
}

function normalizeSubject(value: string | null | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

export function getUserSessionGeneration(): number {
  return currentSessionGeneration;
}

/**
 * Advance the monotonic session generation on login, logout, cross-tab switch,
 * or expiration. Any in-flight refresh or 401 carrying an older generation is
 * fenced out and ignored.
 */
export function advanceUserSessionGeneration(): number {
  currentSessionGeneration += 1;
  return currentSessionGeneration;
}

export function registerUserSessionHandlers(
  nextHandlers: RegisteredHandlers
): void {
  handlers = nextHandlers;
}

/**
 * Execute a single-flight, cross-tab-coordinated token refresh tied strictly to
 * `requestGeneration` and `expectedSubject`.
 *
 * Guarantees:
 * - Only ONE `POST /auth/refresh` runs at a time per tab AND serialized across
 *   same-origin browser tabs via Web Locks (`navigator.locks`) + `localStorage`
 *   re-check so atomic 1-shot rotation never triggers a losing-tab 401 wipe.
 * - Verifies `inspected.sub === expectedSubject` BEFORE writing to `localStorage`
 *   or calling `onTokenRefreshed` — prevents cross-account token commit or
 *   silent account switching.
 * - If logout or account switch advances `currentSessionGeneration` while
 *   refresh is pending, the late result is discarded as `"stale"`.
 * - Strictly differentiates invalid refresh token (HTTP 401 -> `"unauthorized"`),
 *   identity mismatch (`"subject_mismatch"`), and transient failures
 *   (network / 503 -> `"transient"`, no logout).
 */
type SharedAuthSnapshot =
  | { available: false }
  | { available: true; token: string | null; subject: string | null };

type SharedAuthDrift =
  | { kind: "ok"; snapshot: SharedAuthSnapshot }
  | { kind: "cross_tab_logout" }
  | { kind: "cross_tab_account_switch"; actualSubject: string };

/**
 * Inspect shared localStorage auth state without conflating `localStorage`
 * unavailability (throws SecurityError/ReferenceError) with cross-tab logout
 * (keys explicitly absent/empty).
 */
function readSharedAuthSnapshot(): SharedAuthSnapshot {
  let rawDirect: string | null;
  let rawPersist: string | null;
  try {
    if (typeof localStorage === "undefined") {
      return { available: false };
    }
    rawDirect = localStorage.getItem(USER_ACCESS_TOKEN_KEY);
    rawPersist = localStorage.getItem(USER_AUTH_STORAGE_KEY);
  } catch {
    return { available: false };
  }

  const direct =
    typeof rawDirect === "string" && rawDirect.trim().length > 0
      ? rawDirect.trim()
      : null;

  let persistedToken: string | null = null;
  let persistedUserId: string | null = null;
  if (rawPersist) {
    try {
      const parsed = JSON.parse(rawPersist);
      const t = parsed?.state?.accessToken;
      if (typeof t === "string" && t.trim().length > 0) {
        persistedToken = t.trim();
      }
      const uid = parsed?.state?.user?.id;
      if (typeof uid === "string" && uid.trim().length > 0) {
        persistedUserId = uid.trim();
      }
    } catch {
      /* ignore malformed auth-storage JSON */
    }
  }

  const token = direct ?? persistedToken;
  const subject = extractTokenSubject(token) ?? persistedUserId;
  return { available: true, token, subject };
}

/**
 * Detect whether another tab logged out or switched to a different account in
 * shared storage before this tab received/processed a `storage` event.
 * Never treats unavailable `localStorage` as a logout or drift.
 */
function checkSharedAuthDrift(
  hadSharedTokenBefore: boolean,
  expectedSubject: string | null
): SharedAuthDrift {
  const snapshot = readSharedAuthSnapshot();
  if (!snapshot.available) {
    return { kind: "ok", snapshot };
  }
  if (hadSharedTokenBefore && snapshot.token === null) {
    return { kind: "cross_tab_logout" };
  }
  if (
    expectedSubject &&
    snapshot.subject &&
    snapshot.subject !== expectedSubject
  ) {
    return {
      kind: "cross_tab_account_switch",
      actualSubject: snapshot.subject,
    };
  }
  return { kind: "ok", snapshot };
}

export function coordinateTokenRefresh(
  requestGeneration: number,
  doRefresh: () => Promise<string>,
  options?: CoordinateRefreshOptions
): Promise<RefreshOutcome> {
  if (requestGeneration !== currentSessionGeneration) {
    return Promise.resolve({ ok: false, kind: "stale" });
  }

  const snapshotBefore = readSharedAuthSnapshot();
  const hadSharedTokenBefore =
    snapshotBefore.available && Boolean(snapshotBefore.token);
  const tokenBeforeCall = snapshotBefore.available ? snapshotBefore.token : null;
  const expectedSubject =
    normalizeSubject(options?.expectedSubject) ??
    normalizeSubject(handlers.getExpectedSubject?.()) ??
    (snapshotBefore.available ? snapshotBefore.subject : null);

  if (inFlightRefresh && inFlightRefresh.generation === requestGeneration) {
    if (
      expectedSubject &&
      inFlightRefresh.expectedSubject &&
      expectedSubject !== inFlightRefresh.expectedSubject
    ) {
      return Promise.resolve({
        ok: false,
        kind: "subject_mismatch",
        expectedSubject,
        actualSubject: inFlightRefresh.expectedSubject,
      });
    }
    return inFlightRefresh.promise;
  }

  const withLock = options?.withCrossTabLock ?? runWithDefaultCrossTabLock;

  const run = (async (): Promise<RefreshOutcome> => {
    try {
      return await withLock(async (): Promise<RefreshOutcome> => {
        if (requestGeneration !== currentSessionGeneration) {
          return { ok: false, kind: "stale" };
        }

        // Checkpoint 1 (after acquiring cross-tab lock): abort as stale if another
        // tab logged out or switched accounts before our `storage` event fired.
        const driftAfterLock = checkSharedAuthDrift(
          hadSharedTokenBefore,
          expectedSubject
        );
        if (driftAfterLock.kind !== "ok") {
          return { ok: false, kind: "stale" };
        }

        // Cross-tab fast path: another tab may have completed refresh for the
        // SAME subject while we waited for the lock.
        const storedAfterLock = driftAfterLock.snapshot.available
          ? driftAfterLock.snapshot.token
          : null;
        if (storedAfterLock && storedAfterLock !== tokenBeforeCall) {
          const storedInspected = inspectUserToken(storedAfterLock);
          if (
            storedInspected.valid &&
            (!expectedSubject || storedInspected.sub === expectedSubject)
          ) {
            handlers.onTokenRefreshed?.(storedAfterLock, requestGeneration);
            return {
              ok: true,
              accessToken: storedAfterLock,
              generation: requestGeneration,
              reusedCrossTab: true,
            };
          }
        }

        const newToken = await doRefresh();
        if (requestGeneration !== currentSessionGeneration) {
          return { ok: false, kind: "stale" };
        }

        // Checkpoint 2 (FE11R2 commit guard): re-check shared storage IMMEDIATELY
        // before committing. If another tab switched accounts or logged out while
        // `doRefresh()` was pending, discard silently as `"stale"` without writing
        // to storage, without calling `onTokenRefreshed`, and without triggering
        // expiry cleanup on the new tab's session.
        const driftBeforeCommit = checkSharedAuthDrift(
          hadSharedTokenBefore,
          expectedSubject
        );
        if (driftBeforeCommit.kind !== "ok") {
          return { ok: false, kind: "stale" };
        }

        const inspected = inspectUserToken(newToken);
        if (!inspected.valid) {
          return {
            ok: false,
            kind: "unauthorized",
            error: new Error("Refreshed token is invalid or already expired"),
          };
        }

        // FE11R mandatory guard: verify subject BEFORE committing to storage or store!
        if (expectedSubject && inspected.sub !== expectedSubject) {
          return {
            ok: false,
            kind: "subject_mismatch",
            expectedSubject,
            actualSubject: inspected.sub,
            error: new Error("Refreshed token belongs to a different account"),
          };
        }

        writeStoredUserAccessToken(newToken);
        handlers.onTokenRefreshed?.(newToken, requestGeneration);
        return {
          ok: true,
          accessToken: newToken,
          generation: requestGeneration,
        };
      });
    } catch (error) {
      if (requestGeneration !== currentSessionGeneration) {
        return { ok: false, kind: "stale", error };
      }
      if (isInvalidRefreshError(error)) {
        // Checkpoint 3 (refresh 401): if another tab already logged out or switched
        // to another account, return `"stale"` so this old 401 NEVER triggers
        // cleanup that would wipe the new account's shared storage!
        const driftOnError = checkSharedAuthDrift(
          hadSharedTokenBefore,
          expectedSubject
        );
        if (driftOnError.kind !== "ok") {
          return { ok: false, kind: "stale", error };
        }

        // Secondary cross-tab defense (e.g. environments without Web Locks):
        // if another tab just persisted a fresh valid token for the SAME subject,
        // adopt it rather than wiping the newly recovered session!
        const storedAfterErr = driftOnError.snapshot.available
          ? driftOnError.snapshot.token
          : null;
        if (storedAfterErr && storedAfterErr !== tokenBeforeCall) {
          const storedInspected = inspectUserToken(storedAfterErr);
          if (
            storedInspected.valid &&
            (!expectedSubject || storedInspected.sub === expectedSubject)
          ) {
            handlers.onTokenRefreshed?.(storedAfterErr, requestGeneration);
            return {
              ok: true,
              accessToken: storedAfterErr,
              generation: requestGeneration,
              reusedCrossTab: true,
            };
          }
        }
        return { ok: false, kind: "unauthorized", error };
      }
      return { ok: false, kind: "transient", error };
    } finally {
      if (inFlightRefresh && inFlightRefresh.generation === requestGeneration) {
        inFlightRefresh = null;
      }
    }
  })();

  inFlightRefresh = {
    generation: requestGeneration,
    expectedSubject,
    promise: run,
  };
  return run;
}

/**
 * Notify the active auth store that a session for `requestGeneration` is truly
 * invalid/expired (after refresh failed with 401 or retry still returned 401).
 *
 * Deduplicated per generation: concurrent 401s fire expiration at most ONCE,
 * and late 401s from previous generations are ignored.
 */
export function notifyUserSessionExpired(
  ctx: UserSessionExpiryContext
): boolean {
  if (ctx.requestGeneration !== currentSessionGeneration) {
    return false;
  }
  if (expiredGeneration === ctx.requestGeneration) {
    return false;
  }
  expiredGeneration = ctx.requestGeneration;
  advanceUserSessionGeneration();
  if (!handlers.onSessionExpired) {
    return true;
  }
  return handlers.onSessionExpired(ctx);
}

/**
 * Reset coordinator state (for deterministic unit tests only).
 */
export function __resetUserSessionCoordinatorForTests(): void {
  currentSessionGeneration = 1;
  expiredGeneration = 0;
  handlers = {};
  inFlightRefresh = null;
}

// ---------------------------------------------------------------------------
// Safe storage helpers (preserve theme & guest session storage!)
// ---------------------------------------------------------------------------

export function readStoredUserAccessToken(): string | null {
  try {
    const direct = localStorage.getItem(USER_ACCESS_TOKEN_KEY);
    if (direct && direct.trim().length > 0) {
      return direct.trim();
    }
    // Fallback to persisted Zustand auth-storage if accessToken key was missing
    const rawPersist = localStorage.getItem(USER_AUTH_STORAGE_KEY);
    if (rawPersist) {
      const parsed = JSON.parse(rawPersist);
      const token = parsed?.state?.accessToken;
      if (typeof token === "string" && token.trim().length > 0) {
        return token.trim();
      }
    }
    return null;
  } catch {
    return null;
  }
}

export function writeStoredUserAccessToken(token: string): void {
  try {
    localStorage.setItem(USER_ACCESS_TOKEN_KEY, token);
  } catch {
    /* ignore storage quota / privacy errors */
  }
}

/**
 * Clear ONLY user authentication storage keys.
 * NEVER touches `tlpl_user_theme` (FE08) or `sessionStorage.guestRagSessionId`.
 */
export function clearStoredUserAuth(): void {
  try {
    localStorage.removeItem(USER_ACCESS_TOKEN_KEY);
    localStorage.removeItem(USER_LEGACY_USER_KEY);
    localStorage.removeItem(USER_AUTH_STORAGE_KEY);
  } catch {
    /* ignore */
  }
}
