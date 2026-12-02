import { create } from "zustand";
import {
  generateMessageId,
  hasPairedAssistantReply,
  mergeServerSessionMessages,
  recoveryKey,
  type MessageErrorEntry,
} from "@/lib/chatRecovery";

export interface Message {
  id: string;
  replyTo?: string | null;
  role: "user" | "assistant";
  content: string;
  sources?: SourceRef[];
  /** B8 — gợi ý câu hỏi tiếp theo sinh từ RAG. */
  followups?: FollowupRef[];
  /** B7 — kết quả symbolic verification của RAG. */
  verification?: VerificationRef;
  createdAt?: string;
}

export interface SourceRef {
  title?: string;
  url?: string;
  snippet?: string;
  citation?: string;
  context_block?: string;
  score?: number;
  citation_index?: number | null;
  cited_in_answer?: boolean | null;
  evidence_role?: string | null;
  point_number?: string | null;
  score_details?: Record<string, unknown> | null;
  source_provenance?: Record<string, unknown> | null;
  source_verification?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface FollowupRef {
  question: string;
  rationale?: string;
  related_article?: string;
  confidence?: number;
  kind?: string;
  interaction_mode?: "send" | "prefill";
  prefill_template?: string;
}

export interface VerificationRef {
  status: string;
  confidence: number;
  has_citation?: boolean;
  citation_count?: number;
  cites_valid_doc?: boolean;
  context_grounded?: boolean;
  issues?: string[];
  llm_judge_used?: boolean;
  llm_judge_reason?: string | null;
  grounding_basis?: string;
  grounded_reasons?: string[];
  [key: string]: unknown;
}

export interface ChatSession {
  id: string;
  title: string;
  messages: Message[];
  createdAt: string;
  updatedAt: string;
}

const MAX_GUEST_MESSAGES = 3;

/**
 * Guest session id cho RAG Memory Manager.
 *
 * PHẢI là id riêng cho từng browser, KHÔNG dùng chuỗi cố định ("guest")
 * — nếu không, mọi khách trên server sẽ dùng chung 1 session trong
 * Memory Manager → rò dữ liệu hội thoại giữa các người dùng khác nhau.
 *
 * Lưu trong sessionStorage (không persist qua tab mới) → đóng tab là hết,
 * đúng như UX guest (không lưu lịch sử).
 */
const GUEST_SESSION_KEY = "guestRagSessionId";

function getGuestRagSessionId(): string {
  try {
    const existing = sessionStorage.getItem(GUEST_SESSION_KEY);
    if (existing) return existing;
    const generated =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `guest-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    sessionStorage.setItem(GUEST_SESSION_KEY, generated);
    return generated;
  } catch {
    // Trình duyệt chặn storage (private mode / SSR) → fallback in-memory.
    return `guest-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }
}

interface ChatState {
  sessions: ChatSession[];
  activeSessionId: string | null;
  guestMessageCount: number;
  sending: boolean;
  /** Per-session active send count (isolates typing indicator & composer per conversation). */
  sendingBySession: Record<string, number>;
  /** Per-session active mutation count (send, retry, or status-check) for same-session serialization. */
  busyBySession: Record<string, number>;
  /** Per-session monotonic sync sequence to prevent stale snapshot metadata regressions. */
  sessionSyncSeq: Record<string, number>;
  /** Per-(sessionId, messageId) optimistic/in-flight user turns protected against snapshot overwrite. */
  pendingUserMessages: Record<string, boolean>;
  /** Per-(sessionId, messageId) structured error/recovery cards (in-memory only). */
  messageErrors: Record<string, MessageErrorEntry>;
  /** Per-(sessionId, messageId) in-flight retry flags. */
  retryingMessages: Record<string, boolean>;
  /** Per-(sessionId, messageId) in-flight status-check flags (409 MESSAGE_IN_PROGRESS). */
  checkingMessages: Record<string, boolean>;

  // Guest chat (chỉ tồn tại trong tab hiện tại, không persist, không lưu DB)
  addGuestUserMessage: (content: string, customId?: string) => Message;
  addGuestAssistantMessage: (
    content: string,
    sources?: SourceRef[],
    extra?: {
      followups?: FollowupRef[];
      verification?: VerificationRef;
      replyTo?: string | null;
    }
  ) => void;
  resetGuestChat: () => void;

