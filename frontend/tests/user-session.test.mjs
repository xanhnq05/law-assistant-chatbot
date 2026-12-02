import assert from "node:assert/strict";
import path from "node:path";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const FRONTEND_ROOT = fileURLToPath(new URL("..", import.meta.url));

function makeMockStorage() {
  const store = new Map();
  return {
    getItem(k) {
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(String(k), String(v));
    },
    removeItem(k) {
      store.delete(k);
    },
    clear() {
      store.clear();
    },
    get length() {
      return store.size;
    },
    key(i) {
      return Array.from(store.keys())[i] ?? null;
    },
    _dump() {
      return Object.fromEntries(store.entries());
    },
  };
}

function makeJwt(payload) {
  const encode = (obj) =>
    Buffer.from(JSON.stringify(obj), "utf8")
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/g, "");
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(payload)}.sig_test`;
}

let vite;
let userSession;
let chatStoreMod;
let themeMod;
let mockLocalStorage;
let mockSessionStorage;

before(async () => {
  mockLocalStorage = makeMockStorage();
  mockSessionStorage = makeMockStorage();
  globalThis.localStorage = mockLocalStorage;
  globalThis.sessionStorage = mockSessionStorage;

  vite = await createServer({
    root: FRONTEND_ROOT,
    configFile: false,
    envDir: false,
    resolve: {
      alias: {
        "@": path.join(FRONTEND_ROOT, "src"),
      },
    },
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, ws: false, watch: null },
  });

  userSession = await vite.ssrLoadModule("/src/lib/userSession.ts");
  chatStoreMod = await vite.ssrLoadModule("/src/store/useChatStore.ts");
  themeMod = await vite.ssrLoadModule("/src/lib/theme.ts");
});

after(async () => {
  await vite?.close();
});

beforeEach(() => {
  mockLocalStorage.clear();
  mockSessionStorage.clear();
  userSession.__resetUserSessionCoordinatorForTests();
  chatStoreMod.useChatStore.getState().clearAllSessions();
});

test("FE11-A: inspectUserToken validates active JWT and rejects missing, malformed, and expired tokens", () => {
  const nowMs = Date.parse("2026-12-02T10:00:00.000Z");
  const nowSec = Math.floor(nowMs / 1000);

  const validToken = makeJwt({ sub: "user_1", role: "user", iat: nowSec - 60, exp: nowSec + 3600 });
  const valid = userSession.inspectUserToken(validToken, nowMs);
  assert.strictEqual(valid.valid, true);
  assert.strictEqual(valid.sub, "user_1");

  assert.deepStrictEqual(userSession.inspectUserToken(null, nowMs), {
    valid: false,
    reason: "missing",
  });
  assert.deepStrictEqual(userSession.inspectUserToken("", nowMs), {
    valid: false,
    reason: "missing",
  });
  assert.deepStrictEqual(userSession.inspectUserToken("not-a-jwt", nowMs), {
    valid: false,
    reason: "malformed",
  });
  assert.deepStrictEqual(
    userSession.inspectUserToken(makeJwt({ role: "user", exp: nowSec + 600 }), nowMs),
    { valid: false, reason: "malformed" }
  );

  // Within default 5s skew window -> treated as expired
  const expiringToken = makeJwt({ sub: "user_1", role: "user", exp: nowSec + 3 });
  assert.deepStrictEqual(userSession.inspectUserToken(expiringToken, nowMs), {
    valid: false,
    reason: "expired",
    sub: "user_1",
  });

  const expiredToken = makeJwt({ sub: "user_1", role: "user", exp: nowSec - 120 });
  assert.deepStrictEqual(userSession.inspectUserToken(expiredToken, nowMs), {
    valid: false,
    reason: "expired",
    sub: "user_1",
  });
  assert.strictEqual(userSession.extractTokenSubject(expiredToken), "user_1");
});

test("FE11-A: isNonSessionAuthEndpoint excludes refresh/logout/oauth while protecting /auth/me and /chats/*", () => {
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/auth/refresh"), true);
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/auth/logout"), true);
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/auth/google/login"), true);
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/auth/google/callback?code=1"), true);
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/auth/me"), false);
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/chats/"), false);
  assert.strictEqual(userSession.isNonSessionAuthEndpoint("/chats/s1/messages"), false);
});

test("FE11-B & FE11-F: canSafelyRetryAfterRefresh allows idempotent reads/PATCH/DELETE and POST /chats/{id}/messages with message_id ONLY", () => {
  assert.strictEqual(userSession.canSafelyRetryAfterRefresh({ method: "GET", url: "/chats/" }), true);
  assert.strictEqual(userSession.canSafelyRetryAfterRefresh({ method: "PATCH", url: "/chats/s1" }), true);
  assert.strictEqual(userSession.canSafelyRetryAfterRefresh({ method: "DELETE", url: "/chats/s1" }), true);

  // Idempotent FE07 / BUGFIX05 message POST carrying explicit message_id
  assert.strictEqual(
    userSession.canSafelyRetryAfterRefresh({
      method: "POST",
      url: "/chats/s1/messages",
      data: { role: "user", content: "Luật gì?", message_id: "uuid-123" },
    }),
    true
  );
  assert.strictEqual(
    userSession.canSafelyRetryAfterRefresh({
      method: "POST",
      url: "/chats/s1/messages",
      data: JSON.stringify({ role: "user", content: "Luật gì?", message_id: "uuid-456" }),
    }),
    true
  );

  // Non-idempotent POSTs MUST NOT auto-replay blindly
  assert.strictEqual(
    userSession.canSafelyRetryAfterRefresh({
      method: "POST",
      url: "/chats/",
      data: { title: "Đoạn chat mới" },
    }),
    false
  );
  assert.strictEqual(
    userSession.canSafelyRetryAfterRefresh({
      method: "POST",
      url: "/chats/s1/messages",
      data: { role: "user", content: "No message id" },
    }),
    false
  );
});

test("FE11-B: single-flight refresh deduplicates concurrent callers and writes token once", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const freshToken = makeJwt({ sub: "user_1", role: "user", exp: nowSec + 3600 });

  let refreshCalls = 0;
  let refreshedNotifications = 0;
  let resolveRefresh;
  const refreshDeferred = new Promise((res) => {
    resolveRefresh = res;
  });

  userSession.registerUserSessionHandlers({
    onTokenRefreshed(token) {
      refreshedNotifications += 1;
      assert.strictEqual(token, freshToken);
    },
  });

  const gen = userSession.getUserSessionGeneration();
  const doRefresh = () => {
    refreshCalls += 1;
    return refreshDeferred;
  };

  // Three concurrent requests trigger refresh at the same time
  const p1 = userSession.coordinateTokenRefresh(gen, doRefresh);
  const p2 = userSession.coordinateTokenRefresh(gen, doRefresh);
  const p3 = userSession.coordinateTokenRefresh(gen, doRefresh);

  assert.strictEqual(refreshCalls, 1, "Only ONE POST /auth/refresh must run at a time");

  resolveRefresh(freshToken);
  const [r1, r2, r3] = await Promise.all([p1, p2, p3]);

  assert.strictEqual(r1.ok, true);
  assert.strictEqual(r2.ok, true);
  assert.strictEqual(r3.ok, true);
  assert.strictEqual(r1.accessToken, freshToken);
  assert.strictEqual(refreshedNotifications, 1);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), freshToken);
});

test("FE11-B: refresh failure differentiates 401 unauthorized vs 503/network transient error", async () => {
  const gen = userSession.getUserSessionGeneration();

  const err401 = { response: { status: 401, data: { detail: "Invalid or expired refresh token" } } };
  const out401 = await userSession.coordinateTokenRefresh(gen, async () => {
    throw err401;
  });
  assert.strictEqual(out401.ok, false);
  assert.strictEqual(out401.kind, "unauthorized");

  const err503 = { response: { status: 503, data: { detail: "Service Unavailable" } } };
  const out503 = await userSession.coordinateTokenRefresh(gen, async () => {
    throw err503;
  });
  assert.strictEqual(out503.ok, false);
  assert.strictEqual(out503.kind, "transient");

  const netErr = { isAxiosError: true, code: "ERR_NETWORK", message: "Network Error" };
  const outNet = await userSession.coordinateTokenRefresh(gen, async () => {
    throw netErr;
  });
  assert.strictEqual(outNet.ok, false);
  assert.strictEqual(outNet.kind, "transient");
});

test("FE11-C: logout while refresh is pending blocks late refresh response from reviving session", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const lateToken = makeJwt({ sub: "user_1", role: "user", exp: nowSec + 3600 });

  let resolveRefresh;
  const refreshDeferred = new Promise((res) => {
    resolveRefresh = res;
  });

  let tokenApplied = false;
  userSession.registerUserSessionHandlers({
    onTokenRefreshed() {
      tokenApplied = true;
    },
  });

  const genBeforeLogout = userSession.getUserSessionGeneration();
  const pending = userSession.coordinateTokenRefresh(genBeforeLogout, () => refreshDeferred);

  // User clicks Sign Out while refresh is still in flight
  userSession.advanceUserSessionGeneration();
  userSession.clearStoredUserAuth();

  // Refresh completes late
  resolveRefresh(lateToken);
  const outcome = await pending;

  assert.strictEqual(outcome.ok, false);
  assert.strictEqual(outcome.kind, "stale");
  assert.strictEqual(tokenApplied, false);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), null);
});

test("FE11-C: concurrent 401s deduplicate to ONE expiration and late 401 from old session never logs out new session", () => {
  let expiredCalls = 0;
  userSession.registerUserSessionHandlers({
    onSessionExpired() {
      expiredCalls += 1;
      return true;
    },
  });

  const gen1 = userSession.getUserSessionGeneration();
  assert.strictEqual(userSession.notifyUserSessionExpired({ requestGeneration: gen1, url: "/chats/" }), true);
  assert.strictEqual(userSession.notifyUserSessionExpired({ requestGeneration: gen1, url: "/auth/me" }), false);
  assert.strictEqual(userSession.notifyUserSessionExpired({ requestGeneration: gen1, url: "/chats/1" }), false);
  assert.strictEqual(expiredCalls, 1);

  // User signs into a brand-new session (gen2)
  const gen2 = userSession.advanceUserSessionGeneration();
  assert.ok(gen2 > gen1);

  // Late 401 from gen1 arrives -> MUST be ignored!
  assert.strictEqual(userSession.notifyUserSessionExpired({ requestGeneration: gen1, url: "/chats/old" }), false);
  assert.strictEqual(expiredCalls, 1);

  // Legitimate 401 from gen2 fires once
  assert.strictEqual(userSession.notifyUserSessionExpired({ requestGeneration: gen2, url: "/chats/" }), true);
  assert.strictEqual(expiredCalls, 2);
});

test("FE11-D: classifyUserApiError strictly separates 401, 403, 429, 500/502/503, and network errors", () => {
  assert.strictEqual(userSession.classifyUserApiError({ response: { status: 401 } }).kind, "unauthorized");
  assert.strictEqual(
    userSession.classifyUserApiError({ response: { status: 401 } }).message,
    "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
  );
  assert.strictEqual(userSession.classifyUserApiError({ response: { status: 403 } }).kind, "forbidden");
  assert.strictEqual(userSession.classifyUserApiError({ response: { status: 429 } }).kind, "rate_limit");
  assert.strictEqual(userSession.classifyUserApiError({ response: { status: 500 } }).kind, "server");
  assert.strictEqual(userSession.classifyUserApiError({ response: { status: 502 } }).kind, "server");
  assert.strictEqual(userSession.classifyUserApiError({ response: { status: 503 } }).kind, "server");
  assert.strictEqual(
    userSession.classifyUserApiError({ isAxiosError: true, code: "ERR_NETWORK", message: "Network Error" }).kind,
    "network"
  );
});

test("FE11-E & FE11-F: clearStoredUserAuth preserves theme & guestRagSessionId; clearPrivateSessions clears private chats while preserving Guest", () => {
  mockLocalStorage.setItem("accessToken", "tok-1");
  mockLocalStorage.setItem("user", JSON.stringify({ id: "u1" }));
  mockLocalStorage.setItem("auth-storage", JSON.stringify({ state: { accessToken: "tok-1" } }));
  mockLocalStorage.setItem(themeMod.USER_THEME_STORAGE_KEY, "dark");
  mockSessionStorage.setItem("guestRagSessionId", "guest-uuid-keep");

  userSession.clearStoredUserAuth();
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), null);
  assert.strictEqual(mockLocalStorage.getItem("user"), null);
  assert.strictEqual(mockLocalStorage.getItem("auth-storage"), null);
  assert.strictEqual(mockLocalStorage.getItem(themeMod.USER_THEME_STORAGE_KEY), "dark");
  assert.strictEqual(mockSessionStorage.getItem("guestRagSessionId"), "guest-uuid-keep");

  // Populate BOTH a guest chat and private authenticated sessions
  const store = chatStoreMod.useChatStore.getState();
  store.addGuestUserMessage("Câu hỏi khách 1");
  store.setSessions([
    {
      id: "priv-1",
      title: "Hội thoại riêng tư A",
      createdAt: "2026-12-01T10:00:00Z",
      updatedAt: "2026-12-01T10:00:00Z",
      messages: [{ id: "m1", role: "user", content: "Bí mật tài khoản A" }],
    },
  ]);
  store.setMessageError({
    sessionId: "priv-1",
    messageId: "m1",
    code: "RAG_UNAVAILABLE",
    message: "Err",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: true,
  });
  store.setMessageError({
    sessionId: "guest",
    messageId: "g1",
    code: "RAG_UNAVAILABLE",
    message: "Guest err",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: true,
    isGuest: true,
  });

  // Session expires -> clearPrivateSessions MUST wipe priv-1 & its errors, keep guest intact
  chatStoreMod.useChatStore.getState().clearPrivateSessions();
  const afterState = chatStoreMod.useChatStore.getState();
  assert.strictEqual(afterState.sessions.some((s) => s.id === "priv-1"), false);
  assert.strictEqual(afterState.sessions.some((s) => s.id === "guest"), true);
  assert.strictEqual(afterState.guestMessageCount, 1);
  assert.strictEqual(afterState.activeSessionId, null);
  assert.strictEqual("priv-1::m1" in afterState.messageErrors, false);
  assert.strictEqual("guest::g1" in afterState.messageErrors, true);
});
