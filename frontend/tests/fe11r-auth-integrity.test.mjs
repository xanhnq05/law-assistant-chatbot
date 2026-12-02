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
  };
}

function makeJwt(payload) {
  const encode = (obj) =>
    Buffer.from(JSON.stringify(obj), "utf8")
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/g, "");
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(payload)}.fe11r_sig`;
}

function createSerialLock() {
  let tail = Promise.resolve();
  return async function withLock(fn) {
    const prev = tail;
    let release;
    tail = new Promise((r) => {
      release = r;
    });
    await prev;
    try {
      return await fn();
    } finally {
      release();
    }
  };
}

let vite;
let axiosMod;
let userSession;
let servicesMod;
let authServiceMod;
let authStoreMod;
let chatStoreMod;
let mockLocalStorage;
let mockSessionStorage;
let origAxiosPost;
let origChatAdapter;
let origAuthAdapter;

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

  axiosMod = (await vite.ssrLoadModule("axios")).default;
  userSession = await vite.ssrLoadModule("/src/lib/userSession.ts");
  servicesMod = await vite.ssrLoadModule("/src/lib/services.ts");
  authServiceMod = await vite.ssrLoadModule("/src/services/authService.ts");
  chatStoreMod = await vite.ssrLoadModule("/src/store/useChatStore.ts");
  authStoreMod = await vite.ssrLoadModule("/src/store/useAuthStore.ts");

  origAxiosPost = axiosMod.post;
  origChatAdapter = servicesMod.chatApi.defaults.adapter;
  origAuthAdapter = servicesMod.authApi.defaults.adapter;
});

after(async () => {
  if (axiosMod && origAxiosPost) axiosMod.post = origAxiosPost;
  if (servicesMod) {
    servicesMod.chatApi.defaults.adapter = origChatAdapter;
    servicesMod.authApi.defaults.adapter = origAuthAdapter;
  }
  await vite?.close();
});

beforeEach(() => {
  mockLocalStorage.clear();
  mockSessionStorage.clear();
  axiosMod.post = origAxiosPost;
  servicesMod.chatApi.defaults.adapter = origChatAdapter;
  servicesMod.authApi.defaults.adapter = origAuthAdapter;
  userSession.advanceUserSessionGeneration();
  authStoreMod.useAuthStore.setState({
    accessToken: null,
    user: null,
    loading: false,
    validating: false,
    sessionValidated: false,
    lastValidatedAt: 0,
    error: null,
    sessionExpiredNotice: null,
    redirectToSignInSeq: 0,
  });
  chatStoreMod.useChatStore.getState().clearAllSessions();
});

test("FE11R-1a: coordinateTokenRefresh commits token when subject matches active account", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const oldTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 60 });
  const freshTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  const gen = userSession.getUserSessionGeneration();
  const outcome = await userSession.coordinateTokenRefresh(
    gen,
    async () => freshTokA
  );

  assert.strictEqual(outcome.ok, true);
  assert.strictEqual(outcome.accessToken, freshTokA);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), freshTokA);
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, freshTokA);
});

test("FE11R-1b (Reviewer Repro): coordinateTokenRefresh rejects mismatched subject BEFORE writing storage or store", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const oldTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 60 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });
  chatStoreMod.useChatStore.getState().setSessions([
    {
      id: "sess-a",
      title: "Private A",
      createdAt: "2026-12-01T00:00:00Z",
      updatedAt: "2026-12-01T00:00:00Z",
      messages: [],
    },
  ]);

  const gen = userSession.getUserSessionGeneration();
  // Exact reviewer repro: call coordinateTokenRefresh directly without explicit options
  const outcome = await userSession.coordinateTokenRefresh(gen, async () => tokB);

  assert.strictEqual(outcome.ok, false);
  assert.strictEqual(outcome.kind, "subject_mismatch");
  assert.strictEqual(outcome.expectedSubject, "account-A");
  assert.strictEqual(outcome.actualSubject, "account-B");

  // MUST NOT write token B into localStorage or auth store!
  assert.notStrictEqual(mockLocalStorage.getItem("accessToken"), tokB);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), oldTokA);
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, oldTokA);
  assert.strictEqual(authStoreMod.useAuthStore.getState().user?.id, "account-A");
});

test("FE11R-1c: Interceptor + validateSession + ensureFreshAccessToken NEVER replay Account A request with Account B token or silently switch accounts", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const oldTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 60 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  // Mock POST /auth/refresh returning account-B token
  axiosMod.post = async () => ({
    data: { access_token: tokB, token_type: "bearer" },
  });

  // 1) Interceptor path on chatApi
  const sentAuthHeaders = [];
  servicesMod.chatApi.defaults.adapter = async (config) => {
    sentAuthHeaders.push(config.headers?.Authorization);
    const err = new Error("Unauthorized");
    err.config = config;
    err.isAxiosError = true;
    err.response = { status: 401, data: { detail: "Invalid or expired token" }, headers: {}, config };
    throw err;
  };

  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });
  chatStoreMod.useChatStore.getState().setSessions([
    { id: "sess-a", title: "Private A", createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z", messages: [] },
  ]);

  await assert.rejects(() => servicesMod.chatApi.get("/chats/"));

  // Request was NEVER replayed with token B; Account A session cleanly expired & private cache cleared!
  assert.strictEqual(sentAuthHeaders.length, 1);
  assert.strictEqual(sentAuthHeaders[0], `Bearer ${oldTokA}`);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), null);
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, null);
  assert.strictEqual(authStoreMod.useAuthStore.getState().user, null);
  assert.strictEqual(chatStoreMod.useChatStore.getState().sessions.length, 0);
  assert.strictEqual(
    authStoreMod.useAuthStore.getState().sessionExpiredNotice,
    "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
  );

  // 2) ensureFreshAccessToken path
  userSession.advanceUserSessionGeneration();
  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
    sessionExpiredNotice: null,
  });
  const freshRes = await authStoreMod.useAuthStore.getState().ensureFreshAccessToken();
  assert.strictEqual(freshRes, "expired");
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), null);
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, null);

  // 3) validateSession path
  userSession.advanceUserSessionGeneration();
  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
    sessionExpiredNotice: null,
  });
  const validRes = await authStoreMod.useAuthStore.getState().validateSession("startup");
  assert.strictEqual(validRes, false);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), null);
  assert.strictEqual(authStoreMod.useAuthStore.getState().user, null);
});

test("FE11R-2a: Two tabs simultaneously refreshing serialize via cross-tab lock and NEVER double-rotate or wipe recovered session", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const oldTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 60 });
  const freshTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  // Simulate atomic 1-shot Backend refresh rotation: 1st call succeeds, 2nd call would return 401!
  let backendRefreshCalls = 0;
  let rotated = false;
  const atomicBackendRefresh = async () => {
    backendRefreshCalls += 1;
    await new Promise((r) => setTimeout(r, 20));
    if (rotated) {
      const err = new Error("Rotated token already consumed");
      err.response = { status: 401, data: { detail: "Invalid or expired refresh token" } };
      throw err;
    }
    rotated = true;
    return freshTokA;
  };

  // Shared cross-tab Web Lock across two independent tab refresh coordinators
  const sharedLock = createSerialLock();
  const gen = userSession.getUserSessionGeneration();

  // Tab 1 enters lock first; Tab 2 simulates a second tab (distinct invocation bypassing Tab 1's in-memory inFlightRefresh)
  let releaseTab1;
  const tab1Gate = new Promise((r) => {
    releaseTab1 = r;
  });

  const tab1Promise = sharedLock(async () => {
    // Tab 1 calls Backend refresh and writes freshTokA to shared localStorage
    await tab1Gate;
    const tok = await atomicBackendRefresh();
    mockLocalStorage.setItem("accessToken", tok);
    return { ok: true, accessToken: tok };
  });

  // Tab 2 starts coordinateTokenRefresh while Tab 1 holds the cross-tab lock
  const tab2Promise = userSession.coordinateTokenRefresh(
    gen,
    atomicBackendRefresh,
    { expectedSubject: "account-A", withCrossTabLock: sharedLock }
  );

  releaseTab1();
  const [res1, res2] = await Promise.all([tab1Promise, tab2Promise]);

  assert.strictEqual(res1.ok, true);
  assert.strictEqual(res2.ok, true);
  assert.strictEqual(res2.reusedCrossTab, true);
  assert.strictEqual(res2.accessToken, freshTokA);
  assert.strictEqual(backendRefreshCalls, 1, "Tab 2 must adopt Tab 1's fresh token without a competing POST /auth/refresh");
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), freshTokA);
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, freshTokA);
});

test("FE11R-2a (fallback without Web Locks): Losing tab receiving 401 adopts freshly persisted same-subject token instead of wiping session", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const oldTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 60 });
  const freshTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", oldTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: oldTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  const gen = userSession.getUserSessionGeneration();
  const outcome = await userSession.coordinateTokenRefresh(
    gen,
    async () => {
      // Simulate Tab 1 completing & writing freshTokA right before Tab 2 receives 401 from rotation race
      mockLocalStorage.setItem("accessToken", freshTokA);
      const err = new Error("Rotation conflict");
      err.response = { status: 401, data: { detail: "Invalid or expired refresh token" } };
      throw err;
    },
    { expectedSubject: "account-A", withCrossTabLock: (fn) => fn() }
  );

  assert.strictEqual(outcome.ok, true);
  assert.strictEqual(outcome.reusedCrossTab, true);
  assert.strictEqual(outcome.accessToken, freshTokA);
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), freshTokA);
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, freshTokA);
});

test("FE11R-2b: Account switch while validation is pending runs Account B's own validation and never sticks loading/validating", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const tokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  let resolveGetMeA;
  const getMeAPending = new Promise((r) => {
    resolveGetMeA = r;
  });
  let meCalls = [];

  const origGetMe = authServiceMod.authService.getMe;
  authServiceMod.authService.getMe = async () => {
    const curTok = mockLocalStorage.getItem("accessToken");
    const sub = userSession.extractTokenSubject(curTok);
    meCalls.push(sub);
    if (sub === "account-A") {
      return getMeAPending;
    }
    return { id: "account-B", email: "b@example.com", name: "Account B" };
  };

  try {
    // 1) Start validation for Account A (stays pending)
    mockLocalStorage.setItem("accessToken", tokA);
    authStoreMod.useAuthStore.setState({ accessToken: tokA, user: null });
    const valAPromise = authStoreMod.useAuthStore.getState().validateSession("startup");
    assert.strictEqual(authStoreMod.useAuthStore.getState().validating, true);

    // 2) While Account A validation is pending, cross-tab storage event switches to Account B
    mockLocalStorage.setItem("accessToken", tokB);
    authStoreMod.useAuthStore.getState().syncFromStorageEvent({
      key: "accessToken",
      newValue: tokB,
    });

    // Wait for Account B's own validation to finish (MUST NOT reuse Account A's blocked promise!)
    await new Promise((r) => setTimeout(r, 30));

    const stateAfterB = authStoreMod.useAuthStore.getState();
    assert.deepStrictEqual(meCalls, ["account-A", "account-B"]);
    assert.strictEqual(stateAfterB.user?.id, "account-B");
    assert.strictEqual(stateAfterB.accessToken, tokB);
    assert.strictEqual(stateAfterB.validating, false);
    assert.strictEqual(stateAfterB.loading, false);
    assert.strictEqual(stateAfterB.sessionValidated, true);

    // 3) Now Account A's old validation resolves late -> MUST NOT overwrite Account B or stick flags!
    resolveGetMeA({ id: "account-A", email: "a@example.com", name: "Account A" });
    const valAResult = await valAPromise;
    assert.strictEqual(valAResult, false);

    const finalState = authStoreMod.useAuthStore.getState();
    assert.strictEqual(finalState.user?.id, "account-B");
    assert.strictEqual(finalState.accessToken, tokB);
    assert.strictEqual(finalState.validating, false);
    assert.strictEqual(finalState.loading, false);
  } finally {
    authServiceMod.authService.getMe = origGetMe;
  }
});

test("FE11R-2c: Late logout completion for Account A NEVER wipes newly established Account B auth state or private chats", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const tokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  let resolveLogoutA;
  const logoutAPending = new Promise((r) => {
    resolveLogoutA = r;
  });

  const origSignOut = authServiceMod.authService.signOut;
  const origGetMe = authServiceMod.authService.getMe;
  authServiceMod.authService.signOut = () => logoutAPending;
  authServiceMod.authService.getMe = async () => ({
    id: "account-B",
    email: "b@example.com",
    name: "Account B",
  });

  try {
    // Account A is signed in with private sessions
    mockLocalStorage.setItem("accessToken", tokA);
    authStoreMod.useAuthStore.setState({
      accessToken: tokA,
      user: { id: "account-A", email: "a@example.com", name: "Account A" },
    });
    chatStoreMod.useChatStore.getState().setSessions([
      { id: "sess-a", title: "Private A", createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z", messages: [] },
    ]);

    // 1) Start logout for Account A (POST /auth/logout stays pending)
    const logoutAPromise = authStoreMod.useAuthStore.getState().signOut();

    // Local state for Account A MUST already be cleared synchronously!
    assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, null);
    assert.strictEqual(authStoreMod.useAuthStore.getState().user, null);
    assert.strictEqual(chatStoreMod.useChatStore.getState().sessions.length, 0);

    // 2) Account B logs in while Account A's POST /auth/logout is still in flight
    const okB = await authStoreMod.useAuthStore.getState().parseOAuthToken(`#token=${tokB}`);
    assert.strictEqual(okB, true);
    chatStoreMod.useChatStore.getState().setSessions([
      { id: "sess-b", title: "Private B", createdAt: "2026-12-02T00:00:00Z", updatedAt: "2026-12-02T00:00:00Z", messages: [] },
    ]);

    // 3) Account A's slow POST /auth/logout finally completes -> MUST NOT wipe Account B!
    resolveLogoutA();
    await logoutAPromise;

    assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, tokB);
    assert.strictEqual(authStoreMod.useAuthStore.getState().user?.id, "account-B");
    assert.strictEqual(mockLocalStorage.getItem("accessToken"), tokB);
    assert.strictEqual(chatStoreMod.useChatStore.getState().sessions.length, 1);
    assert.strictEqual(chatStoreMod.useChatStore.getState().sessions[0].id, "sess-b");
  } finally {
    authServiceMod.authService.signOut = origSignOut;
    authServiceMod.authService.getMe = origGetMe;
  }
});

