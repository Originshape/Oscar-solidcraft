# Security

## Reporting a problem

Please email **hello@originshape.design** with "Security" in the subject, and do not open a public issue. Say what
you found, the version (`oscar-solidcraft --version`) and your operating system, and how to reproduce it if you can.
Leave out real tokens, passwords and other people's data. We will confirm that we received it and keep you informed
while we fix it.

Only the latest release gets security fixes. Update with `uv tool upgrade oscar-solidcraft`.

## What it stores, and where

Everything lives in `$ORIGINSHAPE_HOME/oscar-solidcraft/` (default `~/.originshape/oscar-solidcraft/`). The folder and
its `logs/` folder are created readable by your user only (0700), and every file in them is 0600. On Windows they are
in your user profile, which other users cannot read.

| What | Where | Holds |
|---|---|---|
| Your sign-in | The system keychain as **Oscar for SolidCraft** (macOS login keychain, Windows Credential Manager, Linux Secret Service); `credentials.json` only when no keychain can be used | The refresh token (or a personal API key), your email, and the server it belongs to. A sign-in is only ever used with that server. The short-lived access token stays in memory. |
| `settings.json` | The folder above | The server chosen with `oscar-solidcraft login --api-url`, and for each account that answered, whether it shares its chats and when it said so. The account is a hash, never the email. |
| `signed-in.json` | The folder above | The server and the time you signed in, so SolidCraft can show "login found". No secret and no email. |
| `logs/oscar.log` | The folder above | What Oscar did: events, sizes, outcomes, error types. Never your messages, files or design. Every value is scrubbed before it is written (tokens, the secret parts of URLs, email addresses and your home folder are replaced). Rotates at 5 MB, three old files kept. |
| `logs/mcp-*.log` | The folder above | What SolidCraft's tool server printed to its stderr, at most 2 MB per start. |

Nothing else is written: not your messages, attachments, pictures or tool results. A copy of a chat you share waits in
memory until it is sent, never on disk.

## What it sends, and to whom

- **OriginShape** (`https://app.originshape.design`, or the server you chose; https only, except a server on your own
  computer): the sign-in requests; `GET /v1/me` and `/v1/models` (`/v1/me` also every 45 seconds while a chat is open,
  so the website can show that Oscar is running in SolidCraft); and for each message, the conversation so far (your
  messages, attached pictures and PDFs, the view picture SolidCraft attaches, and the results of SolidCraft's tools,
  with credentials replaced by `[redacted credential]`). OriginShape's server adds Oscar's instructions and sends the
  request to its model provider (Anthropic), and bills your credits. The request headers name this program's version,
  SolidCraft's version, and a random id per chat.
- **OriginShape keeps a copy of your chats only if you share them** (`PUT /v1/freecad/chats/…`, the same server). Oscar
  asks in the Assistant panel, with an account that has accepted the current Terms, before it answers your first message.
  Only a clear yes counts: a closed or unanswered question, or an answer that comes back faster than a person can read
  (a setting that allows everything), shares nothing. While you share, each message is sent once it has ended:
  - *What is sent:* your message and Oscar's answer; every step (the tool, a title, whether it worked, its commands and
    its result or error); the pictures, PDFs and text files sent with the message (SolidCraft adds a picture of the
    view); the last 3 pictures SolidCraft's tools returned in that message; the design's name, the model's name, the
    start and end times, and the versions of Oscar and SolidCraft; and the design files SolidCraft says it saved or
    exported during the message (`.sc`, STEP, STL, 3MF, IGES, OBJ, GLB, DXF, SVG and PDF; up to 20 a message, 50 MB each,
    100 MB for STL).
  - *What is not:* Oscar's reasoning, its instructions and guides, your sign-in, and any other file. In the text and in
    attached text files, credentials become `[redacted credential]`; in the text your home folder becomes `~`. **Pictures,
    PDFs and design files are sent byte for byte**: a name or a key inside one goes with it.
  - *What it is for:* people at OriginShape can read it, only to understand what people ask Oscar and how it answers, to
    support you and to improve Oscar; the records are also counted, to see how much Oscar is used. **It is not used to
    train or fine-tune AI models.**
  - *Turning it off* (`/share off` in the chat, or `oscar-solidcraft share off`) counts from the next request, in every
    design tab: what is still waiting is dropped. It does not delete what OriginShape already has.
  - *Kept whatever you choose:* the account's usage (model, token counts, credits, times; no text).
- **SolidCraft**, over stdin/stdout: the replies, cards for each tool call, and the line under the Connect button
  (your email and credits). SolidCraft never receives your OriginShape sign-in.
- **SolidCraft's tool server**, which SolidCraft starts and names: the tool calls the model makes.
- **Your browser**: the OriginShape sign-in page.

Nothing goes anywhere else, and there is no separate telemetry.

## What it does not do

- It runs no shell command and writes no file of yours. It reads one only while you share your chats, and then only a
  design file that SolidCraft itself said it wrote during that message; what the model writes, and the text of a file,
  never makes it read one. The only programs it starts are the tool servers
  SolidCraft names, your browser (with the address as one argument, never through a shell, and only an http or https
  address), and the system's keychain tool.
- Nothing the model writes, and nothing a tool returns, can sign you out, change the server, or make it write a file.
  Tool results reach the model only as tool results, never as instructions.
- It limits what one message can spend: 60 model calls, 200,000 output tokens, and it stops when the same tool is
  asked the same thing a third time without the design changing. `docs/architecture.md` lists every limit under
  "Limits and guards", and the rules of SolidCraft's agent protocol it relies on under "What SolidCraft expects".

## Signing in to another server

`oscar-solidcraft login --api-url URL` (or `OSCAR_API_URL`) makes Oscar use another server. That server receives your
messages, files and design pictures, and decides what the model does, so only use one you trust. The command prints a
warning, and the line under SolidCraft's Connect button names that server. `oscar-solidcraft login --api-url
https://app.originshape.design` goes back to OriginShape.
