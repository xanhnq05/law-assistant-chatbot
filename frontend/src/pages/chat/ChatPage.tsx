import { useCallback, useEffect, useRef, useState } from "react";
import {
  Scale,
  X,
  Menu,
  Plus,
  ChevronDown,
  LogOut,
  Trash2,
  Stamp,
  Send,
  Lock,
  MessageCircleQuestion,
  ShieldCheck,
} from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import { useChatStore, MAX_GUEST_MESSAGES, getGuestRagSessionId, type Message, type FollowupRef, type VerificationRef } from "@/store/useChatStore";
import { chatService, type ChatSessionResponse } from "@/services/chatService";
import { authService } from "@/services/authService";
import { ragAsk, type RagFollowup, type RagVerification } from "@/services/ragService";
import { toast } from "sonner";
import {
  AnswerRenderer,
  CitationPreviewPanel,
  CitationProvider,
  type CitationSource,
} from "@/components/chat";

const SUGGESTIONS = [
  "Mức phạt khi vượt đèn đỏ đối với xe máy hiện nay?",
  "Nồng độ cồn cho phép khi điều khiển ô tô là bao nhiêu?",
  "Quy định về đội mũ bảo hiểm đối với người đi xe máy?",
  "Thủ tục đăng ký biển số xe máy mới cần giấy tờ gì?",
];

/** Tạo mã hồ sơ ngắn từ session_id để hiển thị UI */
function makeCodeFromId(id: string | null | undefined) {
  if (!id) return "HS-000";
  return "HS-" + String(id).split("-")[0].slice(0, 6).toUpperCase();
}

function initialsOf(name?: string | null) {
  return (name || "?")
    .split(" ")
    .filter(Boolean)
    .slice(-2)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
}

/**
 * Trang Chat - layout y hệt frontend-vanilla-backup.
 *
 * Hỗ trợ 2 chế độ:
 *  - GUEST: dùng ngay, tối đa 3 tin nhắn. Khi hết → disable input + banner cảnh báo.
 *  - AUTHENTICATED: dùng backend chat-service, có sidebar lịch sử chat, sources, v.v.
 */
