/**
 * AnswerRenderer — Render answer với inline citation chips [1], [2]...
 */

import { Fragment, useMemo } from "react";
import { useCitation, type CitationSource } from "./CitationContext";

interface AnswerRendererProps {
  text: string;
  sources: CitationSource[];
}

interface Segment {
  type: "text" | "citation";
  value: string;
  index?: number;
}

function parseAnswer(text: string): Segment[] {
  const segments: Segment[] = [];
  const regex = /\[(\d+)\]/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ type: "text", value: text.slice(lastIndex, match.index) });
    }
    const index = parseInt(match[1], 10);
    segments.push({ type: "citation", value: match[0], index });
    lastIndex = regex.lastIndex;
  }

  if (lastIndex < text.length) {
    segments.push({ type: "text", value: text.slice(lastIndex) });
  }

  return segments;
}

export function AnswerRenderer({ text, sources }: AnswerRendererProps) {
  const { open, setHovered, hovered, active } = useCitation();

  const sourcesByIndex = useMemo(() => {
    const map = new Map<number, CitationSource>();
    for (const s of sources) {
      map.set(s.index, s);
    }
    return map;
  }, [sources]);

  const segments = useMemo(() => parseAnswer(text || ""), [text]);

  const handleCitationClick = (index: number) => {
    const source = sourcesByIndex.get(index);
    if (source) {
      open(source);
    }
  };

  return (
    <div className="answer-content">
      {segments.map((seg, i) => {
        if (seg.type === "text") {
          return <span key={i}>{seg.value}</span>;
        }
        const idx = seg.index!;
        const hasSource = sourcesByIndex.has(idx);
        const isHovered = hovered === idx;
        const isActive = active?.index === idx;
        return (
          <Fragment key={i}>
            <button
              type="button"
              className={`citation-chip ${isHovered ? "hovered" : ""} ${isActive ? "active" : ""} ${!hasSource ? "missing" : ""}`}
              title={
                hasSource
                  ? `Nguồn [${idx}]: ${sourcesByIndex.get(idx)?.law_title || sourcesByIndex.get(idx)?.citation || "Xem chi tiết"}`
                  : `Nguồn [${idx}] không khả dụng`
              }
              onClick={() => handleCitationClick(idx)}
              onMouseEnter={() => setHovered(idx)}
              onMouseLeave={() => setHovered(null)}
            >
              {seg.value}
            </button>
          </Fragment>
        );
      })}
    </div>
  );
}
