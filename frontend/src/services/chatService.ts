import { chatApi } from "@/lib/services";

/**
 * Chat service - gọi API tới chat-service (port 8002).
 *
 * Tất cả endpoints yêu cầu JWT (Authorization: Bearer token).
 * axios chatApi tự gắn token. Nếu 401 → caller handle (clear token, về guest).
 *
 * QUAN TRỌNG: Backend trả về field `message_id`, `session_id`, `created_at`
 * (snake_case). Frontend dùng `id`, `createdAt` (camelCase).
 */

export interface ChatSessionResponse {
  id: string;
  title: string;
  messages: ChatMessageResponse[];
  createdAt: string;
  updatedAt: string;
}

export interface ChatMessageResponse {
  id: string;
  replyTo?: string | null;
  role: "user" | "assistant";
  content: string;
  sources?: SourceResponse[];
  /** B8 — gợi ý câu hỏi tiếp theo. */
  followups?: FollowupResponse[];
  /** B7 — kết quả verification. */
  verification?: VerificationResponse;
  createdAt: string;
}

export interface FollowupResponse {
  question: string;
  rationale?: string;
  related_article?: string;
  confidence?: number;
}

export interface VerificationResponse {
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

export interface SourceResponse {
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

const CHAT_API = {
  list: "/chats/",
  create: "/chats/",
  get: (id: string) => `/chats/${id}`,
  updateTitle: (id: string) => `/chats/${id}`,
  delete: (id: string) => `/chats/${id}`,
  addMessage: (sessionId: string) => `/chats/${sessionId}/messages`,
};

// ============================================================
// Mappers: snake_case (backend) → camelCase (frontend)
// ============================================================
function mapMessage(m: any): ChatMessageResponse {
  return {
    id: m.message_id ?? m.id ?? "",
    replyTo: m.reply_to ?? m.replyTo ?? null,
    role: m.role,
    content: m.content,
    sources: m.sources,
    followups: Array.isArray(m.followups) ? m.followups : [],
    verification: m.verification ?? undefined,
    createdAt: m.created_at ?? m.createdAt ?? new Date().toISOString(),
  };
}

function mapSession(s: any): ChatSessionResponse {
  return {
    id: s.session_id ?? s.id ?? "",
    title: s.title ?? "Đoạn chat mới",
    messages: Array.isArray(s.messages) ? s.messages.map(mapMessage) : [],
    createdAt: s.created_at ?? s.createdAt ?? new Date().toISOString(),
    updatedAt: s.updated_at ?? s.updatedAt ?? new Date().toISOString(),
  };
}

export const chatService = {
  /** Lấy toàn bộ lịch sử chat của user */
  async getHistory(): Promise<ChatSessionResponse[]> {
    const { data } = await chatApi.get<any[]>(CHAT_API.list);
    return data.map(mapSession);
  },

  /** Tạo session chat mới */
  async createSession(title?: string): Promise<ChatSessionResponse> {
    const { data } = await chatApi.post<any>(CHAT_API.create, { title });
    return mapSession(data);
  },

  /** Lấy 1 session */
  async getSession(sessionId: string): Promise<ChatSessionResponse> {
    const { data } = await chatApi.get<any>(CHAT_API.get(sessionId));
    return mapSession(data);
  },

  /** Đổi title session */
  async updateTitle(
    sessionId: string,
    title: string
  ): Promise<ChatSessionResponse> {
    const { data } = await chatApi.patch<any>(CHAT_API.updateTitle(sessionId), {
      title,
    });
    return mapSession(data);
  },

  /** Xoá session */
  async deleteSession(sessionId: string): Promise<void> {
    await chatApi.delete(CHAT_API.delete(sessionId));
  },

  /** Gửi tin nhắn + nhận reply (RAG tự động sinh assistant message) */
  async sendMessage(
    sessionId: string,
    content: string,
    messageId?: string
  ): Promise<ChatSessionResponse> {
    const payload: Record<string, unknown> = {
      role: "user",
      content,
      sources: [],
    };
    if (messageId) {
      payload.message_id = messageId;
    }
    const { data } = await chatApi.post<any>(
      CHAT_API.addMessage(sessionId),
      payload
    );
    return mapSession(data);
  },
};
