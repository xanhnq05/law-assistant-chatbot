/**
 * CitationPreviewPanel — Slide-in panel bên phải hiển thị chi tiết nguồn trích dẫn.
 * Tuân thủ DATA02C FE06_CONTRACT:
 *  - Legal-content-first: tiêu đề, metadata pháp lý, vai trò/trạng thái trích dẫn,
 *    trạng thái đối chiếu nguồn, đoạn căn cứ pháp luật (`context_block`), sau đó mới tới
 *    khối "Chi tiết kỹ thuật" (mặc định thu gọn).
 *  - Không hiển thị "Độ liên quan" theo `score * 100%`, không progress bar.
 *  - `source_artifact` luôn là plain text / code locator, không phải link tải file.
 *  - `MISMATCH` luôn hiện cảnh báo rõ ràng ngay đầu panel.
 */

import { useEffect, useId, useRef, useState } from "react";
import {
  FileText,
  X,
  Calendar,
  Building2,
  Hash,
  BookOpen,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  HelpCircle,
  Info,
  ChevronDown,
  ChevronUp,
  Database,
  ShieldAlert,
} from "lucide-react";
import {
  cleanChapterTitleDisplay,
  formatCitedState,
  formatContextBlock,
  formatEvidenceRole,
  formatRawScoreValue,
  formatScoreDetails,
  formatSourceVerification,
  isFiniteScoreNumber,
} from "../../lib/citation";
import { useCitation } from "./CitationContext";

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function getVisibleFocusables(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (el) => el.offsetParent !== null
  );
}

function CitationDocument({ context }: { context: string }) {
  const { notice, title, content } = formatContextBlock(context);
  const showArticle = Boolean(title || content.length > 0 || !notice);

  return (
    <>
      {notice && (
        <p className="cpp-notice">
          <AlertCircle width={15} height={15} aria-hidden="true" />
          <span>{notice}</span>
        </p>
      )}
      {showArticle && (
        <article className="cpp-document">
          {title && <h5 className="cpp-document-title">{title}</h5>}
          {content.map(({ kind, label, text }, i) => (
            <p key={i} className={`cpp-document-${kind}`}>
              {label && <strong>{label}</strong>}
              {kind === "point" ? <span>{text}</span> : text}
            </p>
          ))}
          {!notice && !title && content.length === 0 && (
            <p>(Không có nội dung đoạn trích)</p>
          )}
        </article>
      )}
    </>
  );
}

