/**
 * FE08R2-D — Real-module unit tests for Admin Document Viewer In-Memory Cache
 * (`admin-frontend/src/services/documentCache.ts`).
 */
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { pathToFileURL } from "node:url";

const CACHE_URL = pathToFileURL(
  path.resolve(import.meta.dirname, "../src/services/documentCache.ts")
).href;

const { DocumentDetailCache } = await import(CACHE_URL);

function makeDoc(docId, status = "READY", version = "v1") {
  return {
    document: { doc_id: docId, status, updated_at: version },
    logs: [],
    content: { chapters: [] },
    history: [],
  };
}

test("FE08R2-D: caches by doc_id, hits without refetching, isolates different documents", async () => {
  let clock = 1_000_000;
  const cache = new DocumentDetailCache({ ttlMs: 60_000, maxEntries: 5, now: () => clock });
  let callsA = 0;
  let callsB = 0;

  const resA1 = await cache.getOrFetch("D168", async () => {
    callsA++;
    return makeDoc("D168", "READY", "v1");
  });
  const resB1 = await cache.getOrFetch("D151", async () => {
    callsB++;
    return makeDoc("D151", "READY", "v1");
  });
  const resA2 = await cache.getOrFetch("D168", async () => {
    callsA++;
    return makeDoc("D168", "READY", "v2");
  });

  assert.strictEqual(callsA, 1);
  assert.strictEqual(callsB, 1);
  assert.strictEqual(resA1.document.doc_id, "D168");
  assert.strictEqual(resB1.document.doc_id, "D151");
  assert.strictEqual(resA2.document.updated_at, "v1");
});

test("FE08R2-D: TTL expiration fetches fresh data", async () => {
  let clock = 1_000_000;
  const cache = new DocumentDetailCache({ ttlMs: 10_000, maxEntries: 5, now: () => clock });
  let calls = 0;

  const first = await cache.getOrFetch("D168", async () => {
    calls++;
    return makeDoc("D168", "READY", `v${calls}`);
  });
  assert.strictEqual(first.document.updated_at, "v1");

  clock += 9_999;
  const stillFresh = await cache.getOrFetch("D168", async () => {
    calls++;
    return makeDoc("D168", "READY", `v${calls}`);
  });
  assert.strictEqual(calls, 1);
  assert.strictEqual(stillFresh.document.updated_at, "v1");

  clock += 1; // exact expiry
  const refreshed = await cache.getOrFetch("D168", async () => {
    calls++;
    return makeDoc("D168", "READY", `v${calls}`);
  });
  assert.strictEqual(calls, 2);
  assert.strictEqual(refreshed.document.updated_at, "v2");
});

test("FE08R2-D: bounded LRU eviction removes least-recently-used document", () => {
  let clock = 1_000_000;
  const cache = new DocumentDetailCache({ ttlMs: 60_000, maxEntries: 2, now: () => clock });

  cache.set("D1", makeDoc("D1"));
  cache.set("D2", makeDoc("D2"));
  // Touch D1 so D2 becomes least-recently-used
  assert.ok(cache.get("D1"));
  cache.set("D3", makeDoc("D3"));

  assert.strictEqual(cache.size, 2);
  assert.ok(cache.get("D1"), "D1 was recently touched and must remain");
  assert.strictEqual(cache.get("D2"), null, "D2 must be evicted");
  assert.ok(cache.get("D3"));
});

test("FE08R2-D: deduplicates concurrent GET requests for the same doc_id", async () => {
  const cache = new DocumentDetailCache();
  let calls = 0;
  let resolveFetch;
  const deferred = new Promise((r) => {
    resolveFetch = r;
  });

  const p1 = cache.getOrFetch("D168", () => {
    calls++;
    return deferred;
  });
  const p2 = cache.getOrFetch("D168", () => {
    calls++;
    return Promise.resolve(makeDoc("D168", "READY", "other"));
  });

  assert.strictEqual(calls, 1);
  assert.strictEqual(cache.inFlightCount, 1);
  resolveFetch(makeDoc("D168", "READY", "shared"));

  const [r1, r2] = await Promise.all([p1, p2]);
  assert.strictEqual(r1.document.updated_at, "shared");
  assert.strictEqual(r2.document.updated_at, "shared");
  assert.strictEqual(cache.inFlightCount, 0);
});

