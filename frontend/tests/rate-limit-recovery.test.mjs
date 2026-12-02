import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const FRONTEND_ROOT = fileURLToPath(new URL("..", import.meta.url));
const BUGFIX05_EXAMPLES = path.resolve(
  FRONTEND_ROOT,
  "..",
  "codex_reports",
  "BUGFIX05",
  "API_ERROR_EXAMPLES.json"
);

let vite;
let recovery;
let chatStoreMod;

before(async () => {
  vite = await createServer({
    root: FRONTEND_ROOT,
    configFile: false,
    envDir: false,
    resolve: {
      alias: {
        "@": path.join(FRONTEND_ROOT, "src"),
      },
    },
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, ws: false, watch: null },
  });
  recovery = await vite.ssrLoadModule("/src/lib/chatRecovery.ts");
  chatStoreMod = await vite.ssrLoadModule("/src/store/useChatStore.ts");
});

after(async () => {
  await vite?.close();
});

test("generateMessageId produces unique RFC 4122 v4 UUIDs", () => {
  const uuidRe =
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  const ids = new Set();
  for (let i = 0; i < 20; i++) {
    const id = recovery.generateMessageId();
    assert.match(id, uuidRe);
    ids.add(id);
  }
  assert.strictEqual(ids.size, 20);
});

test("computeRemainingSeconds calculates wall-clock delta and handles null/invalid/past retry_at", () => {
  const now = Date.parse("2026-12-01T10:00:00.000Z");

  const valid = recovery.computeRemainingSeconds("2026-12-01T10:00:08.100Z", now);
  assert.deepStrictEqual(valid, { hasValidRetryAt: true, remainingSeconds: 9 });

  const past = recovery.computeRemainingSeconds("2026-12-01T09:59:50.000Z", now);
  assert.deepStrictEqual(past, { hasValidRetryAt: true, remainingSeconds: 0 });

  assert.deepStrictEqual(recovery.computeRemainingSeconds(null, now), {
    hasValidRetryAt: false,
    remainingSeconds: 0,
  });
  assert.deepStrictEqual(recovery.computeRemainingSeconds("not-a-date", now), {
    hasValidRetryAt: false,
    remainingSeconds: 0,
  });
});

test("formatCountdownVi formats seconds, minutes, and hours cleanly", () => {
  assert.strictEqual(recovery.formatCountdownVi(8), "8 giây");
  assert.strictEqual(recovery.formatCountdownVi(60), "1 phút");
  assert.strictEqual(recovery.formatCountdownVi(125), "2 phút 5 giây");
  assert.strictEqual(recovery.formatCountdownVi(3665), "1 giờ 1 phút 5 giây");
});

test("parseStructuredChatError parses actual BUGFIX05 API_ERROR_EXAMPLES.json fixtures strictly", () => {
  const fixtures = JSON.parse(fs.readFileSync(BUGFIX05_EXAMPLES, "utf8"));

  // Authenticated 503 with known retry_at
  const known = recovery.parseStructuredChatError({
    response: {
      status: fixtures.cases.b2_initial_known.http_status,
      data: fixtures.cases.b2_initial_known.response,
    },
  });
  assert.ok(known);
  assert.strictEqual(known.code, "LLM_RATE_LIMITED");
  assert.strictEqual(known.retryable, true);
  assert.strictEqual(known.retryAfterSeconds, 8);
  assert.strictEqual(known.retryAt, "2026-12-01T10:47:09.953784Z");
  assert.strictEqual(known.messageId, "10b16908-7d9c-46c0-a46c-eb2eaf518631");

  // Authenticated 503 with unknown retry_at=null
  const unknown = recovery.parseStructuredChatError({
    response: {
      status: fixtures.cases.b6_unknown.http_status,
      data: fixtures.cases.b6_unknown.response,
    },
  });
  assert.ok(unknown);
  assert.strictEqual(unknown.code, "LLM_RATE_LIMITED");
  assert.strictEqual(unknown.retryAt, null);
  assert.strictEqual(unknown.retryAfterSeconds, null);
  assert.strictEqual(unknown.messageId, "615c4496-e89b-4701-ac19-7321d195bb50");

  // Guest 503 via RagApiError shape (no message_id)
  const guest = recovery.parseStructuredChatError({
    status: fixtures.cases.guest_rag_unknown.http_status,
    detail: fixtures.cases.guest_rag_unknown.response.detail,
  });
  assert.ok(guest);
  assert.strictEqual(guest.code, "LLM_RATE_LIMITED");
  assert.strictEqual(guest.messageId, null);
  assert.strictEqual(guest.retryable, true);

  // 409 MESSAGE_IN_PROGRESS & MESSAGE_ID_CONFLICT
  const inProg = recovery.parseStructuredChatError({
    response: {
      status: 409,
      data: { detail: { code: "MESSAGE_IN_PROGRESS", message_id: "m-1" } },
    },
  });
  assert.strictEqual(inProg?.code, "MESSAGE_IN_PROGRESS");
  assert.strictEqual(inProg?.retryable, false);

  const conflict = recovery.parseStructuredChatError({
    response: {
      status: 409,
      data: { detail: { code: "MESSAGE_ID_CONFLICT", message_id: "m-2" } },
    },
  });
  assert.strictEqual(conflict?.code, "MESSAGE_ID_CONFLICT");
  assert.strictEqual(conflict?.retryable, false);

  // 503 RAG_UNAVAILABLE vs arbitrary generic 503
  const ragDown = recovery.parseStructuredChatError({
    response: {
      status: 503,
      data: {
        detail: {
          code: "RAG_UNAVAILABLE",
          message: "Trợ lý tạm thời chưa khả dụng.",
          message_id: "m-3",
          retryable: true,
        },
      },
    },
  });
  assert.strictEqual(ragDown?.code, "RAG_UNAVAILABLE");
  assert.strictEqual(ragDown?.retryable, true);

  // Generic HTTP 503 without BUGFIX05 code MUST NOT be misinterpreted as LLM_RATE_LIMITED
  const generic503 = recovery.parseStructuredChatError({
    response: { status: 503, data: { detail: "Service Unavailable" } },
  });
  assert.strictEqual(generic503, null);
});

