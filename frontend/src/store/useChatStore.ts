import { create } from "zustand";

export interface Message {
  id: string;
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
  score?: number;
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

  // Guest chat (chỉ tồn tại trong tab hiện tại, không persist, không lưu DB)
  addGuestUserMessage: (content: string) => Message;
  addGuestAssistantMessage: (
    content: string,
    sources?: SourceRef[],
    extra?: { followups?: FollowupRef[]; verification?: VerificationRef }
  ) => void;
  resetGuestChat: () => void;

  // Authenticated chat (persist + DB)
  setSessions: (sessions: ChatSession[]) => void;
  addSession: (session: ChatSession) => void;
  setActiveSession: (id: string | null) => void;
  addMessage: (sessionId: string, message: Message) => void;
  updateSessionTitle: (sessionId: string, title: string) => void;
  deleteSession: (sessionId: string) => void;
  setSending: (val: boolean) => void;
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
export const useChatStore = create<ChatState>()((set, get) => ({
  sessions: [],
  activeSessionId: null,
  guestMessageCount: 0,
  sending: false,

  // ── Guest ──────────────────────────────────────────────────────────────

  addGuestUserMessage(content: string): Message {
    const { guestMessageCount } = get();
    if (guestMessageCount >= MAX_GUEST_MESSAGES) {
      throw new Error("Guest message limit reached");
    }

    const now = new Date().toISOString();
    const userMsg: Message = {
      id: `guest-${Date.now()}`,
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
    extra?: { followups?: FollowupRef[]; verification?: VerificationRef }
  ) {
    const now = new Date().toISOString();
    const assistantMsg: Message = {
      id: `guest-${Date.now()}`,
      role: "assistant",
      content,
      sources,
      followups: extra?.followups ?? [],
      verification: extra?.verification,
      createdAt: now,
    };

    set((state) => ({
      sessions: state.sessions.map((s) =>
        s.id === "guest"
          ? { ...s, messages: [...s.messages, assistantMsg], updatedAt: now }
          : s
      ),
    }));
  },

  resetGuestChat() {
    set({
      sessions: get().sessions.filter((s) => s.id !== "guest"),
      guestMessageCount: 0,
      activeSessionId: get().activeSessionId === "guest" ? null : get().activeSessionId,
    });
  },

  // ── Authenticated ─────────────────────────────────────────────────────

  setSessions(sessions) {
    set({ sessions });
    // Không auto-set activeSessionId nếu đã có session khác (guest)
    const currentActive = get().activeSessionId;
    if (
      sessions.length > 0 &&
      (!currentActive ||
        currentActive === "guest" ||
        !sessions.find((s) => s.id === currentActive))
    ) {
      set({ activeSessionId: sessions[0].id });
    }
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
      sessions: state.sessions.map((s) =>
        s.id === sessionId
          ? {
              ...s,
              messages: [...s.messages, message],
              updatedAt: new Date().toISOString(),
            }
          : s
      ),
    }));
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
      return {
        sessions: remaining,
        activeSessionId:
          state.activeSessionId === sessionId
            ? remaining[0]?.id ?? null
            : state.activeSessionId,
      };
    });
  },

  clearAllSessions() {
    set({
      sessions: [],
      activeSessionId: null,
      guestMessageCount: 0,
    });
  },

  setSending(val) {
    set({ sending: val });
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
