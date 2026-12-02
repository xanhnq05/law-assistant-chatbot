import { Fragment, useMemo, type ReactNode } from "react";
import { CITATION_MARKER_REGEX, buildCitationIndexMap } from "../../lib/citation";
import { useCitation, type CitationSource } from "./CitationContext";

interface AnswerRendererProps {
  text: string;
  sources: CitationSource[];
  messageId?: string;
}

type RenderCitation = (index: number, label: string) => ReactNode;

function appendCitations(nodes: ReactNode[], text: string, renderCitation: RenderCitation) {
  let start = 0;
  for (const match of text.matchAll(CITATION_MARKER_REGEX)) {
    const digits = match[1] ?? match[2];
    const index = digits ? Number.parseInt(digits, 10) : NaN;
    // Ignore non-positive markers like [0]; keep them as plain text.
    if (!Number.isSafeInteger(index) || index < 1) {
      continue;
    }
    const matchIndex = match.index ?? 0;
    nodes.push(text.slice(start, matchIndex));
    nodes.push(
      <Fragment key={nodes.length}>
        {renderCitation(index, match[0])}
      </Fragment>
    );
    start = matchIndex + match[0].length;
  }
  if (start < text.length) nodes.push(text.slice(start));
}

function renderInline(text: string, renderCitation: RenderCitation): ReactNode[] {
  // Recognize escaped markers and code spans before looking for emphasis.
  const tokens = /\\[\\`*<]|(?<!`)(`+)(?!`)([\s\S]+?)(?<!`)\1(?!`)|<br[ \t]*\/?>|\*+/gi;
  const frames: { width: number; nodes: ReactNode[] }[] = [{ width: 0, nodes: [] }];
  let frame = frames[0];
  let start = 0;

  for (const match of text.matchAll(tokens)) {
    appendCitations(frame.nodes, text.slice(start, match.index), renderCitation);
    start = match.index + match[0].length;

    if (match[0].startsWith("\\")) {
      frame.nodes.push(match[0][1]);
      continue;
    }
    if (match[1]) {
      let codeText = match[2].replace(/\n/g, " ");
      if (codeText.startsWith(" ") && codeText.endsWith(" ") && codeText.trim()) {
        codeText = codeText.slice(1, -1);
      }
      const code: ReactNode[] = [];
      appendCitations(code, codeText, renderCitation);
      frame.nodes.push(<code key={frame.nodes.length}>{code}</code>);
      continue;
    }
    if (match[0].startsWith("<")) {
      // Only bare line breaks become elements. All other HTML stays React text.
      frame.nodes.push(<br key={frame.nodes.length} />);
      continue;
    }

    let width = match[0].length;
    const canClose = /\S/.test(text[match.index - 1] ?? "");
    const canOpen = /\S/.test(text[start] ?? "");
    if (width > 3) {
      frame.nodes.push(match[0]);
      continue;
    }

    while (canClose && frame.width > 0 && width >= frame.width) {
      const Tag = frame.width === 2 ? "strong" : "em";
      width -= frame.width;
      const children = frame.nodes;
      frames.pop();
      frame = frames[frames.length - 1];
      frame.nodes.push(<Tag key={frame.nodes.length}>{children}</Tag>);
    }

    if (width && canOpen) {
      // Three asterisks open strong and emphasis together.
      for (const size of width === 3 ? [2, 1] : [width]) {
        frame = { width: size, nodes: [] };
        frames.push(frame);
      }
    } else if (width) {
      frame.nodes.push("*".repeat(width));
    }
  }

  appendCitations(frame.nodes, text.slice(start), renderCitation);
  while (frame.width > 0) {
    const { width, nodes } = frame;
    frames.pop();
    frame = frames[frames.length - 1];
    frame.nodes.push("*".repeat(width), <Fragment key={frame.nodes.length}>{nodes}</Fragment>);
  }
  return frame.nodes;
}