test("FE11R2-CaseA (Reviewer Repro): Account switch in shared storage while refresh A is pending NEVER overwrites Account B or updates Account A store or replays A", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const expiredTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 120 });
  const freshTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", expiredTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: expiredTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  let resolveRefreshA;
  const refreshAPending = new Promise((r) => {
    resolveRefreshA = r;
  });

  const genBefore = userSession.getUserSessionGeneration();
  const outcomePromise = userSession.coordinateTokenRefresh(
    genBefore,
    () => refreshAPending
  );

  // Another tab writes Account B's token into shared localStorage; NO storage event runs in Tab A (local gen unchanged!)
  mockLocalStorage.setItem("accessToken", tokB);
  mockLocalStorage.setItem(
    "auth-storage",
    JSON.stringify({
      state: { accessToken: tokB, user: { id: "account-B", email: "b@example.com", name: "Account B" } },
      version: 0,
    })
  );
  assert.strictEqual(userSession.getUserSessionGeneration(), genBefore);

  // Refresh A completes with fresh token A
  resolveRefreshA(freshTokA);
  const outcome = await outcomePromise;

  assert.strictEqual(outcome.ok, false);
  assert.strictEqual(outcome.kind, "stale");
  // Shared storage MUST still hold Account B's token untouched
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), tokB);
  // Tab A's auth store MUST NOT be updated with freshTokA
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, expiredTokA);

  // End-to-end chatApi interceptor verification: request A is NOT replayed and Account B's storage is NOT wiped
  let chatCalls = 0;
  let resolveAxiosRefresh;
  axiosMod.post = () =>
    new Promise((r) => {
      resolveAxiosRefresh = r;
    });
  servicesMod.chatApi.defaults.adapter = async (config) => {
    chatCalls += 1;
    const err = new Error("Unauthorized");
    err.config = config;
    err.isAxiosError = true;
    err.response = { status: 401, data: { detail: "Expired" }, headers: {}, config };
    throw err;
  };

  userSession.advanceUserSessionGeneration();
  mockLocalStorage.setItem("accessToken", expiredTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: expiredTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  const reqAPromise = servicesMod.chatApi.get("/chats/");
  await new Promise((r) => setTimeout(r, 15));
  mockLocalStorage.setItem("accessToken", tokB);
  resolveAxiosRefresh({ data: { access_token: freshTokA, token_type: "bearer" } });

  await assert.rejects(() => reqAPromise);
  assert.strictEqual(chatCalls, 1, "Old Account A request must NOT be replayed after cross-tab switch");
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), tokB, "Account B token must remain untouched");
});