test("buildDisplayThread pairs historical retries by replyTo and preserves legacy history without replyTo", () => {
  // Scenario A: Old question u1 retried AFTER newer turn u2 already completed
  const retriedThread = recovery.buildDisplayThread([
    { id: "u1", replyTo: null, role: "user", content: "Câu hỏi cũ bị lỗi" },
    { id: "u2", replyTo: null, role: "user", content: "Câu hỏi mới" },
    { id: "a2", replyTo: "u2", role: "assistant", content: "Trả lời câu mới" },
    { id: "a1", replyTo: "u1", role: "assistant", content: "Trả lời câu cũ sau retry" },
  ]);
  assert.deepStrictEqual(
    retriedThread.map((m) => m.id),
    ["u1", "a1", "u2", "a2"]
  );

  // Scenario B: Legacy history with no replyTo metadata stays in exact original order
  const legacyThread = recovery.buildDisplayThread([
    { id: "old-u1", role: "user", content: "Old Q1" },
    { id: "old-a1", role: "assistant", content: "Old A1" },
    { id: "old-u2", role: "user", content: "Old Q2" },
    { id: "old-a2", role: "assistant", content: "Old A2" },
  ]);
  assert.deepStrictEqual(
    legacyThread.map((m) => m.id),
    ["old-u1", "old-a1", "old-u2", "old-a2"]
  );

  // Scenario C: Deduplicates repeated IDs safely
  const deduped = recovery.buildDisplayThread([
    { id: "u1", role: "user", content: "Q1" },
    { id: "u1", role: "user", content: "Q1" },
    { id: "a1", replyTo: "u1", role: "assistant", content: "A1" },
  ]);
  assert.deepStrictEqual(
    deduped.map((m) => m.id),
    ["u1", "a1"]
  );
});

// ── FE07R Deterministic Same-Session Concurrency & ID Reconciliation Tests ───

