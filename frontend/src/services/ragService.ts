import { RAG_SERVICE_URL } from "@/lib/services";

/**
 * RAG service — gọi trực tiếp rag-service:8003 (không qua Vite proxy).
 *
 * Chỉ dùng cho GUEST MODE (browser → rag-service trực tiếp, không cần JWT).
 * Auth mode: chat-service gọi RAG nội bộ, frontend không cần gọi riêng.
 *
 * Note: gọi trực tiếp port 8003 từ browser có thể bị CORS nếu backend
 * không cho phép. rag-service đã whitelist localhost:5500/5173 nên OK.
 */

export interface RagSource {
  citation?: string;
  score?: number;
  context_block?: string;
  law_document_type?: string;
  law_document_number?: string;
  law_title?: string;
  law_date_enacted?: string;
  law_date_effective?: string;
  law_issuing_authority?: string;
  chapter_number?: string;
  chapter_title?: string;
  article_number?: string;
  article_title?: string;
  clause_number?: string;
  related_amendments?: Array<Record<string, string>>;
  [key: string]: unknown;
}

/** B8 — gợi ý câu hỏi tiếp theo. */
export interface RagFollowup {
  question: string;
  rationale?: string;
  related_article?: string;
  confidence?: number;
  kind?: "clarification" | "conditional" | "temporal" | "exploration" | "next_action" | string;
  interaction_mode?: "send" | "prefill";
  prefill_template?: string;
}

/** B7 — kết quả symbolic verification. */
export interface RagVerification {
  status: "pass" | "warn" | "fail" | "disabled" | "skipped" | string;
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

export interface RagResponse {
  answer: string;
  sources: RagSource[];
  verification?: RagVerification;
  followups?: RagFollowup[];
  debug?: Record<string, unknown>;
}

export interface HistoryMessage {
  role: "user" | "assistant";
  content: string;
}

/**
 * Gửi câu hỏi → rag-service → trả answer + sources + verification + followups.
 *
 * @param question    Câu hỏi hiện tại
 * @param history     Lịch sử hội thoại gần đây (tối đa 6 msg = 3 cặp)
 * @param top_k       Số nguồn trích dẫn tối đa (mặc định 5)
 * @param sessionId   Session id để RAG Memory Manager nhớ lịch sử (multi-turn)
 */
export async function ragAsk(
  question: string,
  history: HistoryMessage[] = [],
  top_k: number = 5,
  sessionId?: string
): Promise<RagResponse> {
  const res = await fetch(`${RAG_SERVICE_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      top_k,
      // B7 (verification) và B8 (follow-up) phải bật, nếu không web sẽ
      // không hiển thị được trạng thái kiểm chứng + gợi ý câu hỏi tiếp theo.
      verify: true,
      generate_followups: true,
      ...(sessionId ? { session_id: sessionId } : {}),
      history,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { detail?: string }).detail || "RAG request failed");
  }
  return res.json() as Promise<RagResponse>;
}

/** Health check cho rag-service (dùng cho diagnostics) */
export async function ragPing(): Promise<boolean> {
  try {
    const pingUrl = RAG_SERVICE_URL ? `${RAG_SERVICE_URL}/` : "/rag/";
    const res = await fetch(pingUrl, { method: "GET" });
    return res.ok;
  } catch {
    return false;
  }
}
