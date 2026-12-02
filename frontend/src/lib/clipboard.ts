/**
 * Copy plain/Markdown text to the system clipboard with honest success reporting.
 *
 * - Rejects empty / whitespace-only strings.
 * - Uses `navigator.clipboard.writeText` when available; if it rejects (e.g.
 *   permission denied or browser failure), returns `false` rather than
 *   reporting a false positive.
 * - Falls back to a hidden `<textarea>` + `document.execCommand("copy")` only
 *   when the async Clipboard API is unavailable (e.g. non-secure HTTP context).
 */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof text !== "string" || !text.trim()) {
    return false;
  }

  if (
    typeof navigator !== "undefined" &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === "function"
  ) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      return false;
    }
  }

  if (typeof document === "undefined") {
    return false;
  }

  const previouslyFocused =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
  let textarea: HTMLTextAreaElement | null = null;
  try {
    textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.top = "-9999px";
    textarea.style.left = "-9999px";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    return Boolean(document.execCommand("copy"));
  } catch {
    return false;
  } finally {
    if (textarea && textarea.parentNode) {
      textarea.parentNode.removeChild(textarea);
    }
    if (previouslyFocused && previouslyFocused.isConnected) {
      previouslyFocused.focus({ preventScroll: true });
    }
  }
}
