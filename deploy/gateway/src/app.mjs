import express from "express";
import { rateLimit } from "express-rate-limit";
import { Readable, Transform } from "node:stream";
import { StringDecoder } from "node:string_decoder";
import { pipeline } from "node:stream/promises";
import { createOAuthMetadata, getOAuthProtectedResourceMetadataUrl } from "@modelcontextprotocol/sdk/server/auth/router.js";
import { authorizationHandler } from "@modelcontextprotocol/sdk/server/auth/handlers/authorize.js";
import { tokenHandler } from "@modelcontextprotocol/sdk/server/auth/handlers/token.js";
import { clientRegistrationHandler } from "@modelcontextprotocol/sdk/server/auth/handlers/register.js";
import { revocationHandler } from "@modelcontextprotocol/sdk/server/auth/handlers/revoke.js";
import { requireBearerAuth } from "@modelcontextprotocol/sdk/server/auth/middleware/bearerAuth.js";
import { OwnerOAuthProvider, SCOPE, WRITE_SCOPE } from "./provider.mjs";

const writes = new Set(["save_homework_draft", "submit_homework"]);
const DOWNLOAD_DIR = "/opt/mcp/xuexitong-cli/downloads";
const cleanFilename = (value, suffix = "") => {
  const result = String(value || "").replace(/[/\\\x00-\x1f]/g, "_").replace(/^\.+/, "").slice(0, 120);
  return suffix && !result.toLowerCase().endsWith(suffix) ? (result || "schedule") + suffix : result;
};

/**
 * tools/list may arrive over a long-lived SSE stream. Transform each event
 * immediately instead of await response.text(), which waits for EOF forever.
 * Delimiters and non-data lines are preserved; split UTF-8 chunks are safe.
 */
