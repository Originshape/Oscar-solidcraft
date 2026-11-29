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
| `settings.json` | The folder above | The server chosen with `oscar-solidcraft login --api-url`. |
| `signed-in.json` | The folder above | The server and the time you signed in, so SolidCraft can show "login found". No secret and no email. |
| `logs/oscar.log` | The folder above | What Oscar did: events, sizes, outcomes, error types. Never your messages, files or design. Every value is scrubbed before it is written (tokens, the secret parts of URLs, email addresses and your home folder are replaced). Rotates at 5 MB, three old files kept. |
| `logs/mcp-*.log` | The folder above | What SolidCraft's tool server printed to its stderr, at most 2 MB per start. |

Nothing else is written: not your messages, attachments, pictures or tool results.

## What it sends, and to whom

- **OriginShape** (`https://app.originshape.design`, or the server you chose; https only, except a server on your own
  computer): the sign-in requests; `GET /v1/me` and `/v1/models` (`/v1/me` also every 45 seconds while a chat is open,
  so the website can show that Oscar is running in SolidCraft); and for each message, the conversation so far (your
  messages, attached pictures and PDFs, the view picture SolidCraft attaches, and the results of SolidCraft's tools,
  with credentials replaced by `[redacted credential]`). OriginShape's server adds Oscar's instructions and sends the
  request to its model provider (Anthropic), and bills your credits. The request headers name this program's version,
  SolidCraft's version, and a random id per chat.
- **SolidCraft**, over stdin/stdout: the replies, cards for each tool call, and the line under the Connect button
  (your email and credits). SolidCraft never receives your OriginShape sign-in.
- **SolidCraft's tool server**, which SolidCraft starts and names: the tool calls the model makes.
- **Your browser**: the OriginShape sign-in page.

Nothing goes anywhere else, and there is no separate telemetry.

## What it does not do

- It runs no shell command and reads or writes no file of yours. The only programs it starts are the tool servers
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
