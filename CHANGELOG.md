# Changelog

## 0.2.0 (2027-01-01)

- **You can share your chats with OriginShape, and Oscar asks first.** With an account that has accepted the current
  Terms, the first message in a chat brings up a question in the Assistant panel: **Share my chats** or **Don't share**.
  Nothing is shared before you say yes, and Oscar answers your message either way. A shared chat is kept on OriginShape's
  server: your messages and the answers, each step with its commands and result, the pictures and files sent with your
  messages, the pictures Oscar took of the design, and the design files it saved or exported. People at OriginShape can
  read it; it is used to understand what people ask Oscar, to support you and to improve Oscar, **never to train or
  fine-tune AI models**. You find your shared chats in the studio on originshape.design.
- `/share on` and `/share off` in the chat, or `oscar-solidcraft share on` and `share off` in a terminal, change the
  answer at any time. `oscar-solidcraft status` shows it.
- `README.md` and `SECURITY.md` say what a copy holds, what it leaves out and how it is sent.

## 0.1.1 (2026-12-03)

- While a chat is open, Oscar checks in with OriginShape every 45 seconds (`GET /v1/me`), so the website's
  Integrations page shows SolidCraft as **Running** for as long as Oscar is connected, not only while it is answering.
  The same call keeps the credits under the Connect button current, and shows "Not signed in" within a minute when the
  sign-in is revoked on the website.

## 0.1.0 (2026-10-29)

First release.

- An Agent Client Protocol agent for SolidCraft 0.26's Assistant panel: `initialize`, `authenticate`, `logout`,
  `session/new`, `session/prompt`, `session/cancel`, `session/set_model`, `session/set_config_option` and
  `session/set_mode`, over newline-delimited JSON-RPC on stdin/stdout.
- Sign in to OriginShape with the browser (the panel's **Sign in with OriginShape** button) or with a code
  (`oscar-solidcraft login --device`); the sign-in is kept in the system keychain as "Oscar for SolidCraft" and shared
  safely by every SolidCraft design tab. `oscar-solidcraft login`, `logout` and `status` in a terminal.
- Uses the MCP tool server SolidCraft hands over (`solidcraft-app`): tool cards with SolidCraft's titles, calls one at
  a time with a 6-minute limit, cancellation that reaches the tool server.
- Streams text and short summaries of its reasoning as they arrive, through OriginShape's metered gateway (Origin1
  and Origin1 Super), with prompt caching, a picture budget, retries for network trouble, and clear messages for
  credits, approval, rate limits and an outdated version.
- Keeps the conversation append-only so the model's signed thinking stays valid: old pictures are pruned only when a
  new message starts (thinking is cleared with them), and a round refused for a stale thinking signature (for example
  after OriginShape updates Oscar's instructions) is retried once without thinking.
- Shows `you@example.com · N credits` under the panel's Connect button (plus the server's name when it is not
  OriginShape's own), and writes `signed-in.json` so SolidCraft can tell a sign-in exists.
- Guards against a runaway message: at most 60 model calls, 200,000 output tokens and six retries per message, and it
  stops when the same tool is asked the same thing a third time without the design changing.
- Treats what it receives as untrusted: size, count and nesting limits on SolidCraft's messages, prompts, tool lists
  and tool results; pictures and PDFs checked before they enter the conversation; a sign-in listener that answers only
  its own callback; a sign-in kept only for the server that issued it; private (0700/0600) files; a log scrubbed of
  tokens, URL secrets and email addresses; nothing but JSON-RPC on stdout and no tracebacks on stderr. `SECURITY.md`
  says what it stores and sends.