  // Authenticated chat (persist + DB)
  setSessions: (sessions: ChatSession[]) => void;
  addSession: (session: ChatSession) => void;
  setActiveSession: (id: string | null) => void;
  addMessage: (sessionId: string, message: Message) => void;
  reconcileUserMessageId: (sessionId: string, oldId: string, serverId: string) => boolean;
  allocateSessionSyncSeq: (sessionId: string) => number;
  syncSessionFromServer: (
    sessionId: string,
    updated: {
      title?: string;
      messages: Message[];
      updatedAt: string;
    },
    options?: { requestSeq?: number }
  ) => void;
  updateSessionTitle: (sessionId: string, title: string) => void;
  deleteSession: (sessionId: string) => void;
  setSending: (val: boolean) => void;
  beginSessionSend: (sessionId: string) => void;
  endSessionSend: (sessionId: string) => void;
  beginSessionBusy: (sessionId: string) => void;
  endSessionBusy: (sessionId: string) => void;
  setPendingUserMessage: (sessionId: string, messageId: string, pending: boolean) => void;
  setMessageError: (entry: MessageErrorEntry) => void;
  clearMessageError: (sessionId: string, messageId: string) => void;
  setMessageRetrying: (sessionId: string, messageId: string, retrying: boolean) => void;
  setMessageChecking: (sessionId: string, messageId: string, checking: boolean) => void;
  /**
   * Clear ONLY private authenticated sessions & in-memory state on session
   * expiration, manual logout, or account switch. Preserves any unrelated
   * Guest conversation & Guest message count untouched (FE11-E & FE11-F).
   */
  clearPrivateSessions: () => void;
  clearAllSessions: () => void;

