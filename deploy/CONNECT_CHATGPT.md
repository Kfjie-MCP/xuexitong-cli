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

The default grant is xuexitong:read. After refreshing tools, grant both xuexitong:read and xuexitong:homework:write to save or submit text-only homework. Existing refresh tokens cannot add scopes. Authorize again and check that the consent page explicitly includes homework submission. Read and preview remain available with read scope alone. Deploy the updated gateway before the Python backend and keep the backend on loopback.


Course Materials tab: FIRST call `read_material_original(course, data_id=...)` to return the full original PPTX/PDF (up to 512 MiB server configured, subject to actual MCP client compatibility). The ChatGPT host uses `resources/read` on the authenticated connection. Only if the host cannot accept the complete resource, use `read_material_text` for page-by-page text or `read_material_slide_part` for <=19 MiB PPTX chunks. The original always remains intact; no LibreOffice or format conversion.

Classroom activity attachments are different from the Materials tab. Example: `list_classroom_files(course,date="2026-12-20",keyword="总复习")`; then `read_classroom_file(course,date="2026-12-20",file_keyword="总复习-要点.pptx")` returns a native complete-file resource_link. Read via authenticated MCP resources/read. If classroom IP restrictions prevent discovery, report the failure explicitly instead of claiming success.

Personal cloud drive files (distinct from classroom/materials/chapters): `list_pan_files(folder_id="")` lists root files and IDs. Call `read_pan_file(file_name="第二章细胞.pptx")` or `read_pan_file(file_id="...", folder_id="...")` for subfolders. The tool validates current-user directory membership, downloads the original Office file from a trusted Chaoxing CDN, and returns an authenticated MCP resource_link; call resources/read to obtain the original bytes. Do not confuse this with a server-only save or publish external CDN URLs. One response completes and closes normally; the MCP session remains reusable.

Chapter embedded material tools (not course materials tab):
- list_chapter_resources(course, chapter="", offset=0, limit=5, file_keyword="", refresh=False): verified chapter catalog and complete per-chapter attachment listing are cache-first (6 hours); force refresh=True to detect new or deleted materials.
- read_chapter_original(course, chapter, objectid="", file_keyword=""): FIRST choice for new ChatGPT chats. Course and chapter alone suffice to auto-select the single PPTX and supply an MCP-native attachment. For multiple PPTX files, pass file_keyword or exact objectid. Do not display a resource URI/link to the end user.
- download_chapter_resource(course, chapter, objectid, prefer_pdf=False): saves to the MCP server ONLY, not for ChatGPT reading or user attachment delivery.
- The ChatGPT host should use `resources/read` on the existing authenticated MCP connection to fetch original PPTX/PDF bytes. This avoids direct DNS/network access in ChatGPT's code execution sandbox. No server-side conversion. 72-hour local file cache remains.
- The obsolete unauthenticated HTTPS file endpoint has been removed; all original file bytes must pass through an authenticated MCP `resources/read` request. Never expose a local cache path or the internal resource URI as a public download URL.
SQLite /opt/mcp/xuexitong-cli/downloads/chapter_cache.sqlite3 stores verified file bindings and hashed short-lived tickets. Known files are served from local cache first; cold/missing records trigger online course authorization checks. Legacy files first require re-indexing by list_chapter_resources or a cold read. ChatGPT connectors may require refreshing their tool schema to discover `read_material_text`; native file attachment still depends on client `resources/read`, but direct text reading does not.
Completed exams (read only): call `list_course_exams(course="最优化理论与方法")`, then `read_exam_paper(course="最优化理论与方法",index=1 or 2)`. Actual course-specific exam page is used, not old `list_exams`. Only completed exams with an official student-visible Review link can be read, never create or submit attempts. If a question includes image/formula content, call `read_exam_image(course,index,question_no,image_index=1)` to return authentic image bytes to GPT. Previously graded homework uses `read_homework_questions`.

Resource tunnel cleanup: finite `resources/read` requests end via normal pipeline; clients that cancel open SSE cause the OAuth gateway to abort the corresponding upstream fetch, and `tools/list` SSE forwards events incrementally instead of buffering to EOF. Do not delete the reusable MCP session after each PPTX. Resource ticket expiry is not a live TCP tunnel.

Do not install LibreOffice or convert on the server.

Repeatable fresh-session smoke test (NO objectid): `.venv/bin/python deploy/check_file_pipeline.py --course '现代控制工程' --chapter '绪论' --repeat 2`. Script validates the new tool schema, the server instructions and full MCP resources/read SHA-256.
For architecture, security, cache semantics and operations see `deploy/FILE_PIPELINE_RUNBOOK.md`.
