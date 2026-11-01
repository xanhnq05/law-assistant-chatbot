/**
 * CitationContext — Global state cho citation preview panel.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export interface CitationSource {
  index: number;
  citation: string;
  context_block: string;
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

interface CitationContextValue {
  active: CitationSource | null;
  hovered: number | null;
  open: (citation: CitationSource) => void;
  close: () => void;
  setHovered: (index: number | null) => void;
}

const CitationContext = createContext<CitationContextValue | null>(null);

export function CitationProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<CitationSource | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);

  const open = useCallback((citation: CitationSource) => {
    setActive(citation);
  }, []);

  const close = useCallback(() => {
    setActive(null);
  }, []);

  // Lắng nghe global event từ ChatPage (source-pill click + ESC fallback)
  useEffect(() => {
    const onOpen = (e: Event) => {
      const detail = (e as CustomEvent<CitationSource>).detail;
      if (detail) setActive(detail);
    };
    const onClose = () => setActive(null);
    window.addEventListener("open-citation", onOpen as EventListener);
    window.addEventListener("close-citation", onClose);
    return () => {
      window.removeEventListener("open-citation", onOpen as EventListener);
      window.removeEventListener("close-citation", onClose);
    };
  }, []);

  // ESC để đóng panel
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setActive(null);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [active]);

  const value = useMemo(
    () => ({ active, hovered, open, close, setHovered }),
    [active, hovered, open, close]
  );

  return (
    <CitationContext.Provider value={value}>
      {children}
    </CitationContext.Provider>
  );
}

export function useCitation() {
  const ctx = useContext(CitationContext);
  if (!ctx) {
    throw new Error("useCitation must be used within CitationProvider");
  }
  return ctx;
}
