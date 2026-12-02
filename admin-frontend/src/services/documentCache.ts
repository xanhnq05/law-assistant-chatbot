/**
 * FE08R2-D / FE08R3 — Bounded In-Memory LRU + TTL Cache for Admin Document Detail Responses.
 *
 * Policy:
 * - Scope: In-memory only for the active Admin SPA session (NEVER writes canonical content to localStorage).
 * - Key: `doc_id` (strict per-document isolation).
 * - TTL: 5 minutes (300,000 ms) by default.
 * - Capacity: Max 12 documents with LRU eviction (prevents unbounded heap growth).
 * - Concurrent GET deduplication: Shares a single in-flight promise per `doc_id` when not bypassed
 *   and still at the latest per-document request sequence.
 * - Per-document request sequencing (FE08R3): Every new fetch (normal, forceRefresh, bypassCache)
 *   allocates a monotonically increasing per-doc sequence number. Only the latest request within
 *   the current invalidation/session generation may commit or delete cache state, preventing
 *   out-of-order responses or stale PROCESSING polls from overwriting/evicting newer READY data.
 * - Metadata freshness guard (FE08R3): Reconciles cached entries against fresher document list
 *   metadata (`updated_at` / `status`) so remounting after server-side changes never serves stale cache.
 * - Error safety: Rejected fetches are never cached.
 * - Processing safety: Documents with `status === "PROCESSING"` are never cached.
 */

export interface CacheableDocumentDetail {
  document: {
    doc_id: string;
    status?: string;
    updated_at?: string;
  };
}

export interface DocumentFreshnessHint {
  doc_id?: string;
  status?: string | null;
  updated_at?: string | null;
}

export interface DocumentCacheOptions {
  ttlMs?: number;
  maxEntries?: number;
  now?: () => number;
}

export interface GetOrFetchOptions {
  /** Bypass existing cached value and fetch fresh data from network (still updates cache on success). */
  forceRefresh?: boolean;
  /** Bypass both cache read and in-flight deduplication (used for active PROCESSING polling). */
  bypassCache?: boolean;
}

interface CacheEntry<T> {
  value: T;
  expiresAt: number;
  cachedAt: number;
}

interface InFlightEntry<T> {
  promise: Promise<T>;
  globalGen: number;
  docGen: number;
  reqSeq: number;
}

export const DOCUMENT_CACHE_DEFAULT_TTL_MS = 5 * 60 * 1000; // 5 minutes
export const DOCUMENT_CACHE_DEFAULT_MAX_ENTRIES = 12;

