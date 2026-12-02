import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  AlertCircle,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { toast } from "sonner";

import ConfirmModal from "@/components/ConfirmModal";
import Modal from "@/components/Modal";
import {
  classifyVerificationError,
  getVerificationMutationSeq,
  isAbortError,
  isVerificationPutInFlight,
  subscribeVerificationMutations,
  verificationSettingsService,
  type SharedPutEvent,
  type VerificationErrorInfo,
  type VerificationState,
} from "@/services/verificationSettingsService";

function formatReconcileMessage(
  reasonKind: VerificationErrorInfo["kind"] | undefined,
  enabled: boolean
): string {
  const actualLabel = enabled ? "Đang bật" : "Đang tắt";
  if (reasonKind === "invalid_response") {
    return `Phản hồi từ máy chủ không đúng định dạng sau khi gửi yêu cầu cập nhật. Đã tải lại trạng thái thực tế từ máy chủ: ${actualLabel}.`;
  }
  return `Mất kết nối mạng khi cập nhật. Đã tải lại trạng thái thực tế từ máy chủ: ${actualLabel}.`;
}

export default function VerificationSettingsPanel() {
  const switchLabelId = useId();
  const switchDescId = useId();

  const [setting, setSetting] = useState<VerificationState | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [reconciling, setReconciling] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(() =>
    isVerificationPutInFlight()
  );
  const [error, setError] = useState<VerificationErrorInfo | null>(null);
  const [reconcileNotice, setReconcileNotice] = useState<string | null>(null);
  const [pendingTarget, setPendingTarget] = useState<boolean | null>(null);
  const [infoModalOpen, setInfoModalOpen] = useState<boolean>(false);

  const mountedRef = useRef(true);
  const infoTriggerRef = useRef<HTMLButtonElement | null>(null);
  const infoCloseBtnRef = useRef<HTMLButtonElement | null>(null);
  const settingRef = useRef<VerificationState | null>(null);
  const fetchSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const updateSetting = useCallback((next: VerificationState | null) => {
    settingRef.current = next;
    setSetting(next);
  }, []);

  const fetchSetting = useCallback(
    async (opts?: {
      isReconcile?: boolean;
      reconcileReason?: VerificationErrorInfo["kind"];
      isManualRefresh?: boolean;
      allowWhilePutInFlight?: boolean;
      preserveError?: VerificationErrorInfo | null;
    }) => {
      const isReconcile = Boolean(opts?.isReconcile);
      const isManualRefresh = Boolean(opts?.isManualRefresh);
      const allowWhilePutInFlight = Boolean(opts?.allowWhilePutInFlight);
      const preservedError = opts?.preserveError ?? null;
      if (!isReconcile && !allowWhilePutInFlight && isVerificationPutInFlight()) {
        return;
      }

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      const myFetchSeq = ++fetchSeqRef.current;
      const mutationSeqAtStart = getVerificationMutationSeq();

      if (isReconcile) {
        setReconciling(true);
      } else if (isManualRefresh) {
        setRefreshing(true);
        setReconcileNotice(null);
      } else {
        setLoading(true);
        setReconcileNotice(null);
      }
      setError(preservedError);

      try {
        const next = await verificationSettingsService.get(controller.signal);
        if (
          !mountedRef.current ||
          myFetchSeq !== fetchSeqRef.current ||
          mutationSeqAtStart !== getVerificationMutationSeq()
        ) {
          return;
        }
        updateSetting(next);
        setError(preservedError);
        if (isReconcile) {
          setReconcileNotice(
            formatReconcileMessage(opts?.reconcileReason, next.enabled)
          );
        }
      } catch (err) {
        if (isAbortError(err)) return;
        if (
          !mountedRef.current ||
          myFetchSeq !== fetchSeqRef.current ||
          mutationSeqAtStart !== getVerificationMutationSeq()
        ) {
          return;
        }
        const classified = classifyVerificationError(err);
        // Never fabricate a fake OFF state when GET fails or reconciliation fails
        updateSetting(null);
        setError(classified);
        if (isReconcile) {
          setReconcileNotice(null);
        }
      } finally {
        if (
          mountedRef.current &&
          myFetchSeq === fetchSeqRef.current &&
          mutationSeqAtStart === getVerificationMutationSeq()
        ) {
          setLoading(false);
          setRefreshing(false);
          setReconciling(false);
        }
      }
    },
    [updateSetting]
  );

  // Subscribe to shared in-flight PUT events and fetch initial live status on mount
  useEffect(() => {
    mountedRef.current = true;

    const unsubscribe = subscribeVerificationMutations((event: SharedPutEvent) => {
      if (!mountedRef.current) return;

      if (event.kind === "started") {
        abortRef.current?.abort();
        setLoading(false);
        setRefreshing(false);
        setReconciling(false);
        setSubmitting(true);
        setError(null);
        setReconcileNotice(null);
        return;
      }

      if (event.kind === "succeeded") {
        abortRef.current?.abort();
        setLoading(false);
        setRefreshing(false);
        setReconciling(false);
        setSubmitting(false);
        setPendingTarget(null);
        setError(null);
        setReconcileNotice(null);
        // Always trust `event.state.enabled` from the confirmed server HTTP 200 response
        updateSetting(event.state);
        toast.success(
          event.state.enabled
            ? "Đã bật xác minh câu trả lời."
            : "Đã tắt xác minh câu trả lời."
        );
        return;
      }

      if (event.kind === "needs_reconcile") {
        // Network failure or invalid/malformed PUT response: backend may or may not
        // have updated. Never retry PUT automatically and never show fake success.
        abortRef.current?.abort();
        setLoading(false);
        setRefreshing(false);
        setSubmitting(false);
        setPendingTarget(null);
        updateSetting(null);
        void fetchSetting({
          isReconcile: true,
          reconcileReason: event.error.kind,
        });
        return;
      }

      if (event.kind === "failed") {
        // Abort any older GET whose mutationSeq is now stale so loading/refreshing never gets stuck.
        abortRef.current?.abort();
        setLoading(false);
        setRefreshing(false);
        setReconciling(false);
        setSubmitting(false);
        setPendingTarget(null);
        if (event.error.kind === "unauthorized") {
          // Centralized 401 handler ends the expired session and redirects to /login once.
          return;
        }
        toast.error(event.error.message);

        if (settingRef.current === null) {
          // No trusted setting yet (e.g. returned to Settings while PUT was pending and initial
          // GET was superseded). Fetch actual server state while preserving the PUT error notice.
          void fetchSetting({ preserveError: event.error });
        } else {
          setError(event.error);
        }
      }
    });

    // Hydrate current server status on mount (even if a previous PUT is still in flight;
    // mutationSeq guard guarantees any earlier GET can never overwrite the PUT result).
    const putRunningOnMount = isVerificationPutInFlight();
    setSubmitting(putRunningOnMount);
    void fetchSetting({ allowWhilePutInFlight: putRunningOnMount });

    return () => {
      mountedRef.current = false;
      unsubscribe();
      abortRef.current?.abort();
    };
  }, [fetchSetting, updateSetting]);

  const busy = loading || reconciling || submitting;
  const toggleDisabled = busy || setting === null;

  function handleRequestToggle() {
    if (toggleDisabled || setting === null || isVerificationPutInFlight()) return;
    setPendingTarget(!setting.enabled);
  }

  function handleConfirmToggle() {
    if (pendingTarget === null || isVerificationPutInFlight()) return;
    const targetEnabled = pendingTarget;
    verificationSettingsService.submitUpdate(targetEnabled);
  }

  const statusText = loading
    ? "Đang tải trạng thái..."
    : reconciling
      ? "Đang đồng bộ trạng thái..."
      : setting === null
        ? submitting
          ? "Đang cập nhật..."
          : "Chưa xác định"
        : setting.enabled
          ? "Đang bật"
          : "Đang tắt";

  const statusStateAttr = loading
    ? "loading"
    : reconciling
      ? "reconciling"
      : setting === null
        ? "unknown"
        : setting.enabled
          ? "on"
          : "off";

  const statusPillClass =
    statusStateAttr === "on"
      ? "bg-emerald-50 text-emerald-700 border-emerald-200"
      : statusStateAttr === "off"
        ? "bg-slate-100 text-slate-700 border-slate-200"
        : statusStateAttr === "loading" || statusStateAttr === "reconciling"
          ? "bg-blue-50 text-blue-700 border-blue-200"
          : "bg-amber-50 text-amber-800 border-amber-200";

  const defaultStatusLabel =
    setting === null
      ? "Chưa xác định"
      : setting.default_enabled
        ? "Đang bật (ON)"
        : "Đang tắt (OFF)";

  const persistenceLabel =
    setting === null
      ? "Chưa xác định"
      : setting.persistence === "process"
        ? "Theo tiến trình RAG hiện tại (process)"
        : setting.persistence;

  return (
    <section
      aria-label="Cài đặt xác minh câu trả lời B7"
      className="space-y-6"
      data-b7-status={statusStateAttr}
    >
      {/* Page Header */}
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <h2 className="text-xl font-bold text-[var(--ink)]">Cài đặt hệ thống</h2>
        <button
          type="button"
          onClick={() => void fetchSetting({ isManualRefresh: setting !== null })}
          disabled={busy || refreshing}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-[hsl(var(--border))] bg-[var(--surface)] text-sm font-medium text-[var(--ink)] hover:bg-[var(--panel-raised)] disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[hsl(var(--ring))] transition"
        >
          <RefreshCw
            className={`w-4 h-4 ${
              loading || refreshing || reconciling ? "animate-spin settings-spinner" : ""
            }`}
            aria-hidden="true"
          />
          Tải lại trạng thái
        </button>
      </div>

      {/* Main Feature Card */}
      <div className="settings-card shadow-sm p-5 sm:p-6 space-y-4">
        {/* Top Row: Title, info icon, badges, status, toggle */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="inline-flex items-center justify-center w-8 h-8 rounded-lg bg-blue-50 text-blue-600 shrink-0">
                <ShieldCheck className="w-4 h-4" aria-hidden="true" />
              </span>
              <h3
                id={switchLabelId}
                className="text-base sm:text-lg font-semibold text-[var(--ink)]"
              >
                Xác minh câu trả lời (B7)
              </h3>
              <button
                ref={infoTriggerRef}
                type="button"
                onClick={() => setInfoModalOpen(true)}
                data-testid="b7-info-btn"
                aria-label="Xem lưu ý vận hành B7"
                title="Lưu ý vận hành B7"
                className="inline-flex items-center justify-center w-6 h-6 rounded-full text-[var(--ink-soft)] hover:text-[var(--ink)] hover:bg-[var(--panel-raised)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[hsl(var(--ring))] transition"
              >
                <AlertCircle className="w-4 h-4" aria-hidden="true" />
              </button>
              <span
                role="status"
                aria-live="polite"
                data-testid="b7-status-pill"
                className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold border ${statusPillClass}`}
              >
                {(loading || reconciling || (submitting && setting === null)) && (
                  <RefreshCw
                    className="w-3 h-3 animate-spin settings-spinner"
                    aria-hidden="true"
                  />
                )}
                {statusText}
              </span>
            </div>
            <p id={switchDescId} className="text-xs text-[var(--ink-soft)]">
              Mặc định khi khởi động:{" "}
              <span
                data-testid="b7-default-enabled"
                className="font-semibold text-[var(--ink)]"
              >
                {defaultStatusLabel}
              </span>
            </p>
          </div>

          {/* Toggle Switch Control (neutral placeholder when setting === null so screen readers never hear confirmed OFF) */}
          <div className="flex items-center justify-between sm:justify-end gap-3 pt-2 sm:pt-0 border-t sm:border-t-0 border-[hsl(var(--border))] shrink-0">
            <span className="text-xs font-medium text-[var(--ink-soft)] sm:hidden">
              Trạng thái bật/tắt
            </span>
            {setting === null ? (
              <button
                type="button"
                disabled
                aria-disabled="true"
                aria-labelledby={switchLabelId}
                aria-describedby={switchDescId}
                aria-busy={busy}
                data-testid="b7-toggle-switch"
                data-switch-state="unknown"
                className="settings-switch settings-switch-unknown"
              >
                <span className="sr-only">
                  {loading || reconciling
                    ? "Đang tải trạng thái xác minh câu trả lời (chưa xác định)"
                    : submitting
                      ? "Đang cập nhật trạng thái xác minh câu trả lời (chưa xác định)"
                      : "Trạng thái xác minh câu trả lời chưa xác định, chưa thể bật hoặc tắt"}
                </span>
                <span
                  aria-hidden="true"
                  className="settings-switch-thumb settings-switch-thumb-unknown"
                />
              </button>
            ) : (
              <button
                type="button"
                role="switch"
                aria-checked={setting.enabled}
                aria-labelledby={switchLabelId}
                aria-describedby={switchDescId}
                aria-busy={busy}
                disabled={toggleDisabled}
                onClick={handleRequestToggle}
                data-testid="b7-toggle-switch"
                data-switch-state={setting.enabled ? "on" : "off"}
                className={`settings-switch ${
                  setting.enabled ? "settings-switch-on" : "settings-switch-off"
                }`}
              >
                <span className="sr-only">
                  {setting.enabled
                    ? "Tắt xác minh câu trả lời (B7)"
                    : "Bật xác minh câu trả lời (B7)"}
                </span>
                <span
                  aria-hidden="true"
                  className={`settings-switch-thumb ${
                    setting.enabled ? "translate-x-5" : "translate-x-0.5"
                  }`}
                />
              </button>
            )}
          </div>
        </div>

        {/* Loading / Reconciling / Background-PUT Banner */}
        {(loading || reconciling || (submitting && pendingTarget === null)) && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2.5 rounded-lg border border-blue-200 bg-blue-50/80 px-4 py-3 text-sm text-blue-800"
          >
            <RefreshCw
              className="w-4 h-4 shrink-0 animate-spin settings-spinner"
              aria-hidden="true"
            />
            <span>
              {reconciling
                ? "Đang kiểm tra lại trạng thái thực tế từ máy chủ..."
                : submitting && pendingTarget === null
                  ? "Đang chờ hoàn tất yêu cầu cập nhật cấu hình xác minh trước đó..."
                  : "Đang tải trạng thái xác minh thực tế từ máy chủ..."}
            </span>
          </div>
        )}

        {/* Reconciliation Notice after indeterminate PUT outcome (network error / malformed 200) */}
        {reconcileNotice && !error && !loading && !reconciling && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
          >
            <AlertCircle
              className="w-4 h-4 shrink-0 mt-0.5 text-amber-600"
              aria-hidden="true"
            />
            <p className="leading-relaxed">{reconcileNotice}</p>
          </div>
        )}

        {/* Structured Error Banner */}
        {error && !loading && !reconciling && (
          <div
            role="alert"
            className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
          >
            <div className="flex items-start gap-2.5 min-w-0">
              <AlertCircle
                className="w-4 h-4 shrink-0 mt-0.5 text-red-600"
                aria-hidden="true"
              />
              <div className="space-y-0.5 min-w-0">
                <p className="font-medium">{error.message}</p>
                {setting === null && (
                  <p className="text-xs text-red-700/90">
                    Trạng thái hiện tại chưa xác định. Bấm &quot;Tải lại trạng
                    thái&quot; để đồng bộ lại với máy chủ.
                  </p>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={() => void fetchSetting()}
              disabled={busy}
              className="inline-flex items-center justify-center gap-1.5 shrink-0 px-3 py-1.5 rounded-lg border border-red-200 bg-white text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500 transition"
            >
              <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
              Tải lại trạng thái
            </button>
          </div>
        )}

      </div>

      {/* FE08R2-F: Informational modal for B7 operational semantics */}
      <Modal
        open={infoModalOpen}
        onClose={() => setInfoModalOpen(false)}
        title="Thông tin xác minh câu trả lời (B7)"
        maxWidthClass="max-w-lg"
        initialFocusRef={infoCloseBtnRef}
        returnFocusRef={infoTriggerRef}
        footer={
          <button
            ref={infoCloseBtnRef}
            type="button"
            onClick={() => setInfoModalOpen(false)}
            className="px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[hsl(var(--ring))] transition"
          >
            Đóng
          </button>
        }
      >
        <div className="space-y-4 text-sm text-[var(--ink-soft)] leading-relaxed">
          <p className="text-[var(--ink)]">
            Xác minh câu trả lời (B7) là tính năng thử nghiệm kiểm tra nội dung câu
            trả lời dựa trên bằng chứng pháp lý đối với các yêu cầu đủ điều kiện xác minh.
          </p>
          <ul className="list-disc pl-5 space-y-2">
            <li>
              Thay đổi áp dụng cho yêu cầu chat tiếp theo nếu đủ điều kiện xác minh.
            </li>
            <li>
              Yêu cầu đang xử lý giữ nguyên trạng thái cấu hình tại thời điểm bắt đầu.
            </li>
            <li>
              Không thay đổi kết quả xác minh của các hội thoại trước đó.
            </li>
            <li>
              Khi RAG service khởi động lại hoặc tạo lại (restart/recreate), trạng thái
              trở về mặc định khi khởi động ({defaultStatusLabel}).
            </li>
          </ul>
          <p className="text-xs text-[var(--ink-soft)] pt-2 border-t border-[hsl(var(--border))]">
            Phạm vi lưu cấu hình:{" "}
            <span className="font-semibold text-[var(--ink)]">{persistenceLabel}</span>
          </p>
        </div>
      </Modal>

      {/* Reusable FE02 Confirmation Modal */}
      <ConfirmModal
        open={pendingTarget !== null}
        title={
          pendingTarget
            ? "Xác nhận bật xác minh câu trả lời (B7)"
            : "Xác nhận tắt xác minh câu trả lời (B7)"
        }
        confirmText={pendingTarget ? "Bật xác minh" : "Tắt xác minh"}
        cancelText="Hủy"
        loadingText="Đang cập nhật..."
        tone="default"
        initialFocus="cancel"
        loading={submitting}
        onConfirm={handleConfirmToggle}
        onClose={() => {
          if (!submitting) setPendingTarget(null);
        }}
      >
        {pendingTarget !== null && (
          <div className="space-y-2">
            <p>
              {pendingTarget
                ? "Bạn có chắc chắn muốn bật tính năng thử nghiệm Xác minh câu trả lời (B7) không?"
                : "Bạn có chắc chắn muốn tắt tính năng Xác minh câu trả lời (B7) không?"}
            </p>
            <p className="text-xs text-slate-500">
              Thay đổi chỉ áp dụng cho các yêu cầu chat tiếp theo đủ điều kiện xác minh,
              không ảnh hưởng yêu cầu đang chạy hoặc hội thoại cũ, và sẽ trở về mặc định
              khi RAG service khởi động lại.
            </p>
          </div>
        )}
      </ConfirmModal>
    </section>
  );
}
