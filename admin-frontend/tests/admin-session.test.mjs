import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import {
  ADMIN_LEGACY_USER_STORAGE_KEY,
  ADMIN_TOKEN_STORAGE_KEY,
  SESSION_EXPIRED_MESSAGE,
  __resetAdminSessionCoordinatorForTests,
  advanceAdminSessionGeneration,
  classifyAdminApiError,
  clearStoredAdminToken,
  decodeJwtPayload,
  getAdminSessionGeneration,
  inspectAdminToken,
  isNonSessionAuthEndpoint,
  notifyAdminUnauthorized,
  readStoredAdminToken,
  registerAdminSessionExpiryHandler,
  writeStoredAdminToken,
} from "../src/lib/adminSession.ts";

function makeJwt(payloadObj, headerObj = { alg: "HS256", typ: "JWT" }) {
  const b64 = (obj) => Buffer.from(JSON.stringify(obj), "utf8").toString("base64url");
  return `${b64(headerObj)}.${b64(payloadObj)}.fake-signature`;
}

beforeEach(() => {
  __resetAdminSessionCoordinatorForTests();
});

test("FE09-A: inspectAdminToken validates active JWT and rejects missing, malformed, and expired tokens", () => {
  const nowMs = 1_700_000_000_000;
  const nowSec = Math.floor(nowMs / 1000);

  const validJwt = makeJwt({
    sub: "67a1b2c3d4e5f60718293a4b",
    role: "admin",
    iat: nowSec - 60,
    exp: nowSec + 3600,
  });
  const validRes = inspectAdminToken(validJwt, nowMs);
  assert.equal(validRes.valid, true);
  assert.equal(validRes.payload.role, "admin");

  const expiredJwt = makeJwt({
    sub: "67a1b2c3d4e5f60718293a4b",
    role: "admin",
    iat: nowSec - 7200,
    exp: nowSec - 60,
  });
  assert.deepEqual(inspectAdminToken(expiredJwt, nowMs), {
    valid: false,
    reason: "expired",
  });

  // Token within skew window (exp = now + 2s, skew = 5s) -> treated as expired
  const nearExpiryJwt = makeJwt({
    sub: "67a1b2c3d4e5f60718293a4b",
    role: "admin",
    exp: nowSec + 2,
  });
  assert.deepEqual(inspectAdminToken(nearExpiryJwt, nowMs, 5), {
    valid: false,
    reason: "expired",
  });

  assert.deepEqual(inspectAdminToken("", nowMs), { valid: false, reason: "missing" });
  assert.deepEqual(inspectAdminToken(null, nowMs), { valid: false, reason: "missing" });
  assert.deepEqual(inspectAdminToken("not-a-jwt", nowMs), {
    valid: false,
    reason: "malformed",
  });
  assert.deepEqual(inspectAdminToken("a.b", nowMs), {
    valid: false,
    reason: "malformed",
  });
  assert.deepEqual(
    inspectAdminToken(makeJwt({ role: "admin", exp: nowSec + 3600 }), nowMs),
    { valid: false, reason: "malformed" }
  );
  assert.deepEqual(
    inspectAdminToken(makeJwt({ sub: "abc", role: "admin" }), nowMs),
    { valid: false, reason: "malformed" }
  );
  assert.equal(decodeJwtPayload("invalid.!!!.sig"), null);
});

test("FE09-B: isNonSessionAuthEndpoint excludes login/logout/refresh while protecting /auth/me and /admin/*", () => {
  assert.equal(isNonSessionAuthEndpoint("/auth/demo/login"), true);
  assert.equal(isNonSessionAuthEndpoint("http://localhost:5174/auth/demo/login"), true);
  assert.equal(isNonSessionAuthEndpoint("/auth/logout"), true);
  assert.equal(isNonSessionAuthEndpoint("/auth/refresh"), true);

  assert.equal(isNonSessionAuthEndpoint("/auth/me"), false);
  assert.equal(isNonSessionAuthEndpoint("/admin/documents?limit=100"), false);
  assert.equal(isNonSessionAuthEndpoint("/admin/settings/verification"), false);
  assert.equal(isNonSessionAuthEndpoint(undefined), false);
});