test("FE11R2-CaseB (Reviewer Repro): Cross-tab logout clearing shared storage while refresh A is pending NEVER restores token A or updates store", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const expiredTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 120 });
  const freshTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", expiredTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: expiredTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  let resolveRefreshA;
  const refreshAPending = new Promise((r) => {
    resolveRefreshA = r;
  });

  const genBefore = userSession.getUserSessionGeneration();
  const outcomePromise = userSession.coordinateTokenRefresh(
    genBefore,
    () => refreshAPending
  );

  // Another tab logs out and clears shared storage; NO storage event processed in Tab A yet
  mockLocalStorage.removeItem("accessToken");
  mockLocalStorage.removeItem("auth-storage");
  mockLocalStorage.removeItem("user");
  assert.strictEqual(userSession.getUserSessionGeneration(), genBefore);

  // Refresh A resolves late with freshTokA
  resolveRefreshA(freshTokA);
  const outcome = await outcomePromise;

  assert.strictEqual(outcome.ok, false);
  assert.strictEqual(outcome.kind, "stale");
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), null, "Logged-out storage must NOT be resurrected");
  assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, expiredTokA, "onTokenRefreshed must NOT run");
});

test("FE11R2-3: Storage switches to Account B while Tab A waits for Web Lock -> aborts without calling doRefresh or wiping Account B", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const expiredTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 120 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  mockLocalStorage.setItem("accessToken", expiredTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: expiredTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  const sharedLock = createSerialLock();
  let releaseBlocker;
  const blockerGate = new Promise((r) => {
    releaseBlocker = r;
  });
  const blockerDone = sharedLock(() => blockerGate);

  let doRefreshCalls = 0;
  const gen = userSession.getUserSessionGeneration();
  const tabAPromise = userSession.coordinateTokenRefresh(
    gen,
    async () => {
      doRefreshCalls += 1;
      return makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });
    },
    { expectedSubject: "account-A", withCrossTabLock: sharedLock }
  );

  // While Tab A is queued on the Web Lock, Tab B writes Account B's token
  mockLocalStorage.setItem("accessToken", tokB);
  releaseBlocker();
  await blockerDone;

  const outcome = await tabAPromise;
  assert.strictEqual(outcome.ok, false);
  assert.strictEqual(outcome.kind, "stale");
  assert.strictEqual(doRefreshCalls, 0, "Stale tab must NOT even call POST /auth/refresh after lock handoff");
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), tokB, "Account B token must remain intact");
});