  // Guest helpers
  canSendGuestMessage: () => boolean;
  getGuestRemaining: () => number;
}

/**
 * Chat store — CHÚ Ý: KHÔNG dùng `persist` middleware nữa.
 *
 * Lý do:
 * - Guest session KHÔNG được persist (ChatGPT-style: reload = mất sạch).
 *   Nếu persist → sau reload vẫn thấy "Trò chuyện với AI" + messages cũ → trái UX.
 * - Auth sessions được quản lý qua backend (`GET /chats/`), nên không cần
 *   cache trong localStorage để tránh state drift.
 *
 * Mỗi lần load app, auth sessions sẽ được fetch lại từ backend (đã handle
 * trong ChatPage.useEffect). Guest session mặc định trống.
 */
function omitSessionKeys<T>(record: Record<string, T>, sessionId: string): Record<string, T> {
  const prefix = `${sessionId}::`;
  const next: Record<string, T> = {};
  for (const [k, v] of Object.entries(record)) {
    if (!k.startsWith(prefix)) next[k] = v;
  }
  return next;
}

export const useChatStore = create<ChatState>()((set, get) => ({
  sessions: [],
  activeSessionId: null,
  guestMessageCount: 0,
  sending: false,
  sendingBySession: {},
  busyBySession: {},
  sessionSyncSeq: {},
  pendingUserMessages: {},
  messageErrors: {},
  retryingMessages: {},
  checkingMessages: {},

  // ── Guest ──────────────────────────────────────────────────────────────

  addGuestUserMessage(content: string, customId?: string): Message {
    const { guestMessageCount } = get();
    if (guestMessageCount >= MAX_GUEST_MESSAGES) {
      throw new Error("Guest message limit reached");
    }

    const now = new Date().toISOString();
    const userMsg: Message = {
      id: customId || generateMessageId(),
      role: "user",
      content,
      createdAt: now,
    };

    set((state) => ({
      guestMessageCount: state.guestMessageCount + 1,
      sessions:
        state.sessions.length === 0 ||
        state.sessions.every((s) => s.id !== "guest")
          ? [
              {
                id: "guest",
                title: "Trò chuyện với AI",
                messages: [userMsg],
                createdAt: now,
                updatedAt: now,
              },
            ]
          : state.sessions.map((s) =>
              s.id === "guest"
                ? { ...s, messages: [...s.messages, userMsg], updatedAt: now }
                : s
            ),
      activeSessionId: "guest",
    }));

    return userMsg;
  },

  addGuestAssistantMessage(
    content: string,
    sources?: SourceRef[],
    extra?: {
      followups?: FollowupRef[];
      verification?: VerificationRef;
      replyTo?: string | null;
    }
  ) {
    const now = new Date().toISOString();
    const assistantMsg: Message = {
      id: generateMessageId(),
      replyTo: extra?.replyTo ?? null,
      role: "assistant",
      content,
      sources,
      followups: extra?.followups ?? [],
      verification: extra?.verification,
      createdAt: now,
    };

    set((state) => {
      const nextErrors = { ...state.messageErrors };
      if (extra?.replyTo) {
        delete nextErrors[recoveryKey("guest", extra.replyTo)];
      }
      return {
        sessions: state.sessions.map((s) =>
          s.id === "guest"
            ? { ...s, messages: [...s.messages, assistantMsg], updatedAt: now }
            : s
        ),
        messageErrors: nextErrors,
      };
    });
  },

  resetGuestChat() {
    set((state) => {
      const nextSending = { ...state.sendingBySession };
      delete nextSending["guest"];
      const nextBusy = { ...state.busyBySession };
      delete nextBusy["guest"];
      const nextSeq = { ...state.sessionSyncSeq };
      delete nextSeq["guest"];
      return {
        sessions: state.sessions.filter((s) => s.id !== "guest"),
        guestMessageCount: 0,
        activeSessionId:
          state.activeSessionId === "guest" ? null : state.activeSessionId,
        sendingBySession: nextSending,
        busyBySession: nextBusy,
        sessionSyncSeq: nextSeq,
        sending: Object.values(nextSending).some((n) => n > 0),
        pendingUserMessages: omitSessionKeys(state.pendingUserMessages, "guest"),
        messageErrors: omitSessionKeys(state.messageErrors, "guest"),
        retryingMessages: omitSessionKeys(state.retryingMessages, "guest"),
        checkingMessages: omitSessionKeys(state.checkingMessages, "guest"),
      };
    });
  },

  // ── Authenticated ─────────────────────────────────────────────────────

  setSessions(sessions) {
    set((state) => {
      const guestSession = state.sessions.find((s) => s.id === "guest");
      const privateOnly = sessions.filter((s) => s.id !== "guest");
      const nextSessions = guestSession
        ? [...privateOnly, guestSession]
        : privateOnly;
      const currentActive = state.activeSessionId;
      let nextActive = currentActive;
      if (privateOnly.length > 0) {
        if (
          !currentActive ||
          currentActive === "guest" ||
          !privateOnly.some((s) => s.id === currentActive)
        ) {
          nextActive = privateOnly[0].id;
        }
      } else if (currentActive && currentActive !== "guest") {
        nextActive = null;
      }
      return {
        sessions: nextSessions,
        activeSessionId: nextActive,
      };
    });
  },

  addSession(session) {
    set((state) => ({
      sessions: [session, ...state.sessions],
      activeSessionId: session.id,
    }));
  },

  setActiveSession(id) {
    set({ activeSessionId: id });
  },

  addMessage(sessionId, message) {
    set((state) => ({
      sessions: state.sessions.map((s) => {
        if (s.id !== sessionId) return s;
        if (message.id && s.messages.some((m) => m.id === message.id)) {
          return s;
        }
        return {
          ...s,
          messages: [...s.messages, message],
          updatedAt: new Date().toISOString(),
        };
      }),
    }));
  },

  reconcileUserMessageId(sessionId, oldId, serverId) {
    if (!serverId || oldId === serverId) return false;
    let reconciled = false;
    set((state) => {
      const targetSession = state.sessions.find((s) => s.id === sessionId);
      if (!targetSession) return state;

      const oldMsg = targetSession.messages.find((m) => m.id === oldId);
      const existingServerMsg = targetSession.messages.find((m) => m.id === serverId);

      // Guard against ID conflict: if serverId already belongs to a DIFFERENT
      // message (different role or content), do NOT delete or overwrite it!
      if (
        existingServerMsg &&
        (!oldMsg ||
          existingServerMsg.role !== "user" ||
          existingServerMsg.content !== oldMsg.content)
      ) {
        return state;
      }

      reconciled = true;
      const oldKey = recoveryKey(sessionId, oldId);
      const newKey = recoveryKey(sessionId, serverId);

      const nextErrors = { ...state.messageErrors };
      if (oldKey in nextErrors) {
        nextErrors[newKey] = { ...nextErrors[oldKey], messageId: serverId };
        delete nextErrors[oldKey];
      }
      const nextRetrying = { ...state.retryingMessages };
      if (oldKey in nextRetrying) {
        nextRetrying[newKey] = nextRetrying[oldKey];
        delete nextRetrying[oldKey];
      }
      const nextChecking = { ...state.checkingMessages };
      if (oldKey in nextChecking) {
        nextChecking[newKey] = nextChecking[oldKey];
        delete nextChecking[oldKey];
      }
      const nextPending = { ...state.pendingUserMessages };
      if (oldKey in nextPending) {
        nextPending[newKey] = nextPending[oldKey];
        delete nextPending[oldKey];
      }

      return {
        sessions: state.sessions.map((s) => {
          if (s.id !== sessionId) return s;
          return {
            ...s,
            messages: existingServerMsg
              ? s.messages.filter((m) => m.id !== oldId)
              : s.messages.map((m) =>
                  m.id === oldId ? { ...m, id: serverId } : m
                ),
          };
        }),
        messageErrors: nextErrors,
        retryingMessages: nextRetrying,
        checkingMessages: nextChecking,
        pendingUserMessages: nextPending,
      };
    });
    return reconciled;
  },

  allocateSessionSyncSeq(sessionId) {
    const next = (get().sessionSyncSeq[sessionId] ?? 0) + 1;
    set((state) => ({
      sessionSyncSeq: {
        ...state.sessionSyncSeq,
        [sessionId]: next,
      },
    }));
    return next;
  },

  syncSessionFromServer(sessionId, updated, options) {
    set((state) => {
      const targetSession = state.sessions.find((s) => s.id === sessionId);
      if (!targetSession) return state;

      const currentSeq = state.sessionSyncSeq[sessionId] ?? 0;
      const requestSeq = options?.requestSeq;
      const isStaleMetadata =
        typeof requestSeq === "number" && requestSeq < currentSeq;

      // Collect all optimistic / pending / errored / retrying / checking user message IDs
      // in THIS session so a server snapshot taken before they persisted never drops them.
      const prefix = `${sessionId}::`;
      const protectedUserIds = new Set<string>();
      for (const key of Object.keys(state.pendingUserMessages)) {
        if (key.startsWith(prefix)) protectedUserIds.add(key.slice(prefix.length));
      }
      for (const [key, entry] of Object.entries(state.messageErrors)) {
        if (key.startsWith(prefix)) protectedUserIds.add(entry.messageId);
      }
      for (const key of Object.keys(state.retryingMessages)) {
        if (key.startsWith(prefix)) protectedUserIds.add(key.slice(prefix.length));
      }
      for (const key of Object.keys(state.checkingMessages)) {
        if (key.startsWith(prefix)) protectedUserIds.add(key.slice(prefix.length));
      }

      const mergedMessages = mergeServerSessionMessages(
        targetSession.messages,
        updated.messages,
        protectedUserIds
      );

      // Only clear recovery error for messages in THIS session that now have a
      // verified paired assistant reply (`reply_to === messageId`) in mergedMessages.
      const nextErrors = { ...state.messageErrors };
      for (const [k, entry] of Object.entries(nextErrors)) {
        if (
          k.startsWith(prefix) &&
          hasPairedAssistantReply(mergedMessages, entry.messageId)
        ) {
          delete nextErrors[k];
        }
      }

      // Advance updatedAt/title only when snapshot is not stale
      const incomingUpdatedAt = updated.updatedAt || targetSession.updatedAt;
      const incomingTs = Date.parse(incomingUpdatedAt);
      const currentTs = Date.parse(targetSession.updatedAt);
      const keepExistingMeta =
        isStaleMetadata ||
        (Number.isFinite(incomingTs) &&
          Number.isFinite(currentTs) &&
          incomingTs < currentTs);

      const nextSeq =
        typeof requestSeq === "number"
          ? Math.max(currentSeq, requestSeq)
          : currentSeq;

      return {
        sessions: state.sessions.map((s) =>
          s.id === sessionId
            ? {
                ...s,
                title: keepExistingMeta ? s.title : updated.title || s.title,
                messages: mergedMessages,
                updatedAt: keepExistingMeta ? s.updatedAt : incomingUpdatedAt,
              }
            : s
        ),
        messageErrors: nextErrors,
        sessionSyncSeq:
          nextSeq !== currentSeq
            ? { ...state.sessionSyncSeq, [sessionId]: nextSeq }
            : state.sessionSyncSeq,
      };
    });
  },

  updateSessionTitle(sessionId, title) {
    set((state) => ({
      sessions: state.sessions.map((s) =>
        s.id === sessionId ? { ...s, title } : s
      ),
    }));
  },

  deleteSession(sessionId) {
    set((state) => {
      const remaining = state.sessions.filter((s) => s.id !== sessionId);
      const nextSending = { ...state.sendingBySession };
      delete nextSending[sessionId];
      const nextBusy = { ...state.busyBySession };
      delete nextBusy[sessionId];
      const nextSeq = { ...state.sessionSyncSeq };
      delete nextSeq[sessionId];
      return {
        sessions: remaining,
        activeSessionId:
          state.activeSessionId === sessionId
            ? remaining[0]?.id ?? null
            : state.activeSessionId,
        sendingBySession: nextSending,
        busyBySession: nextBusy,
        sessionSyncSeq: nextSeq,
        sending: Object.values(nextSending).some((n) => n > 0),
        pendingUserMessages: omitSessionKeys(state.pendingUserMessages, sessionId),
        messageErrors: omitSessionKeys(state.messageErrors, sessionId),
        retryingMessages: omitSessionKeys(state.retryingMessages, sessionId),
        checkingMessages: omitSessionKeys(state.checkingMessages, sessionId),
      };
    });
  },

  clearPrivateSessions() {
    set((state) => {
      const keepGuestOnly = <T,>(record: Record<string, T>): Record<string, T> => {
        const next: Record<string, T> = {};
        for (const [k, v] of Object.entries(record)) {
          if (k === "guest" || k.startsWith("guest::")) {
            next[k] = v;
          }
        }
        return next;
      };
      const nextSending = keepGuestOnly(state.sendingBySession);
      return {
        sessions: state.sessions.filter((s) => s.id === "guest"),
        activeSessionId:
          state.activeSessionId === "guest" ? "guest" : null,
        sendingBySession: nextSending,
        busyBySession: keepGuestOnly(state.busyBySession),
        sessionSyncSeq: keepGuestOnly(state.sessionSyncSeq),
        sending: Object.values(nextSending).some((n) => n > 0),
        pendingUserMessages: keepGuestOnly(state.pendingUserMessages),
        messageErrors: keepGuestOnly(state.messageErrors),
        retryingMessages: keepGuestOnly(state.retryingMessages),
        checkingMessages: keepGuestOnly(state.checkingMessages),
      };
    });
  },

  clearAllSessions() {
    set({
      sessions: [],
      activeSessionId: null,
      guestMessageCount: 0,
      sending: false,
      sendingBySession: {},
      busyBySession: {},
      sessionSyncSeq: {},
      pendingUserMessages: {},
      messageErrors: {},
      retryingMessages: {},
      checkingMessages: {},
    });
  },

  setSending(val) {
    set({ sending: val });
  },

  beginSessionSend(sessionId) {
    set((state) => {
      const next = {
        ...state.sendingBySession,
        [sessionId]: (state.sendingBySession[sessionId] ?? 0) + 1,
      };
      return { sendingBySession: next, sending: true };
    });
  },

  endSessionSend(sessionId) {
    set((state) => {
      const cur = state.sendingBySession[sessionId] ?? 0;
      const next = { ...state.sendingBySession };
      if (cur <= 1) delete next[sessionId];
      else next[sessionId] = cur - 1;
      return {
        sendingBySession: next,
        sending: Object.values(next).some((n) => n > 0),
      };
    });
  },

  beginSessionBusy(sessionId) {
    set((state) => ({
      busyBySession: {
        ...state.busyBySession,
        [sessionId]: (state.busyBySession[sessionId] ?? 0) + 1,
      },
    }));
  },

  endSessionBusy(sessionId) {
    set((state) => {
      const cur = state.busyBySession[sessionId] ?? 0;
      const next = { ...state.busyBySession };
      if (cur <= 1) delete next[sessionId];
      else next[sessionId] = cur - 1;
      return { busyBySession: next };
    });
  },

  setPendingUserMessage(sessionId, messageId, pending) {
    const key = recoveryKey(sessionId, messageId);
    set((state) => {
      const next = { ...state.pendingUserMessages };
      if (pending) next[key] = true;
      else delete next[key];
      return { pendingUserMessages: next };
    });
  },

  setMessageError(entry) {
    const key = recoveryKey(entry.sessionId, entry.messageId);
    set((state) => ({
      messageErrors: {
        ...state.messageErrors,
        [key]: entry,
      },
    }));
  },

  clearMessageError(sessionId, messageId) {
    const key = recoveryKey(sessionId, messageId);
    set((state) => {
      if (!(key in state.messageErrors)) return state;
      const next = { ...state.messageErrors };
      delete next[key];
      return { messageErrors: next };
    });
  },

  setMessageRetrying(sessionId, messageId, retrying) {
    const key = recoveryKey(sessionId, messageId);
    set((state) => {
      const next = { ...state.retryingMessages };
      if (retrying) next[key] = true;
      else delete next[key];
      return { retryingMessages: next };
    });
  },

  setMessageChecking(sessionId, messageId, checking) {
    const key = recoveryKey(sessionId, messageId);
    set((state) => {
      const next = { ...state.checkingMessages };
      if (checking) next[key] = true;
      else delete next[key];
      return { checkingMessages: next };
    });
  },

  // ── Guest helpers ──────────────────────────────────────────────────────

  canSendGuestMessage() {
    return get().guestMessageCount < MAX_GUEST_MESSAGES;
  },

  getGuestRemaining() {
    return Math.max(0, MAX_GUEST_MESSAGES - get().guestMessageCount);
  },
}));

export { MAX_GUEST_MESSAGES, getGuestRagSessionId };
