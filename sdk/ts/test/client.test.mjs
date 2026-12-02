import assert from "node:assert/strict";
import test from "node:test";

import { RagVrApiError, RagVrClient } from "../dist/index.js";

test("routes requests to the versioned API using scoped credentials", async () => {
  const calls = [];
  const client = new RagVrClient({
    baseUrl: "https://example.test/",
    token: "vrk_test",
    fetch: async (url, init) => {
      calls.push([url, init.method, init.headers.Authorization, init.body]);
      return new Response(JSON.stringify({ ok: true, api: "v1" }));
    },
  });
  const payload = { query: "inspection" };

  assert.deepEqual(await client.health(), { ok: true, api: "v1" });
  await client.search(payload);
  await client.approveAgentAction("receipt/1");

  assert.equal(calls.length, 3);
  assert.deepEqual(calls[0], ["https://example.test/api/v1/health", "GET", "Bearer vrk_test", undefined]);
  assert.deepEqual(calls[1], ["https://example.test/api/v1/search", "POST", "Bearer vrk_test", JSON.stringify(payload)]);
  assert.deepEqual(calls[2].slice(0, 3), [
    "https://example.test/api/v1/agent/approvals/receipt%2F1/approve", "POST", "Bearer vrk_test",
  ]);
});

test("preserves the server's rate-limit status and retry interval", async () => {
  const client = new RagVrClient({
    baseUrl: "https://example.test",
    token: "session-token",
    fetch: async (_url, init) => {
      assert.equal(init.headers["X-VR-Token"], "session-token");
      assert.equal(init.headers.Authorization, undefined);
      return new Response(JSON.stringify({ error: "Budget exhausted" }), {
        status: 429,
        headers: { "Retry-After": "3600" },
      });
    },
  });

  await assert.rejects(client.ask({ question: "What is the SOP?" }), (error) => {
    assert.ok(error instanceof RagVrApiError);
    assert.equal(error.status, 429);
    assert.equal(error.message, "Budget exhausted");
    assert.equal(error.retryAfter, 3600);
    return true;
  });
});