test("FE08R2-D: never caches rejected fetches or PROCESSING documents", async () => {
  const cache = new DocumentDetailCache();
  await assert.rejects(
    () => cache.getOrFetch("D168", () => Promise.reject(new Error("HTTP 500"))),
    /HTTP 500/
  );
  assert.strictEqual(cache.get("D168"), null);
  assert.strictEqual(cache.inFlightCount, 0);

  let polls = 0;
  const r1 = await cache.getOrFetch("D999", async () => {
    polls++;
    return makeDoc("D999", "PROCESSING", `poll-${polls}`);
  });
  assert.strictEqual(r1.document.status, "PROCESSING");
  assert.strictEqual(cache.get("D999"), null, "PROCESSING doc must never be cached");

  const r2 = await cache.getOrFetch(
    "D999",
    async () => {
      polls++;
      return makeDoc("D999", "READY", `poll-${polls}`);
    },
    { bypassCache: true }
  );
  assert.strictEqual(polls, 2);
  assert.strictEqual(r2.document.status, "READY");
  assert.ok(cache.get("D999"), "Completed READY doc is cached after polling completes");
});

test("FE08R2-D: invalidation or logout clear during in-flight GET prevents stale cache poisoning", async () => {
  const cache = new DocumentDetailCache();
  let resolveOld;
  const oldReq = cache.getOrFetch(
    "D168",
    () =>
      new Promise((r) => {
        resolveOld = r;
      })
  );

  // Edit / Reparse / Delete invalidates D168 while old GET is still in flight
  cache.invalidate("D168");
  resolveOld(makeDoc("D168", "READY", "stale-v1"));
  await oldReq;

  assert.strictEqual(
    cache.get("D168"),
    null,
    "Stale in-flight response resolved after invalidate() must not populate cache"
  );

  // Logout clear() wipes all cached entries and blocks in-flight repopulation
  cache.set("D151", makeDoc("D151"));
  let resolveLogoutReq;
  const reqBeforeLogout = cache.getOrFetch(
    "D184",
    () =>
      new Promise((r) => {
        resolveLogoutReq = r;
      })
  );
  cache.clear();
  resolveLogoutReq(makeDoc("D184", "READY", "before-logout"));
  await reqBeforeLogout;

  assert.strictEqual(cache.size, 0);
  assert.strictEqual(cache.get("D151"), null);
  assert.strictEqual(cache.get("D184"), null);
});

test("FE08R2-D: mismatched doc_id response is never stored under another document key", () => {
  const cache = new DocumentDetailCache();
  cache.set("D168", makeDoc("D151"));
  assert.strictEqual(cache.get("D168"), null);
  assert.strictEqual(cache.size, 0);
});

// =========================================================================
// FE08R3 — Deterministic Race Condition & Freshness Unit Tests
// =========================================================================

test("FE08R3-1: slow normal GET cannot overwrite faster forceRefresh GET and new callers never get stale in-flight promise", async () => {
  const cache = new DocumentDetailCache();
  let resolveA, resolveB;

  const pA = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolveA = r; })
  );
  const pB = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolveB = r; }),
    { forceRefresh: true }
  );

  // A new normal caller arriving while B is in flight must deduplicate onto newer B, NOT stale A
  let cFetcherCalls = 0;
  const pC = cache.getOrFetch("D168", async () => {
    cFetcherCalls++;
    return makeDoc("D168", "READY", "unexpected");
  });
  assert.strictEqual(cFetcherCalls, 0);
  assert.strictEqual(pC, pB, "Caller must share newer forceRefresh promise B, not stale promise A");

  // Fast B resolves first -> cache holds "new"
  resolveB(makeDoc("D168", "READY", "new"));
  const resB = await pB;
  const resC = await pC;
  assert.strictEqual(resB.document.updated_at, "new");
  assert.strictEqual(resC.document.updated_at, "new");
  assert.strictEqual(cache.get("D168")?.document.updated_at, "new");

  // Slow A resolves afterward -> MUST NOT overwrite cache with "old"
  resolveA(makeDoc("D168", "READY", "old"));
  await pA;
  assert.strictEqual(
    cache.get("D168")?.document.updated_at,
    "new",
    "Stale GET A must never overwrite newer forceRefresh GET B in cache"
  );
});