const headingPattern = /^ {0,3}(#{1,6})[ \t]+(.+)$/;
const headingTags = ["h2", "h3", "h4", "h5", "h6", "h6"] as const;
const boldTitlePattern =
  /^ {0,3}\*\*(?!\*)(?:(?!\*\*).)+\*\*(?:[ \t]*(?:\[\s*\d+\s*\]|【\s*\d+\s*】))*[ \t]*$/;
const quotePattern = /^ {0,3}>[ \t]?/;
const listPattern = /^( {0,3})([-*]|\d{1,9}\.)([ \t]+)(\S.*)$/;

function splitTableRow(line: string): string[] | null {
  const cells: string[] = [];
  let cell = "";
  let start = 0;
  for (const token of line.matchAll(/\\[\\|]|\|/g)) {
    cell += line.slice(start, token.index);
    start = token.index + token[0].length;
    if (token[0] === "|") {
      cells.push(cell.trim());
      cell = "";
    } else {
      cell += token[0] === "\\|" ? "|" : token[0];
    }
  }
  if (!cells.length) return null;

  cells.push((cell + line.slice(start)).trim());
  if (cells[0] === "") cells.shift();
  if (cells.at(-1) === "") cells.pop();
  return cells;
}

function renderBlocks(lines: string[], renderCitation: RenderCitation, depth = 0): ReactNode[] {
  // Pathological nesting can still be read as text, with working citations.
  if (depth >= 12) return [<p key={0}>{renderInline(lines.join("\n"), renderCitation)}</p>];

  const blocks: ReactNode[] = [];
  const isBoldTitle = (line: string) => depth === 0 && boldTitlePattern.test(line);
  let cursor = 0;

  while (cursor < lines.length) {
    const start = cursor;
    const line = lines[cursor];
    if (!line.trim()) {
      cursor++;
      continue;
    }

    const heading = line.match(headingPattern);
    if (heading) {
      const Heading = headingTags[heading[1].length - 1];
      const title = heading[2].replace(/[ \t]+#+[ \t]*$/, "").trim();
      blocks.push(<Heading key={start}>{renderInline(title, renderCitation)}</Heading>);
      cursor++;
      continue;
    }
    if (isBoldTitle(line)) {
      blocks.push(<h3 key={start}>{renderInline(line.trim(), renderCitation)}</h3>);
      cursor++;
      continue;
    }

    if (quotePattern.test(line)) {
      const quote: string[] = [];
      while (cursor < lines.length && quotePattern.test(lines[cursor])) {
        quote.push(lines[cursor].replace(quotePattern, ""));
        cursor++;
      }
      blocks.push(
        <blockquote key={start}>{renderBlocks(quote, renderCitation, depth + 1)}</blockquote>
      );
      continue;
    }

    let item = line.match(listPattern);
    if (item) {
      const ordered = item[2].endsWith(".");
      const indent = item[1];
      const number = ordered ? parseInt(item[2], 10) : undefined;
      const items: ReactNode[] = [];
      while (item && item[1] === indent && item[2].endsWith(".") === ordered) {
        const itemStart = cursor;
        const contentIndent = item[1].length + item[2].length + item[3].length;
        const content = [item[4]];
        cursor++;
        while (cursor < lines.length) {
          const next = lines[cursor];
          if (!next.trim()) {
            content.push("");
          } else if (next.length >= contentIndent && /^[ \t]+$/.test(next.slice(0, contentIndent))) {
            content.push(next.slice(contentIndent));
          } else {
            break;
          }
          cursor++;
        }
        items.push(<li key={itemStart}>{renderBlocks(content, renderCitation, depth + 1)}</li>);
        item = lines[cursor]?.match(listPattern) ?? null;
      }
      blocks.push(ordered ? <ol key={start} start={number}>{items}</ol> : <ul key={start}>{items}</ul>);
      continue;
    }

    const header = splitTableRow(line);
    const divider = header?.length ? splitTableRow(lines[cursor + 1] ?? "") : null;
    if (header && divider?.length === header.length && divider.every((cell) => /^:?-+:?$/.test(cell))) {
      const alignments = divider.map((cell) => {
        if (cell.endsWith(":")) return cell.startsWith(":") ? "center" : "right";
        return cell.startsWith(":") ? "left" : undefined;
      });
      const rows: ReactNode[] = [];
      cursor += 2;
      while (cursor < lines.length) {
        const row = splitTableRow(lines[cursor]);
        if (!row || row.length !== header.length) break;
        rows.push(
          <tr key={cursor}>
            {row.map((cell, column) => (
              <td key={column} style={{ textAlign: alignments[column] }}>{renderInline(cell, renderCitation)}</td>
            ))}
          </tr>
        );
        cursor++;
      }
      blocks.push(
        <div className="answer-table-scroll" key={start} role="region" aria-label="Bảng trong câu trả lời" tabIndex={0}>
          <table>
            <thead>
              <tr>
                {header.map((cell, column) => (
                  <th key={column} scope="col" style={{ textAlign: alignments[column] }}>
                    {renderInline(cell, renderCitation)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>{rows}</tbody>
          </table>
        </div>
      );
      continue;
    }

    cursor++;
    while (cursor < lines.length) {
      const next = lines[cursor];
      if (!next.trim() || headingPattern.test(next) || isBoldTitle(next) ||
          quotePattern.test(next) || listPattern.test(next)) break;
      cursor++;
    }
    blocks.push(<p key={start}>{renderInline(lines.slice(start, cursor).join("\n"), renderCitation)}</p>);
  }
  return blocks;
}

function CitationChip({
  index,
  label,
  source,
  messageId,
}: {
  index: number;
  label: string;
  source: CitationSource | undefined;
  messageId?: string;
}) {
  const { open, setHovered, hovered, active } = useCitation();
  const matchesScope = (targetMessageId?: string) =>
    messageId ? targetMessageId === messageId : !targetMessageId;

  const isHovered =
    hovered !== null && hovered.index === index && matchesScope(hovered.messageId);
  const isActive =
    active !== null && active.index === index && matchesScope(active.messageId);

  const isMismatch =
    source?.source_verification?.status?.toUpperCase() === "MISMATCH";

  return (
    <button
      type="button"
      className={`citation-chip ${isHovered ? "hovered" : ""} ${isActive ? "active" : ""} ${!source ? "missing" : ""} ${isMismatch ? "mismatch" : ""}`}
      title={
        source
          ? `Nguồn [${index}]: ${source.law_title || source.citation || "Xem chi tiết"}`
          : `Nguồn [${index}]: Chưa có thông tin nguồn`
      }
      aria-label={
        source
          ? `Mở nguồn trích dẫn [${index}]: ${source.law_title || source.citation || "Xem chi tiết"}`
          : `Nguồn [${index}] — Chưa có thông tin nguồn`
      }
      aria-disabled={!source || undefined}
      onClick={(e) => {
        if (source) open(source, e.currentTarget);
      }}
      onMouseEnter={() => {
        if (source) setHovered({ messageId, index });
      }}
      onMouseLeave={() => setHovered(null)}
    >
      {label}
    </button>
  );
}

export function AnswerRenderer({ text, sources, messageId }: AnswerRendererProps) {
  const content = useMemo(() => {
    const sourcesByIndex = buildCitationIndexMap(sources);
    return renderBlocks((text || "").split(/\r\n?|\n/), (index, label) => (
      <CitationChip
        index={index}
        label={label}
        source={sourcesByIndex.get(index)}
        messageId={messageId}
      />
    ));
  }, [messageId, sources, text]);

  return <div className="answer-content">{content}</div>;
}