function parseTimestampMs(raw?: string | null): number | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const parsed = Date.parse(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Determine whether an existing cached document detail is stale relative to newer
 * server metadata (e.g., from a fresh `GET /admin/documents` list response).
 *
 * Returns `false` if the hint is older than the cached detail so stale list snapshots
 * never evict a fresher detail response.
 */
function isCachedDetailStale(
  cached: CacheableDocumentDetail["document"],
  hint?: DocumentFreshnessHint | null
): boolean {
  if (!hint) return false;
  if (hint.status === "PROCESSING") return true;

  const hintUpdated = typeof hint.updated_at === "string" ? hint.updated_at.trim() : "";
  const cachedUpdated = typeof cached.updated_at === "string" ? cached.updated_at.trim() : "";

  if (hintUpdated && cachedUpdated) {
    const hintTs = parseTimestampMs(hintUpdated);
    const cachedTs = parseTimestampMs(cachedUpdated);
    if (hintTs !== null && cachedTs !== null) {
      if (hintTs > cachedTs) return true;
      if (hintTs < cachedTs) return false;
      // Equal timestamps: check if status changed
      return Boolean(hint.status && cached.status && hint.status !== cached.status);
    }
    if (hintUpdated !== cachedUpdated) {
      return true;
    }
  } else if (hintUpdated && !cachedUpdated) {
    return true;
  }

  if (hint.status && cached.status && hint.status !== cached.status) {
    return true;
  }

  return false;
}

export class DocumentDetailCache<T extends CacheableDocumentDetail> {
  private readonly ttlMs: number;
  private readonly maxEntries: number;
  private readonly now: () => number;
  private readonly entries = new Map<string, CacheEntry<T>>();
  private readonly inFlight = new Map<string, InFlightEntry<T>>();
  private readonly docGenerations = new Map<string, number>();
  private readonly docRequestSeqs = new Map<string, number>();
  private globalGeneration = 0;

  constructor(options: DocumentCacheOptions = {}) {
    this.ttlMs =
      typeof options.ttlMs === "number" && options.ttlMs > 0
        ? options.ttlMs
        : DOCUMENT_CACHE_DEFAULT_TTL_MS;
    this.maxEntries =
      typeof options.maxEntries === "number" && options.maxEntries > 0
        ? Math.floor(options.maxEntries)
        : DOCUMENT_CACHE_DEFAULT_MAX_ENTRIES;
    this.now = options.now ?? (() => Date.now());
  }

  private getDocGen(docId: string): number {
    return this.docGenerations.get(docId) ?? 0;
  }

  private bumpDocGen(docId: string): void {
    this.docGenerations.set(docId, this.getDocGen(docId) + 1);
  }

  private getDocReqSeq(docId: string): number {
    return this.docRequestSeqs.get(docId) ?? 0;
  }

  private nextDocReqSeq(docId: string): number {
    const next = this.getDocReqSeq(docId) + 1;
    this.docRequestSeqs.set(docId, next);
    return next;
  }

  private shouldCache(value: T): boolean {
    if (!value || !value.document || !value.document.doc_id) return false;
    // Never cache actively processing documents so polling/reopen always gets fresh progress
    if (value.document.status === "PROCESSING") return false;
    return true;
  }

  private writeEntryInternal(docId: string, value: T): void {
    if (!this.shouldCache(value)) {
      this.entries.delete(docId);
      return;
    }
    // Guard against mismatched doc_id responses ever polluting another document's slot
    if (value.document.doc_id !== docId) {
      return;
    }
    const ts = this.now();
    this.entries.delete(docId);
    this.entries.set(docId, {
      value,
      cachedAt: ts,
      expiresAt: ts + this.ttlMs,
    });
    while (this.entries.size > this.maxEntries) {
      const oldestKey = this.entries.keys().next().value;
      if (oldestKey === undefined) break;
      this.entries.delete(oldestKey);
    }
  }

  /**
   * Synchronously read a fresh cached value for `docId`, or `null` if absent, expired,
   * or older than the optional server metadata hint (`updated_at` / `status`).
   * Promotes hit to most-recently-used position.
   */
  get(docId: string, freshnessHint?: DocumentFreshnessHint | null): T | null {
    const entry = this.entries.get(docId);
    if (!entry) return null;
    if (this.now() >= entry.expiresAt) {
      this.entries.delete(docId);
      return null;
    }
    if (isCachedDetailStale(entry.value.document, freshnessHint)) {
      this.invalidate(docId);
      return null;
    }
    // LRU touch: delete and re-insert so Map iteration order keeps oldest first
    this.entries.delete(docId);
    this.entries.set(docId, entry);
    return entry.value;
  }

  /**
   * Reconcile cached entries against fresh server list metadata (e.g. after remount or list poll).
   * Invalidates any cached entry whose stored `updated_at` / `status` is older than the list item.
   */
  reconcileList(items: readonly DocumentFreshnessHint[]): void {
    for (const item of items) {
      const docId = item.doc_id;
      if (!docId) continue;
      const entry = this.entries.get(docId);
      if (!entry) continue;
      if (this.now() >= entry.expiresAt || isCachedDetailStale(entry.value.document, item)) {
        this.invalidate(docId);
      }
    }
  }

  /**
   * Explicitly insert or update a cache entry (enforcing LRU capacity and superseding
   * any older in-flight GET for the same `docId`).
   */
  set(docId: string, value: T): void {
    this.nextDocReqSeq(docId);
    this.inFlight.delete(docId);
    this.writeEntryInternal(docId, value);
  }

  /**
   * Return cached value if fresh, deduplicate concurrent in-flight GETs for the same `docId`,
   * or invoke `fetcher()` and commit the result only if still the latest valid request.
   */
  getOrFetch(
    docId: string,
    fetcher: () => Promise<T>,
    options: GetOrFetchOptions = {}
  ): Promise<T> {
    const forceRefresh = Boolean(options.forceRefresh);
    const bypassCache = Boolean(options.bypassCache);

    if (!forceRefresh && !bypassCache) {
      const cached = this.get(docId);
      if (cached !== null) {
        return Promise.resolve(cached);
      }
      const existing = this.inFlight.get(docId);
      if (
        existing &&
        existing.globalGen === this.globalGeneration &&
        existing.docGen === this.getDocGen(docId) &&
        existing.reqSeq === this.getDocReqSeq(docId)
      ) {
        return existing.promise;
      }
    }

    const startGlobalGen = this.globalGeneration;
    const startDocGen = this.getDocGen(docId);
    const reqSeq = this.nextDocReqSeq(docId);

    // Supersede any older in-flight promise so new callers never receive a stale promise
    this.inFlight.delete(docId);

    const reqPromise = fetcher().then(
      (result) => {
        const currentInFlight = this.inFlight.get(docId);
        if (currentInFlight?.promise === reqPromise) {
          this.inFlight.delete(docId);
        }
        // Only commit cache write/delete if no invalidation, logout clear, or newer request occurred
        if (
          startGlobalGen === this.globalGeneration &&
          startDocGen === this.getDocGen(docId) &&
          reqSeq === this.getDocReqSeq(docId)
        ) {
          this.writeEntryInternal(docId, result);
        }
        return result;
      },
      (err) => {
        const currentInFlight = this.inFlight.get(docId);
        if (currentInFlight?.promise === reqPromise) {
          this.inFlight.delete(docId);
        }
        throw err;
      }
    );

    if (!bypassCache) {
      this.inFlight.set(docId, {
        promise: reqPromise,
        globalGen: startGlobalGen,
        docGen: startDocGen,
        reqSeq,
      });
    }

    return reqPromise;
  }

  /**
   * Invalidate a single document's cache entry and detach any stale in-flight GET.
   */
  invalidate(docId: string): void {
    this.bumpDocGen(docId);
    this.nextDocReqSeq(docId);
    this.entries.delete(docId);
    this.inFlight.delete(docId);
  }

  /**
   * Clear the entire cache (called on logout or authenticated session change).
   */
  clear(): void {
    this.globalGeneration += 1;
    this.entries.clear();
    this.inFlight.clear();
    this.docGenerations.clear();
    this.docRequestSeqs.clear();
  }

  get size(): number {
    return this.entries.size;
  }

  get inFlightCount(): number {
    return this.inFlight.size;
  }
}
