import { readFileSync } from "node:fs";
import { createGateway } from "./app.mjs";
const publicUrl = process.env.PUBLIC_URL;
if (!publicUrl) throw new Error("Set PUBLIC_URL in the server environment");
const password = readFileSync(process.env.MCP_TOKEN_FILE || "/var/lib/xuexitong-mcp-auth/password", "utf8").trim();
if (!password) throw new Error("Xuexitong connection password missing");
const { app, provider } = createGateway({
  password,
  publicUrl,
  upstreamUrl: process.env.UPSTREAM_URL || "http://127.0.0.1:18740",
  database: process.env.OAUTH_DATABASE || "/var/lib/xuexitong-mcp-auth/oauth.sqlite",
});
const server = app.listen(Number(process.env.PORT || 18741), "127.0.0.1", () =>
  console.log("Xuexitong MCP OAuth gateway ready"));
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal,
  () => server.close(() => { provider.close(); process.exit(0); }));
