/**
 * Admin SPA — multi-service axios with centralized FE09 401 session-expiry handling.
 *
 * - AUTH_SERVICE_URL: /auth/demo/login, /auth/me, /auth/logout
 * - DOCUMENT_SERVICE_URL: /admin/* (yêu cầu JWT + role=admin)
 *
 * Token lưu riêng trong localStorage("adminToken") để không lẫn với user SPA.
 * Mọi request có Bearer token đều gắn `_sessionGeneration` tại thời điểm gửi đi
 * để phản hồi 401 đến muộn từ phiên cũ không thể đăng xuất phiên mới.
 */
import axios, {
  AxiosError,
  type AxiosRequestConfig,
  type InternalAxiosRequestConfig,
} from "axios";

import {
  getAdminSessionGeneration,
  isNonSessionAuthEndpoint,
  notifyAdminUnauthorized,
  readStoredAdminToken,
} from "@/lib/adminSession";

export const USE_GATEWAY = import.meta.env.VITE_USE_GATEWAY === "true";

function resolveDevUrl(envValue: string | undefined, fallback: string): string {
  if (envValue !== undefined) return envValue.trim().replace(/\/+$/, "");
  return fallback;
}

const AUTH_SERVICE_URL =
  import.meta.env.VITE_USE_GATEWAY === "true"
    ? ""
    : resolveDevUrl(
        import.meta.env.VITE_AUTH_SERVICE_URL,
        import.meta.env.DEV ? "http://localhost:8001" : ""
      );
const DOCUMENT_SERVICE_URL =
  import.meta.env.VITE_USE_GATEWAY === "true"
    ? ""
    : resolveDevUrl(
        import.meta.env.VITE_DOCUMENT_SERVICE_URL,
        import.meta.env.DEV ? "http://localhost:8004" : ""
      );
const DOCUMENT_GATEWAY_URL =
  import.meta.env.VITE_USE_GATEWAY === "true"
    ? ""
    : resolveDevUrl(
        import.meta.env.VITE_DOCUMENT_DOWNLOAD_GATEWAY_URL,
        import.meta.env.DEV ? "http://localhost:8080" : ""
      );

export { AUTH_SERVICE_URL, DOCUMENT_SERVICE_URL, DOCUMENT_GATEWAY_URL };

export interface AdminRequestConfig extends AxiosRequestConfig {
  _sessionGeneration?: number;
  _hadAuthToken?: boolean;
  _skipSessionExpiryHandling?: boolean;
}

type InternalAdminRequestConfig = InternalAxiosRequestConfig & {
  _sessionGeneration?: number;
  _hadAuthToken?: boolean;
  _skipSessionExpiryHandling?: boolean;
};

function createInstance(baseURL: string) {
  return axios.create({
    baseURL,
    withCredentials: true,
    headers: { "Content-Type": "application/json" },
    timeout: 60000, // upload PDF/DOCX cần timeout dài hơn
  });
}

function attachAdminAuthHeader(config: InternalAdminRequestConfig) {
  const token = readStoredAdminToken();
  config._sessionGeneration = getAdminSessionGeneration();
  config._hadAuthToken = Boolean(token);
  if (token && config.headers) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
}

function handleAdminResponseError(error: AxiosError) {
  const status = error.response?.status;
  const cfg = error.config as InternalAdminRequestConfig | undefined;

  if (
    status === 401 &&
    cfg &&
    !cfg._skipSessionExpiryHandling &&
    cfg._hadAuthToken &&
    !isNonSessionAuthEndpoint(cfg.url)
  ) {
    const requestGeneration =
      typeof cfg._sessionGeneration === "number"
        ? cfg._sessionGeneration
        : getAdminSessionGeneration();
    notifyAdminUnauthorized({
      requestGeneration,
      url: cfg.url,
    });
  }

  return Promise.reject(error);
}

// ----------------------------------------------------------------
// AUTH (verify JWT & demo login)
// ----------------------------------------------------------------
const authInstance = createInstance(AUTH_SERVICE_URL);
authInstance.interceptors.request.use(attachAdminAuthHeader);
authInstance.interceptors.response.use((r) => r, handleAdminResponseError);

// ----------------------------------------------------------------
// DOCUMENT-SERVICE (admin-only)
// ----------------------------------------------------------------
const docInstance = createInstance(DOCUMENT_SERVICE_URL);
docInstance.interceptors.request.use(attachAdminAuthHeader);
docInstance.interceptors.response.use((r) => r, handleAdminResponseError);

export const authApi = authInstance;
export const docApi = docInstance;