test("FE09-C: classifyAdminApiError strictly separates 401, 403, 500/502/503, and network errors", () => {
  const err401 = classifyAdminApiError({
    isAxiosError: true,
    response: { status: 401, data: { detail: "Phiên đăng nhập không hợp lệ." } },
  });
  assert.equal(err401.kind, "unauthorized");
  assert.equal(err401.status, 401);
  assert.equal(err401.message, SESSION_EXPIRED_MESSAGE);

  const err403 = classifyAdminApiError({
    isAxiosError: true,
    response: { status: 403, data: { detail: "Yêu cầu quyền admin." } },
  });
  assert.equal(err403.kind, "forbidden");
  assert.equal(err403.status, 403);
  assert.equal(err403.message, "Yêu cầu quyền admin.");

  for (const code of [500, 502, 503, 504]) {
    const serverErr = classifyAdminApiError({
      isAxiosError: true,
      response: { status: code, data: { detail: "Service unavailable" } },
    });
    assert.equal(serverErr.kind, "server");
    assert.equal(serverErr.status, code);
  }

  const netErr = classifyAdminApiError({
    isAxiosError: true,
    code: "ERR_NETWORK",
    message: "Network Error",
  });
  assert.equal(netErr.kind, "network");
  assert.equal(netErr.status, undefined);
});

test("FE09-B: session generation deduplicates concurrent 401s and blocks late 401 from an old session", () => {
  let expireCalls = 0;
  registerAdminSessionExpiryHandler(({ requestGeneration }) => {
    if (requestGeneration !== getAdminSessionGeneration()) return false;
    advanceAdminSessionGeneration();
    expireCalls += 1;
    return true;
  });

  // Session 1: 3 concurrent API requests fail with 401 -> only ONE expiry fires!
  const gen1 = getAdminSessionGeneration();
  const first = notifyAdminUnauthorized({ requestGeneration: gen1, url: "/admin/documents" });
  const second = notifyAdminUnauthorized({ requestGeneration: gen1, url: "/admin/revisions" });
  const third = notifyAdminUnauthorized({
    requestGeneration: gen1,
    url: "/admin/settings/verification",
  });
  assert.equal(first, true);
  assert.equal(second, false);
  assert.equal(third, false);
  assert.equal(expireCalls, 1);

  // User logs in again -> new session generation gen2
  const gen2 = advanceAdminSessionGeneration();
  assert.ok(gen2 > gen1);

  // Late 401 from old session gen1 arrives after new login -> MUST NOT expire gen2!
  const lateFromOld = notifyAdminUnauthorized({
    requestGeneration: gen1,
    url: "/admin/documents/old-doc",
  });
  assert.equal(lateFromOld, false);
  assert.equal(expireCalls, 1);
  assert.equal(getAdminSessionGeneration(), gen2);

  // Real 401 from active session gen2 DOES expire gen2 once
  const active401 = notifyAdminUnauthorized({
    requestGeneration: gen2,
    url: "/admin/documents",
  });
  assert.equal(active401, true);
  assert.equal(expireCalls, 2);
});

test("FE09-D: clearStoredAdminToken removes admin tokens while preserving theme preference", () => {
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };

  store.set("tlpl_admin_theme", "dark");
  store.set(ADMIN_LEGACY_USER_STORAGE_KEY, '{"role":"admin"}');
  writeStoredAdminToken("abc.def.ghi");
  assert.equal(readStoredAdminToken(), "abc.def.ghi");

  clearStoredAdminToken();
  assert.equal(readStoredAdminToken(), null);
  assert.equal(store.has(ADMIN_TOKEN_STORAGE_KEY), false);
  assert.equal(store.has(ADMIN_LEGACY_USER_STORAGE_KEY), false);
  assert.equal(store.get("tlpl_admin_theme"), "dark");
});
