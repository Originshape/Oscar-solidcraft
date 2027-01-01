# Architecture

`oscar-solidcraft` sits between three parties:

```
 SolidCraft (Assistant panel)        oscar-solidcraft                    OriginShape (app.originshape.design)
 ───────────────────────────         ────────────────                    ──────────────────────────────────
  ACP client  ── stdin/stdout ──▶  acp.Agent ── turn.Turn ── gateway ──▶ /v1/llm/anthropic/v1/messages
  (JSON-RPC, one process            │              │                      (adds Oscar's prompt + guides,
   per design tab)                  │              └── mcp.McpServer        meters credits, relays SSE)
                                    │                    │ stdio          /oauth/*, /v1/me, /v1/models,
                                    │                    │                /v1/freecad/chats (shared chats)
                                    └── auth/* ──────────┼──────────────▶
                                                         ▼
                                        solidcraft-cli mcp --connect …   (SolidCraft's tools, given in
                                        ("solidcraft-app")                 session/new)
```

The program↔server contract is summarised below, and the rules SolidCraft's ACP client imposes under "What SolidCraft
expects".

## Modules

| Module | Job |
|---|---|
| `cli.py` | The command: no arguments runs the agent; `--version` (imports nothing else: SolidCraft gives it 3 s); `login [--device] [--api-url]`, `logout`, `status`, `share [on\|off]`. |
| `identity.py` | Every name that differs from Oscar for FreeCAD: OAuth client id, user agent, keychain item, folders, device-name fallback, update command. |
| `auth/` | Sign-in, ported from Oscar for FreeCAD with its tests: loopback PKCE and device flows, discovery, the keystore (keychain/file/memory) with a cross-process refresh lock, the session (single-flight refresh, rotation, one silent retry on 401), `/v1/me` and `/v1/models`. |
| `jsonrpc.py` | Newline-delimited JSON-RPC 2.0 for both ACP (our stdio) and MCP (each child's stdio): concurrent request handling, one writer per stream, -32601 for unknown methods. |
| `acp.py` | The agent: `initialize`, `authenticate`, `logout`, `session/new`, `session/prompt`, `session/cancel`, `session/set_model`, `session/set_config_option`, `session/set_mode`; sessions; the status label; shutdown. |
| `mcp.py` | The MCP client: start what SolidCraft gives — with SolidCraft's own `SOLIDCRAFT_MCP_ALL_TOOLS=1` set unless the environment decided otherwise, because the panel's server lists only the eight core tools while Oscar is the agent the wider set is for (`OSCAR_MCP_ALL_TOOLS=off` leaves it) — handshake, paged `tools/list`, `tools/call` with a 360 s limit, `notifications/cancelled`, stop. |
| `tools.py` | The tool list the model sees (names, `crash_reports` left out, `oscar_guide` left to the server), card titles and kinds, MCP results → tool results and cards. |
| `conversation.py` | The history as Anthropic messages: prompt blocks → content, the append-only rule, cache breakpoints on copies, the stepwise picture budget (which strips thinking when it edits). |
| `gateway.py` | One model round: headers and body, the SSE parser, the message builder, the error table, retries. |
| `turn.py` | The loop for one prompt: rounds, tool calls in order, `oscar_guide` placeholders, stop reasons, cancellation, the version gate, the safety valves and the stale-signature retry. |
| `sharing.py` | Whether the user lets OriginShape keep a copy of their chats: the question in the chat, the answer kept per account, `/share`. |
| `transcript.py` | What one message did, for that copy: text, attached files, tool calls in plain words, pictures, and the files SolidCraft says it wrote. |
| `records.py` | What of it is sent (cleaned, cut to the server's limits), and the thread that sends it. |
| `status.py` | The status label text and the `signed-in.json` marker, both driven by `auth.session.on_change`. |
| `errors.py` | The errors SolidCraft sees, and the "auth" sanitizer every non-sign-in message passes through. |
| `browser.py` | Opens the sign-in page detached (no stdio, its own session), and only an http(s) URL, as one argument, never through a shell. |
| `threads.py` | Blocking work on daemon threads, so nothing in flight can keep the process alive after SolidCraft closes stdin. |
| `logs.py`, `context_guard.py`, `fsretry.py` | The log file (every value scrubbed: tokens, URL secrets, emails, the home folder), credential redaction, Windows-safe atomic replace (all from Oscar for FreeCAD). |

## A session

1. `initialize`: capabilities (pictures and embedded PDFs yes, audio no, stdio MCP only, `logout`), and two sign-in
   methods: `originshape` (type `agent`: SolidCraft shows **Sign in with OriginShape**) and `originshape-device`
   (type `terminal`: SolidCraft shows `oscar-solidcraft login --device` to copy). It never fails for sign-in reasons.
2. `session/new`: a local check of the stored sign-in (-32000 when there is none), then in parallel a token renewal
   (8 s at most), the MCP servers (15 s each) and `/v1/models` (4 s, else the built-in Origin1 / Origin1 Super). The
   reply carries `models` (what SolidCraft 0.26 reads) and `configOptions` (what the current ACP spec says). A
   server that fails to start leaves the session without its tools, and the first prompt says so. SolidCraft's Test
   button gives `initialize` and `session/new` one 20 s deadline; signed in, both answer in about 0.2 s against a
   local server, and in at most about 8 s when OriginShape is slow to renew the token.
3. `authenticate`: the loopback sign-in. The browser opens detached; the label says "Finish signing in in your
   browser…"; the website's result page is `<app>/device/done?app=solidcraft&result=<outcome>`. A second
   `authenticate` cancels the first. Every failure is -32000, so SolidCraft shows its sign-in box again.
4. While a chat is open, until the process ends: `GET /v1/me` every 45 s (`HEARTBEAT_S`). OriginShape's Integrations
   page shows SolidCraft as *Running* while a sign-in of this client was used in the last 3 minutes, and the server
   records a use at most once a minute, so a use lands every 90 s and one lost call doesn't show it stopped. The same
   call keeps the label's credits current and notices a sign-in revoked on the website; the label is sent only when it
   changed. Signed out, nothing is asked; a failed call is logged and the next one goes out on time.

## A turn

```
session/prompt
  ├─ "/share", "/share on", "/share off" → answered here, no model call
  ├─ version gate: /v1/me client.min_version (cached 30 s)        → 426 error if too old
  ├─ sharing: no answer from this account yet → the question ("Sharing chats" below); yes → keep a transcript
  ├─ prune pictures (more than 6 → keep the newest 3, and strip every thinking block), BEFORE the prompt joins
  ├─ user message from the prompt blocks (text, image, PDF document, text resources), credentials redacted
  └─ up to 60 rounds:
       ├─ safety valve only: more than 12 pictures, or a request over 24 MB → prune (and strip) the same way
       ├─ request: system = [SolidCraft's _meta.systemPrompt.append, each MCP server's instructions, context line
       │           fixed for the session]; tools = MCP tools; messages = history; cache_control on copies (last
       │           system block, last tool, newest user message, the one before: at most 4);
       │           thinking {adaptive, display: summarized}; max_tokens from the catalog
       ├─ 400 "Invalid `signature` in `thinking` block" / "bound to a different conversation" → strip all thinking,
       │           send the round once more (logged, nothing shown); a second failure is a normal error
       ├─ stream: text → agent_message_chunk, thinking summaries → agent_thought_chunk; the assistant message is
       │           kept as received (a text note is appended when it holds only thinking)
       ├─ tool_use → for each call, in order:
       │     oscar_guide → card "oscar_guide: <name>" (read, completed); result "Supplied by the OriginShape server."
       │     MCP tool    → card mcp__<server>__<tool> pending → in_progress → tools/call → completed | failed
       ├─ guards → max_turn_requests with a line in the chat: the same tool and input a 3rd time without a
       │           successful edit in between (not run), 200,000 output tokens in this prompt (calls not run)
       └─ end_turn / stop_sequence → end_turn; max_tokens; refusal; 60 rounds → max_turn_requests
session/cancel → the task is cancelled: the HTTP socket is shut, the MCP call gets notifications/cancelled, every
                 unanswered tool call gets a "stopped" result, and the prompt answers stopReason "cancelled".
afterwards     → the transcript, if there is one, goes to the recorder, however the turn ended
               → /v1/me again, and the status label "you@example.com · N credits".
```

Errors from the gateway become JSON-RPC errors, never a text reply (a text-only `end_turn` makes SolidCraft say "The
model didn't use SolidCraft's tools"): 401 after the silent renewal → -32000 "sign in again"; 402 → 402 with the
billing link; 403 waitlisted/suspended → 403; 429 → wait `Retry-After` (≤ 20 s, twice); 5xx, network and
`overloaded_error` → two retries with back-off, with "(connection dropped, trying again)" when text was already shown,
and never more than six retries for the whole prompt; then "Oscar couldn't reach the model service." Only -32000 may
contain "auth": SolidCraft reads any message containing it as "sign-in needed".

## Sharing chats

OriginShape keeps a copy of a chat only when the user said yes. The copy, the server's side and the admin's and the
user's pages are the same as for Oscar for FreeCAD.

- **The question.** This program has no window, so it asks in the chat: a message with what a copy holds and what it is
  for, then ACP's `session/request_permission` with "Share my chats" (`allow_once`) and "Don't share" (`reject_once`).
  The turn waits for the answer (180 s at most), then goes on whatever it was. It is asked only when the account is
  approved and accepted the Terms in force (`/v1/me` `consent.terms_current`): the server takes no record otherwise.
- **Only a clear yes counts.** Cancelled, unsupported, timed out, or answered within 0.7 s (a client that allows
  everything by itself) is no answer: nothing is shared, and a later chat asks again, 3 times in all.
- **One answer per account and server**, in `settings.json` under a hash. Every process reads it again before every
  request, so `/share off` in one design tab stops them all. `sharing.WORDING` goes up when what is shared, or why,
  changes; everyone is then asked again.
- **What a turn becomes** (`transcript.py`): the message as typed and its files; Oscar's text; each tool call with a
  title, its commands one per line and SolidCraft's result, laid out to be read; the last 3 pictures; the files
  SolidCraft wrote. Only SolidCraft's own result names such a file, with its `path` and size in `bytes`. It is read when
  it is sent, if it has a CAD extension, is a regular file, and was written during the turn.
- **Sending** (`records.py`): one daemon thread, `PUT /v1/freecad/chats/{session id}/turns/{n}`, then
  `PUT …/files?name=&kind=attachment|output&turn=` for each file. The session id is the `x-oscar-session` of the chat's
  model requests, which is how the server finds the credits it used. Network trouble, 429 and 5xx are tried again after
  2, 10 and 30 s; anything else drops the record. A failure never reaches the chat.

## The server contract

| What | Value |
|---|---|
| OAuth client | `oscar-solidcraft`, scopes `oscar:chat oscar:account offline_access`, redirect `http://127.0.0.1:<port>/callback` |
| After the browser sign-in | 303 to `<app>/device/done?app=solidcraft&result=<outcome>` |
| Model call | `POST /v1/llm/anthropic/v1/messages`, `Authorization: Bearer <access token>`, `stream: true`, `thinking: {"type": "adaptive", "display": "summarized"}`, model `origin1` / `origin1-super` |
| Headers | `user-agent: Oscar-SolidCraft/<v>`, `x-oscar-client: oscar-solidcraft/<v>+solidcraft-<SolidCraft v>`, `x-oscar-session: <ACP session id>`, `x-oscar-project: <first 32 hex of sha256(session id)>` |
| Account | `GET /v1/me` (`client.latest_version` / `client.min_version` for the version gate and "update available"), `GET /v1/models` |
| Running | `GET /v1/me` every 45 s while a chat is open: the website's *Running* is "this client's sign-in was used in the last 3 minutes" (`GET /v1/me/devices` `online`) |
| Shared chats | `PUT /v1/freecad/chats/{session id}/turns/{n}` and `PUT …/files?name=&kind=&turn=` (raw bytes); the server tells the two apps apart by the OAuth client; 403 `terms_required` until the account accepted the Terms in force |
| Guides | the model calls `oscar_guide {name}`; this program answers `"Supplied by the OriginShape server."`; the server puts the guide in |
| Errors | `{"type":"error","error":{"type","code","message","action_url"?,"details"?}}` |

## What SolidCraft expects

The rules of SolidCraft 0.26's ACP client that this program is built around, as read in SolidCraft's source. Each one
is also stated where the code depends on it (`acp.py`, `errors.py`, `tools.py`, `mcp.py`, `browser.py`):

- **"auth" means sign in.** Any JSON-RPC error with code -32000, or whose message contains "auth" (any case, so
  "OAuth", "author", "Unauthorized" and a `/oauth/` link count), on any request, makes SolidCraft drop the session
  and show its sign-in box; after a successful `authenticate` it runs `session/new` again and resends the message.
  So -32000 (`SignInRequired`) is the only error that may say anything; every other message goes through
  `errors.safe_message`, which rewrites any word or link holding "auth". `initialize` never fails for sign-in reasons:
  if it did, SolidCraft would show no sign-in method at all.
- **The Test button** sends `initialize`, then `session/new` with `mcpServers: []`, and gives both ONE 20 s deadline.
  `session/new` therefore decides quickly (a local check of the stored sign-in, a token renewal of at most 8 s, the
  model list of at most 4 s). `--version` gets 3 s and no network.
- **Sign-in methods.** A method of type `agent` becomes a button "Sign in with {name}" that sends `authenticate`
  (with no timeout); type `terminal` shows `oscar-solidcraft` plus its `args` for the user to copy.
  `_auth/status_update` is a notification whose `label` shows under the Connect button. A file named
  `signed-in.json` only makes the agent list say "login found".
- **Tool cards.** SolidCraft recognises its own tools by the card title `mcp__<server>__<tool>` (the server name
  containing "solidcraft"), reads `rawInput` (objects up to 64 KiB) and parses up to 64 KiB of the result text as
  JSON to build the card's summary. It drops any stdout line over 8 MiB, so a card stays well under that.
- **Every prompt is answered.** After `session/cancel` SolidCraft stays busy until `session/prompt` is answered, with
  no timeout of its own; a stopped turn answers `stopReason: "cancelled"`. A text-only `end_turn` reply to an
  edit-sounding prompt makes SolidCraft say the model did not use its tools, so failures are JSON-RPC errors, not text.
- **Several processes, several sessions.** Each design tab runs its own agent process, all sharing one stored
  sign-in (hence the cross-process refresh lock). "New chat" sends `session/new` again to the same process, after
  cancelling a running turn; leaving a tab cancels the turn but keeps the process.
- **Tools work only inside a turn.** SolidCraft's tool server refuses calls outside a `session/prompt` (`tools/list`
  and the MCP handshake are answered locally). It may hold a call for the user's Allow/Deny for 240 s and return
  `still running:` after about 300 s, hence the 360 s call limit.
- **Shutdown.** SolidCraft closes our stdin, then 1.2 s later sends SIGTERM to the whole process group, then SIGKILL.
  The browser is started in its own session so the group kill does not close it.
- **stderr is shown.** When the agent exits, SolidCraft shows its last 6 stderr lines in the chat (and a future
  version may log every JSON-RPC line). So nothing secret, and no traceback or file path, is ever written to stderr or
  stdout; the log file gets the details.

## Limits and guards

Everything that reaches this program from outside (SolidCraft, a tool server, the OriginShape server, the model's
own output) is treated as possibly hostile or broken. The limits, and where they live:

| What | Limit | Where |
|---|---|---|
| A JSON-RPC line (ACP and MCP) | 64 MiB; nesting at most 64 levels (deeper messages are refused with -32600 before any code reads them); ids must be strings or integers | `jsonrpc.py` |
| Our stdin and stdout | Moved off fds 0 and 1, which point at the null device: no child process and no stray `print` can read SolidCraft's requests or write into the reply stream | `jsonrpc.stdio_transport` |
| stderr | Tracebacks and warnings go to the log as their type only | `acp.quiet_stderr` |
| What the client says about itself | `clientInfo` name, title and version: 64 printable characters each; `_meta.systemPrompt.append`: 32,000 characters; at most 8 tool servers per session | `acp.py` |
| A prompt | 100 blocks; a picture 10 MB and a PDF 16 MB decoded; 24 MB in all. Larger is refused with a 413 error. A picture or PDF that is not valid base64, or not the format it claims, becomes a note (it would make every later request of the chat fail) | `conversation.py` |
| A tool server's handshake | 20 pages of `tools/list`, 400 tools read, 16,000 characters of instructions; its stderr is drained into `logs/mcp-<name>.log`, at most 2 MB per start | `mcp.py` |
| The tools offered to the model | 200 tools and 256 KB of definitions in all; a tool's own name must be printable text of at most 128 characters (the model's copy is renamed to `^[a-zA-Z0-9_-]{1,64}$`), its schema at most 32 KB, its description is clipped to 8,000 characters | `tools.py` |
| A tool result | 100 content blocks, 50,000 characters of text for the model, 8 pictures of at most 10 MB each and 16 MB together (each checked as above), a card of at most 6 MB; an error a tool server sends: 2,000 characters | `tools.py` |
| The model's stream | 64 MiB per round, 16 MiB per event; a tool input nested deeper than 64 levels is refused like one that is not JSON | `gateway.py` |
| One prompt's spending | 60 rounds; the same tool with the same input 3 times without a successful edit in between (the third is not run); 200,000 output tokens; 6 retries over all its rounds (2 per round for 5xx and network, 2 for 429) | `turn.py`, `gateway.py` |
| A shared chat | 100,000 characters of message, 400,000 of answer; 500 steps and 2 MB of them, a step's result 4,000 characters and its commands 100,000; 20 files SolidCraft wrote per message, 50 MB each (100 MB for STL); 50 turns and 64 MB waiting to be sent, the oldest lose their files first | `records.py`, `transcript.py` |
| The sign-in listener | 127.0.0.1 on a random port; only `GET /callback` with the right `Host`; 16 KB and 10 s per request; 16 connections at once; a callback with the wrong state is answered "mismatch" and does not end the sign-in; the result page is the fixed `/device/done?app=solidcraft&result=<outcome>` on the app's origin | `auth/loopback.py` |
| Server URLs | https, or http on a loopback host; no user name or password; a plain DNS name or IP literal as the host; discovery's issuer and token endpoints on the API URL's own origin; no redirect is ever followed; TLS verification is never turned off | `auth/config.py`, `auth/discovery.py`, `auth/transport.py`, `gateway.py` |
| A stored sign-in | Bound to the API URL it was issued for: another server (a changed `OSCAR_API_URL` or `login --api-url`) starts signed out | `auth/keystore.py` |

## Preserved thinking

Each thinking block's signature binds the exact prefix before it: `system`, the tool set (sorted by name) and every
earlier message. Changing any of it invalidates every later thinking block, and the API refuses the request (for
accounts created from 2026-08-31 on). Removing thinking blocks is allowed. So the history is append-only: content is
cleaned when it enters, `cache_control` goes on copies, `system` and `tools` are fixed per session (the context line's
date included), and the only edit, pruning old pictures, happens when a new prompt starts and removes every thinking
block in the same step. Appending is always safe: a new prompt merged into a trailing user message, the results of a
stopped round, a tool call dropped from the newest reply at `max_tokens`. When the server changes Oscar's prompt under
a running conversation, the next round is refused once; the turn strips the thinking and sends it again. The tests'
fake gateway enforces the same binding on every request.

## Why Oscar's prompt is on the server

The program runs a generic loop and holds no Oscar prompt and no guides:

- **Updates without reinstalls.** SolidCraft ships about one release a day, and its tools and command ids change with
  it. Oscar's SolidCraft knowledge changes with a server deploy, not with every user running `uv tool upgrade`.
- **The prompt stays private.** This program can be public (its source is Apache-2.0) without publishing Oscar's
  prompt or guides; the server adds them only for this client's OAuth tokens.
- **Caching still works.** The server's additions are fixed and come first; this program puts the cache breakpoints
  itself (the server adds none), so a request never carries more than Anthropic's four.

## Processes and files

- SolidCraft runs one agent per design tab. They share the stored sign-in; a refresh holds a lock file
  (`$ORIGINSHAPE_HOME/oscar-solidcraft/.refresh_<hash>.lock`) and adopts a token another process already rotated, so
  a used refresh token is never sent (the server would end the sign-in for all of them).
- stdout carries only JSON-RPC lines, written by one thread on a private copy of the descriptor; fds 0 and 1 point
  at the null device, so the tool servers, the browser and the keychain tools never inherit our stdio. stderr carries
  nothing but a warning when the log cannot be written, or one line naming the error type after a crash (SolidCraft
  shows the last stderr lines to the user). The log is `logs/oscar.log`.
- Files: `$ORIGINSHAPE_HOME/oscar-solidcraft/` and its `logs/` folder are created readable by the user only (0700),
  and every file in them is 0600. On Windows they live in the user's profile, whose permissions already keep other
  users out.
- Shutdown: on EOF or SIGTERM the agent cancels turns and the sign-in, stops the MCP servers (EOF, terminate, kill)
  and exits in well under SolidCraft's 1.2 s. In the same time each turn of a shared chat still waiting gets one try,
  without its files, unless the sign-in would have to be renewed first: a renewal cut off half-way would sign the user
  out.
