/**
 * FE07 — Rate limit error parsing, wall-clock countdown, UUID generation,
 * and reply_to conversation threading utilities (aligned with BUGFIX05).
 */

export type StructuredErrorCode =
  | "LLM_RATE_LIMITED"
  | "RAG_UNAVAILABLE"
  | "MESSAGE_IN_PROGRESS"
  | "MESSAGE_ID_CONFLICT";

export interface ParsedChatError {
  httpStatus: number;
  code: StructuredErrorCode;
  message: string;
  retryAfterSeconds: number | null;
  retryAt: string | null;
  retryable: boolean;
  messageId: string | null;
}

export interface MessageErrorEntry {
  sessionId: string;
  messageId: string;
  code: StructuredErrorCode;
  message: string;
  retryAfterSeconds: number | null;
  retryAt: string | null;
  retryable: boolean;
  isGuest?: boolean;
  /** Wall-clock timestamp (ms) when this error entry was recorded, for pure countdown rendering. */
  recordedAtMs?: number;
}

export interface ThreadMessageLike {
  id: string;
  replyTo?: string | null;
  role: "user" | "assistant";
  content: string;
}

/** Build a stable compound state key scoped by (sessionId, messageId). */
export function recoveryKey(sessionId: string, messageId: string): string {
  return `${sessionId}::${messageId}`;
}