test("FE07R-1: stale retry snapshot arriving after newer snapshot never overwrites assistant answer or other error cards", () => {
  const store = chatStoreMod.useChatStore;
  store.getState().clearAllSessions();
  store.getState().setSessions([
    {
      id: "sess-1",
      title: "Phiên A",
      createdAt: "2026-12-01T10:00:00Z",
      updatedAt: "2026-12-01T10:00:00Z",
      messages: [
        { id: "u1", replyTo: null, role: "user", content: "Q1" },
        { id: "u2", replyTo: null, role: "user", content: "Q2" },
        { id: "u3", replyTo: null, role: "user", content: "Q3" },
      ],
    },
  ]);
  store.getState().setMessageError({
    sessionId: "sess-1",
    messageId: "u1",
    code: "LLM_RATE_LIMITED",
    message: "Rate limited",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: true,
  });
  store.getState().setMessageError({
    sessionId: "sess-1",
    messageId: "u2",
    code: "RAG_UNAVAILABLE",
    message: "Unavailable",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: true,
  });
  store.getState().setMessageError({
    sessionId: "sess-1",
    messageId: "u3",
    code: "LLM_RATE_LIMITED",
    message: "Rate limited",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: true,
  });

  // Retry 1 (u1) started first -> seq 1; Retry 2 (u2) started second -> seq 2
  const seq1 = store.getState().allocateSessionSyncSeq("sess-1");
  const seq2 = store.getState().allocateSessionSyncSeq("sess-1");

  // Retry 2 resolves FIRST with both u1, u2, u3 and assistant a2
  store.getState().syncSessionFromServer(
    "sess-1",
    {
      title: "Phiên A - cập nhật mới",
      updatedAt: "2026-12-01T10:05:00Z",
      messages: [
        { id: "u1", replyTo: null, role: "user", content: "Q1" },
        { id: "u2", replyTo: null, role: "user", content: "Q2" },
        { id: "u3", replyTo: null, role: "user", content: "Q3" },
        { id: "a2", replyTo: "u2", role: "assistant", content: "A2" },
      ],
    },
    { requestSeq: seq2 }
  );

  // Retry 1 (older snapshot, lacks a2!) resolves LATER with a1
  store.getState().syncSessionFromServer(
    "sess-1",
    {
      title: "Phiên A",
      updatedAt: "2026-12-01T10:04:00Z",
      messages: [
        { id: "u1", replyTo: null, role: "user", content: "Q1" },
        { id: "u2", replyTo: null, role: "user", content: "Q2" },
        { id: "u3", replyTo: null, role: "user", content: "Q3" },
        { id: "a1", replyTo: "u1", role: "assistant", content: "A1" },
      ],
    },
    { requestSeq: seq1 }
  );

  const sess = store.getState().sessions.find((s) => s.id === "sess-1");
  const ids = sess.messages.map((m) => m.id);
  assert.ok(ids.includes("a1"), "a1 from Retry 1 must be present");
  assert.ok(ids.includes("a2"), "a2 from Retry 2 must NOT be wiped by stale snapshot");
  assert.strictEqual(ids.length, new Set(ids).size, "Zero duplicate messages");
  assert.strictEqual(sess.title, "Phiên A - cập nhật mới", "Stale title must NOT overwrite newer title");
  assert.strictEqual(sess.updatedAt, "2026-12-01T10:05:00Z", "Stale updatedAt must NOT overwrite newer timestamp");

  // u1 and u2 errors cleared (verified reply_to), u3 error preserved!
  const errs = store.getState().messageErrors;
  assert.strictEqual(errs["sess-1::u1"], undefined);
  assert.strictEqual(errs["sess-1::u2"], undefined);
  assert.ok(errs["sess-1::u3"], "Unanswered u3 error card must remain intact");
});

test("FE07R-2: server snapshot missing optimistic pending user message preserves optimistic message", () => {
  const store = chatStoreMod.useChatStore;
  store.getState().clearAllSessions();
  store.getState().setSessions([
    {
      id: "sess-opt",
      title: "Phiên Optimistic",
      createdAt: "2026-12-01T10:00:00Z",
      updatedAt: "2026-12-01T10:00:00Z",
      messages: [{ id: "u1", replyTo: null, role: "user", content: "Q1" }],
    },
  ]);

  // Add optimistic u2 (pending send)
  store.getState().addMessage("sess-opt", {
    id: "u2-opt",
    replyTo: null,
    role: "user",
    content: "Q2 optimistic",
  });
  store.getState().setPendingUserMessage("sess-opt", "u2-opt", true);

  // Stale snapshot (e.g. from retry u1 or GET status check) does NOT contain u2-opt yet
  store.getState().syncSessionFromServer("sess-opt", {
    updatedAt: "2026-12-01T10:01:00Z",
    messages: [
      { id: "u1", replyTo: null, role: "user", content: "Q1" },
      { id: "a1", replyTo: "u1", role: "assistant", content: "A1" },
    ],
  });

  const sess = store.getState().sessions.find((s) => s.id === "sess-opt");
  assert.deepStrictEqual(
    sess.messages.map((m) => m.id),
    ["u1", "a1", "u2-opt"],
    "Optimistic user message must survive server snapshot missing it"
  );
});