test("FE08R3-2: two forceRefresh requests completing out of order (and earlier finishing while newer still pending)", async () => {
  const cache = new DocumentDetailCache();
  let resolve1, resolve2;

  const p1 = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolve1 = r; }),
    { forceRefresh: true }
  );
  const p2 = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolve2 = r; }),
    { forceRefresh: true }
  );

  // Reverse completion: p2 resolves first, p1 resolves second
  resolve2(makeDoc("D168", "READY", "refresh-2"));
  await p2;
  assert.strictEqual(cache.get("D168")?.document.updated_at, "refresh-2");

  resolve1(makeDoc("D168", "READY", "refresh-1"));
  await p1;
  assert.strictEqual(cache.get("D168")?.document.updated_at, "refresh-2");

  // Now test earlier forceRefresh finishing while a newer forceRefresh is still in flight
  let resolve3, resolve4;
  const p3 = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolve3 = r; }),
    { forceRefresh: true }
  );
  const p4 = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolve4 = r; }),
    { forceRefresh: true }
  );

  resolve3(makeDoc("D168", "READY", "refresh-3-stale"));
  await p3;
  // Must NOT overwrite with refresh-3-stale while refresh-4 is newer
  assert.strictEqual(cache.get("D168")?.document.updated_at, "refresh-2");

  resolve4(makeDoc("D168", "READY", "refresh-4-latest"));
  await p4;
  assert.strictEqual(cache.get("D168")?.document.updated_at, "refresh-4-latest");
});

test("FE08R3-3: out-of-order bypassCache polling responses never overwrite newer data and detach stale in-flight GET", async () => {
  const cache = new DocumentDetailCache();
  let resolveNormal, resolvePoll1, resolvePoll2;

  // Start a normal GET, then supersede with two bypassCache polls
  const pNormal = cache.getOrFetch("D168", () => new Promise((r) => { resolveNormal = r; }));
  const pPoll1 = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolvePoll1 = r; }),
    { bypassCache: true }
  );
  // Stale pNormal must no longer be in inFlight for new callers
  assert.strictEqual(cache.inFlightCount, 0);

  const pPoll2 = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolvePoll2 = r; }),
    { bypassCache: true }
  );

  resolvePoll2(makeDoc("D168", "READY", "poll-2-newest"));
  await pPoll2;
  assert.strictEqual(cache.get("D168")?.document.updated_at, "poll-2-newest");

  resolvePoll1(makeDoc("D168", "READY", "poll-1-older"));
  await pPoll1;
  resolveNormal(makeDoc("D168", "READY", "normal-oldest"));
  await pNormal;

  assert.strictEqual(cache.get("D168")?.document.updated_at, "poll-2-newest");
});

test("FE08R3-4: stale PROCESSING response arriving after newer READY response must not delete cached READY entry", async () => {
  const cache = new DocumentDetailCache();
  let resolveProc, resolveReady;

  const pProc = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolveProc = r; }),
    { bypassCache: true }
  );
  const pReady = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolveReady = r; }),
    { bypassCache: true }
  );

  resolveReady(makeDoc("D168", "READY", "2026-12-01T12:00:05Z"));
  await pReady;
  assert.strictEqual(cache.get("D168")?.document.status, "READY");

  // Stale PROCESSING poll finishes late -> must NOT delete READY cache entry
  resolveProc(makeDoc("D168", "PROCESSING", "2026-12-01T12:00:01Z"));
  await pProc;
  assert.strictEqual(cache.get("D168")?.document.status, "READY");
  assert.strictEqual(cache.get("D168")?.document.updated_at, "2026-12-01T12:00:05Z");
});