/** Generate an RFC 4122 v4 UUID for stable per-turn message identity. */
export function generateMessageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }
  // Last-resort fallback for non-browser environments without Web Crypto
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/** Validate whether a string is a parseable timestamp and return epoch ms or null. */
export function parseValidRetryAtMs(retryAt: string | null | undefined): number | null {
  if (typeof retryAt !== "string") return null;
  const trimmed = retryAt.trim();
  if (!trimmed) return null;
  const parsed = Date.parse(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Compute remaining cooldown seconds strictly from wall-clock `retry_at`
 * using the BUGFIX05 / FE07 formula:
 *   Math.max(0, Math.ceil((Date.parse(retry_at) - Date.now()) / 1000))
 */
export function computeRemainingSeconds(
  retryAt: string | null | undefined,
  nowMs: number = Date.now()
): { hasValidRetryAt: boolean; remainingSeconds: number } {
  const targetMs = parseValidRetryAtMs(retryAt);
  if (targetMs === null) {
    return { hasValidRetryAt: false, remainingSeconds: 0 };
  }
  const remainingSeconds = Math.max(0, Math.ceil((targetMs - nowMs) / 1000));
  return { hasValidRetryAt: true, remainingSeconds };
}

/** Format remaining seconds into clear Vietnamese hours / minutes / seconds. */
export function formatCountdownVi(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  if (safe < 60) {
    return `${safe} giây`;
  }
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const seconds = safe % 60;
  if (hours > 0) {
    const parts = [`${hours} giờ`];
    if (minutes > 0 || seconds > 0) parts.push(`${minutes} phút`);
    if (seconds > 0) parts.push(`${seconds} giây`);
    return parts.join(" ");
  }
  return seconds > 0 ? `${minutes} phút ${seconds} giây` : `${minutes} phút`;
}

const KNOWN_CODES: ReadonlySet<string> = new Set<StructuredErrorCode>([
  "LLM_RATE_LIMITED",
  "RAG_UNAVAILABLE",
  "MESSAGE_IN_PROGRESS",
  "MESSAGE_ID_CONFLICT",
]);

function extractDetailAndStatus(err: unknown): {
  status: number | null;
  detail: Record<string, unknown> | null;
} {
  if (!err || typeof err !== "object") {
    return { status: null, detail: null };
  }
  const e = err as {
    status?: unknown;
    detail?: unknown;
    response?: { status?: unknown; data?: { detail?: unknown } };
  };

  // Axios error shape (`chatApi`)
  if (e.response && typeof e.response === "object") {
    const status = typeof e.response.status === "number" ? e.response.status : null;
    const rawDetail = e.response.data?.detail;
    const detail =
      rawDetail && typeof rawDetail === "object" && !Array.isArray(rawDetail)
        ? (rawDetail as Record<string, unknown>)
        : null;
    return { status, detail };
  }

  // RagApiError shape (`ragService`)
  if (typeof e.status === "number") {
    const rawDetail = e.detail;
    const detail =
      rawDetail && typeof rawDetail === "object" && !Array.isArray(rawDetail)
        ? (rawDetail as Record<string, unknown>)
        : null;
    return { status: e.status, detail };
  }

  return { status: null, detail: null };
}

/**
 * Parse structured BUGFIX05 errors strictly by actual HTTP status + `detail.code`.
 * Returns `null` for generic HTTP/network errors (including arbitrary 503s without
 * a known BUGFIX05 `detail.code`) so existing generic error handling is preserved.
 */
export function parseStructuredChatError(err: unknown): ParsedChatError | null {
  const { status, detail } = extractDetailAndStatus(err);
  if (status === null || !detail) return null;

  const rawCode = typeof detail.code === "string" ? detail.code : "";
  if (!KNOWN_CODES.has(rawCode)) return null;

  const code = rawCode as StructuredErrorCode;
  // Enforce exact status-to-code contract semantics
  if (
    (code === "LLM_RATE_LIMITED" || code === "RAG_UNAVAILABLE") &&
    status !== 503
  ) {
    return null;
  }
  if (
    (code === "MESSAGE_IN_PROGRESS" || code === "MESSAGE_ID_CONFLICT") &&
    status !== 409
  ) {
    return null;
  }

  const message =
    typeof detail.message === "string" && detail.message.trim()
      ? detail.message.trim()
      : code === "LLM_RATE_LIMITED"
        ? "Trợ lý đang chạm giới hạn xử lý. Vui lòng thử lại sau."
        : code === "RAG_UNAVAILABLE"
          ? "Trợ lý tạm thời chưa khả dụng."
          : code === "MESSAGE_IN_PROGRESS"
            ? "Câu hỏi này đang được xử lý."
            : "Mã tin nhắn bị xung đột với nội dung khác.";

  const retryAfterSeconds =
    typeof detail.retry_after_seconds === "number" &&
    Number.isFinite(detail.retry_after_seconds)
      ? detail.retry_after_seconds
      : null;

  const retryAt =
    typeof detail.retry_at === "string" && detail.retry_at.trim()
      ? detail.retry_at.trim()
      : null;

  const messageId =
    typeof detail.message_id === "string" && detail.message_id.trim()
      ? detail.message_id.trim()
      : null;

  let retryable: boolean;
  if (code === "MESSAGE_ID_CONFLICT" || code === "MESSAGE_IN_PROGRESS") {
    retryable = false;
  } else if (typeof detail.retryable === "boolean") {
    retryable = detail.retryable;
  } else {
    retryable = true;
  }

  return {
    httpStatus: status,
    code,
    message,
    retryAfterSeconds,
    retryAt,
    retryable,
    messageId,
  };
}

/**
 * Deduplicate messages by ID (keeping latest) and pair assistant responses
 * directly beneath their matching user message via `replyTo`.
 *
 * - Historical retries (where an older user question gets answered after newer
 *   turns exist) stay paired cleanly under the original user question.
 * - Legacy history messages (without `replyTo`) preserve their exact original
 *   chronological order without any false assumptions.
 */
export function buildDisplayThread<T extends ThreadMessageLike>(messages: T[]): T[] {
  if (!Array.isArray(messages) || messages.length === 0) return [];

  // 1) Deduplicate by non-empty ID while preserving order of first occurrence
  //    (updating content/metadata from later copy if server returned updated copy).
  const deduped: T[] = [];
  const indexById = new Map<string, number>();
  for (const msg of messages) {
    if (!msg) continue;
    if (msg.id) {
      const existingIdx = indexById.get(msg.id);
      if (existingIdx !== undefined) {
        deduped[existingIdx] = msg;
        continue;
      }
      indexById.set(msg.id, deduped.length);
    }
    deduped.push(msg);
  }

  // 2) Collect user message IDs and group assistant messages that explicitly reference them via replyTo.
  const userIds = new Set<string>();
  for (const m of deduped) {
    if (m.role === "user" && m.id) {
      userIds.add(m.id);
    }
  }

  const repliesByUserId = new Map<string, T[]>();
  const pairedAssistantIndices = new Set<number>();

  deduped.forEach((m, idx) => {
    if (m.role === "assistant" && m.replyTo && userIds.has(m.replyTo)) {
      const list = repliesByUserId.get(m.replyTo) ?? [];
      list.push(m);
      repliesByUserId.set(m.replyTo, list);
      pairedAssistantIndices.add(idx);
    }
  });

  // 3) Emit thread: each user message followed immediately by its paired replyTo
  //    assistant(s); unpaired/legacy assistant messages stay in their original slot.
  const ordered: T[] = [];
  deduped.forEach((m, idx) => {
    if (pairedAssistantIndices.has(idx)) {
      return;
    }
    ordered.push(m);
    if (m.role === "user" && m.id) {
      const replies = repliesByUserId.get(m.id);
      if (replies && replies.length > 0) {
        for (const reply of replies) {
          ordered.push(reply);
        }
      }
    }
  });

  return ordered;
}

/** Check if a given user message already has a paired assistant reply via replyTo. */
export function hasPairedAssistantReply<T extends ThreadMessageLike>(
  messages: T[],
  userMessageId: string
): boolean {
  if (!userMessageId) return false;
  return messages.some(
    (m) => m.role === "assistant" && m.replyTo === userMessageId
  );
}

/**
 * Non-destructive merge of an incoming server session snapshot with current local
 * session messages.
 *
 * Guarantees:
 * - Authoritative server copies update existing message IDs in place (no duplicates).
 * - Any assistant reply already received locally (matched by `id` or `replyTo`)
 *   is NEVER erased if an older/stale snapshot arrives late.
 * - Any local optimistic / pending / errored user message (listed in
 *   `protectedUserIds`) that is not yet reflected in the server snapshot is
 *   preserved without duplication.
 */
export function mergeServerSessionMessages<T extends ThreadMessageLike>(
  localMessages: T[],
  serverMessages: T[],
  protectedUserIds: ReadonlySet<string> = new Set()
): T[] {
  const merged: T[] = [];
  const indexById = new Map<string, number>();
  const assistantReplyToSet = new Set<string>();

  const pushOrReplace = (msg: T) => {
    if (!msg) return;
    if (msg.id) {
      const existingIdx = indexById.get(msg.id);
      if (existingIdx !== undefined) {
        merged[existingIdx] = msg;
        if (msg.role === "assistant" && msg.replyTo) {
          assistantReplyToSet.add(msg.replyTo);
        }
        return;
      }
      indexById.set(msg.id, merged.length);
    }
    if (msg.role === "assistant" && msg.replyTo) {
      assistantReplyToSet.add(msg.replyTo);
    }
    merged.push(msg);
  };

  // 1) Take all authoritative messages from the server snapshot (deduplicated).
  for (const srv of serverMessages) {
    pushOrReplace(srv);
  }

  // 2) Preserve newer local messages missing from a stale/partial server snapshot:
  //    - Any assistant reply already received locally (never lose an answered turn).
  //    - Any user message that is currently pending/optimistic/errored OR already
  //      has a local paired assistant reply.
  const localAnsweredUserIds = new Set<string>();
  for (const lm of localMessages) {
    if (lm && lm.role === "assistant" && lm.replyTo) {
      localAnsweredUserIds.add(lm.replyTo);
    }
  }

  for (const lm of localMessages) {
    if (!lm) continue;
    if (lm.id && indexById.has(lm.id)) continue;

    if (lm.role === "assistant") {
      // Avoid duplicating an assistant reply for a user turn that the server
      // snapshot already answered under a different assistant message_id.
      if (lm.replyTo && assistantReplyToSet.has(lm.replyTo)) {
        continue;
      }
      pushOrReplace(lm);
      continue;
    }

    if (
      lm.role === "user" &&
      lm.id &&
      (protectedUserIds.has(lm.id) || localAnsweredUserIds.has(lm.id))
    ) {
      pushOrReplace(lm);
    }
  }

  return merged;
}