export function CitationPreviewPanel() {
  const { active, close } = useCitation();
  const isOpen = active !== null;
  const titleId = useId();
  const panelRef = useRef<HTMLElement | null>(null);

  const activeKey = active
    ? `${active.messageId ?? ""}:${active.index ?? ""}:${active.source_provenance?.raw_node_id ?? ""}:${active.citation}`
    : "closed";

  // Make background siblings inert while modal dialog is open so keyboard/AT focus
  // cannot escape to background controls, while preserving pre-existing inert states.
  useEffect(() => {
    if (!isOpen) return;
    const panel = panelRef.current;
    const parent = panel?.parentElement;
    if (!panel || !parent) return;

    const modified: HTMLElement[] = [];
    for (const child of Array.from(parent.children)) {
      if (!(child instanceof HTMLElement)) continue;
      if (child === panel || child.classList.contains("citation-panel-backdrop")) continue;
      if (!child.inert) {
        child.inert = true;
        modified.push(child);
      }
    }

    return () => {
      for (const el of modified) {
        el.inert = false;
      }
    };
  }, [isOpen]);

  // Modal focus trap (Tab / Shift+Tab) and stray focusin containment while open
  useEffect(() => {
    if (!isOpen) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const panel = panelRef.current;
      if (!panel) return;

      const focusables = getVisibleFocusables(panel);
      if (focusables.length === 0) {
        e.preventDefault();
        panel.focus();
        return;
      }

      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const current = document.activeElement;

      if (!panel.contains(current)) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      } else if (e.shiftKey && current === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && current === last) {
        e.preventDefault();
        first.focus();
      }
    };

    const handleFocusIn = (e: FocusEvent) => {
      const panel = panelRef.current;
      if (!panel) return;
      const target = e.target;
      if (target instanceof Node && !panel.contains(target)) {
        const focusables = getVisibleFocusables(panel);
        (focusables[0] ?? panel).focus();
      }
    };

    window.addEventListener("keydown", handleKeyDown, true);
    document.addEventListener("focusin", handleFocusIn, true);
    return () => {
      window.removeEventListener("keydown", handleKeyDown, true);
      document.removeEventListener("focusin", handleFocusIn, true);
    };
  }, [isOpen]);

  return (
    <>
      {isOpen && (
        <div
          className="citation-panel-backdrop"
          onClick={() => close({ restoreFocus: true })}
          aria-hidden="true"
        />
      )}

      <aside
        ref={panelRef}
        className={`citation-preview-panel ${isOpen ? "open" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-hidden={!isOpen}
        aria-labelledby={isOpen ? titleId : undefined}
        tabIndex={-1}
      >
        {active && (
          <CitationPreviewPanelBody
            key={activeKey}
            active={active}
            titleId={titleId}
            onClose={() => close({ restoreFocus: true })}
          />
        )}
      </aside>
    </>
  );
}

function CitationPreviewPanelBody({
  active,
  titleId,
  onClose,
}: {
  active: NonNullable<ReturnType<typeof useCitation>["active"]>;
  titleId: string;
  onClose: () => void;
}) {
  const infoBoxId = useId();
  const techPanelId = useId();
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const [infoOpen, setInfoOpen] = useState(false);
  const [techOpen, setTechOpen] = useState(false);

  // Focus close button & reset scroll position when opening / switching source
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = 0;
    }
    if (closeBtnRef.current) {
      closeBtnRef.current.focus();
      if (
        typeof window !== "undefined" &&
        typeof window.requestAnimationFrame === "function" &&
        document.activeElement !== closeBtnRef.current
      ) {
        window.requestAnimationFrame(() => {
          closeBtnRef.current?.focus();
        });
      }
    }
  }, [active]);

  const citedDisplay = formatCitedState(active.cited_in_answer);
  const roleDisplay = formatEvidenceRole(active.evidence_role);
  const scoreDisplay = formatScoreDetails(active.score_details);
  const verificationDisplay = formatSourceVerification(active.source_verification);
  const chapterTitleClean = cleanChapterTitleDisplay(
    active.chapter_title,
    active.chapter_number
  );
  const provenance = active.source_provenance ?? null;

  const hasProvenanceFields = Boolean(
    provenance &&
      (provenance.source_version !== undefined ||
        provenance.source_json_sha256 ||
        provenance.source_doc_sha256 ||
        provenance.source_artifact ||
        provenance.raw_node_id)
  );

  const hasLegacyRawScore = Boolean(
    !active.score_details && isFiniteScoreNumber(active.score)
  );

  return (
          <div className="cpp-inner">
            <div className="cpp-header">
              <div className="cpp-title-wrap">
                {active.index !== null && (
                  <span className="cpp-index-badge">[{active.index}]</span>
                )}
                <h3 className="cpp-title" id={titleId}>
                  {active.law_title || active.citation || "Nguồn trích dẫn"}
                </h3>
              </div>
              <button
                ref={closeBtnRef}
                type="button"
                className="cpp-close-btn"
                onClick={onClose}
                aria-label="Đóng"
                title="Đóng (Esc)"
              >
                <X width={18} height={18} />
              </button>
            </div>

            <div className="cpp-scroll" ref={scrollRef}>
              {/* ── Top-level prominent MISMATCH warning (FE06-E) ─────────── */}
              {verificationDisplay.kind === "mismatch" && (
                <div className="cpp-mismatch-alert" role="alert">
                  <AlertTriangle width={16} height={16} aria-hidden="true" />
                  <div className="cpp-mismatch-content">
                    <strong>{verificationDisplay.label}</strong>
                    <p>{verificationDisplay.explanation}</p>
                    {verificationDisplay.reasonLabel && (
                      <p className="cpp-mismatch-reason">
                        {verificationDisplay.reasonLabel}
                      </p>
                    )}
                  </div>
                </div>
              )}

              {/* ── Compact role, cited state & source verification row ───── */}
              <div className="cpp-status-bar">
                <div className="cpp-status-chips">
                  <span
                    className={`cpp-status-chip role-${roleDisplay.role}`}
                    title="Vai trò của nguồn trong truy xuất"
                  >
                    {roleDisplay.label}
                  </span>
                  <span
                    className={`cpp-status-chip cited-${citedDisplay.state}`}
                    title="Trạng thái xuất hiện marker trích dẫn trong câu trả lời"
                  >
                    {citedDisplay.label}
                  </span>
                  <span
                    className={`cpp-verify-pill kind-${verificationDisplay.kind}`}
                    data-source-verification={verificationDisplay.kind}
                  >
                    {verificationDisplay.kind === "verified" ? (
                      <CheckCircle2 width={13} height={13} aria-hidden="true" />
                    ) : verificationDisplay.kind === "mismatch" ? (
                      <ShieldAlert width={13} height={13} aria-hidden="true" />
                    ) : (
                      <HelpCircle width={13} height={13} aria-hidden="true" />
                    )}
                    <span>{verificationDisplay.label}</span>
                  </span>
                  <button
                    type="button"
                    className="cpp-info-btn"
                    aria-expanded={infoOpen}
                    aria-controls={infoBoxId}
                    aria-label="Giải thích trạng thái nguồn và đối chiếu"
                    title="Giải thích trạng thái nguồn và đối chiếu"
                    onClick={() => setInfoOpen((prev) => !prev)}
                  >
                    <Info width={13} height={13} aria-hidden="true" />
                  </button>
                </div>

                {infoOpen && (
                  <div id={infoBoxId} className="cpp-info-box" role="note">
                    <p>
                      <strong>Đối chiếu nguồn:</strong> {verificationDisplay.explanation}
                    </p>
                    {verificationDisplay.reasonLabel && (
                      <p className="cpp-info-sub">{verificationDisplay.reasonLabel}</p>
                    )}
                    <p>
                      <strong>Vai trò &amp; trạng thái trích dẫn:</strong> &ldquo;{roleDisplay.label}&rdquo;
                      phản ánh vai trò truy xuất, độc lập với việc câu trả lời có gắn ký hiệu
                      trích dẫn hay không (&ldquo;{citedDisplay.label}&rdquo;).
                    </p>
                  </div>
                )}
              </div>

              {/* ── Legal metadata (FE06-B) ──────────────────────────────── */}
              <div className="cpp-meta">
                {(active.law_document_type || active.law_document_number) && (
                  <div className="cpp-meta-item">
                    <FileText width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">
                      {active.law_document_type ? "Loại văn bản:" : "Số hiệu:"}
                    </span>
                    <span className="cpp-meta-value">
                      {[active.law_document_type, active.law_document_number]
                        .filter(Boolean)
                        .join(" ")}
                    </span>
                  </div>
                )}
                {active.law_issuing_authority && (
                  <div className="cpp-meta-item">
                    <Building2 width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Cơ quan ban hành:</span>
                    <span className="cpp-meta-value">{active.law_issuing_authority}</span>
                  </div>
                )}
                {active.law_date_enacted && (
                  <div className="cpp-meta-item">
                    <Calendar width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Ngày ban hành:</span>
                    <span className="cpp-meta-value">{active.law_date_enacted}</span>
                  </div>
                )}
                {active.law_date_effective && (
                  <div className="cpp-meta-item">
                    <Calendar width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Ngày có hiệu lực:</span>
                    <span className="cpp-meta-value">{active.law_date_effective}</span>
                  </div>
                )}
                {(active.chapter_number || chapterTitleClean) && (
                  <div className="cpp-meta-item">
                    <BookOpen width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Chương:</span>
                    <span className="cpp-meta-value">
                      {active.chapter_number ? `Chương ${active.chapter_number}` : ""}
                      {active.chapter_number && chapterTitleClean ? " — " : ""}
                      {chapterTitleClean || ""}
                    </span>
                  </div>
                )}
                {active.article_number && (
                  <div className="cpp-meta-item">
                    <Hash width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Điều:</span>
                    <span className="cpp-meta-value">
                      Điều {active.article_number}
                      {active.article_title && ` — ${active.article_title}`}
                    </span>
                  </div>
                )}
                {active.clause_number && (
                  <div className="cpp-meta-item">
                    <Hash width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Khoản:</span>
                    <span className="cpp-meta-value">Khoản {active.clause_number}</span>
                  </div>
                )}
                {active.point_number && (
                  <div className="cpp-meta-item">
                    <Hash width={13} height={13} aria-hidden="true" />
                    <span className="cpp-meta-label">Điểm:</span>
                    <span className="cpp-meta-value">Điểm {active.point_number}</span>
                  </div>
                )}
              </div>

              {/* ── Primary content: context_block verbatim (NOT "Toàn văn") ── */}
              <section className="cpp-body">
                <h4 className="cpp-body-label">Đoạn căn cứ pháp luật</h4>
                <CitationDocument context={active.context_block || ""} />
              </section>

              {/* ── Related amendments (if present) ──────────────────────── */}
              {Array.isArray(active.related_amendments) &&
                active.related_amendments.length > 0 && (
                  <div className="cpp-amendments">
                    <div className="cpp-amendments-label">
                      <AlertCircle width={13} height={13} aria-hidden="true" />
                      <span>Quan hệ sửa đổi / thay thế</span>
                    </div>
                    <ul>
                      {active.related_amendments.map((rel, i) => (
                        <li key={i}>
                          <strong>
                            {(rel as Record<string, string>).type || "Liên quan"}
                          </strong>
                          : {(rel as Record<string, string>).target_label}{" "}
                          {(rel as Record<string, string>).target_number}
                          {(rel as Record<string, string>).reason && (
                            <em> — {(rel as Record<string, string>).reason}</em>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

              {/* ── Collapsible Technical Details (collapsed by default) ─── */}
              <section className="cpp-tech-section" aria-label="Chi tiết kỹ thuật">
                <button
                  type="button"
                  className="cpp-tech-toggle"
                  aria-expanded={techOpen}
                  aria-controls={techPanelId}
                  onClick={() => setTechOpen((prev) => !prev)}
                >
                  <span className="cpp-tech-toggle-left">
                    <Database width={13} height={13} aria-hidden="true" />
                    <span>Chi tiết kỹ thuật</span>
                    <span className="cpp-tech-origin-hint">{scoreDisplay.originLabel}</span>
                  </span>
                  {techOpen ? (
                    <ChevronUp width={15} height={15} aria-hidden="true" />
                  ) : (
                    <ChevronDown width={15} height={15} aria-hidden="true" />
                  )}
                </button>

                {techOpen && (
                  <div id={techPanelId} className="cpp-tech-body">
                    {/* Score details (FE06-D: raw values by origin, NO %, NO progress bar) */}
                    <div className="cpp-tech-block">
                      <h5 className="cpp-tech-heading">Điểm truy xuất</h5>
                      <dl className="cpp-tech-kv">
                        <div className="cpp-tech-row">
                          <dt>Nguồn điểm</dt>
                          <dd>{scoreDisplay.originLabel}</dd>
                        </div>
                        {scoreDisplay.statusText && (
                          <div className="cpp-tech-row">
                            <dt>Trạng thái</dt>
                            <dd>{scoreDisplay.statusText}</dd>
                          </div>
                        )}
                        {scoreDisplay.rows.map((row) => (
                          <div className="cpp-tech-row" key={row.key}>
                            <dt>{row.label}</dt>
                            <dd>
                              <code>{row.formatted}</code>
                            </dd>
                          </div>
                        ))}
                        {hasLegacyRawScore && isFiniteScoreNumber(active.score) && (
                          <div className="cpp-tech-row">
                            <dt>Điểm thô (bản ghi cũ)</dt>
                            <dd>
                              <code>{formatRawScoreValue(active.score)}</code>
                            </dd>
                          </div>
                        )}
                      </dl>
                      {scoreDisplay.note && (
                        <p className="cpp-tech-note">{scoreDisplay.note}</p>
                      )}
                    </div>

                    {/* Source provenance & verification details (FE06-E) */}
                    <div className="cpp-tech-block">
                      <h5 className="cpp-tech-heading">Xuất xứ &amp; đối chiếu nguồn</h5>
                      {hasProvenanceFields || verificationDisplay.rawReason ? (
                        <dl className="cpp-tech-kv">
                          {provenance && (
                            <>
                              <div className="cpp-tech-row">
                                <dt>Phiên bản nguồn</dt>
                                <dd>
                                  {provenance.source_version ? (
                                    <code className="cpp-tech-code-wrap">
                                      {provenance.source_version}
                                    </code>
                                  ) : (
                                    <span className="cpp-tech-muted">Chưa có phiên bản</span>
                                  )}
                                </dd>
                              </div>
                              {provenance.source_json_sha256 && (
                                <div className="cpp-tech-row">
                                  <dt>SHA-256 JSON nguồn</dt>
                                  <dd>
                                    <code className="cpp-tech-code-wrap">
                                      {provenance.source_json_sha256}
                                    </code>
                                  </dd>
                                </div>
                              )}
                              {!provenance.source_json_sha256 &&
                                provenance.source_doc_sha256 && (
                                  <div className="cpp-tech-row">
                                    <dt>SHA-256 văn bản (cũ)</dt>
                                    <dd>
                                      <code className="cpp-tech-code-wrap">
                                        {provenance.source_doc_sha256}
                                      </code>
                                    </dd>
                                  </div>
                                )}
                              {provenance.source_artifact && (
                                <div className="cpp-tech-row">
                                  <dt>Định vị artifact</dt>
                                  <dd>
                                    <code className="cpp-tech-code-wrap">
                                      {provenance.source_artifact}
                                    </code>
                                  </dd>
                                </div>
                              )}
                              {provenance.raw_node_id && (
                                <div className="cpp-tech-row">
                                  <dt>Mã nút gốc</dt>
                                  <dd>
                                    <code className="cpp-tech-code-wrap">
                                      {provenance.raw_node_id}
                                    </code>
                                  </dd>
                                </div>
                              )}
                            </>
                          )}
                          {verificationDisplay.rawReason && (
                            <div className="cpp-tech-row">
                              <dt>Lý do đối chiếu</dt>
                              <dd>
                                <span>{verificationDisplay.reasonLabel}</span>
                                <code className="cpp-tech-reason-code">
                                  {verificationDisplay.rawReason}
                                </code>
                              </dd>
                            </div>
                          )}
                        </dl>
                      ) : (
                        <p className="cpp-tech-note">
                          Chưa có dữ liệu xuất xứ kỹ thuật cho bản ghi này.
                        </p>
                      )}
                    </div>
                  </div>
                )}
              </section>
            </div>

            {active.citation && (
              <div className="cpp-footer">
                <span className="cpp-footer-label">Citation:</span>
                <code>{active.citation}</code>
              </div>
            )}
          </div>
  );
}