export default function ChatPage() {
  const { user, isAuthenticated, signOut, clearAuth } = useAuth();

  // Chat store
  const sessions = useChatStore((s) => s.sessions);
  const activeSessionId = useChatStore((s) => s.activeSessionId);
  const sending = useChatStore((s) => s.sending);
  const guestRemaining = useChatStore((s) => s.getGuestRemaining());
  const canSendGuest = useChatStore((s) => s.canSendGuestMessage());

  const setSessions = useChatStore((s) => s.setSessions);
  const addSession = useChatStore((s) => s.addSession);
  const setActiveSession = useChatStore((s) => s.setActiveSession);
  const addMessageLocal = useChatStore((s) => s.addMessage);
  const setSending = useChatStore((s) => s.setSending);
  const addGuestUserMessage = useChatStore((s) => s.addGuestUserMessage);
  const addGuestAssistantMessage = useChatStore((s) => s.addGuestAssistantMessage);
  const deleteSessionLocal = useChatStore((s) => s.deleteSession);
  const clearAllSessions = useChatStore((s) => s.clearAllSessions);

  const activeSession = sessions.find((s) => s.id === activeSessionId);

  // Local state
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  const [input, setInput] = useState("");
  const [banner, setBanner] = useState<{ type: "error" | "info" | "warn"; text: string } | null>(null);
  const [creatingSession, setCreatingSession] = useState(false);

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const composerTextareaRef = useRef<HTMLTextAreaElement>(null);

  // Ref tới clearAuth để handleAuthExpired có identity ổn định (useCallback
  // với deps []). Nếu đưa clearAuth vào deps, mỗi lần store đổi identity →
  // useEffect fetch lịch sử chạy lại → gọi API lặp lại.
  const clearAuthRef = useRef(clearAuth);
  useEffect(() => {
    clearAuthRef.current = clearAuth;
  }, [clearAuth]);

  /**
   * Xử lý khi API trả 401/403 (phiên hết hạn hoặc token không hợp lệ).
   *
   * QUAN TRỌNG — không được `window.location.reload()` ở đây:
   * reload sẽ rehydrate lại zustand persist ("auth-storage"). Nếu persist vẫn
   * còn `user` cũ thì `isAuthenticated` lại true → ChatPage gọi API lần nữa →
   * 401 lần nữa → reload lần nữa ⇒ toast nhảy liên tục vô hạn.
   *
   * `clearAuth()` đã xoá cả state + localStorage + persist key, nên reload
   * (nếu cần) sẽ vào thẳng chế độ guest.
   *
   * Dùng `useCallback` + `useRef` để hàm có identity ổn định: nếu không,
   * useEffect bên dưới sẽ chạy lại mỗi lần render (dependency đổi) →
   * gọi API lặp lại → vòng lặp.
   */
  const handleAuthExpired = useCallback(() => {
    clearAuthRef.current();
    toast.error("Phiên đăng nhập hết hạn. Vui lòng đăng nhập lại.");
  }, []);

  // ── Khi authenticated, fetch lịch sử chat từ backend ───────────────────
  useEffect(() => {
    if (!isAuthenticated) return;
    let cancelled = false;
    (async () => {
      try {
        const data = await chatService.getHistory();
        if (cancelled) return;
        setSessions(
          data.map((s) => ({
            id: s.id,
            title: s.title,
            createdAt: s.createdAt,
            updatedAt: s.updatedAt,
            messages: s.messages.map((m) => ({
              id: m.id,
              role: m.role,
              content: m.content,
              sources: m.sources,
              followups: m.followups,
              verification: m.verification,
              createdAt: m.createdAt,
            })),
          }))
        );
      } catch (err) {
        // Service isolation: chat-service fail → vẫn cho guest chat
        console.error("Không tải được lịch sử chat:", err);
        // Nếu 401 → token chết, về guest
        const status = (err as { response?: { status?: number } })?.response?.status;
        if (status === 401 || status === 403) {
          handleAuthExpired();
          return;
        }
        // Lỗi khác (network, 500...) → cảnh báo nhẹ, vẫn dùng app được
        setBanner({
          type: "warn",
          text: "Không tải được lịch sử đoạn chat. Bạn vẫn chat được ở chế độ khách.",
        });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, setSessions, handleAuthExpired]);

  // ── Auto-scroll xuống tin nhắn mới nhất ─────────────────────────────────
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeSession?.messages.length, sending]);

  // ── Đóng user menu khi click ra ngoài ───────────────────────────────────
  useEffect(() => {
    if (!menuOpen) return;
    const onClick = () => setMenuOpen(false);
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, [menuOpen]);

  // ── ESC để đóng citation panel ─────────────────────────────────────────
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // Tránh trigger trên dialog/textarea
        const tag = (e.target as HTMLElement | null)?.tagName;
        if (tag === "TEXTAREA" || tag === "INPUT") return;
        // Dispatch event để CitationContext đóng panel
        window.dispatchEvent(new CustomEvent("close-citation"));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // ── Handlers ────────────────────────────────────────────────────────────
  const handleGoogleLogin = () => {
    window.location.href = authService.getGoogleOAuthUrl();
  };

  const handleSignOut = async () => {
    // Cleanup session rỗng (nếu có) trên backend trước khi đăng xuất
    const currentActiveId = useChatStore.getState().activeSessionId;
    if (currentActiveId) {
      await cleanupEmptySession(currentActiveId);
    }
    try {
      await signOut();
      // Xóa sạch toàn bộ sessions (kể cả guest) + reset counter
      clearAllSessions();
      setMenuOpen(false);
      toast.success("Đã đăng xuất");
    } catch {
      toast.error("Đăng xuất thất bại");
    }
  };

  const handleNewChat = async () => {
    if (!isAuthenticated) return;
    // Debounce: nếu đang tạo thì bỏ qua click spam
    if (creatingSession) return;
    setCreatingSession(true);
    try {
      // Cleanup session rỗng hiện tại (nếu có) trên backend
      const currentActiveId = useChatStore.getState().activeSessionId;
      if (currentActiveId) {
        await cleanupEmptySession(currentActiveId);
      }
      const newSession: ChatSessionResponse = await chatService.createSession(
        "Đoạn chat mới"
      );
      addSession({
        id: newSession.id,
        title: newSession.title,
        createdAt: newSession.createdAt,
        updatedAt: newSession.updatedAt,
        messages: [],
      });
      setBanner(null);
    } catch (err) {
      console.error("handleNewChat:", err);
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403) {
        handleAuthExpired();
        return;
      }
      setBanner({ type: "error", text: "Không tạo được đoạn chat mới." });
    } finally {
      setCreatingSession(false);
    }
  };

// Khi session đang active mà user không chat gì (vẫn "Đoạn chat mới" + 0 message)
// thì xoá session rỗng đó trên backend khi chuyển sang session khác / tạo mới / đăng xuất.
// Idempotent: gọi nhiều lần cũng OK, fail thì im lặng.
const cleanupEmptySession = async (sessionId: string) => {
    const state = useChatStore.getState();
    const sess = state.sessions.find((s) => s.id === sessionId);
    if (!sess) return;
    const isEmpty =
      sess.messages.length === 0 && sess.title === "Đoạn chat mới";
    if (!isEmpty) return;
    // Xóa local NGAY để UI không thấy session rỗng nữa
    deleteSessionLocal(sessionId);
    try {
      await chatService.deleteSession(sessionId);
    } catch {
      /* ignore - cleanup best-effort */
    }
  };

  const handleDeleteChat = async (id: string, evt: React.MouseEvent) => {
    evt.stopPropagation();
    if (!confirm("Xóa hồ sơ này? Hành động không thể hoàn tác.")) return;
    try {
      await chatService.deleteSession(id);
      deleteSessionLocal(id);
    } catch (err) {
      console.error(err);
      setBanner({ type: "error", text: "Không xoá được đoạn chat." });
    }
  };

  // ── Gửi tin nhắn ───────────────────────────────────────────────────────
  /** Logic gửi dùng chung (composer + click gợi ý câu hỏi tiếp theo). */
  const sendContent = async (content: string) => {
    if (!content || sending) return;

    setBanner(null);

    // ── GUEST MODE ────────────────────────────────────────────────────────
    if (!isAuthenticated) {
      if (!canSendGuest) {
        toast.warning(
          "Bạn đã dùng hết 3 lượt tin nhắn miễn phí. Vui lòng đăng nhập để tiếp tục.",
          { duration: 5000 }
        );
        return;
      }

      // 1) Lấy history TRƯỚC khi thêm message hiện tại vào store.
      // Nếu lấy sau, câu hỏi hiện tại sẽ nằm trong `history` → RAG nhận
      // câu hỏi 2 lần (qua `question` + qua `history`) → LLM bị phân tán
      // và follow-up resolver tưởng câu này đã hỏi rồi.
      const guestSession = useChatStore.getState().sessions.find((s) => s.id === "guest");
      const recentMsgs = (guestSession?.messages ?? []).slice(-6); // max 6 msgs
      const history = recentMsgs.map((m) => ({
        role: m.role as "user" | "assistant",
        content: m.content,
      }));

      // 2) Thêm user message vào store (persist localStorage)
      addGuestUserMessage(content);
      setInput("");
      setSending(true);

      try {
        // 3) Gọi rag-service thật (browser → Vite proxy → rag-service:8003)
        // session_id riêng cho từng browser → RAG Memory Manager nhớ lịch
        // sử multi-turn mà KHÔNG rò dữ liệu giữa các khách.
        const ragResult = await ragAsk(content, history, 5, getGuestRagSessionId());
        addGuestAssistantMessage(
          ragResult.answer,
          ragResult.sources.map((s) => ({
            title: s.law_title || s.citation || "Nguồn",
            snippet: s.context_block,
            score: s.score,
          })),
          {
            followups: (ragResult.followups ?? []) as FollowupRef[],
            verification: ragResult.verification as VerificationRef | undefined,
          }
        );
      } catch (err) {
        console.error("RAG error:", err);
        addGuestAssistantMessage(
          "Xin lỗi, hệ thống đang bận. Vui lòng thử lại sau."
        );
        toast.error("Không gửi được tin nhắn. Vui lòng thử lại.");
      } finally {
        setSending(false);
      }

      // 3) Check giới hạn sau khi gửi
      const remaining = useChatStore.getState().getGuestRemaining();
      if (remaining === 0) {
        setTimeout(() => {
          setBanner({
            type: "warn",
            text: "Bạn đã hết lượt tin nhắn miễn phí. Đăng nhập để tiếp tục!",
          });
        }, 300);
      }
      return;
    }

    // ── AUTHENTICATED MODE ───────────────────────────────────────────────
    let sessionId = activeSessionId;
    if (!sessionId) {
      try {
        const newSession: ChatSessionResponse = await chatService.createSession(
          "Đoạn chat mới"
        );
        addSession({
          id: newSession.id,
          title: newSession.title,
          createdAt: newSession.createdAt,
          updatedAt: newSession.updatedAt,
          messages: [],
        });
        sessionId = newSession.id;
      } catch (err) {
        console.error("Lỗi tạo session mới:", err);
        const status = (err as { response?: { status?: number } })?.response?.status;
        if (status === 401 || status === 403) {
          handleAuthExpired();
          return;
        }
        setBanner({ type: "error", text: "Không tạo được phiên chat mới." });
        return;
      }
    }

    // Optimistic update
    const tempUserMsg: Message = {
      id: `tmp-${Date.now()}`,
      role: "user",
      content,
      createdAt: new Date().toISOString(),
    };
    addMessageLocal(sessionId, tempUserMsg);
    setInput("");
    setSending(true);

        try {
      const updated = await chatService.sendMessage(sessionId, content);
      const messages = updated.messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        sources: m.sources,
        followups: m.followups,
        verification: m.verification,
        createdAt: m.createdAt,
      }));
      const currentSessions = useChatStore.getState().sessions;
      setSessions(
        currentSessions.map((s) =>
          s.id === sessionId
            ? { ...s, messages, updatedAt: updated.updatedAt }
            : s
        )
      );

      // Auto-rename session lần đầu tiên: lấy 30 ký tự đầu của message user
      // (Giống ChatGPT). Backend đã tự set title = content[:30] nếu session
      // title = "Đoạn chat mới", nhưng ta cũng update local store để UI refresh ngay.
      const session = currentSessions.find((s) => s.id === sessionId);
      if (session && session.title === "Đoạn chat mới") {
        const newTitle = content.slice(0, 30).trim() || "Đoạn chat mới";
        try {
          const refreshed = await chatService.updateTitle(sessionId, newTitle);
          const after = useChatStore.getState().sessions;
          setSessions(
            after.map((s) =>
              s.id === sessionId ? { ...s, title: refreshed.title || newTitle, messages } : s
            )
          );
        } catch {
          // Fallback: set title local trực tiếp nếu backend update fail
          const after = useChatStore.getState().sessions;
          setSessions(
            after.map((s) =>
              s.id === sessionId ? { ...s, title: newTitle, messages } : s
            )
          );
        }
      }
    } catch (err) {
      console.error("sendMessage error:", err);
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403) {
        handleAuthExpired();
        setSending(false);
        return;
      }
      setBanner({ type: "error", text: "Gửi tin nhắn thất bại. Vui lòng thử lại." });
    } finally {
      setSending(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleSend = async () => {
    const content = input.trim();
    if (!content || sending) return;
    await sendContent(content);
  };

  const handleSuggestionClick = (text: string) => {
    if (sending) return;
    setInput(text);
    setTimeout(() => {
      composerTextareaRef.current?.focus();
    }, 0);
  };

  /**
   * Click vào 1 gợi ý câu hỏi tiếp theo (B8):
   * - interaction_mode === "prefill" (clarification cần dữ kiện từ user):
   *   chỉ điền sẵn mẫu trống vào composer và focus để user tự hoàn thiện
   *   (KHÔNG tự gửi hoặc tự bịa dữ kiện chưa xác nhận).
   * - interaction_mode === "send" (mặc định, câu hỏi góc nhìn người dùng):
   *   điền vào ô nhập và gửi ngay.
   */
  const handleFollowupClick = (followup: RagFollowup) => {
    if (sending) return;
    if (!followup?.question || !followup.question.trim()) return;
    if (followup.interaction_mode === "prefill") {
      const draft = (followup.prefill_template || followup.question).trim();
      setInput(draft);
      setTimeout(() => {
        const ta = composerTextareaRef.current;
        if (ta) {
          ta.focus();
          ta.setSelectionRange(draft.length, draft.length);
        }
      }, 0);
      return;
    }
    const q = followup.question.trim();
    setInput(q);
    void sendContent(q);
  };

  // ── Render helpers ────────────────────────────────────────────────────
  const inputDisabled = sending || (!isAuthenticated && !canSendGuest);
  const firstName = (user?.name || "bạn").split(" ").pop() || "bạn";

  // ── JSX ────────────────────────────────────────────────────────────────
  return (
    <CitationProvider>
      <div className="app-shell">
      {/* ── Sidebar ─────────────────────────────────────────────────── */}
      {isAuthenticated && (
        <aside className={`sidebar ${sidebarOpen ? "" : "closed"}`} id="sidebar">
          <div className="sidebar-header">
            <div className="icon-ring-sm">
              <Scale width={16} height={16} />
            </div>
            <span className="brand-name">Trợ Lý Pháp Luật</span>
            <button
              className="icon-btn close-btn"
              title="Đóng"
              onClick={() => setSidebarOpen(false)}
            >
              <X width={18} height={18} />
            </button>
          </div>

          <div className="new-chat-wrap">
            <button
              className="new-chat-btn"
              type="button"
              onClick={handleNewChat}
              disabled={creatingSession}
              title={creatingSession ? "Đang xử lý..." : "Bắt đầu đoạn chat mới"}
            >
              <Plus width={16} height={16} />
              <span>{creatingSession ? "Đang tạo..." : "Đoạn chat mới"}</span>
            </button>
          </div>

          <div className="chat-list" id="chatList">
            <div className="chat-list-label">Đoạn chat tư vấn</div>
            <div id="chatListItems">
              {sessions.length === 0 ? (
                <div className="chat-empty">
                  Chưa có đoạn chat nào. Bấm "Đoạn chat mới" để bắt đầu.
                </div>
              ) : (
                sessions.map((c) => {
                  const isActive = c.id === activeSessionId;
                  return (
                    <div
                      key={c.id}
                      className={`chat-item-wrap ${isActive ? "active" : ""}`}
                    >
                      <button
                        className="chat-item"
                        type="button"
                        onClick={() => setActiveSession(c.id)}
                      >
                        <span className="code">
                          {makeCodeFromId(c.id)}
                        </span>
                        <span className="title">
                          {c.title || "Đoạn chat mới"}
                        </span>
                      </button>
                      <button
                        className="chat-delete-btn"
                        type="button"
                        onClick={(e) => handleDeleteChat(c.id, e)}
                        title="Xóa đoạn chat"
                      >
                        <Trash2 width={13} height={13} />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* ── User menu (sidebar) ──────────────────────────────── */}
          <div className="sidebar-user">
            <button
              className="user-row"
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setMenuOpen((v) => !v);
              }}
            >
              <span id="userAvatarSlot">
                {user?.picture ? (
                  <img
                    src={user.picture}
                    alt=""
                    className="user-avatar"
                    referrerPolicy="no-referrer"
                  />
                ) : (
                  <div className="user-avatar">{initialsOf(user?.name)}</div>
                )}
              </span>
              <div className="user-meta">
                <div className="name">{user?.name || "Người dùng"}</div>
                <div className="email">{user?.email || ""}</div>
              </div>
              <ChevronDown width={15} height={15} />
            </button>
            {menuOpen && (
              <div className="user-menu">
                <button
                  className="logout-btn"
                  type="button"
                  onClick={handleSignOut}
                >
                  <LogOut width={15} height={15} />
                  <span>Đăng xuất</span>
                </button>
              </div>
            )}
          </div>
        </aside>
      )}

      {/* ── Main panel ───────────────────────────────────────────── */}
      <div className="main-panel">
        {/* Topbar */}
        <div className="topbar">
          <button
            className="icon-btn menu-toggle"
            title="Mở menu"
            onClick={() => setSidebarOpen((v) => !v)}
          >
            <Menu width={20} height={20} />
          </button>
          <div className="topbar-text">
            <div className="topbar-title">
              {activeSession?.title || "Đoạn chat mới"}
            </div>
            <div className="topbar-code">
              {activeSession ? makeCodeFromId(activeSession.id) : ""}
            </div>
          </div>

          {!isAuthenticated && (
            <div style={{ marginLeft: "auto" }}>
              <button
                type="button"
                onClick={handleGoogleLogin}
                className="google-btn"
                style={{ width: "auto", padding: "8px 16px", fontSize: 13 }}
              >
                <svg width="14" height="14" viewBox="0 0 48 48" aria-hidden="true">
                  <path
                    fill="#FFC107"
                    d="M43.6 20.5H42V20H24v8h11.3c-1.6 4.6-6 8-11.3 8-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.6 6 29.6 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"
                  />
                </svg>
                Đăng nhập
              </button>
            </div>
          )}
        </div>

        {/* Banner */}
        {banner && (
          <div className={`banner ${banner.type}`}>{banner.text}</div>
        )}

        {/* Banner: guest hết lượt */}
        {!isAuthenticated && !canSendGuest && (
          <div className="banner warn">
            <Lock width={14} height={14} />
            <span>
              Bạn đã dùng hết 3 lượt tin nhắn miễn phí. Đăng nhập để tiếp tục.
            </span>
            <button
              type="button"
              className="google-btn ml-auto"
              style={{ width: "auto", padding: "6px 14px", fontSize: 12 }}
              onClick={handleGoogleLogin}
            >
              Đăng nhập
            </button>
          </div>
        )}

        {/* Messages area */}
        <div className="messages-area" id="messagesArea">
          {!activeSession || activeSession.messages.length === 0 ? (
            <div className="empty-state">
              <div className="icon-ring">
                <Stamp width={24} height={24} />
              </div>
              <h2>Xin chào, {firstName}</h2>
              <p>
                {isAuthenticated
                  ? "Đặt câu hỏi về luật giao thông đường bộ, hoặc chọn một gợi ý bên dưới để bắt đầu."
                  : `Đặt câu hỏi về luật giao thông đường bộ để dùng thử. Bạn còn ${guestRemaining}/${MAX_GUEST_MESSAGES} lượt miễn phí.`}
              </p>
              <div className="suggestions-grid">
                {SUGGESTIONS.map((s, i) => (
                  <button
                    key={i}
                    className="suggestion-btn"
                    type="button"
                    onClick={() => handleSuggestionClick(s)}
                    disabled={inputDisabled}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="chat-thread">
              {activeSession.messages.map((m) => (
                <ChatBubble
                  key={m.id}
                  message={m}
                  onFollowupClick={handleFollowupClick}
                  sending={sending}
                />
              ))}
              {sending && (
                <div className="message-row assistant">
                  <div className="stamp-avatar">
                    <Stamp width={14} height={14} />
                  </div>
                  <div className="typing-bubble">
                    <span className="typing-dot"></span>
                    <span className="typing-dot"></span>
                    <span className="typing-dot"></span>
                  </div>
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
          )}
        </div>

        {/* Composer */}
        <div className="composer">
          <div className="composer-inner">
            <div className="composer-box">
              <textarea
                ref={composerTextareaRef}
                id="messageInput"
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  !isAuthenticated && !canSendGuest
                    ? "Vui lòng đăng nhập để tiếp tục…"
                    : "Đặt câu hỏi về luật giao thông đường bộ…"
                }
                disabled={inputDisabled}
                onInput={(e) => {
                  const ta = e.currentTarget;
                  ta.style.height = "auto";
                  ta.style.height = Math.min(ta.scrollHeight, 160) + "px";
                }}
              />
              <button
                className="send-btn"
                id="sendBtn"
                type="button"
                disabled={!input.trim() || sending}
                onClick={handleSend}
                aria-label="Gửi"
              >
                <Send width={14} height={14} />
              </button>
            </div>
            <p className="composer-disclaimer">
              Thông tin do AI cung cấp chỉ mang tính tham khảo, không thay thế tư vấn pháp lý chính thức.
              {!isAuthenticated && canSendGuest && (
                <span style={{ marginLeft: 8 }}>
                  · Còn {guestRemaining}/{MAX_GUEST_MESSAGES} lượt miễn phí
                </span>
              )}
            </p>
          </div>
        </div>
      </div>

      {/* ── Citation Preview Panel (slide-in từ bên phải) ─────────────── */}
      <CitationPreviewPanel />
    </div>
    </CitationProvider>
  );
}

// ── Chat bubble component ─────────────────────────────────────────────────
/**
 * Convert sources từ backend (RagSource / SourceRef) thành CitationSource chuẩn.
 * Index được gán 1-based để khớp với [1], [2]... trong answer text.
 */
function toCitationSources(sources: RagSource[] | SourceRef[] | undefined): CitationSource[] {
  if (!Array.isArray(sources)) return [];
  return sources.map((s, i) => {
    const obj = s as Record<string, unknown>;
    return {
      index: i + 1,
      citation: (obj.citation as string) || (obj.title as string) || "",
      context_block: (obj.context_block as string) || (obj.snippet as string) || "",
      law_title: obj.law_title as string | undefined,
      law_document_type: obj.law_document_type as string | undefined,
      law_document_number: obj.law_document_number as string | undefined,
      law_date_enacted: obj.law_date_enacted as string | undefined,
      law_date_effective: obj.law_date_effective as string | undefined,
      law_issuing_authority: obj.law_issuing_authority as string | undefined,
      chapter_number: obj.chapter_number as string | undefined,
      chapter_title: obj.chapter_title as string | undefined,
      article_number: obj.article_number as string | undefined,
      article_title: obj.article_title as string | undefined,
      clause_number: obj.clause_number as string | undefined,
      score: typeof obj.score === "number" ? (obj.score as number) : undefined,
      related_amendments: obj.related_amendments as
        | Array<Record<string, string>>
        | undefined,
    } as CitationSource;
  });
}

/** Local minimal type cho source map (RagSource / SourceRef đều dùng chung shape) */
interface RagSource {
  citation?: string;
  context_block?: string;
  law_title?: string;
  law_document_type?: string;
  law_document_number?: string;
  law_date_enacted?: string;
  law_date_effective?: string;
  law_issuing_authority?: string;
  chapter_number?: string;
  chapter_title?: string;
  article_number?: string;
  article_title?: string;
  clause_number?: string;
  score?: number;
  related_amendments?: Array<Record<string, string>>;
  [key: string]: unknown;
}
interface SourceRef {
  title?: string;
  url?: string;
  snippet?: string;
  score?: number;
}

function ChatBubble({
  message,
  onFollowupClick,
  sending,
}: {
  message: Message;
  onFollowupClick?: (followup: RagFollowup) => void;
  sending?: boolean;
}) {
  if (message.role === "user") {
    return (
      <div className="message-row user">
        <div className="message-col">
          <div className="bubble user">{message.content}</div>
        </div>
      </div>
    );
  }
  const rawSources = Array.isArray(message.sources) ? message.sources : [];
  const sources = toCitationSources(rawSources);
  const followups: RagFollowup[] = Array.isArray(message.followups)
    ? (message.followups as RagFollowup[])
    : [];
  const verification = message.verification as RagVerification | undefined;
  return (
    <div className="message-row assistant">
      <div className="stamp-avatar">
        <Stamp width={14} height={14} />
      </div>
      <div className="message-col">
        {/* ── Answer text với inline citation chips [1], [2]... ──────────── */}
        <div className="bubble assistant">
          <AnswerRenderer text={message.content} sources={sources} />
        </div>

        {/* ── B7: badge trạng thái kiểm chứng ───────────────────────────── */}
        {verification && <VerificationBadge verification={verification} />}

        {/* ── Footer: tóm tắt số nguồn + danh sách citations (compact) ───── */}
        {sources.length > 0 && (
          <div className="sources-strip" aria-label="Danh sách trích dẫn">
            <div className="sources-strip-header">
              <span className="sources-strip-icon">📚</span>
              <span className="sources-strip-count">
                {sources.length} nguồn trích dẫn
              </span>
            </div>
            <div className="sources-strip-list">
              {sources.map((s, i) => {
                const title =
                  s.law_title ||
                  s.law_document_type ||
                  s.citation ||
                  "Nguồn";
                return (
                  <button
                    key={i}
                    type="button"
                    className="source-pill"
                    onClick={() => {
                      // Click vào pill cũng mở preview (giống chip [N] trong text)
                      const ev = new CustomEvent("open-citation", {
                        detail: s,
                      });
                      window.dispatchEvent(ev);
                    }}
                    title={title}
                  >
                    <span className="source-pill-num">[{s.index}]</span>
                    <span className="source-pill-text">{title}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* ── B8: gợi ý câu hỏi tiếp theo (click để hỏi luôn) ──────────── */}
        {followups.length > 0 && (
          <div className="followup-block" aria-label="Gợi ý câu hỏi tiếp theo">
            <div className="followup-header">
              <MessageCircleQuestion width={13} height={13} />
              <span>Câu hỏi tiếp theo gợi ý</span>
            </div>
            <div className="followup-list">
              {followups.map((f, i) => {
                const isPrefill = f.interaction_mode === "prefill";
                return (
                <button
                  key={i}
                  type="button"
                  className={`followup-chip${isPrefill ? " followup-chip-prefill" : ""}`}
                  disabled={sending}
                  onClick={() => onFollowupClick?.(f)}
                  title={
                    isPrefill
                      ? (f.rationale || "Điền mẫu bổ sung thông tin vào ô nhập")
                      : (f.rationale || "Hỏi tiếp câu này")
                  }
                >
                  <MessageCircleQuestion
                    className="followup-chip-icon"
                    width={13}
                    height={13}
                  />
                  <span className="followup-chip-text">
                    <span className="followup-chip-question">
                      {f.question}
                      {isPrefill && (
                        <span className="followup-chip-badge">Điền bổ sung</span>
                      )}
                    </span>
                    {(f.related_article || f.rationale) && (
                      <span className="followup-chip-meta">
                        {f.related_article ? `${f.related_article} · ` : ""}
                        {f.rationale}
                      </span>
                    )}
                  </span>
                </button>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/** B7 — badge hiển thị trạng thái kiểm chứng của câu trả lời. */
function VerificationBadge({
  verification,
}: {
  verification: RagVerification;
}) {
  const status = String(verification?.status ?? "").toLowerCase();
  const isDisabled = status === "disabled" || status === "skipped";
  const cls =
    status === "pass"
      ? "pass"
      : status === "warn"
        ? "warn"
        : isDisabled
          ? "disabled"
          : "fail";
  const label =
    status === "pass"
      ? "Đã kiểm chứng"
      : status === "warn"
        ? "Kiểm chứng: cảnh báo"
        : isDisabled
          ? "Chưa kiểm chứng (B7 tạm tắt)"
          : "Chưa kiểm chứng được";
  const conf =
    !isDisabled && typeof verification?.confidence === "number"
      ? ` · ${Math.round(verification.confidence * 100)}%`
      : "";
  const issues = Array.isArray(verification?.issues)
    ? verification.issues.join(", ")
    : "";
  const title = issues ? `${label}${conf}\n${issues}` : `${label}${conf}`;

  return (
    <span className={`verify-badge ${cls}`} title={title}>
      <ShieldCheck width={12} height={12} />
      <span className="verify-badge-dot" />
      <span>
        {label}
        {conf}
      </span>
    </span>
  );
}