test("FE11R2-4: Old refresh 401 arriving after cross-tab switch to Account B returns stale and NEVER wipes Account B storage", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const expiredTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 120 });
  const tokB = makeJwt({ sub: "account-B", role: "user", exp: nowSec + 3600 });

  let rejectRefreshA;
  axiosMod.post = () =>
    new Promise((_res, rej) => {
      rejectRefreshA = rej;
    });

  servicesMod.chatApi.defaults.adapter = async (config) => {
    const err = new Error("Unauthorized");
    err.config = config;
    err.isAxiosError = true;
    err.response = { status: 401, data: { detail: "Expired" }, headers: {}, config };
    throw err;
  };

  mockLocalStorage.setItem("accessToken", expiredTokA);
  authStoreMod.useAuthStore.setState({
    accessToken: expiredTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  const reqAPromise = servicesMod.chatApi.get("/chats/");
  await new Promise((r) => setTimeout(r, 15));

  // Tab B switches shared storage to Account B
  mockLocalStorage.setItem("accessToken", tokB);
  mockLocalStorage.setItem(
    "auth-storage",
    JSON.stringify({
      state: { accessToken: tokB, user: { id: "account-B", email: "b@example.com", name: "Account B" } },
      version: 0,
    })
  );

  // Now Tab A's old POST /auth/refresh fails with HTTP 401
  const err401 = new Error("Refresh failed");
  err401.response = { status: 401, data: { detail: "Invalid or expired refresh token" } };
  rejectRefreshA(err401);

  await assert.rejects(() => reqAPromise);

  // Account B's shared storage MUST remain 100% intact!
  assert.strictEqual(mockLocalStorage.getItem("accessToken"), tokB);
  assert.ok(mockLocalStorage.getItem("auth-storage")?.includes(tokB));
});

