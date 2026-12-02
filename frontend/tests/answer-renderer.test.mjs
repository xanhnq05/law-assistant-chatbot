import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

let vite;
let AnswerRenderer;
let CitationProvider;

before(async () => {
  vite = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    configFile: false,
    envDir: false,
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, ws: false, watch: null },
  });
  ({ AnswerRenderer } = await vite.ssrLoadModule("/src/components/chat/AnswerRenderer.tsx"));
  ({ CitationProvider } = await vite.ssrLoadModule("/src/components/chat/CitationContext.tsx"));
});

after(async () => {
  await vite?.close();
});

function renderAnswer(text) {
  const sources = [{ index: 1, citation: "Nguồn thử A", context_block: "Nội dung thử" }];
  return renderToStaticMarkup(
    createElement(CitationProvider, null, createElement(AnswerRenderer, { text, sources }))
  );
}

test("renders a comparison as a table with escaped pipes, safe breaks and citations", () => {
  const html = renderAnswer([
    "Đối chiếu hai quy định.",
    "",
    "| Quy định | Phạm vi | Thời hạn |",
    "| --- | :---: | ---: |",
    "| A | X \\| Y<br />Trừ trường hợp được miễn [1] | 5 ngày |",
    "| B | **Nhóm khác** [2] | 10 ngày |",
    "",
    "Áp dụng theo từng trường hợp.",
  ].join("\n"));

  assert.match(html, /class="answer-table-scroll"[^>]+tabindex="0"><table>/i);
  assert.match(html, /<th scope="col" style="text-align:center">Phạm vi<\/th>/);
  assert.match(html, /X \| Y<br\/>Trừ trường hợp được miễn <button[^>]+>\[1\]<\/button>/);
  assert.match(html, /<strong>Nhóm khác<\/strong> <button[^>]+missing[^>]+>\[2\]<\/button>/);
  assert.match(html, /<\/table><\/div><p>Áp dụng theo từng trường hợp\.<\/p>/);
});

test("keeps ordered lists, bullets, consecutive citation chips and plain pipe text", () => {
  const html = renderAnswer("1. Văn bản A [1][2]\n2. Văn bản B\n\n- Ngoại lệ\n\nA | B");

  assert.match(html, /<ol start="1"><li><p>Văn bản A <button[^>]+>\[1\]<\/button><button[^>]+>\[2\]<\/button>/);
  assert.match(html, /<ul><li><p>Ngoại lệ<\/p><\/li><\/ul><p>A \| B<\/p>/);
  assert.doesNotMatch(html, /<table>/);
});

test("does not interpret attributed HTML, escaped breaks or breaks inside code", () => {
  const html = renderAnswer("<img src=x onerror=alert(1)> <br onclick=alert(1)> \\<br> `<BR>`");

  assert.doesNotMatch(html, /<(?:img|br)\b/i);
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt; &lt;br onclick=alert\(1\)&gt; &lt;br&gt; <code>&lt;BR&gt;<\/code>/);
});
