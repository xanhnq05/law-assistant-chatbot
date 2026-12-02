/**
 * FE08 / FE08R — Admin Portal Theme Engine (`default` | `light` | `dark`).
 *
 * - Default = existing Admin Portal appearance (NOT OS prefers-color-scheme).
 * - `currentTheme` is the single runtime source of truth for the active session.
 * - Persists independently in localStorage under `tlpl_admin_theme`.
 * - Invalid values or unavailable localStorage safely fall back to `default` on init,
 *   while still permitting in-session theme switching without resets on mount.
 * - Never sends network requests (never calls verification PUT API).
 */
import { useCallback, useSyncExternalStore } from "react";

export type ThemeMode = "default" | "light" | "dark";

export const ADMIN_THEME_STORAGE_KEY = "tlpl_admin_theme";
export const VALID_THEME_MODES: readonly ThemeMode[] = ["default", "light", "dark"];

export function parseThemeMode(raw: unknown): ThemeMode {
  if (raw === "default" || raw === "light" || raw === "dark") {
    return raw;
  }
  return "default";
}

export function readStoredTheme(storage?: Pick<Storage, "getItem"> | null): ThemeMode {
  try {
    const store =
      storage !== undefined
        ? storage
        : typeof window !== "undefined"
          ? window.localStorage
          : null;
    if (!store) return "default";
    return parseThemeMode(store.getItem(ADMIN_THEME_STORAGE_KEY));
  } catch {
    return "default";
  }
}

export function writeStoredTheme(
  mode: ThemeMode,
  storage?: Pick<Storage, "setItem"> | null
): void {
  try {
    const store =
      storage !== undefined
        ? storage
        : typeof window !== "undefined"
          ? window.localStorage
          : null;
    if (!store) return;
    store.setItem(ADMIN_THEME_STORAGE_KEY, mode);
  } catch {
    // Ignore SecurityError / QuotaExceededError — in-memory theme remains active
  }
}

export function applyThemeToDocument(mode: ThemeMode): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.setAttribute("data-theme", mode);
  root.classList.toggle("dark", mode === "dark");
  // Admin Default (Navy/Gold) & Dark (Charcoal) use dark color-scheme; Light uses light
  root.style.colorScheme = mode === "light" ? "light" : "dark";
}

// Single runtime source of truth for the current session; localStorage is only for init/persistence
let currentTheme: ThemeMode = readStoredTheme();
const listeners = new Set<() => void>();
let storageListenerAttached = false;

// Ensure document attribute matches on module load
applyThemeToDocument(currentTheme);

function emitChange(): void {
  for (const listener of Array.from(listeners)) {
    listener();
  }
}

function handleStorageEvent(e: StorageEvent): void {
  if (e.key !== null && e.key !== ADMIN_THEME_STORAGE_KEY) return;
  const next = parseThemeMode(e.newValue);
  if (next === currentTheme) return;
  currentTheme = next;
  applyThemeToDocument(next);
  emitChange();
}

function attachStorageListener(): void {
  if (storageListenerAttached || typeof window === "undefined") return;
  if (typeof window.addEventListener !== "function") return;
  window.addEventListener("storage", handleStorageEvent);
  storageListenerAttached = true;
}

function detachStorageListener(): void {
  if (!storageListenerAttached || typeof window === "undefined") return;
  if (typeof window.removeEventListener !== "function") return;
  window.removeEventListener("storage", handleStorageEvent);
  storageListenerAttached = false;
}

export function getCurrentTheme(): ThemeMode {
  return currentTheme;
}

function getServerSnapshot(): ThemeMode {
  return currentTheme;
}

export function subscribeTheme(listener: () => void): () => void {
  listeners.add(listener);
  attachStorageListener();
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      detachStorageListener();
    }
  };
}

export function setAppTheme(next: ThemeMode): void {
  const safe = parseThemeMode(next);
  const changed = safe !== currentTheme;
  currentTheme = safe;
  applyThemeToDocument(safe);
  writeStoredTheme(safe);
  if (changed) {
    emitChange();
  }
}

export function useTheme() {
  const theme = useSyncExternalStore(
    subscribeTheme,
    getCurrentTheme,
    getServerSnapshot
  );

  const setTheme = useCallback((mode: ThemeMode) => {
    setAppTheme(mode);
  }, []);

  return { theme, setTheme };
}