test("FE11R2-5: Unavailable localStorage (throws SecurityError) NEVER causes false logout during same-tab refresh", async () => {
  const nowSec = Math.floor(Date.now() / 1000);
  const expiredTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec - 120 });
  const freshTokA = makeJwt({ sub: "account-A", role: "user", exp: nowSec + 3600 });

  authStoreMod.useAuthStore.setState({
    accessToken: expiredTokA,
    user: { id: "account-A", email: "a@example.com", name: "Account A" },
  });

  const origLS = globalThis.localStorage;
  globalThis.localStorage = {
    getItem() {
      throw new Error("SecurityError: storage unavailable");
    },
    setItem() {
      throw new Error("SecurityError: storage unavailable");
    },
    removeItem() {
      throw new Error("SecurityError: storage unavailable");
    },
  };

  try {
    const gen = userSession.getUserSessionGeneration();
    const outcome = await userSession.coordinateTokenRefresh(
      gen,
      async () => freshTokA,
      { expectedSubject: "account-A" }
    );
    assert.strictEqual(outcome.ok, true);
    assert.strictEqual(outcome.accessToken, freshTokA);
    assert.strictEqual(authStoreMod.useAuthStore.getState().accessToken, freshTokA);
  } finally {
    globalThis.localStorage = origLS;
  }
});