export function createToolsListSSETransform(annotate) {
  const decoder = new StringDecoder("utf8");
  let pending = "";
  const changeEvent = event => event.replace(/^data:[ \t]*(.+)$/gm, (line, value) => {
    try { return "data: " + JSON.stringify(annotate(JSON.parse(value))); }
    catch { return line; }
  });
  return new Transform({
    transform(chunk, encoding, done) {
      pending += decoder.write(chunk);
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(pending))) {
        const separator = boundary[0];
        this.push(changeEvent(pending.slice(0, boundary.index)) + separator);
        pending = pending.slice(boundary.index + separator.length);
      }
      if (Buffer.byteLength(pending) > 4 * 1024 * 1024) {
        done(new Error("mcp_sse_event_too_large"));
      } else {
        done();
      }
    },
    flush(done) {
      pending += decoder.end();
      if (pending) this.push(changeEvent(pending));
      done();
    },
  });
}
export function createGateway({ publicUrl, upstreamUrl, database, password }) {
  const resource = new URL("/xuexitong/mcp", publicUrl);
  const issuer = new URL("/xuexitong", publicUrl);
  const provider = new OwnerOAuthProvider({ database, password, resource: resource.href, issuer: issuer.href });
  const app = express();
  app.disable("x-powered-by");
  app.set("trust proxy", 1);
  const oauth = "/xuexitong/oauth";
  const metadata = createOAuthMetadata({ provider, issuerUrl: issuer, scopesSupported: [SCOPE, WRITE_SCOPE] });
  for (const [key, path] of Object.entries({
    authorization_endpoint: "authorize", token_endpoint: "token",
    registration_endpoint: "register", revocation_endpoint: "revoke"
  })) metadata[key] = new URL(oauth + "/" + path, publicUrl).href;
  metadata.authorization_response_iss_parameter_supported = true;
  metadata.revocation_endpoint_auth_methods_supported = ["client_secret_post", "none"];
  app.use(oauth + "/authorize", (req, res, next) => {
    const original = res.redirect.bind(res);
    res.redirect = (status, target) => {
      const uri = new URL(typeof status === "string" ? status : target);
      uri.searchParams.set("iss", issuer.href);
      return original(typeof status === "number" ? status : 302, uri.href);
    };
    next();
  }, authorizationHandler({ provider }));
  app.post(oauth + "/approve", rateLimit({ windowMs: 15 * 60 * 1000, limit: 12 }),
    express.urlencoded({ extended: false }), (req, res) => {
      res.set({ "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" });
      const result = provider.approve(String(req.body.request || ""), String(req.body.password || ""));
      console.info(JSON.stringify({ event: "oauth_approval", outcome: result.error || (result.repeated ? "repeat_redirect" : "success") }));
      if (result.error === "password_incorrect") return provider.renderAuthorization(String(req.body.request || ""), res.status(401), "password_incorrect");
      if (result.error === "request_expired") return provider.renderAuthorization(String(req.body.request || ""), res.status(400), "request_expired");
      return res.redirect(302, result.redirect);
    });
  app.use(oauth + "/token", tokenHandler({ provider }));
  app.use(oauth + "/register", clientRegistrationHandler({ clientsStore: provider.clientsStore, clientSecretExpirySeconds: 0 }));
  app.use(oauth + "/revoke", revocationHandler({ provider }));
  app.get("/.well-known/oauth-authorization-server/xuexitong", (_req, res) => res.json(metadata));
  app.get("/.well-known/oauth-protected-resource/xuexitong/mcp", (_req, res) => res.json({
    resource: resource.href, authorization_servers: [issuer.href],
    scopes_supported: [SCOPE, WRITE_SCOPE], resource_name: "学习通 MCP"
  }));
  app.get("/healthz", (_req, res) => res.json({ ok: true, service: "xuexitong-oauth-gateway" }));
  const authenticate = requireBearerAuth({
    verifier: provider, requiredScopes: [SCOPE],
    resourceMetadataUrl: getOAuthProtectedResourceMetadataUrl(resource)
  });
  const proxy = async (req, res) => {
    let requestBody = req.body;
    if (Array.isArray(requestBody)) return res.status(400).json({ error: "batch_not_supported" });
    if (requestBody?.method === "tools/call") {
      const name = requestBody.params?.name;
      if (typeof name !== "string") return res.status(400).json({ error: "invalid_tool_name" });
      if (writes.has(name) && !req.auth?.scopes?.includes(WRITE_SCOPE)) {
        const challenge = 'Bearer error="insufficient_scope", scope="' + SCOPE + ' ' + WRITE_SCOPE +
          '", resource_metadata="' + getOAuthProtectedResourceMetadataUrl(resource) + '"';
        return res.status(403).set("WWW-Authenticate", challenge).json({ error: "insufficient_scope" });
      }
      if (name === "login") {
        return res.json({ jsonrpc: "2.0", id: requestBody.id ?? null,
          error: { code: -32601, message: "Remote login is disabled. Server credentials are managed locally." } });
      }
      if (name === "download_material" || name === "export_schedule_ics") {
        const args = { ...(requestBody.params?.arguments || {}), save_dir: DOWNLOAD_DIR };
        if (name === "download_material") args.filename = cleanFilename(args.filename);
        else args.filename = cleanFilename(args.filename || "schedule.ics", ".ics");
        requestBody = { ...requestBody, params: { ...requestBody.params, arguments: args } };
      }
    }
    const headers = { Accept: req.get("accept") || "application/json, text/event-stream" };
    for (const name of ["content-type", "mcp-protocol-version", "mcp-session-id", "last-event-id"]) {
      if (req.get(name)) headers[name] = req.get(name);
    }
    // One MCP request owns exactly one upstream fetch. A completed finite
    // response ends via pipeline; a disconnected client aborts the upstream.
    // SSE GET subscriptions remain open only for as long as the client does.
    const controller = new AbortController();
    let cancelledByClient = false;
    let timedOut = false;
    const abortOnDisconnect = () => {
      cancelledByClient = true;
      controller.abort();
    };
    const abortOnResponseClose = () => {
      if (!res.writableFinished) abortOnDisconnect();
    };
    req.once("aborted", abortOnDisconnect);
    res.once("close", abortOnResponseClose);
    const timer = req.method === "GET" ? null : setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 5 * 60 * 1000);
    timer?.unref();
    try {
      const response = await fetch(new URL("/mcp", upstreamUrl), {
        method: req.method, headers, signal: controller.signal,
        body: ["GET", "HEAD"].includes(req.method) ? undefined : JSON.stringify(requestBody)
      });
      res.status(response.status);
      for (const name of ["content-type", "mcp-session-id", "mcp-protocol-version", "cache-control", "allow"]) {
        if (response.headers.has(name)) res.set(name, response.headers.get(name));
      }
      const isSSE = response.headers.get("content-type")?.includes("text/event-stream");
      if (isSSE) res.set("X-Accel-Buffering", "no");
      if (requestBody?.method === "tools/list" && response.ok) {
        const annotate = packet => {
          if (!packet?.result?.tools) return packet;
          packet.result.tools = packet.result.tools.filter(t => t.name !== "login");
          for (const tool of packet.result.tools) {
            const securitySchemes = [{ type: "oauth2", scopes: writes.has(tool.name) ? [SCOPE, WRITE_SCOPE] : [SCOPE] }];
            tool.securitySchemes = securitySchemes;
            tool._meta = { ...tool._meta, securitySchemes };
            if (tool.name === "download_material" || tool.name === "export_schedule_ics") {
              delete tool.inputSchema?.properties?.save_dir;
              tool.inputSchema.required = (tool.inputSchema?.required || []).filter(field => field !== "save_dir");
              tool.description += " Files are saved on the MCP server under " + DOWNLOAD_DIR + "; save_dir is fixed server-side.";
            }
          }
          return packet;
        };
        if (isSSE && response.body) {
          await pipeline(Readable.fromWeb(response.body), createToolsListSSETransform(annotate), res);
          return;
        }
        return res.json(annotate(JSON.parse(await response.text())));
      }
      if (response.body) await pipeline(Readable.fromWeb(response.body), res);
      else res.end();
    } catch (err) {
      if (cancelledByClient || res.destroyed || req.aborted
          || err?.code === "ERR_STREAM_PREMATURE_CLOSE") return;
      if (timedOut) {
        if (!res.headersSent) res.status(504).json({ error: "mcp_upstream_timeout" });
        else res.end();
        return;
      }
      console.error("mcp_proxy_failed", err?.message || "unknown");
      if (!res.headersSent) res.status(502).json({ error: "mcp_upstream_unavailable" });
      else res.end();
    } finally {
      if (timer) clearTimeout(timer);
      req.off("aborted", abortOnDisconnect);
      res.off("close", abortOnResponseClose);
    }
  };
  app.all(resource.pathname, authenticate, express.json({ limit: "1mb" }), proxy);
  return { app, provider };
}
