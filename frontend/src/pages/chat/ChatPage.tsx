import { Fragment, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Scale,
  X,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  ChevronDown,
  LogOut,
  Trash2,
  Stamp,
  Send,
  Lock,
  MessageCircleQuestion,
  ShieldCheck,
  Copy,
  Check,
  AlertCircle,
  AlertTriangle,
} from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import { useAuthStore } from "@/store/useAuthStore";
import { useChatStore, MAX_GUEST_MESSAGES, getGuestRagSessionId, type Message, type FollowupRef, type SourceRef, type VerificationRef } from "@/store/useChatStore";
import { chatService, type ChatSessionResponse } from "@/services/chatService";
import { authService } from "@/services/authService";
import { ragAsk, type RagFollowup, type RagVerification } from "@/services/ragService";
import { isSessionRefreshedNoRetryError } from "@/lib/services";
import { classifyUserApiError, getUserSessionGeneration } from "@/lib/userSession";
import { toast } from "sonner";
import {
  AnswerRenderer,
  CitationPreviewPanel,
  CitationProvider,
  MessageRecoveryCard,
  useCitation,
  type CitationSource,
} from "@/components/chat";
import {
  formatSourcesSummary,
  mapMessageSources,
  partitionMessageSources,
} from "@/lib/citation";
import ConfirmModal from "@/components/ui/ConfirmModal";
import ThemeSelector from "@/components/ui/ThemeSelector";
import { copyTextToClipboard } from "@/lib/clipboard";
import {
  buildDisplayThread,
  computeRemainingSeconds,
  generateMessageId,
  hasPairedAssistantReply,
  parseStructuredChatError,
  recoveryKey,
  type ParsedChatError,
} from "@/lib/chatRecovery";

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
  const { user, isAuthenticated, signOut, ensureFreshAccessToken } = useAuth();

  // Chat store
  const sessions = useChatStore((s) => s.sessions);
  const activeSessionId = useChatStore((s) => s.activeSessionId);
  const sendingBySession = useChatStore((s) => s.sendingBySession);
  const busyBySession = useChatStore((s) => s.busyBySession);
  const messageErrors = useChatStore((s) => s.messageErrors);
  const retryingMessages = useChatStore((s) => s.retryingMessages);
  const checkingMessages = useChatStore((s) => s.checkingMessages);
  const guestRemaining = useChatStore((s) => s.getGuestRemaining());
  const canSendGuest = useChatStore((s) => s.canSendGuestMessage());

  const setSessions = useChatStore((s) => s.setSessions);
  const addSession = useChatStore((s) => s.addSession);
  const setActiveSession = useChatStore((s) => s.setActiveSession);
  const addMessageLocal = useChatStore((s) => s.addMessage);
  const reconcileUserMessageId = useChatStore((s) => s.reconcileUserMessageId);
  const allocateSessionSyncSeq = useChatStore((s) => s.allocateSessionSyncSeq);
  const syncSessionFromServer = useChatStore((s) => s.syncSessionFromServer);
  const updateSessionTitleLocal = useChatStore((s) => s.updateSessionTitle);
  const beginSessionSend = useChatStore((s) => s.beginSessionSend);
  const endSessionSend = useChatStore((s) => s.endSessionSend);
  const beginSessionBusy = useChatStore((s) => s.beginSessionBusy);
  const endSessionBusy = useChatStore((s) => s.endSessionBusy);
  const setPendingUserMessage = useChatStore((s) => s.setPendingUserMessage);
  const setMessageError = useChatStore((s) => s.setMessageError);
  const setMessageRetrying = useChatStore((s) => s.setMessageRetrying);
  const setMessageChecking = useChatStore((s) => s.setMessageChecking);
  const addGuestUserMessage = useChatStore((s) => s.addGuestUserMessage);
  const addGuestAssistantMessage = useChatStore((s) => s.addGuestAssistantMessage);
  const deleteSessionLocal = useChatStore((s) => s.deleteSession);

  // Strict isolation: Guest mode only views "guest"; Authenticated mode only views private sessions
  const privateSessions = useMemo(
    () => sessions.filter((s) => s.id !== "guest"),
    [sessions]
  );
  const activeSession = isAuthenticated
    ? privateSessions.find((s) => s.id === activeSessionId)
    : sessions.find((s) => s.id === "guest");
  const activeSessionKey = isAuthenticated ? activeSessionId : "guest";
  const activeSending = Boolean(
    activeSessionKey && (sendingBySession[activeSessionKey] ?? 0) > 0
  );
  const activeSessionBusy = Boolean(
    activeSessionKey && (busyBySession[activeSessionKey] ?? 0) > 0
  );

  // Local state — separate desktop sidebar state and mobile drawer state
  const [isMobile, setIsMobile] = useState(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(max-width: 768px)").matches
      : false
  );
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(true);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [input, setInput] = useState("");
  const [banner, setBanner] = useState<{ type: "error" | "info" | "warn"; text: string } | null>(null);
  const [historyState, setHistoryState] = useState<{
    userId: string | null;
    status: "idle" | "loading" | "loaded" | "error";
    error: string | null;
  }>({ userId: null, status: "idle", error: null });
  const [creatingSession, setCreatingSession] = useState(false);
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<{ id: string; title: string } | null>(null);
  const [deletingChat, setDeletingChat] = useState(false);

  const signingOutRef = useRef(false);
  const deletingChatRef = useRef(false);
  /** Per-session synchronous mutex serializing send/retry/status-sync within the SAME session (including "guest"). */
  const busySessionRef = useRef<Set<string>>(new Set());
  const inFlightRetryRef = useRef<Set<string>>(new Set());
  const inFlightCheckRef = useRef<Set<string>>(new Set());
  const pendingSyncTimersRef = useRef<Map<string, number>>(new Map());
  const sidebarRef = useRef<HTMLElement>(null);
  const sidebarCollapseBtnRef = useRef<HTMLButtonElement>(null);
  const sidebarExpandBtnRef = useRef<HTMLButtonElement>(null);
  const mobileMenuBtnRef = useRef<HTMLButtonElement>(null);
  const mobileCloseBtnRef = useRef<HTMLButtonElement>(null);
  const pendingSidebarFocusRef = useRef<
    "expand" | "collapse" | "mobile-menu" | "mobile-close" | null
  >(null);
  const userMenuTriggerRef = useRef<HTMLButtonElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const composerTextareaRef = useRef<HTMLTextAreaElement>(null);

  // Sync viewport breakpoint for independent desktop/mobile sidebar states
  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia("(max-width: 768px)");
    const onChange = (e: MediaQueryListEvent) => {
      setIsMobile(e.matches);
      if (!e.matches) {
        setMobileDrawerOpen(false);
      }
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const isSidebarVisible = isMobile ? mobileDrawerOpen : desktopSidebarOpen;

  // Deterministic keyboard focus handoff on sidebar/drawer open & close,
  // and ensure focus never remains inside an inert/collapsed sidebar.
  useEffect(() => {
    const pending = pendingSidebarFocusRef.current;
    if (pending) {
      pendingSidebarFocusRef.current = null;
      if (pending === "expand" && !isMobile && !desktopSidebarOpen) {
        sidebarExpandBtnRef.current?.focus();
        return;
      }
      if (pending === "collapse" && !isMobile && desktopSidebarOpen) {
        sidebarCollapseBtnRef.current?.focus();
        return;
      }
      if (pending === "mobile-close" && isMobile && mobileDrawerOpen) {
        mobileCloseBtnRef.current?.focus();
        return;
      }
      if (pending === "mobile-menu" && isMobile && !mobileDrawerOpen) {
        mobileMenuBtnRef.current?.focus();
        return;
      }
    }

    if (
      !isSidebarVisible &&
      sidebarRef.current &&
      document.activeElement instanceof HTMLElement &&
      sidebarRef.current.contains(document.activeElement)
    ) {
      const fallback = isMobile
        ? mobileMenuBtnRef.current
        : sidebarExpandBtnRef.current;
      if (fallback && fallback.isConnected) {
        fallback.focus();
      } else {
        document.activeElement.blur();
      }
    }
  }, [desktopSidebarOpen, mobileDrawerOpen, isMobile, isSidebarVisible]);

  const handleCollapseDesktopSidebar = () => {
    pendingSidebarFocusRef.current = "expand";
    setDesktopSidebarOpen(false);
  };

  const handleExpandDesktopSidebar = () => {
    pendingSidebarFocusRef.current = "collapse";
    setDesktopSidebarOpen(true);
  };

  const handleOpenMobileDrawer = () => {
    pendingSidebarFocusRef.current = "mobile-close";
    setMobileDrawerOpen(true);
  };

  const handleCloseMobileDrawer = () => {
    pendingSidebarFocusRef.current = "mobile-menu";
    setMobileDrawerOpen(false);
  };

  // ── Reset non-guest timers/locks & reload history when account changes ───
  const authenticatedUserId = isAuthenticated ? (user?.id ?? null) : null;
  const historyStatus =
    authenticatedUserId && historyState.userId === authenticatedUserId
      ? historyState.status
      : "idle";
  const historyError =
    authenticatedUserId && historyState.userId === authenticatedUserId
      ? historyState.error
      : null;

  const loadHistory = useCallback(async () => {
    const authState = useAuthStore.getState();
    const ownerId = authState.user?.id ?? null;
    if (!authState.accessToken || !ownerId) return;

    const reqGen = getUserSessionGeneration();
    setHistoryState({ userId: ownerId, status: "loading", error: null });

    const freshness = await ensureFreshAccessToken();
    if (
      freshness === "expired" ||
      freshness === "guest" ||
      reqGen !== getUserSessionGeneration() ||
      useAuthStore.getState().user?.id !== ownerId
    ) {
      return;
    }
    if (freshness === "transient") {
      setHistoryState({
        userId: ownerId,
        status: "error",
        error: "Không thể kết nối tới máy chủ để xác thực phiên. Vui lòng thử lại.",
      });
      return;
    }

    try {
      const data = await chatService.getHistory();
      if (
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      setSessions(
        data.map((s) => ({
          id: s.id,
          title: s.title,
          createdAt: s.createdAt,
          updatedAt: s.updatedAt,
          messages: s.messages.map((m) => ({
            id: m.id,
            replyTo: m.replyTo ?? null,
            role: m.role,
            content: m.content,
            sources: m.sources,
            followups: m.followups,
            verification: m.verification,
            createdAt: m.createdAt,
          })),
        }))
      );
      setHistoryState({ userId: ownerId, status: "loaded", error: null });
    } catch (err) {
      if (
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      console.error("Không tải được lịch sử chat:", err);
      const classified = classifyUserApiError(
        err,
        "Không thể tải lịch sử hội thoại. Vui lòng thử lại."
      );
      // 401 is handled centrally by Axios interceptor -> useAuthStore
      if (classified.kind === "unauthorized") {
        return;
      }
      // 403 / 429 / 5xx / network: NEVER logout and NEVER show fake empty history!
      setHistoryState({
        userId: ownerId,
        status: "error",
        error: classified.message,
      });
    }
  }, [ensureFreshAccessToken, setSessions]);

  useEffect(() => {
    // Cancel any scheduled MESSAGE_IN_PROGRESS timers & non-guest locks on account change/logout
    const timers = pendingSyncTimersRef.current;
    for (const timerId of timers.values()) {
      window.clearTimeout(timerId);
    }
    timers.clear();
    for (const sid of Array.from(busySessionRef.current)) {
      if (sid !== "guest") busySessionRef.current.delete(sid);
    }
    for (const k of Array.from(inFlightRetryRef.current)) {
      if (!k.startsWith("guest::")) inFlightRetryRef.current.delete(k);
    }
    for (const k of Array.from(inFlightCheckRef.current)) {
      if (!k.startsWith("guest::")) inFlightCheckRef.current.delete(k);
    }

    if (!authenticatedUserId) {
      return;
    }

    void loadHistory();
  }, [authenticatedUserId, loadHistory]);

  // Cleanup scheduled MESSAGE_IN_PROGRESS sync timers on unmount
  useEffect(() => {
    const timers = pendingSyncTimersRef.current;
    return () => {
      for (const timerId of timers.values()) {
        window.clearTimeout(timerId);
      }
      timers.clear();
    };
  }, []);

  // ── Auto-scroll xuống tin nhắn mới nhất ─────────────────────────────────
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeSession?.messages.length, activeSending]);

  // ── Đóng user menu khi click ra ngoài ───────────────────────────────────
  useEffect(() => {
    if (!menuOpen) return;
    const onClick = () => setMenuOpen(false);
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, [menuOpen]);

  // ── Đóng citation panel khi chuyển hội thoại để tránh hiển thị nguồn stale ──
  useEffect(() => {
    window.dispatchEvent(
      new CustomEvent("close-citation", { detail: { restoreFocus: false } })
    );
  }, [activeSessionId]);

  // ── Handlers ────────────────────────────────────────────────────────────
  const handleGoogleLogin = () => {
    window.location.href = authService.getGoogleOAuthUrl();
  };

  const handleSignOut = async () => {
    const genBefore = getUserSessionGeneration();
    // Cleanup session rỗng (nếu có) trên backend trước khi đăng xuất chủ động
    const currentActiveId = useChatStore.getState().activeSessionId;
    if (currentActiveId && currentActiveId !== "guest") {
      await cleanupEmptySession(currentActiveId);
      if (genBefore !== getUserSessionGeneration()) return;
    }
    try {
      // signOut() advances generation and clears auth + private sessions synchronously
      // BEFORE awaiting POST /auth/logout, so a late logout completion never wipes a new session.
      await signOut();
      setMenuOpen(false);
      if (!useAuthStore.getState().accessToken) {
        toast.success("Đã đăng xuất");
      }
    } catch {
      toast.error("Đăng xuất thất bại");
    }
  };

  const handleRequestSignOut = () => {
    setMenuOpen(false);
    setLogoutConfirmOpen(true);
  };

  const handleConfirmSignOut = async () => {
    if (signingOutRef.current) return;
    signingOutRef.current = true;
    setSigningOut(true);
    try {
      await handleSignOut();
      setLogoutConfirmOpen(false);
    } finally {
      signingOutRef.current = false;
      setSigningOut(false);
    }
  };

  const handleNewChat = async () => {
    if (!isAuthenticated) return;
    // Debounce: nếu đang tạo thì bỏ qua click spam
    if (creatingSession) return;
    const reqGen = getUserSessionGeneration();
    const ownerId = user?.id ?? null;
    setCreatingSession(true);
    try {
      const freshness = await ensureFreshAccessToken();
      if (
        freshness === "expired" ||
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      if (freshness === "transient") {
        setBanner({
          type: "error",
          text: "Không thể kết nối máy chủ để xác thực phiên. Vui lòng thử lại.",
        });
        return;
      }

      // Cleanup session rỗng hiện tại (nếu có) trên backend
      const currentActiveId = useChatStore.getState().activeSessionId;
      if (currentActiveId && currentActiveId !== "guest") {
        await cleanupEmptySession(currentActiveId);
      }
      const newSession: ChatSessionResponse = await chatService.createSession(
        "Đoạn chat mới"
      );
      if (
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      addSession({
        id: newSession.id,
        title: newSession.title,
        createdAt: newSession.createdAt,
        updatedAt: newSession.updatedAt,
        messages: [],
      });
      setHistoryState({ userId: ownerId, status: "loaded", error: null });
      setBanner(null);
    } catch (err) {
      if (reqGen !== getUserSessionGeneration()) return;
      console.error("handleNewChat:", err);
      if (isSessionRefreshedNoRetryError(err)) {
        setBanner({
          type: "info",
          text: "Phiên đăng nhập vừa được làm mới. Vui lòng bấm \"Đoạn chat mới\" lần nữa.",
        });
        return;
      }
      const classified = classifyUserApiError(err, "Không tạo được đoạn chat mới.");
      if (classified.kind === "unauthorized") return;
      setBanner({ type: "error", text: classified.message });
    } finally {
      setCreatingSession(false);
    }
  };

// Khi session đang active mà user không chat gì (vẫn "Đoạn chat mới" + 0 message)
// thì xoá session rỗng đó trên backend khi chuyển sang session khác / tạo mới / đăng xuất chủ động.
// KHÔNG BAO GIỜ gọi khi phiên tự động hết hạn.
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

  const handleDeleteChat = (id: string, title: string, evt: React.MouseEvent) => {
    evt.stopPropagation();
    setDeleteTarget({ id, title: title || "Đoạn chat mới" });
  };

  const handleConfirmDeleteChat = async () => {
    if (!deleteTarget || deletingChatRef.current) return;
    const reqGen = getUserSessionGeneration();
    const ownerId = user?.id ?? null;
    deletingChatRef.current = true;
    setDeletingChat(true);
    const { id } = deleteTarget;
    try {
      await chatService.deleteSession(id);
      if (
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      deleteSessionLocal(id);
      setDeleteTarget(null);
    } catch (err) {
      if (reqGen !== getUserSessionGeneration()) {
        setDeleteTarget(null);
        return;
      }
      console.error(err);
      const classified = classifyUserApiError(err, "Không xoá được đoạn chat.");
      if (classified.kind !== "unauthorized") {
        setBanner({ type: "error", text: classified.message });
      }
      setDeleteTarget(null);
    } finally {
      deletingChatRef.current = false;
      setDeletingChat(false);
    }
  };

  // ── Helper: đồng bộ 1 session từ Backend (dùng cho 409 MESSAGE_IN_PROGRESS) ─
  const handleCheckInProgress = useCallback(
    async (sessionId: string, messageId: string, silent = false) => {
      const authState = useAuthStore.getState();
      const ownerId = authState.user?.id ?? null;
      if (!authState.accessToken || !ownerId) return;
      const reqGen = getUserSessionGeneration();

      const key = recoveryKey(sessionId, messageId);
      // Serialize with any active send/retry/check in the SAME session
      if (
        busySessionRef.current.has(sessionId) ||
        inFlightCheckRef.current.has(key)
      ) {
        return;
      }
      busySessionRef.current.add(sessionId);
      beginSessionBusy(sessionId);
      inFlightCheckRef.current.add(key);
      setMessageChecking(sessionId, messageId, true);
      const requestSeq = allocateSessionSyncSeq(sessionId);
      try {
        const refreshed = await chatService.getSession(sessionId);
        if (
          reqGen !== getUserSessionGeneration() ||
          useAuthStore.getState().user?.id !== ownerId
        ) {
          return;
        }
        const mapped: Message[] = refreshed.messages.map((m) => ({
          id: m.id,
          replyTo: m.replyTo ?? null,
          role: m.role,
          content: m.content,
          sources: m.sources,
          followups: m.followups,
          verification: m.verification,
          createdAt: m.createdAt,
        }));
        syncSessionFromServer(
          sessionId,
          {
            title: refreshed.title,
            messages: mapped,
            updatedAt: refreshed.updatedAt,
          },
          { requestSeq }
        );
        if (!hasPairedAssistantReply(mapped, messageId) && !silent) {
          toast.info("Câu hỏi vẫn đang được xử lý trên máy chủ.");
        }
      } catch (err) {
        if (
          reqGen !== getUserSessionGeneration() ||
          useAuthStore.getState().user?.id !== ownerId
        ) {
          return;
        }
        const classified = classifyUserApiError(
          err,
          "Chưa thể kiểm tra trạng thái câu hỏi. Vui lòng thử lại."
        );
        if (classified.kind === "unauthorized") {
          return;
        }
        if (!silent) {
          toast.error(classified.message);
        }
      } finally {
        inFlightCheckRef.current.delete(key);
        setMessageChecking(sessionId, messageId, false);
        busySessionRef.current.delete(sessionId);
        endSessionBusy(sessionId);
      }
    },
    [
      allocateSessionSyncSeq,
      beginSessionBusy,
      endSessionBusy,
      setMessageChecking,
      syncSessionFromServer,
    ]
  );

  /**
   * Record a structured BUGFIX05 error card for a specific (sessionId, messageId).
   * Returns the effective messageId after safe reconciliation so callers can
   * always clean up both original and reconciled in-flight guards.
   */
  const applyStructuredTurnError = useCallback(
    (
      sessionId: string,
      clientMessageId: string,
      parsed: ParsedChatError,
      isGuest = false
    ): string => {
      let effectiveId = clientMessageId;
      // NEVER reconcile into a conflicting message_id on 409 MESSAGE_ID_CONFLICT
      if (
        !isGuest &&
        parsed.code !== "MESSAGE_ID_CONFLICT" &&
        parsed.messageId &&
        parsed.messageId !== clientMessageId
      ) {
        const reconciled = reconcileUserMessageId(
          sessionId,
          clientMessageId,
          parsed.messageId
        );
        if (reconciled) {
          effectiveId = parsed.messageId;
        }
      }

      setMessageError({
        sessionId,
        messageId: effectiveId,
        code: parsed.code,
        message: parsed.message,
        retryAfterSeconds: parsed.retryAfterSeconds,
        retryAt: parsed.retryAt,
        retryable: parsed.retryable,
        isGuest,
        recordedAtMs: Date.now(),
      });

      // For 409 MESSAGE_IN_PROGRESS: schedule ONE polite GET sync (never loop POST)
      if (!isGuest && parsed.code === "MESSAGE_IN_PROGRESS") {
        const key = recoveryKey(sessionId, effectiveId);
        const existingTimer = pendingSyncTimersRef.current.get(key);
        if (existingTimer !== undefined) {
          window.clearTimeout(existingTimer);
        }
        const timerId = window.setTimeout(() => {
          pendingSyncTimersRef.current.delete(key);
          void handleCheckInProgress(sessionId, effectiveId, true);
        }, 2500);
        pendingSyncTimersRef.current.set(key, timerId);
      }

      return effectiveId;
    },
    [handleCheckInProgress, reconcileUserMessageId, setMessageError]
  );

  // ── Helper: trích history trước một guest message để gửi RAG ─────────────
  const buildGuestHistoryBefore = (beforeMessageId?: string) => {
    const guestSession = useChatStore
      .getState()
      .sessions.find((s) => s.id === "guest");
    const msgs = guestSession?.messages ?? [];
    const slice = beforeMessageId
      ? msgs.slice(
          0,
          Math.max(
            0,
            msgs.findIndex((m) => m.id === beforeMessageId)
          )
        )
      : msgs;
    const errors = useChatStore.getState().messageErrors;
    // Exclude failed unanswered guest user turns from RAG history
    const clean = slice.filter(
      (m) => !(m.role === "user" && recoveryKey("guest", m.id) in errors)
    );
    return clean.slice(-6).map((m) => ({
      role: m.role as "user" | "assistant",
      content: m.content,
    }));
  };

  // ── Retry một câu hỏi bị lỗi (giữ nguyên session_id + message_id + content) ─
  const handleRetryMessage = useCallback(
    async (sessionId: string, message: Message) => {
      const originalId = message.id;
      const originalKey = recoveryKey(sessionId, originalId);

      // Synchronous per-session & per-message mutex prevents duplicate clicks
      // and serializes retry/send/status-check within the SAME session (incl. guest).
      if (
        busySessionRef.current.has(sessionId) ||
        inFlightRetryRef.current.has(originalKey)
      ) {
        return;
      }

      const currentError = useChatStore.getState().messageErrors[originalKey];
      if (!currentError || !currentError.retryable) return;

      // Enforce known wall-clock cooldown even if triggered programmatically
      if (currentError.code === "LLM_RATE_LIMITED") {
        const { hasValidRetryAt, remainingSeconds } = computeRemainingSeconds(
          currentError.retryAt
        );
        if (hasValidRetryAt && remainingSeconds > 0) return;
      }

      const isGuestTurn = Boolean(currentError.isGuest || sessionId === "guest");
      const reqGen = getUserSessionGeneration();
      const ownerId = isGuestTurn ? null : (useAuthStore.getState().user?.id ?? null);
      if (!isGuestTurn && (!ownerId || !useAuthStore.getState().accessToken)) {
        return;
      }

      let effectiveId = originalId;
      busySessionRef.current.add(sessionId);
      beginSessionBusy(sessionId);
      inFlightRetryRef.current.add(originalKey);
      setMessageRetrying(sessionId, originalId, true);

      try {
        // Guest retry: reuse same guest bubble without burning another guest slot
        if (isGuestTurn) {
          const historyBefore = buildGuestHistoryBefore(originalId);
          const ragResult = await ragAsk(
            message.content,
            historyBefore,
            5,
            getGuestRagSessionId()
          );
          // addGuestAssistantMessage pairs via replyTo and clears guest error atomically
          addGuestAssistantMessage(
            ragResult.answer,
            Array.isArray(ragResult.sources)
              ? ragResult.sources.map((s) =>
                  s && typeof s === "object" && !Array.isArray(s)
                    ? ({
                        ...s,
                        title: s.law_title || s.citation || "Nguồn",
                        snippet: s.context_block,
                      } as SourceRef)
                    : (s as unknown as SourceRef)
                )
              : [],
            {
              followups: (ragResult.followups ?? []) as FollowupRef[],
              verification: ragResult.verification as VerificationRef | undefined,
              replyTo: originalId,
            }
          );
          return;
        }

        // Authenticated retry: same URL, same session_id, same message_id, same role & content
        const requestSeq = allocateSessionSyncSeq(sessionId);
        const updated = await chatService.sendMessage(
          sessionId,
          message.content,
          originalId
        );
        if (
          reqGen !== getUserSessionGeneration() ||
          useAuthStore.getState().user?.id !== ownerId
        ) {
          return;
        }
        const mapped: Message[] = updated.messages.map((m) => ({
          id: m.id,
          replyTo: m.replyTo ?? null,
          role: m.role,
          content: m.content,
          sources: m.sources,
          followups: m.followups,
          verification: m.verification,
          createdAt: m.createdAt,
        }));
        // Non-destructive merge: clears error ONLY when paired reply_to assistant exists
        syncSessionFromServer(
          sessionId,
          {
            title: updated.title,
            messages: mapped,
            updatedAt: updated.updatedAt,
          },
          { requestSeq }
        );
      } catch (err) {
        if (
          !isGuestTurn &&
          (reqGen !== getUserSessionGeneration() ||
            useAuthStore.getState().user?.id !== ownerId)
        ) {
          return;
        }
        console.error("retryMessage error:", err);
        const parsed = parseStructuredChatError(err);
        if (parsed) {
          const reconciledId = applyStructuredTurnError(
            sessionId,
            originalId,
            parsed,
            isGuestTurn
          );
          if (reconciledId !== originalId) {
            inFlightRetryRef.current.delete(originalKey);
            effectiveId = reconciledId;
            inFlightRetryRef.current.add(recoveryKey(sessionId, effectiveId));
          }
          return;
        }
        if (!isGuestTurn) {
          if (isSessionRefreshedNoRetryError(err)) {
            toast.info("Phiên đăng nhập vừa được làm mới. Vui lòng bấm Thử lại.");
            return;
          }
          const classified = classifyUserApiError(
            err,
            "Thử lại thất bại. Vui lòng thử lại sau."
          );
          if (classified.kind === "unauthorized") {
            return;
          }
          toast.error(classified.message);
          return;
        }
        toast.error("Thử lại thất bại. Vui lòng thử lại sau.");
      } finally {
        // Always clean up BOTH original and reconciled IDs so retrying never sticks
        inFlightRetryRef.current.delete(originalKey);
        inFlightRetryRef.current.delete(recoveryKey(sessionId, effectiveId));
        setMessageRetrying(sessionId, originalId, false);
        if (effectiveId !== originalId) {
          setMessageRetrying(sessionId, effectiveId, false);
        }
        busySessionRef.current.delete(sessionId);
        endSessionBusy(sessionId);
      }
    },
    [
      addGuestAssistantMessage,
      allocateSessionSyncSeq,
      applyStructuredTurnError,
      beginSessionBusy,
      endSessionBusy,
      setMessageRetrying,
      syncSessionFromServer,
    ]
  );

  // ── Gửi tin nhắn ───────────────────────────────────────────────────────
  /** Logic gửi dùng chung (composer + click gợi ý câu hỏi tiếp theo). */
  const sendContent = async (content: string) => {
    if (!content) return;

    setBanner(null);

    // ── GUEST MODE ────────────────────────────────────────────────────────
    if (!isAuthenticated) {
      // Serialize guest sends with guest retries to keep guest history accurate
      if (busySessionRef.current.has("guest")) return;
      if (!canSendGuest) {
        toast.warning(
          "Bạn đã dùng hết 3 lượt tin nhắn miễn phí. Vui lòng đăng nhập để tiếp tục.",
          { duration: 5000 }
        );
        return;
      }

      // 1) Lấy history TRƯỚC khi thêm message hiện tại vào store.
      const history = buildGuestHistoryBefore();
      const guestMsgId = generateMessageId();

      // 2) Thêm user message vào store và khóa phiên guest
      addGuestUserMessage(content, guestMsgId);
      setInput("");
      busySessionRef.current.add("guest");
      beginSessionBusy("guest");
      beginSessionSend("guest");
      setPendingUserMessage("guest", guestMsgId, true);

      try {
        const ragResult = await ragAsk(content, history, 5, getGuestRagSessionId());
        addGuestAssistantMessage(
          ragResult.answer,
          Array.isArray(ragResult.sources)
            ? ragResult.sources.map((s) =>
                s && typeof s === "object" && !Array.isArray(s)
                  ? ({
                      ...s,
                      title: s.law_title || s.citation || "Nguồn",
                      snippet: s.context_block,
                    } as SourceRef)
                  : (s as unknown as SourceRef)
              )
            : [],
          {
            followups: (ragResult.followups ?? []) as FollowupRef[],
            verification: ragResult.verification as VerificationRef | undefined,
            replyTo: guestMsgId,
          }
        );
      } catch (err) {
        console.error("RAG error:", err);
        const parsed = parseStructuredChatError(err);
        if (parsed) {
          applyStructuredTurnError("guest", guestMsgId, parsed, true);
        } else {
          addGuestAssistantMessage(
            "Xin lỗi, hệ thống đang bận. Vui lòng thử lại sau.",
            undefined,
            { replyTo: guestMsgId }
          );
          toast.error("Không gửi được tin nhắn. Vui lòng thử lại.");
        }
      } finally {
        setPendingUserMessage("guest", guestMsgId, false);
        endSessionSend("guest");
        busySessionRef.current.delete("guest");
        endSessionBusy("guest");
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
    const reqGen = getUserSessionGeneration();
    const ownerId = user?.id ?? null;
    if (!ownerId) return;

    let sessionId =
      activeSessionId && activeSessionId !== "guest" ? activeSessionId : null;
    if (sessionId && busySessionRef.current.has(sessionId)) return;

    if (!sessionId) {
      if (creatingSession) return;
      setCreatingSession(true);
      try {
        const freshness = await ensureFreshAccessToken();
        if (
          freshness === "expired" ||
          reqGen !== getUserSessionGeneration() ||
          useAuthStore.getState().user?.id !== ownerId
        ) {
          return;
        }
        if (freshness === "transient") {
          setBanner({
            type: "error",
            text: "Không thể kết nối máy chủ để xác thực phiên. Vui lòng thử lại.",
          });
          return;
        }

        const newSession: ChatSessionResponse = await chatService.createSession(
          "Đoạn chat mới"
        );
        if (
          reqGen !== getUserSessionGeneration() ||
          useAuthStore.getState().user?.id !== ownerId
        ) {
          return;
        }
        addSession({
          id: newSession.id,
          title: newSession.title,
          createdAt: newSession.createdAt,
          updatedAt: newSession.updatedAt,
          messages: [],
        });
        setHistoryState({ userId: ownerId, status: "loaded", error: null });
        sessionId = newSession.id;
      } catch (err) {
        if (reqGen !== getUserSessionGeneration()) return;
        console.error("Lỗi tạo session mới:", err);
        if (isSessionRefreshedNoRetryError(err)) {
          setBanner({
            type: "info",
            text: "Phiên đăng nhập vừa được làm mới. Vui lòng bấm gửi lại.",
          });
          return;
        }
        const classified = classifyUserApiError(
          err,
          "Không tạo được phiên chat mới."
        );
        if (classified.kind === "unauthorized") return;
        setBanner({ type: "error", text: classified.message });
        return;
      } finally {
        setCreatingSession(false);
      }
    }

    // Generate stable UUID ONCE for this logical user turn (BUGFIX05 / FE07-C)
    const messageId = generateMessageId();
    let effectiveMessageId = messageId;
    const targetSessionId = sessionId;
    if (busySessionRef.current.has(targetSessionId)) return;

    const targetSessionBefore = useChatStore
      .getState()
      .sessions.find((s) => s.id === targetSessionId);
    const shouldAutoRename =
      Boolean(targetSessionBefore) &&
      targetSessionBefore?.title === "Đoạn chat mới";

    const optimisticUserMsg: Message = {
      id: messageId,
      replyTo: null,
      role: "user",
      content,
      createdAt: new Date().toISOString(),
    };
    addMessageLocal(targetSessionId, optimisticUserMsg);
    setInput("");
    busySessionRef.current.add(targetSessionId);
    beginSessionBusy(targetSessionId);
    beginSessionSend(targetSessionId);
    setPendingUserMessage(targetSessionId, messageId, true);
    const requestSeq = allocateSessionSyncSeq(targetSessionId);

    try {
      const updated = await chatService.sendMessage(
        targetSessionId,
        content,
        messageId
      );
      if (
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      const messages: Message[] = updated.messages.map((m) => ({
        id: m.id,
        replyTo: m.replyTo ?? null,
        role: m.role,
        content: m.content,
        sources: m.sources,
        followups: m.followups,
        verification: m.verification,
        createdAt: m.createdAt,
      }));
      // Non-destructive isolated update: ONLY updates targetSessionId
      syncSessionFromServer(
        targetSessionId,
        {
          title: updated.title,
          messages,
          updatedAt: updated.updatedAt,
        },
        { requestSeq }
      );

      // Auto-rename session lần đầu tiên nếu backend vẫn để title mặc định
      if (shouldAutoRename && (!updated.title || updated.title === "Đoạn chat mới")) {
        const newTitle = content.slice(0, 30).trim() || "Đoạn chat mới";
        try {
          const refreshed = await chatService.updateTitle(targetSessionId, newTitle);
          if (
            reqGen === getUserSessionGeneration() &&
            useAuthStore.getState().user?.id === ownerId
          ) {
            updateSessionTitleLocal(targetSessionId, refreshed.title || newTitle);
          }
        } catch {
          if (
            reqGen === getUserSessionGeneration() &&
            useAuthStore.getState().user?.id === ownerId
          ) {
            updateSessionTitleLocal(targetSessionId, newTitle);
          }
        }
      }
    } catch (err) {
      if (
        reqGen !== getUserSessionGeneration() ||
        useAuthStore.getState().user?.id !== ownerId
      ) {
        return;
      }
      console.error("sendMessage error:", err);
      const parsed = parseStructuredChatError(err);
      if (parsed) {
        effectiveMessageId = applyStructuredTurnError(
          targetSessionId,
          messageId,
          parsed,
          false
        );
        return;
      }
      if (isSessionRefreshedNoRetryError(err)) {
        setBanner({
          type: "info",
          text: "Phiên đăng nhập vừa được làm mới. Vui lòng thử gửi lại.",
        });
        return;
      }
      const classified = classifyUserApiError(
        err,
        "Gửi tin nhắn thất bại. Vui lòng thử lại."
      );
      if (classified.kind === "unauthorized") {
        return;
      }
      setBanner({ type: "error", text: classified.message });
    } finally {
      setPendingUserMessage(targetSessionId, messageId, false);
      if (effectiveMessageId !== messageId) {
        setPendingUserMessage(targetSessionId, effectiveMessageId, false);
      }
      endSessionSend(targetSessionId);
      busySessionRef.current.delete(targetSessionId);
      endSessionBusy(targetSessionId);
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
    if (!content || activeSessionBusy) return;
    await sendContent(content);
  };

  const handleSuggestionClick = (text: string) => {
    if (activeSessionBusy) return;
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
    if (activeSessionBusy) return;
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
  const displayedMessages = useMemo(
    () => (activeSession ? buildDisplayThread(activeSession.messages) : []),
    [activeSession]
  );
  const inputDisabled =
    activeSessionBusy || creatingSession || (!isAuthenticated && !canSendGuest);
  const firstName = (user?.name || "bạn").split(" ").pop() || "bạn";
  const topbarTitleText = activeSession?.title || "Trợ lý pháp luật giao thông";

  // ── JSX ────────────────────────────────────────────────────────────────
  return (
    <CitationProvider>
      <div
        className={`app-shell${
          isAuthenticated && !isMobile && !desktopSidebarOpen
            ? " sidebar-collapsed"
            : ""
        }`}
      >
      {/* ── Mobile sidebar backdrop ─────────────────────────────────── */}
      {isAuthenticated && isMobile && mobileDrawerOpen && (
        <div
          className="sidebar-backdrop"
          aria-hidden="true"
          onClick={handleCloseMobileDrawer}
        />
      )}

      {/* ── Sidebar ─────────────────────────────────────────────────── */}
      {isAuthenticated && (
        <aside
          ref={sidebarRef}
          className={`sidebar ${isSidebarVisible ? "" : "closed"}`}
          id="sidebar"
          aria-label="Lịch sử hội thoại"
          aria-hidden={!isSidebarVisible}
          inert={!isSidebarVisible || undefined}
        >
          <div className="sidebar-header">
            <div className="icon-ring-sm">
              <Scale width={16} height={16} />
            </div>
            <span className="brand-name">Trợ lý pháp luật giao thông</span>
            {isMobile ? (
              <button
                ref={mobileCloseBtnRef}
                type="button"
                className="icon-btn close-btn"
                title="Đóng thanh bên"
                aria-label="Đóng thanh bên"
                onClick={handleCloseMobileDrawer}
              >
                <X width={18} height={18} />
              </button>
            ) : (
              <button
                ref={sidebarCollapseBtnRef}
                type="button"
                className="icon-btn sidebar-collapse-btn"
                title="Thu gọn thanh bên"
                aria-label="Thu gọn thanh bên"
                aria-controls="sidebar"
                aria-expanded={desktopSidebarOpen}
                onClick={handleCollapseDesktopSidebar}
              >
                <PanelLeftClose width={17} height={17} />
              </button>
            )}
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
              {historyStatus === "loading" && privateSessions.length === 0 ? (
                <div className="chat-empty" data-testid="chat-history-loading">
                  Đang tải lịch sử hội thoại...
                </div>
              ) : historyStatus === "error" && privateSessions.length === 0 ? (
                <div
                  className="chat-empty"
                  data-testid="chat-history-error"
                  style={{ display: "flex", flexDirection: "column", gap: 8 }}
                >
                  <span>
                    {historyError ||
                      "Không thể tải lịch sử hội thoại. Vui lòng thử lại."}
                  </span>
                  <button
                    type="button"
                    data-testid="chat-history-retry-btn"
                    onClick={() => void loadHistory()}
                    style={{
                      alignSelf: "flex-start",
                      padding: "5px 10px",
                      fontSize: "12px",
                      fontWeight: 600,
                      borderRadius: "6px",
                      border: "1px solid var(--border)",
                      background: "transparent",
                      color: "var(--gold, currentColor)",
                      cursor: "pointer",
                    }}
                  >
                    Thử lại
                  </button>
                </div>
              ) : privateSessions.length === 0 ? (
                <div className="chat-empty">
                  Chưa có đoạn chat nào. Bấm &quot;Đoạn chat mới&quot; để bắt đầu.
                </div>
              ) : (
                <>
                  {historyStatus === "error" && historyError && (
                    <div
                      className="chat-empty"
                      data-testid="chat-history-error"
                      style={{
                        display: "flex",
                        flexDirection: "column",
                        gap: 6,
                        marginBottom: 8,
                      }}
                    >
                      <span>{historyError}</span>
                      <button
                        type="button"
                        data-testid="chat-history-retry-btn"
                        onClick={() => void loadHistory()}
                        style={{
                          alignSelf: "flex-start",
                          padding: "4px 8px",
                          fontSize: "12px",
                          fontWeight: 600,
                          borderRadius: "6px",
                          border: "1px solid var(--border)",
                          background: "transparent",
                          color: "var(--gold, currentColor)",
                          cursor: "pointer",
                        }}
                      >
                        Thử lại
                      </button>
                    </div>
                  )}
                  {privateSessions.map((c) => {
                  const isActive = c.id === activeSessionId;
                  return (
                    <div
                      key={c.id}
                      className={`chat-item-wrap ${isActive ? "active" : ""}`}
                    >
                      <button
                        className="chat-item"
                        type="button"
                        onClick={() => {
                          setActiveSession(c.id);
                          if (isMobile) handleCloseMobileDrawer();
                        }}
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
                        onClick={(e) => handleDeleteChat(c.id, c.title, e)}
                        title="Xóa đoạn chat"
                        aria-label={`Xóa đoạn chat ${c.title || "Đoạn chat mới"}`}
                      >
                        <Trash2 width={13} height={13} />
                      </button>
                    </div>
                  );
                })}
                </>
              )}
            </div>
          </div>

          {/* ── User menu (sidebar) ──────────────────────────────── */}
          <div className="sidebar-user">
            <button
              ref={userMenuTriggerRef}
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
                  onClick={handleRequestSignOut}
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
          {isAuthenticated && isMobile && (
            <button
              ref={mobileMenuBtnRef}
              type="button"
              className="icon-btn menu-toggle"
              title="Mở thanh bên"
              aria-label="Mở thanh bên"
              aria-controls="sidebar"
              aria-expanded={mobileDrawerOpen}
              onClick={() =>
                mobileDrawerOpen
                  ? handleCloseMobileDrawer()
                  : handleOpenMobileDrawer()
              }
            >
              <Menu width={20} height={20} />
            </button>
          )}
          {isAuthenticated && !isMobile && !desktopSidebarOpen && (
            <button
              ref={sidebarExpandBtnRef}
              type="button"
              className="icon-btn sidebar-expand-btn"
              title="Mở rộng thanh bên"
              aria-label="Mở rộng thanh bên"
              aria-controls="sidebar"
              aria-expanded={desktopSidebarOpen}
              onClick={handleExpandDesktopSidebar}
            >
              <PanelLeftOpen width={18} height={18} />
            </button>
          )}
          <div className="topbar-text">
            <div className="topbar-title" title={topbarTitleText}>
              {topbarTitleText}
            </div>
            <div className="topbar-code">
              {activeSession ? makeCodeFromId(activeSession.id) : ""}
            </div>
          </div>

          <div className="topbar-right">
            <ThemeSelector compact />
            {!isAuthenticated && (
              <button
                type="button"
                onClick={handleGoogleLogin}
                className="google-btn"
                style={{ width: "auto", padding: "8px 14px", fontSize: 13, whiteSpace: "nowrap" }}
              >
                <svg width="14" height="14" viewBox="0 0 48 48" aria-hidden="true">
                  <path
                    fill="#FFC107"
                    d="M43.6 20.5H42V20H24v8h11.3c-1.6 4.6-6 8-11.3 8-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.6 6 29.6 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"
                  />
                </svg>
                Đăng nhập
              </button>
            )}
          </div>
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
              <div className="empty-state-brand">Trợ lý pháp luật giao thông</div>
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
              {displayedMessages.map((m) => {
                const errKey =
                  m.role === "user" && activeSession
                    ? recoveryKey(activeSession.id, m.id)
                    : "";
                const errEntry =
                  errKey &&
                  !hasPairedAssistantReply(activeSession.messages, m.id)
                    ? messageErrors[errKey]
                    : undefined;
                const isRetryingThis = Boolean(retryingMessages[errKey]);
                const isCheckingThis = Boolean(checkingMessages[errKey]);
                return (
                  <Fragment key={m.id}>
                    <ChatBubble
                      message={m}
                      onFollowupClick={handleFollowupClick}
                      sending={activeSessionBusy}
                    />
                    {errEntry && activeSession && (
                      <MessageRecoveryCard
                        entry={errEntry}
                        retrying={isRetryingThis}
                        checkingStatus={isCheckingThis}
                        sessionBusy={
                          activeSessionBusy && !isRetryingThis && !isCheckingThis
                        }
                        onRetry={() => void handleRetryMessage(activeSession.id, m)}
                        onCheckStatus={
                          errEntry.code === "MESSAGE_IN_PROGRESS" &&
                          !errEntry.isGuest
                            ? () =>
                                void handleCheckInProgress(
                                  activeSession.id,
                                  m.id,
                                  false
                                )
                            : undefined
                        }
                      />
                    )}
                  </Fragment>
                );
              })}
              {activeSending && (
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
                disabled={!input.trim() || activeSessionBusy || creatingSession}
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

      {/* ── Modal xác nhận đăng xuất ──────────────────────────────────── */}
      <ConfirmModal
        open={logoutConfirmOpen}
        title="Xác nhận đăng xuất"
        description="Bạn có chắc chắn muốn đăng xuất không?"
        cancelLabel="Hủy"
        confirmLabel="Đăng xuất"
        pendingLabel="Đang đăng xuất..."
        variant="destructive"
        pending={signingOut}
        onConfirm={() => void handleConfirmSignOut()}
        onCancel={() => {
          if (!signingOut) setLogoutConfirmOpen(false);
        }}
        returnFocusRef={userMenuTriggerRef}
      />

      {/* ── Modal xác nhận xóa đoạn chat ──────────────────────────────── */}
      <ConfirmModal
        open={deleteTarget !== null}
        title="Xác nhận xóa đoạn chat"
        description={
          deleteTarget ? (
            <>
              Bạn có chắc chắn muốn xóa đoạn chat{" "}
              <strong style={{ color: "var(--text-primary)" }}>
                &ldquo;{deleteTarget.title}&rdquo;
              </strong>{" "}
              không? Hành động này không thể hoàn tác.
            </>
          ) : null
        }
        cancelLabel="Hủy"
        confirmLabel="Xóa"
        pendingLabel="Đang xóa..."
        variant="destructive"
        pending={deletingChat}
        onConfirm={() => void handleConfirmDeleteChat()}
        onCancel={() => {
          if (!deletingChat) setDeleteTarget(null);
        }}
      />
    </div>
    </CitationProvider>
  );
}

// ── Chat bubble component ─────────────────────────────────────────────────
function UserMessageBubble({
  messageId,
  content,
}: {
  messageId: string;
  content: string;
}) {
  const contentId = useId();
  const contentRef = useRef<HTMLDivElement | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [isOverflowing, setIsOverflowing] = useState(false);

  const measureOverflow = useCallback(() => {
    const el = contentRef.current;
    if (!el) return;
    if (!expanded) {
      setIsOverflowing(el.scrollHeight > el.clientHeight + 2);
      return;
    }
    const lineHeight = parseFloat(window.getComputedStyle(el).lineHeight) || 22.4;
    const clampedMaxHeight = Math.ceil(lineHeight * 5);
    setIsOverflowing(el.scrollHeight > clampedMaxHeight + 4);
  }, [expanded]);

  useLayoutEffect(() => {
    measureOverflow();
  }, [content, expanded, measureOverflow]);

  useEffect(() => {
    const el = contentRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      measureOverflow();
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [measureOverflow]);

  const showToggle = isOverflowing;

  return (
    <div className="message-row user" data-message-id={messageId}>
      <div className="message-col">
        <div className="bubble user">
          <div
            id={contentId}
            ref={contentRef}
            className={`user-message-text${!expanded ? " clamped" : ""}`}
          >
            {content}
          </div>
          {showToggle && (
            <button
              type="button"
              className="user-message-toggle"
              aria-expanded={expanded}
              aria-controls={contentId}
              onClick={() => setExpanded((v) => !v)}
            >
              {expanded ? "Thu gọn" : "Xem thêm"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function CopyAnswerButton({ text }: { text: string }) {
  const [status, setStatus] = useState<"idle" | "copied" | "error">("idle");
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleCopy = async () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    const ok = await copyTextToClipboard(text);
    if (ok) {
      setStatus("copied");
      timerRef.current = window.setTimeout(() => {
        setStatus("idle");
        timerRef.current = null;
      }, 2000);
    } else {
      setStatus("error");
      toast.error("Không thể sao chép câu trả lời.");
      timerRef.current = window.setTimeout(() => {
        setStatus("idle");
        timerRef.current = null;
      }, 2500);
    }
  };

  const label =
    status === "copied"
      ? "Đã sao chép"
      : status === "error"
        ? "Sao chép thất bại"
        : "Sao chép";

  return (
    <button
      type="button"
      className={`copy-answer-btn${status !== "idle" ? ` ${status}` : ""}`}
      onClick={() => void handleCopy()}
      title={label}
      aria-label={
        status === "copied"
          ? "Đã sao chép câu trả lời"
          : status === "error"
            ? "Sao chép câu trả lời thất bại"
            : "Sao chép câu trả lời"
      }
    >
      {status === "copied" ? (
        <Check width={13} height={13} aria-hidden="true" />
      ) : status === "error" ? (
        <AlertCircle width={13} height={13} aria-hidden="true" />
      ) : (
        <Copy width={13} height={13} aria-hidden="true" />
      )}
      <span>{label}</span>
    </button>
  );
}

function SourcePillButton({
  source,
  messageId,
}: {
  source: CitationSource;
  messageId: string;
}) {
  const { open, active, hovered, setHovered } = useCitation();
  const title =
    source.law_title ||
    source.law_document_type ||
    source.citation ||
    "Nguồn";
  const isMismatch =
    source.source_verification?.status?.toUpperCase() === "MISMATCH";
  const isActive =
    active !== null &&
    active.messageId === messageId &&
    (source.index !== null ? active.index === source.index : active === source);
  const isHovered =
    hovered !== null &&
    source.index !== null &&
    hovered.messageId === messageId &&
    hovered.index === source.index;

  const ariaLabel = [
    source.index !== null ? `Nguồn [${source.index}]` : "Nguồn tham khảo",
    title,
    isMismatch ? "Cảnh báo: Nội dung nguồn không khớp dữ liệu" : null,
  ]
    .filter(Boolean)
    .join(" — ");

  return (
    <button
      type="button"
      className={`source-pill${isActive ? " active" : ""}${isHovered ? " hovered" : ""}${isMismatch ? " mismatch" : ""}`}
      onClick={(e) => open(source, e.currentTarget)}
      onMouseEnter={() => {
        if (source.index !== null) {
          setHovered({ messageId, index: source.index });
        }
      }}
      onMouseLeave={() => setHovered(null)}
      title={isMismatch ? `${title} — Cảnh báo: Nội dung nguồn không khớp dữ liệu` : title}
      aria-label={ariaLabel}
    >
      {source.index !== null && (
        <span className="source-pill-num">[{source.index}]</span>
      )}
      <span className="source-pill-text">{title}</span>
      {isMismatch && (
        <AlertTriangle
          width={12}
          height={12}
          className="source-pill-warn-icon"
          aria-hidden="true"
        />
      )}
    </button>
  );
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
    return <UserMessageBubble messageId={message.id} content={message.content} />;
  }
  return (
    <AssistantMessageBubble
      message={message}
      onFollowupClick={onFollowupClick}
      sending={sending}
    />
  );
}

function AssistantMessageBubble({
  message,
  onFollowupClick,
  sending,
}: {
  message: Message;
  onFollowupClick?: (followup: RagFollowup) => void;
  sending?: boolean;
}) {
  const sources = useMemo(
    () => mapMessageSources(Array.isArray(message.sources) ? message.sources : [], message.id),
    [message.sources, message.id]
  );
  const { cited, supplemental, unspecified } = useMemo(
    () => partitionMessageSources(sources),
    [sources]
  );
  const sourcesSummary = useMemo(() => formatSourcesSummary(sources), [sources]);
  const showGroupedSources = sourcesSummary.showGroups;
  const sourcesSummaryLabel = sourcesSummary.label;

  const followups: RagFollowup[] = Array.isArray(message.followups)
    ? (message.followups as RagFollowup[])
    : [];
  const verification = message.verification as RagVerification | undefined;
  const msgLifecycle = message as Message & {
    streaming?: boolean;
    isStreaming?: boolean;
    status?: string;
  };
  const isIncomplete =
    Boolean(msgLifecycle.streaming) ||
    Boolean(msgLifecycle.isStreaming) ||
    msgLifecycle.status === "streaming" ||
    msgLifecycle.status === "pending";
  const canCopy =
    !isIncomplete &&
    typeof message.content === "string" &&
    message.content.trim().length > 0;
  return (
    <div
      className="message-row assistant"
      data-message-id={message.id}
      data-reply-to={message.replyTo ?? undefined}
    >
      <div className="stamp-avatar">
        <Stamp width={14} height={14} />
      </div>
      <div className="message-col">
        {/* ── Answer text với inline citation chips [1], [2]... ──────────── */}
        <div className="bubble assistant">
          <AnswerRenderer
            text={message.content}
            sources={sources}
            messageId={message.id}
          />
        </div>

        {/* ── Actions & B7: nút sao chép câu trả lời + badge kiểm chứng ─── */}
        {(canCopy || verification) && (
          <div className="assistant-actions">
            {canCopy && <CopyAnswerButton text={message.content} />}
            {verification && <VerificationBadge verification={verification} />}
          </div>
        )}

        {/* ── Footer: tóm tắt số nguồn + danh sách nguồn tham khảo (giữ nguyên citation_index) ── */}
        {sources.length > 0 && (
          <div className="sources-strip" aria-label="Danh sách nguồn tham khảo">
            <div className="sources-strip-header">
              <span className="sources-strip-icon" aria-hidden="true">📚</span>
              <span className="sources-strip-count">{sourcesSummaryLabel}</span>
            </div>
            {showGroupedSources ? (
              <div className="sources-groups">
                {cited.length > 0 && (
                  <div className="sources-group">
                    <span className="sources-group-label">Nguồn được trích dẫn</span>
                    <div className="sources-strip-list">
                      {cited.map((s, i) => (
                        <SourcePillButton
                          key={`cited-${s.index ?? i}-${i}`}
                          source={s}
                          messageId={message.id}
                        />
                      ))}
                    </div>
                  </div>
                )}
                {supplemental.length > 0 && (
                  <div className="sources-group">
                    <span className="sources-group-label">Nguồn không được trích dẫn</span>
                    <div className="sources-strip-list">
                      {supplemental.map((s, i) => (
                        <SourcePillButton
                          key={`supp-${s.index ?? i}-${i}`}
                          source={s}
                          messageId={message.id}
                        />
                      ))}
                    </div>
                  </div>
                )}
                {unspecified.length > 0 && (
                  <div className="sources-group">
                    <span className="sources-group-label">Chưa xác định trích dẫn</span>
                    <div className="sources-strip-list">
                      {unspecified.map((s, i) => (
                        <SourcePillButton
                          key={`other-${s.index ?? i}-${i}`}
                          source={s}
                          messageId={message.id}
                        />
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="sources-strip-list">
                {sources.map((s, i) => (
                  <SourcePillButton
                    key={`src-${s.index ?? i}-${i}`}
                    source={s}
                    messageId={message.id}
                  />
                ))}
              </div>
            )}
          </div>
        )}

        {/* ── B8: gợi ý câu hỏi tiếp theo (click để hỏi luôn) ──────────── */}
        {followups.length > 0 && (
          <div className="followup-block" aria-label="Gợi ý câu hỏi tiếp theo">
            <div className="followup-header">
              <MessageCircleQuestion width={13} height={13} />
              <span>Câu hỏi tiếp theo gợi ý</span>
            </div>
            <ul className="followup-list">
              {followups.map((f, i) => {
                const isPrefill = f.interaction_mode === "prefill";
                return (
                <li key={i} className="followup-item">
                  <button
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
                    <span className="followup-bullet" aria-hidden="true" />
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
                </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

/** B7 — badge hiển thị trạng thái kiểm chứng câu trả lời (độc lập với source_verification). */
function VerificationBadge({
  verification,
}: {
  verification: RagVerification;
}) {
  const status = String(verification?.status ?? "").trim().toLowerCase();
  if (!status) return null;
  if (status === "skipped" && verification.grounding_basis === "out_of_scope") {
    return null;
  }
  const isDisabled = status === "disabled" || status === "skipped";
  const isScoredStatus = status === "pass" || status === "warn" || status === "fail";
  const cls =
    status === "pass"
      ? "pass"
      : status === "warn"
        ? "warn"
        : status === "fail"
          ? "fail"
          : "disabled";
  const label =
    status === "pass"
      ? "Đã kiểm chứng"
      : status === "warn"
        ? "Kiểm chứng: cảnh báo"
        : status === "fail"
          ? "Chưa kiểm chứng được"
          : isDisabled
            ? "Chưa kiểm chứng"
            : "Chưa xác định kiểm chứng";
  const conf =
    isScoredStatus &&
    typeof verification?.confidence === "number" &&
    Number.isFinite(verification.confidence)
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
