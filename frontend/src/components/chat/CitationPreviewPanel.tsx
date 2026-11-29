/**
 * CitationPreviewPanel — Slide-in panel bên phải hiển thị chi tiết citation.
 */

import { useId } from "react";
import { FileText, X, Calendar, Building2, Hash, BookOpen, AlertCircle, Percent } from "lucide-react";
import { useCitation } from "./CitationContext";

interface DocumentLine {
  kind: "heading" | "clause" | "point" | "metadata" | "paragraph";
  label?: string;
  text: string;
}

const documentTitlePattern = /^(?:Nguồn:\s*)?(?:Bộ luật|Luật|Nghị định|Thông tư|Nghị quyết|Pháp lệnh|Quyết định|Văn bản)(?=[\s:–—-]|$)/iu;

function formatContextBlock(context: string) {
  const lines = context.trim().split(/\r\n?|\n/);
  const notice = lines[0].match(/^\[([^[\]]*\p{L}[^[\]]*)\]$/u)?.[1];
  const firstContent = lines.findIndex((line, index) => (!notice || index > 0) && line.trim());
  if (firstContent < 0) return { notice, title: undefined, content: [] };

  const documentName = lines[firstContent].trim();
  const title = documentTitlePattern.test(documentName) ? documentName : undefined;
  const content: DocumentLine[] = [];
  let afterBlank = true;

  for (const rawLine of lines.slice(firstContent + (title ? 1 : 0))) {
    const line = rawLine.trim();
    if (!line) {
      afterBlank = true;
      continue;
    }

    const point = line.match(/^([a-zđ]{1,2}\))\s*(.*)$/iu);
    const article = line.match(/^(Điều\s+\d+[a-z]?(?:[.:]|(?=\s|$)))(.*)$/iu);
    const clause = line.match(/^(Khoản\s+\d+[a-z]?(?:,\s*điểm\s+[a-zđ]{1,2})?(?:[.:]|(?=\s|$))|\d+[a-z]?\.(?=\s|$))(.*)$/iu);
    if (point) {
      content.push({ kind: "point", label: point[1], text: point[2] });
    } else if (article) {
      content.push({ kind: "heading", label: article[1], text: article[2] });
    } else if (clause) {
      content.push({ kind: "clause", label: clause[1], text: clause[2] });
    } else if (/^(?:Chương\s|Các điểm(?:\s|:)|Quan hệ sửa đổi)/iu.test(line)) {
      content.push({ kind: "heading", text: line });
    } else if (/^(?:Cơ quan ban hành|Ngày ban hành|Ngày có hiệu lực):/iu.test(line)) {
      content.push({ kind: "metadata", text: line });
    } else {
      const previous = content.at(-1);
      const isContinuation = previous?.kind === "paragraph" ||
        ((previous?.kind === "point" || previous?.kind === "clause") && /^\s/.test(rawLine));
      if (!afterBlank && previous && isContinuation) previous.text += "\n" + line;
      else content.push({ kind: "paragraph", text: line });
    }
    afterBlank = false;
  }

  return { notice, title, content };
}

function CitationDocument({ context }: { context: string }) {
  const { notice, title, content } = formatContextBlock(context);

  return (
    <>
      {notice && (
        <p className="cpp-notice">
          <AlertCircle width={15} height={15} aria-hidden="true" />
          <span>{notice}</span>
        </p>
      )}
      <article className="cpp-document">
        {title && <h5 className="cpp-document-title">{title}</h5>}
        {content.map(({ kind, label, text }, i) => (
          <p key={i} className={`cpp-document-${kind}`}>
            {label && <strong>{label}</strong>}
            {kind === "point" ? <span>{text}</span> : text}
          </p>
        ))}
        {!title && content.length === 0 && <p>(Không có nội dung)</p>}
      </article>
    </>
  );
}

export function CitationPreviewPanel() {
  const { active, close } = useCitation();
  const isOpen = active !== null;
  const titleId = useId();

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
        aria-labelledby={isOpen ? titleId : undefined}
      >
        {active && (
          <div className="cpp-inner">
            <div className="cpp-header">
              <div className="cpp-title-wrap">
                <span className="cpp-index-badge">[{active.index}]</span>
                <h3 className="cpp-title" id={titleId}>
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

            <div className="cpp-scroll">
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

              <section className="cpp-body">
                <h4 className="cpp-body-label">Nội dung văn bản</h4>
                <CitationDocument context={active.context_block || ""} />
              </section>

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
            </div>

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
