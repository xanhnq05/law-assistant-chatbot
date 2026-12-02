import { useEffect, useState } from "react";
import { AlertTriangle, Clock, RefreshCw, ShieldAlert } from "lucide-react";
import {
  computeRemainingSeconds,
  formatCountdownVi,
  type MessageErrorEntry,
} from "@/lib/chatRecovery";

interface MessageRecoveryCardProps {
  entry: MessageErrorEntry;
  retrying: boolean;
  checkingStatus?: boolean;
  /** True when another operation in the SAME session is currently in flight. */
  sessionBusy?: boolean;
  onRetry: () => void;
  onCheckStatus?: () => void;
}

/**
 * FE07 — Structured recovery/error card rendered directly below a failed user
 * question. Never renders legal assistant styling, citations, verification
 * badges, copy button, or follow-up questions.
 */
export default function MessageRecoveryCard({
  entry,
  retrying,
  checkingStatus = false,
  sessionBusy = false,
  onRetry,
  onCheckStatus,
}: MessageRecoveryCardProps) {
  const isRateLimited = entry.code === "LLM_RATE_LIMITED";
  const isRagUnavailable = entry.code === "RAG_UNAVAILABLE";
  const isInProgress = entry.code === "MESSAGE_IN_PROGRESS";
  const isIdConflict = entry.code === "MESSAGE_ID_CONFLICT";

  const [nowMs, setNowMs] = useState(() => Date.now());
  const referenceNowMs =
    typeof entry.recordedAtMs === "number"
      ? Math.max(nowMs, entry.recordedAtMs)
      : nowMs;
  const countdown = isRateLimited
    ? computeRemainingSeconds(entry.retryAt, referenceNowMs)
    : { hasValidRetryAt: false, remainingSeconds: 0 };
  const needsLiveTick =
    isRateLimited && countdown.hasValidRetryAt && countdown.remainingSeconds > 0;

  // Recalculate wall-clock `nowMs` via interval tick, tab visibility change, and window focus
  // (never decrementing a counter variable; auto-stops once remainingSeconds hits 0).
  useEffect(() => {
    if (!needsLiveTick) return;

    const syncClock = () => {
      setNowMs(Date.now());
    };

    const timerId = window.setInterval(syncClock, 300);
    document.addEventListener("visibilitychange", syncClock);
    window.addEventListener("focus", syncClock);

    return () => {
      window.clearInterval(timerId);
      document.removeEventListener("visibilitychange", syncClock);
      window.removeEventListener("focus", syncClock);
    };
  }, [needsLiveTick, entry.retryAt]);

  const inCooldown =
    isRateLimited && countdown.hasValidRetryAt && countdown.remainingSeconds > 0;

  let heading = "Trợ lý tạm thời hết tài nguyên xử lý.";
  let detailText = "";
  let variant: "rate-limit" | "unavailable" | "in-progress" | "conflict" =
    "rate-limit";

  if (isRateLimited) {
    variant = "rate-limit";
    heading = "Trợ lý tạm thời hết tài nguyên xử lý.";
    if (countdown.hasValidRetryAt) {
      if (countdown.remainingSeconds > 0) {
        detailText = `Vui lòng thử lại sau ${formatCountdownVi(
          countdown.remainingSeconds
        )}.`;
      } else {
        detailText =
          "Đã hết thời gian chờ gợi ý. Bạn có thể bấm Thử lại để gửi lại yêu cầu.";
      }
    } else {
      detailText =
        "Chưa xác định được thời gian phục hồi. Bạn có thể thử lại thủ công.";
    }
  } else if (isRagUnavailable) {
    variant = "unavailable";
    heading = "Trợ lý tạm thời chưa khả dụng.";
    detailText =
      entry.message && entry.message !== heading
        ? entry.message
        : "Dịch vụ xử lý đang gián đoạn tạm thời. Bạn có thể thử lại.";
  } else if (isInProgress) {
    variant = "in-progress";
    heading = "Câu hỏi này đang được xử lý.";
    detailText =
      "Yêu cầu trước đó vẫn đang chạy trên máy chủ. Hãy chờ hoặc kiểm tra kết quả để đồng bộ.";
  } else if (isIdConflict) {
    variant = "conflict";
    heading = "Không thể thử lại câu hỏi này.";
    detailText =
      "Mã tin nhắn bị xung đột với nội dung khác trên hệ thống. Vui lòng nhập câu hỏi mới thay vì gửi lại lượt này.";
  }

  const showRetryButton =
    (isRateLimited || isRagUnavailable) && entry.retryable;
  const retryDisabled = retrying || sessionBusy || inCooldown || !entry.retryable;
  const checkDisabled = checkingStatus || sessionBusy;

  return (
    <div
      className="recovery-row"
      data-recovery-card="true"
      data-recovery-code={entry.code}
      data-recovery-message-id={entry.messageId}
    >
      <div
        className={`recovery-card ${variant}`}
        role={isInProgress ? "status" : "alert"}
        aria-live="polite"
      >
        <div className="recovery-card-body">
          <span className="recovery-card-icon" aria-hidden="true">
            {isInProgress ? (
              <Clock width={16} height={16} />
            ) : isIdConflict ? (
              <ShieldAlert width={16} height={16} />
            ) : (
              <AlertTriangle width={16} height={16} />
            )}
          </span>
          <div className="recovery-card-copy">
            <p className="recovery-card-title">{heading}</p>
            <p className="recovery-card-desc" data-recovery-desc="true">
              {detailText}
            </p>
          </div>
        </div>

        {(showRetryButton || isInProgress) && (
          <div className="recovery-card-actions">
            {showRetryButton && (
              <button
                type="button"
                className={`recovery-action-btn${retrying ? " loading" : ""}`}
                disabled={retryDisabled}
                aria-disabled={retryDisabled}
                aria-busy={retrying}
                data-recovery-retry-btn="true"
                onClick={onRetry}
              >
                <RefreshCw
                  width={14}
                  height={14}
                  className={retrying ? "recovery-spinner" : undefined}
                  aria-hidden="true"
                />
                <span>{retrying ? "Đang thử lại..." : "Thử lại"}</span>
              </button>
            )}

            {isInProgress && onCheckStatus && (
              <button
                type="button"
                className={`recovery-action-btn secondary${
                  checkingStatus ? " loading" : ""
                }`}
                disabled={checkDisabled}
                aria-disabled={checkDisabled}
                aria-busy={checkingStatus}
                data-recovery-check-btn="true"
                onClick={onCheckStatus}
              >
                <RefreshCw
                  width={14}
                  height={14}
                  className={checkingStatus ? "recovery-spinner" : undefined}
                  aria-hidden="true"
                />
                <span>
                  {checkingStatus ? "Đang kiểm tra..." : "Kiểm tra kết quả"}
                </span>
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
