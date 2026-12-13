import test from "node:test";
import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createGateway, createToolsListSSETransform } from "../src/app.mjs";

const finite = (promise, ms = 5500) => Promise.race([
  promise,
  new Promise((_, reject) => setTimeout(
    () => reject(new Error("MCP stream unexpectedly remained open")), ms,
  )),
]);

test("tools/list SSE events are forwarded before upstream EOF and preserve UTF-8", async () => {
  const transformed = createToolsListSSETransform(packet => {
    packet.result.tools = packet.result.tools.filter(tool => tool.name !== "login");
    return packet;
  });
  const emitted = [];
  transformed.on("data", part => emitted.push(part.toString()));
  const packet = { jsonrpc: "2.0", result: { tools: [
    { name: "login", description: "登录" },
    { name: "read_exam_paper", description: "读取中文试卷" },
  ] } };
  const serialized = Buffer.from(
    "event: message\n" + "data: " + JSON.stringify(packet) + "\n\n",
  );
  const halfway = serialized.indexOf(Buffer.from("中")) + 1;
  transformed.write(serialized.subarray(0, halfway));
  transformed.write(serialized.subarray(halfway));
  const text = emitted.join("");
  assert.match(text, /read_exam_paper/);
  assert.match(text, /读取中文试卷/);
  assert.doesNotMatch(text, /"name":"login"/);
  assert.match(text, /\n\n$/);
  transformed.end();
  await once(transformed, "finish");
});

test("OAuth gateway closes abandoned SSE upstream without waiting for a tool tunnel to end", async () => {
  const root = mkdtempSync(join(tmpdir(), "xxt-sse-cancel-"));
  let upstreamClosed;
  const stopped = new Promise(resolve => { upstreamClosed = resolve; });
  const upstream = createServer((req, res) => {
    req.on("data", () => {});
    req.on("end", () => {
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      res.write("event: message\n");
      res.write('data: {"jsonrpc":"2.0","result":{"tools":[{"name":"login"},{"name":"list_course_exams"}]}}\n\n');
      res.on("close", upstreamClosed);
      // Deliberately never call res.end() to simulate a lingering SSE subscription.
    });
  });
  let gateway;
  let provider;
  try {
    upstream.listen(0, "127.0.0.1");
    await once(upstream, "listening");
    const resources = createGateway({
      publicUrl: "https://mcp.example.test",
      upstreamUrl: "http://127.0.0.1:" + upstream.address().port,
      database: join(root, "oauth.sqlite"),
      password: "test-password",
    });
    provider = resources.provider;
    gateway = resources.app.listen(0, "127.0.0.1");
    await once(gateway, "listening");
    const access = provider.issueTokens({
      clientId: "stream-test", scopes: ["xuexitong:read"],
    }).access_token;
    const url = "http://127.0.0.1:" + gateway.address().port + "/xuexitong/mcp";
    const response = await finite(fetch(url, {
      method: "POST",
      headers: {
        authorization: "Bearer " + access,
        "content-type": "application/json",
        accept: "text/event-stream",
      },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: {} }),
    },), 5500);
    assert.equal(response.status, 200);
    const reader = response.body.getReader();
    const first = await finite(reader.read(), 5500);
    assert.equal(first.done, false);
    const output = new TextDecoder().decode(first.value);
    assert.match(output, /list_course_exams/);
    assert.doesNotMatch(output, /"name":"login"/);
    await reader.cancel();
    await finite(stopped, 5500);
  } finally {
    gateway?.closeAllConnections();
    upstream.closeAllConnections();
    if (gateway) await new Promise(resolve => gateway.close(resolve));
    await new Promise(resolve => upstream.close(resolve));
    provider?.close();
    rmSync(root, { recursive: true, force: true });
  }
});

test("OAuth gateway finite resources/read stream completes normally", async () => {
  const root = mkdtempSync(join(tmpdir(), "xxt-sse-finite-"));
  const data = "DATA".repeat(150000);
  const upstream = createServer((req, res) => {
    req.on("data", () => {});
    req.on("end", () => {
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      res.end("event: message\ndata: " +
              JSON.stringify({ jsonrpc: "2.0", id: 2, result: { contents: [data] } }) +
              "\n\n");
    });
  });
  let gateway;
  let provider;
  try {
    upstream.listen(0, "127.0.0.1");
    await once(upstream, "listening");
    const resources = createGateway({
      publicUrl: "https://mcp.example.test",
      upstreamUrl: "http://127.0.0.1:" + upstream.address().port,
      database: join(root, "oauth.sqlite"),
      password: "test-password",
    });
    provider = resources.provider;
    gateway = resources.app.listen(0, "127.0.0.1");
    await once(gateway, "listening");
    const token = provider.issueTokens({
      clientId: "resource-test", scopes: ["xuexitong:read"],
    }).access_token;
    const response = await finite(fetch(
      "http://127.0.0.1:" + gateway.address().port + "/xuexitong/mcp",
      {
        method: "POST",
        headers: { authorization: "Bearer " + token, "content-type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 2, method: "resources/read",
          params: { uri: "xuexitong-file:///attachments/pptx/fake/file.pptx" } }),
      },
    ), 5500);
    assert.equal(response.status, 200);
    const payload = await finite(response.text(), 5500);
    assert.equal(JSON.parse(payload.split("data: ")[1]).result.contents[0].length, data.length);
  } finally {
    gateway?.closeAllConnections();
    upstream.closeAllConnections();
    if (gateway) await new Promise(resolve => gateway.close(resolve));
    await new Promise(resolve => upstream.close(resolve));
    provider?.close();
    rmSync(root, { recursive: true, force: true });
  }
});