test("FE08R3-5: invalidate() and logout clear() block cache writes from multiple concurrent in-flight requests", async () => {
  const cache = new DocumentDetailCache();
  let r1, r2, r3;

  const p1 = cache.getOrFetch("D168", () => new Promise((r) => { r1 = r; }));
  const p2 = cache.getOrFetch("D168", () => new Promise((r) => { r2 = r; }), { forceRefresh: true });
  const p3 = cache.getOrFetch("D168", () => new Promise((r) => { r3 = r; }), { bypassCache: true });

  cache.invalidate("D168");
  r1(makeDoc("D168", "READY", "v1"));
  r2(makeDoc("D168", "READY", "v2"));
  r3(makeDoc("D168", "READY", "v3"));
  await Promise.all([p1, p2, p3]);
  assert.strictEqual(cache.get("D168"), null);

  // Logout clear() while multiple docs have concurrent in-flight requests
  let rA, rB;
  const pA = cache.getOrFetch("D168", () => new Promise((r) => { rA = r; }), { forceRefresh: true });
  const pB = cache.getOrFetch("D151", () => new Promise((r) => { rB = r; }));
  cache.clear();
  rA(makeDoc("D168", "READY", "pre-logout"));
  rB(makeDoc("D151", "READY", "pre-logout"));
  await Promise.all([pA, pB]);
  assert.strictEqual(cache.size, 0);
  assert.strictEqual(cache.get("D168"), null);
  assert.strictEqual(cache.get("D151"), null);
});

test("FE08R3-6: per-document request sequencing and invalidation remain strictly isolated across doc IDs", async () => {
  const cache = new DocumentDetailCache();
  let resolve168Old, resolve168New, resolve151;

  const p151 = cache.getOrFetch("D151", () => new Promise((r) => { resolve151 = r; }));
  const p168Old = cache.getOrFetch("D168", () => new Promise((r) => { resolve168Old = r; }));
  const p168New = cache.getOrFetch(
    "D168",
    () => new Promise((r) => { resolve168New = r; }),
    { forceRefresh: true }
  );

  cache.invalidate("D168");
  resolve168New(makeDoc("D168", "READY", "168-new"));
  resolve168Old(makeDoc("D168", "READY", "168-old"));
  resolve151(makeDoc("D151", "READY", "151-ok"));
  await Promise.all([p151, p168Old, p168New]);

  assert.strictEqual(cache.get("D168"), null, "Invalidated D168 must stay empty");
  assert.strictEqual(cache.get("D151")?.document.updated_at, "151-ok", "D151 must remain unaffected by D168 race/invalidation");
});

test("FE08R3-7: cached entry older than fresh list metadata (e.g. after remount) is invalidated, while older list does not evict newer cache", () => {
  const cache = new DocumentDetailCache();
  cache.set("D168", makeDoc("D168", "READY", "2026-12-01T10:00:00Z"));
  cache.set("D151", makeDoc("D151", "READY", "2026-12-01T10:00:00Z"));

  // Older list snapshot must NOT evict newer cached detail
  cache.reconcileList([
    { doc_id: "D168", status: "READY", updated_at: "2026-12-01T09:00:00Z" },
    { doc_id: "D151", status: "READY", updated_at: "2026-12-01T10:00:00Z" },
  ]);
  assert.strictEqual(cache.get("D168")?.document.updated_at, "2026-12-01T10:00:00Z");
  assert.strictEqual(cache.get("D151")?.document.updated_at, "2026-12-01T10:00:00Z");

  // Newer list metadata after component remount invalidates D168 while preserving unchanged D151
  cache.reconcileList([
    { doc_id: "D168", status: "READY", updated_at: "2026-12-01T10:05:00Z" },
    { doc_id: "D151", status: "READY", updated_at: "2026-12-01T10:00:00Z" },
  ]);
  assert.strictEqual(cache.get("D168"), null, "Stale D168 must be invalidated when list updated_at is newer");
  assert.strictEqual(cache.get("D151")?.document.updated_at, "2026-12-01T10:00:00Z");

  // Direct get() freshnessHint also rejects stale cache on openDetail()
  cache.set("D168", makeDoc("D168", "READY", "2026-12-01T10:05:00Z"));
  assert.strictEqual(
    cache.get("D168", { status: "READY", updated_at: "2026-12-01T10:05:00Z" })?.document.updated_at,
    "2026-12-01T10:05:00Z"
  );
  assert.strictEqual(
    cache.get("D168", { status: "READY", updated_at: "2026-12-01T10:10:00Z" }),
    null,
    "get() with newer updated_at hint must invalidate stale cache and return null"
  );
});
