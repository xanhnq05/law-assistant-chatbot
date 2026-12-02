/**
 * Admin B7 runtime verification settings service + lightweight shared PUT coordinator.
 *
 * Contract: ADMIN01 (`FE05_CONTRACT.md`)
 * - Origin: Admin Portal (`http://localhost:5174` via `docApi` same-origin proxy).
 * - Endpoints:
 *   - GET /admin/settings/verification
 *   - PUT /admin/settings/verification  { enabled: boolean }
 * - Never calls port 8080 and never stores B7 state in localStorage.
 * - Shared module-level in-flight PUT coordination guarantees at most one active
 *   PUT across unmount/remount navigation (e.g., browser Back -> Return to Settings)
 *   without introducing an external state framework.
 */
import axios from "axios";

import { docApi } from "@/lib/services";

export interface VerificationState {
  enabled: boolean;
  default_enabled: boolean;
  experimental: boolean;
  persistence: "process" | string;
}

export type VerificationErrorKind =
  | "unauthorized"
  | "forbidden"
  | "validation"
  | "unavailable"
  | "network"
  | "invalid_response"
  | "unknown";

export interface VerificationErrorInfo {
  kind: VerificationErrorKind;
  status?: number;
  message: string;
}

export type SharedPutEvent =
  | { kind: "started"; seq: number; requestedEnabled: boolean }
  | { kind: "succeeded"; seq: number; state: VerificationState }
  | { kind: "needs_reconcile"; seq: number; error: VerificationErrorInfo }
  | { kind: "failed"; seq: number; error: VerificationErrorInfo };

export class InvalidVerificationResponseError extends Error {
  constructor(message = "Phản hồi cấu hình xác minh không hợp lệ.") {
    super(message);
    this.name = "InvalidVerificationResponseError";
  }
}

export function parseVerificationState(data: unknown): VerificationState {
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new InvalidVerificationResponseError();
  }
  const obj = data as Record<string, unknown>;
  if (
    typeof obj.enabled !== "boolean" ||
    typeof obj.default_enabled !== "boolean" ||
    typeof obj.experimental !== "boolean" ||
    typeof obj.persistence !== "string" ||
    obj.persistence.trim().length === 0
  ) {
    throw new InvalidVerificationResponseError();
  }
  return {
    enabled: obj.enabled,
    default_enabled: obj.default_enabled,
    experimental: obj.experimental,
    persistence: obj.persistence.trim(),
  };
}

export function isAbortError(err: unknown): boolean {
  if (axios.isCancel(err)) return true;
  if (err && typeof err === "object") {
    const e = err as { name?: string; code?: string };
    return e.name === "AbortError" || e.name === "CanceledError" || e.code === "ERR_CANCELED";
  }
  return false;
}

export function isIndeterminateMutationError(info: VerificationErrorInfo): boolean {
  if (info.kind === "network" || info.kind === "invalid_response") {
    return true;
  }
  if (info.status === 502 || info.status === 504) {
    return true;
  }
  return false;
}

export function classifyVerificationError(err: unknown): VerificationErrorInfo {
  if (err instanceof InvalidVerificationResponseError) {
    return {
      kind: "invalid_response",
      message: err.message,
    };
  }
  if (axios.isAxiosError(err)) {
    const status = err.response?.status;
    if (status === 401) {
      return {
        kind: "unauthorized",
        status,
        message: "Phiên đăng nhập không hợp lệ.",
      };
    }
    if (status === 403) {
      return {
        kind: "forbidden",
        status,
        message: "Không có quyền Admin.",
      };
    }
    if (status === 422) {
      return {
        kind: "validation",
        status,
        message: "Payload không hợp lệ.",
      };
    }
    if (status === 503) {
      return {
        kind: "unavailable",
        status,
        message: "Chưa thể kết nối cấu hình xác minh.",
      };
    }
    if (!err.response) {
      return {
        kind: "network",
        message: "Mất kết nối mạng khi trao đổi với máy chủ cấu hình xác minh.",
      };
    }
    return {
      kind: "unknown",
      status,
      message: "Không thể tải hoặc cập nhật cấu hình xác minh. Vui lòng thử lại.",
    };
  }
  return {
    kind: "unknown",
    message: "Không thể tải hoặc cập nhật cấu hình xác minh. Vui lòng thử lại.",
  };
}

// ---------------------------------------------------------------------------
// Module-level shared in-flight PUT coordinator (single active PUT per portal)
// ---------------------------------------------------------------------------
let sharedMutationSeq = 0;
let activePutPromise: Promise<void> | null = null;
const mutationListeners = new Set<(event: SharedPutEvent) => void>();

function emitMutationEvent(event: SharedPutEvent) {
  for (const listener of Array.from(mutationListeners)) {
    try {
      listener(event);
    } catch (err) {
      console.error("[verificationSettings] listener error:", err);
    }
  }
}

export function getVerificationMutationSeq(): number {
  return sharedMutationSeq;
}

export function isVerificationPutInFlight(): boolean {
  return activePutPromise !== null;
}

export function subscribeVerificationMutations(
  listener: (event: SharedPutEvent) => void
): () => void {
  mutationListeners.add(listener);
  return () => {
    mutationListeners.delete(listener);
  };
}

export const verificationSettingsService = {
  async get(signal?: AbortSignal): Promise<VerificationState> {
    const { data } = await docApi.get<unknown>("/admin/settings/verification", {
      signal,
    });
    return parseVerificationState(data);
  },

  async update(enabled: boolean): Promise<VerificationState> {
    const { data } = await docApi.put<unknown>(
      "/admin/settings/verification",
      { enabled: Boolean(enabled) },
      {
        headers: { "Content-Type": "application/json" },
      }
    );
    return parseVerificationState(data);
  },

  /**
   * Single-flight shared PUT across component mounts.
   * Returns `false` immediately if another PUT is already in flight.
   */
  submitUpdate(enabled: boolean): boolean {
    if (activePutPromise !== null) {
      return false;
    }

    const startSeq = ++sharedMutationSeq;
    emitMutationEvent({
      kind: "started",
      seq: startSeq,
      requestedEnabled: Boolean(enabled),
    });

    const task = (async () => {
      try {
        const confirmed = await verificationSettingsService.update(enabled);
        const doneSeq = ++sharedMutationSeq;
        activePutPromise = null;
        emitMutationEvent({
          kind: "succeeded",
          seq: doneSeq,
          state: confirmed,
        });
      } catch (err) {
        const doneSeq = ++sharedMutationSeq;
        activePutPromise = null;
        const classified = classifyVerificationError(err);
        if (isIndeterminateMutationError(classified)) {
          emitMutationEvent({
            kind: "needs_reconcile",
            seq: doneSeq,
            error: classified,
          });
        } else {
          emitMutationEvent({
            kind: "failed",
            seq: doneSeq,
            error: classified,
          });
        }
      }
    })();

    activePutPromise = task;
    return true;
  },
};