test("FE07R-3: stale GET status check after POST 201 never erases answer or clears unrelated error", () => {
  const store = chatStoreMod.useChatStore;
  store.getState().clearAllSessions();
  store.getState().setSessions([
    {
      id: "sess-get",
      title: "Phiên GET race",
      createdAt: "2026-12-01T10:00:00Z",
      updatedAt: "2026-12-01T10:00:00Z",
      messages: [
        { id: "u1", replyTo: null, role: "user", content: "Q1" },
        { id: "u2", replyTo: null, role: "user", content: "Q2" },
      ],
    },
  ]);
  store.getState().setMessageError({
    sessionId: "sess-get",
    messageId: "u2",
    code: "MESSAGE_IN_PROGRESS",
    message: "In progress",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: false,
  });

  const getSeq = store.getState().allocateSessionSyncSeq("sess-get");
  const postSeq = store.getState().allocateSessionSyncSeq("sess-get");

  // POST 201 completes first with a1 & a2
  store.getState().syncSessionFromServer(
    "sess-get",
    {
      updatedAt: "2026-12-01T10:02:00Z",
      messages: [
        { id: "u1", replyTo: null, role: "user", content: "Q1" },
        { id: "a1", replyTo: "u1", role: "assistant", content: "A1" },
        { id: "u2", replyTo: null, role: "user", content: "Q2" },
        { id: "a2", replyTo: "u2", role: "assistant", content: "A2" },
      ],
    },
    { requestSeq: postSeq }
  );

  // Older GET returns snapshot BEFORE a2 existed
  store.getState().syncSessionFromServer(
    "sess-get",
    {
      updatedAt: "2026-12-01T10:01:00Z",
      messages: [
        { id: "u1", replyTo: null, role: "user", content: "Q1" },
        { id: "a1", replyTo: "u1", role: "assistant", content: "A1" },
        { id: "u2", replyTo: null, role: "user", content: "Q2" },
      ],
    },
    { requestSeq: getSeq }
  );

  const sess = store.getState().sessions.find((s) => s.id === "sess-get");
  assert.ok(sess.messages.some((m) => m.id === "a2"), "Stale GET must not drop a2");
  assert.strictEqual(store.getState().messageErrors["sess-get::u2"], undefined);
});

test("FE07R-4: reconcileUserMessageId migrates error/retrying state safely and aborts on ID conflict", () => {
  const store = chatStoreMod.useChatStore;
  store.getState().clearAllSessions();
  store.getState().setSessions([
    {
      id: "sess-id",
      title: "Phiên ID",
      createdAt: "2026-12-01T10:00:00Z",
      updatedAt: "2026-12-01T10:00:00Z",
      messages: [
        { id: "existing-other", replyTo: null, role: "user", content: "Nội dung hoàn toàn khác" },
        { id: "client-u1", replyTo: null, role: "user", content: "Câu hỏi gốc" },
      ],
    },
  ]);
  store.getState().setMessageRetrying("sess-id", "client-u1", true);
  store.getState().setMessageError({
    sessionId: "sess-id",
    messageId: "client-u1",
    code: "LLM_RATE_LIMITED",
    message: "Limited",
    retryAfterSeconds: null,
    retryAt: null,
    retryable: true,
  });

  // Case A: Conflict with existing-other (different content) -> MUST abort without deleting either message!
  const conflictResult = store
    .getState()
    .reconcileUserMessageId("sess-id", "client-u1", "existing-other");
  assert.strictEqual(conflictResult, false);
  assert.strictEqual(
    store.getState().sessions[0].messages.length,
    2,
    "Conflict must NOT delete or overwrite existing message"
  );

  // Case B: Valid reconciliation to fresh server ID -> migrates cleanly & zero duplicates
  const okResult = store
    .getState()
    .reconcileUserMessageId("sess-id", "client-u1", "server-u1");
  assert.strictEqual(okResult, true);
  const ids = store.getState().sessions[0].messages.map((m) => m.id);
  assert.deepStrictEqual(ids, ["existing-other", "server-u1"]);
  assert.strictEqual(store.getState().messageErrors["sess-id::client-u1"], undefined);
  assert.strictEqual(store.getState().messageErrors["sess-id::server-u1"]?.messageId, "server-u1");
  assert.strictEqual(store.getState().retryingMessages["sess-id::server-u1"], true);

  // Clearing reconciled ID leaves zero stuck retrying state
  store.getState().setMessageRetrying("sess-id", "server-u1", false);
  assert.strictEqual(Object.keys(store.getState().retryingMessages).length, 0);
});

