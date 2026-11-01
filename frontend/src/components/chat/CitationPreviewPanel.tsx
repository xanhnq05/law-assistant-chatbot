/**
 * CitationPreviewPanel — Slide-in panel bên phải hiển thị chi tiết citation.
 */

import { FileText, X, Calendar, Building2, Hash, BookOpen, AlertCircle, Percent } from "lucide-react";
import { useCitation } from "./CitationContext";

export function CitationPreviewPanel() {
  const { active, close } = useCitation();
  const isOpen = active !== null;

  return (
    <>
      {isOpen && (
        <div
          className="citation-panel-backdrop"
          onClick={close}
          aria-hidden="true"
        />
      )}

      <aside
        className={`citation-preview-panel ${isOpen ? "open" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-hidden={!isOpen}
      >
        {active && (
          <div className="cpp-inner">
            <div className="cpp-header">
              <div className="cpp-title-wrap">
                <span className="cpp-index-badge">[{active.index}]</span>
                <h3 className="cpp-title">
                  {active.law_title || active.citation || "Nguồn trích dẫn"}
                </h3>
              </div>
              <button
                type="button"
                className="cpp-close-btn"
                onClick={close}
                aria-label="Đóng"
                title="Đóng (Esc)"
              >
                <X width={18} height={18} />
              </button>
            </div>

            <div className="cpp-meta">
              {active.law_document_type && (
                <div className="cpp-meta-item">
                  <FileText width={13} height={13} />
                  <span className="cpp-meta-label">Loại văn bản:</span>
                  <span className="cpp-meta-value">
                    {active.law_document_type}
                    {active.law_document_number && ` ${active.law_document_number}`}
                  </span>
                </div>
              )}
              {active.law_issuing_authority && (
                <div className="cpp-meta-item">
                  <Building2 width={13} height={13} />
                  <span className="cpp-meta-label">Cơ quan ban hành:</span>
                  <span className="cpp-meta-value">{active.law_issuing_authority}</span>
                </div>
              )}
              {active.law_date_enacted && (
                <div className="cpp-meta-item">
                  <Calendar width={13} height={13} />
                  <span className="cpp-meta-label">Ngày ban hành:</span>
                  <span className="cpp-meta-value">{active.law_date_enacted}</span>
                </div>
              )}
              {active.law_date_effective && (
                <div className="cpp-meta-item">
                  <Calendar width={13} height={13} />
                  <span className="cpp-meta-label">Ngày có hiệu lực:</span>
                  <span className="cpp-meta-value">{active.law_date_effective}</span>
                </div>
              )}
              {active.chapter_number && (
                <div className="cpp-meta-item">
                  <BookOpen width={13} height={13} />
                  <span className="cpp-meta-label">Chương:</span>
                  <span className="cpp-meta-value">
                    Chương {active.chapter_number}
                    {active.chapter_title && ` — ${active.chapter_title}`}
                  </span>
                </div>
              )}
              {active.article_number && (
                <div className="cpp-meta-item">
                  <Hash width={13} height={13} />
                  <span className="cpp-meta-label">Điều:</span>
                  <span className="cpp-meta-value">
                    Điều {active.article_number}
                    {active.article_title && ` — ${active.article_title}`}
                  </span>
                </div>
              )}
              {active.clause_number && (
                <div className="cpp-meta-item">
                  <Hash width={13} height={13} />
                  <span className="cpp-meta-label">Khoản:</span>
                  <span className="cpp-meta-value">Khoản {active.clause_number}</span>
                </div>
              )}
              {typeof active.score === "number" && (
                <div className="cpp-meta-item">
                  <Percent width={13} height={13} />
                  <span className="cpp-meta-label">Độ liên quan:</span>
                  <span className="cpp-meta-value">
                    {(active.score * 100).toFixed(1)}%
                  </span>
                </div>
              )}
            </div>

            <div className="cpp-body">
              <div className="cpp-body-label">
                <FileText width={13} height={13} />
                <span>Nội dung văn bản</span>
              </div>
              <div className="cpp-body-content">
                {active.context_block || "(Không có nội dung)"}
              </div>
            </div>

            {Array.isArray(active.related_amendments) &&
              active.related_amendments.length > 0 && (
                <div className="cpp-amendments">
                  <div className="cpp-amendments-label">
                    <AlertCircle width={13} height={13} />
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

            <div className="cpp-footer">
              <span className="cpp-footer-label">Citation:</span>
              <code>{active.citation}</code>
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
