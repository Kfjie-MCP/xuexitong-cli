import test from "node:test";
import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createGateway } from "../src/app.mjs";

test("文件下载旧接口关闭，MCP 工具与 resources/read 必须 OAuth 鉴权", async () => {
  const root = mkdtempSync(join(tmpdir(), "xxt-gateway-"));
  const { app, provider } = createGateway({
    publicUrl: "https://mcp.example.test",
    upstreamUrl: "http://127.0.0.1:9",
    database: join(root, "oauth.sqlite"),
    password: "test-password",
  });
  const server = app.listen(0, "127.0.0.1");
  try {
    await once(server, "listening");
    const host = "http://127.0.0.1:" + server.address().port;
    const health = await fetch(host + "/healthz");
    assert.equal(health.status, 200);
    const legacy = await fetch(host + "/xuexitong/files/example/file.pptx");
    assert.equal(legacy.status, 404, "旧公网下载入口必须关闭");
    for (const method of ["tools/call", "resources/read"]) {
      const result = await fetch(host + "/xuexitong/mcp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id: 1,
          method,
          params: method === "resources/read"
            ? { uri: "xuexitong-file:///attachments/pptx/fake/file.pptx" }
            : { name: "read_chapter_original", arguments: {} },
        }),
      });
      assert.equal(result.status, 401, "未鉴权请求不得进入上游: " + method);
    }
  } finally {
    await new Promise(resolve => server.close(resolve));
    provider.close();
    rmSync(root, { recursive: true, force: true });
  }
});
