import { Fragment, useMemo, type ReactNode } from "react";
import { useCitation, type CitationSource } from "./CitationContext";

interface AnswerRendererProps {
  text: string;
  sources: CitationSource[];
}

type RenderCitation = (index: number, label: string) => ReactNode;

function appendCitations(nodes: ReactNode[], text: string, renderCitation: RenderCitation) {
  let start = 0;
  for (const match of text.matchAll(/\[(\d+)\]/g)) {
    nodes.push(text.slice(start, match.index));
    nodes.push(
      <Fragment key={nodes.length}>
        {renderCitation(parseInt(match[1], 10), match[0])}
      </Fragment>
    );
    start = match.index + match[0].length;
  }
  if (start < text.length) nodes.push(text.slice(start));
}

function renderInline(text: string, renderCitation: RenderCitation): ReactNode[] {
  // Recognize escaped markers and code spans before looking for emphasis.
  const tokens = /\\[\\`*]|(?<!`)(`+)(?!`)([\s\S]+?)(?<!`)\1(?!`)|\*+/g;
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
const boldTitlePattern = /^ {0,3}\*\*(?!\*)(?:(?!\*\*).)+\*\*(?:[ \t]*\[\d+\])*[ \t]*$/;
const quotePattern = /^ {0,3}>[ \t]?/;
const listPattern = /^( {0,3})([-*]|\d{1,9}\.)([ \t]+)(\S.*)$/;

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

function CitationChip({ index, label, source }: {
  index: number;
  label: string;
  source: CitationSource | undefined;
}) {
  const { open, setHovered, hovered, active } = useCitation();
  const isHovered = hovered === index;
  const isActive = active?.index === index;

  return (
    <button
      type="button"
      className={`citation-chip ${isHovered ? "hovered" : ""} ${isActive ? "active" : ""} ${!source ? "missing" : ""}`}
      title={
        source
          ? `Nguồn [${index}]: ${source.law_title || source.citation || "Xem chi tiết"}`
          : `Nguồn [${index}] không khả dụng`
      }
      onClick={() => { if (source) open(source); }}
      onMouseEnter={() => setHovered(index)}
      onMouseLeave={() => setHovered(null)}
    >
      {label}
    </button>
  );
}

export function AnswerRenderer({ text, sources }: AnswerRendererProps) {
  const content = useMemo(() => {
    const sourcesByIndex = new Map(sources.map((source) => [source.index, source]));
    return renderBlocks((text || "").split(/\r\n?|\n/), (index, label) => (
      <CitationChip index={index} label={label} source={sourcesByIndex.get(index)} />
    ));
  }, [sources, text]);

  return <div className="answer-content">{content}</div>;
}
