# Connect Xuexitong to ChatGPT

Endpoint: https://mcp.example.com/xuexitong/mcp
Protocol: Streamable HTTP
Authentication: OAuth (independent learning-platform authorization password)
Resource metadata: https://mcp.example.com/.well-known/oauth-protected-resource/xuexitong/mcp
Authorization metadata: https://mcp.example.com/.well-known/oauth-authorization-server/xuexitong

Use ChatGPT web > Plugins > + > Add custom MCP server.
The site asks for a one-time owner password during OAuth authorization.
To view the password over SSH: sudo cat /var/lib/xuexitong-mcp-auth/password
This is NOT the learning platform login password.

Remote tool "login" is deliberately unavailable: learning platform credentials are stored
only in the server's private config file. Other tools are available only after OAuth.
File downloads and ICS exports are confined to /opt/mcp/xuexitong-cli/downloads.

Service management:
  sudo systemctl status xuexitong-mcp-oauth
  sudo systemctl restart xuexitong-mcp-oauth
  sudo journalctl -u xuexitong-mcp-oauth -n 30 --no-pager

Keep passwords, cookies, and OAuth DB out of Git.


Chapter embedded material tools (not course materials tab):
- list_chapter_resources(course, chapter="", offset=0, limit=5, file_keyword="", refresh=False): verified chapter catalog and complete per-chapter attachment listing are cache-first (6 hours); force refresh=True to detect new or deleted materials.
- read_chapter_original(course, chapter, objectid="", file_keyword=""): FIRST choice for new ChatGPT chats. Course and chapter alone suffice to auto-select the single PPTX and supply an MCP-native attachment. For multiple PPTX files, pass file_keyword or exact objectid. Do not display a resource URI/link to the end user.
- download_chapter_resource(course, chapter, objectid, prefer_pdf=False): saves to the MCP server ONLY, not for ChatGPT reading or user attachment delivery.
- The ChatGPT host should use `resources/read` on the existing authenticated MCP connection to fetch original PPTX/PDF bytes. This avoids direct DNS/network access in ChatGPT's code execution sandbox. No server-side conversion. 72-hour local file cache remains.
- The obsolete unauthenticated HTTPS file endpoint has been removed; all original file bytes must pass through an authenticated MCP `resources/read` request. Never expose a local cache path or the internal resource URI as a public download URL.
SQLite /opt/mcp/xuexitong-cli/downloads/chapter_cache.sqlite3 stores verified file bindings and hashed short-lived tickets. Known files are served from local cache first; cold/missing records trigger online course authorization checks. Legacy files first require re-indexing by list_chapter_resources or a cold read. A ChatGPT connector may require refresh to update its tool description; downloading/mounting support depends on the client.
Do not install LibreOffice or convert on the server.

Repeatable fresh-session smoke test (NO objectid): `.venv/bin/python deploy/check_file_pipeline.py --course '现代控制工程' --chapter '绪论' --repeat 2`. Script validates the new tool schema, the server instructions and full MCP resources/read SHA-256.
For architecture, security, cache semantics and operations see `deploy/FILE_PIPELINE_RUNBOOK.md`.
