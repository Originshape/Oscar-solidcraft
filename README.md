# Oscar for SolidCraft

Oscar from OriginShape, in [SolidCraft](https://solidcraft.io)'s Assistant panel.

`oscar-solidcraft` is a small program that SolidCraft runs as an
[Agent Client Protocol](https://agentclientprotocol.com) (ACP) agent. It signs you in to your OriginShape account in
the browser, sends your messages to OriginShape's model service (which bills your OriginShape credits), and builds the
design with SolidCraft's own tools (`batch`, `execute`, `measure`, `screenshot` …). Oscar's CAD know-how lives on
OriginShape's server, so Oscar gets better with a server update; this program only connects the pieces.

## Requirements

- SolidCraft **0.26 or newer**, the desktop app (the browser version has no Assistant panel).
- An OriginShape account. Sign-in happens on [originshape.design](https://app.originshape.design); new accounts get
  trial credits.
- [uv](https://docs.astral.sh/uv/) to install it (uv brings its own Python; Python 3.10 or newer otherwise).

## Install

```sh
uv tool install oscar-solidcraft
```

This puts an `oscar-solidcraft` command in `~/.local/bin`, which SolidCraft searches. Check it with
`oscar-solidcraft --version`. Update later with `uv tool upgrade oscar-solidcraft`.

## Add it to SolidCraft

1. **Preferences → AI → Add agent → Custom command**, and enter `oscar-solidcraft`.
2. Press **Test**. Before you have signed in it reports "Sign-in needed"; that is expected.
3. Open the **Assistant** panel, pick Oscar and press **Connect**.
4. Press **Sign in with OriginShape**. Your browser opens on originshape.design; approve there, and the panel is
   ready. The line under the Connect button then shows `you@example.com · 42.5 credits`.

No browser on this computer? Choose **OriginShape with a code** instead: SolidCraft shows a command to copy. Run it
(`oscar-solidcraft login --device`) in a terminal, enter the code it prints on any device, then press
**I've signed in: connect again**.

Pick **Origin1** or **Origin1 Super** in the panel's model menu. Each design tab runs its own Oscar; they share one
sign-in.

## Commands

| Command | What it does |
|---|---|
| `oscar-solidcraft` | Runs the agent on stdin/stdout. SolidCraft starts it; you don't run it yourself. |
| `oscar-solidcraft login` | Signs in with your browser. |
| `oscar-solidcraft login --device` | Signs in with a code, for a computer without a browser. |
| `oscar-solidcraft login --api-url URL` | Signs in to another OriginShape server and keeps using it (saved). It warns you first: that server receives your messages and design pictures. |
| `oscar-solidcraft logout` | Signs out on this computer and revokes the sign-in. |
| `oscar-solidcraft status` | Who is signed in, credits, the server, where the sign-in is kept, and the log folder. |
| `oscar-solidcraft --version` | Prints the version. |

You can also sign Oscar out from the website: **Settings → Devices**, then revoke the app.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `OSCAR_API_URL` | `https://app.originshape.design` | The OriginShape server (wins over `login --api-url`). Any other server is named in the line under SolidCraft's Connect button. |
| `ORIGINSHAPE_HOME` | `~/.originshape` | Oscar keeps its files in `$ORIGINSHAPE_HOME/oscar-solidcraft/`. |
| `OSCAR_CREDENTIAL_STORE` | `auto` | Where the sign-in is kept: `auto` (the system keychain, else a file), `keychain`, `file` or `memory`. |
| `OSCAR_CREDENTIAL_FILE` | `$ORIGINSHAPE_HOME/oscar-solidcraft/credentials.json` | The file used by `file` (and by `auto` without a keychain). |
| `OSCAR_LOG_LEVEL` | `info` | `debug`, `info`, `warning` or `error`. |
| `BROWSER` | the system's | The command that opens the sign-in page (`%s` is replaced by the address). |

## Files

Everything lives in `$ORIGINSHAPE_HOME/oscar-solidcraft/`, a folder only you can read:

- `signed-in.json`: the server and the time you signed in (never a secret, no email), so SolidCraft can show "login
  found".
- `credentials.json`: the sign-in, only when no system keychain could be used (readable by you only).
- `settings.json`: the server chosen with `login --api-url`.
- `logs/oscar.log`: what Oscar did (events, sizes and outcomes; never your messages or keys, and tokens, email
  addresses and your home folder are scrubbed from every line). It rotates at 5 MB. `logs/mcp-*.log` holds what
  SolidCraft's tool server printed.

On macOS the sign-in is in your login keychain as **Oscar for SolidCraft**; on Windows in Credential Manager; on
Linux in the Secret Service keyring when one runs.

## Troubleshooting

- **"Sign-in needed" in Test.** Normal before the first sign-in. Connect in the Assistant panel and sign in.
- **The browser didn't open.** Use **OriginShape with a code**, or run `oscar-solidcraft login` in a terminal (it
  prints the link), then press **I've signed in: connect again**.
- **"You're out of OriginShape credits."** Add credits on the billing page the message links to.
- **"Your OriginShape account is waiting for approval."** You'll get an email once it's approved.
- **"This version of Oscar for SolidCraft is too old."** Run `uv tool upgrade oscar-solidcraft`, then Connect again.
- **"Oscar stopped here: …"** Oscar ends a message that asks SolidCraft the same thing a third time without the
  design changing, or that has used 200,000 output tokens, so a runaway message cannot spend your credits. Send
  another message to go on.
- **"This message is too large to send."** A message may carry 100 parts, pictures up to 10 MB and PDFs up to 16 MB,
  24 MB in all. Attach fewer or smaller files.
- **"SolidCraft's tools could not be started."** Press Connect again. If it persists, check SolidCraft's AI settings
  (its tool bridge must be on) and `logs/mcp-*.log`.
- **SolidCraft can't find the command.** Run `uv tool update-shell`, or enter the full path that
  `which oscar-solidcraft` prints as the custom command.
- **Anything else.** `oscar-solidcraft status` shows the state, and `logs/oscar.log` what happened. SolidCraft shows
  the last lines Oscar wrote to stderr when it stops.

## What data goes where

- **Your messages, the pictures and PDFs you attach, the view picture SolidCraft attaches, and the results of
  SolidCraft's tools** (including screenshots of your design) are sent to OriginShape's model service, which adds
  Oscar's instructions and forwards them to the model provider (Anthropic) to produce the answer. Credentials found
  in that text are replaced with `[redacted credential]` before anything is sent.
- **Your OriginShape sign-in** goes only to OriginShape's server. SolidCraft never sees it, and it is never written to
  the log or to stderr.
- **Your design** stays in SolidCraft. Oscar sees only what SolidCraft's tools return during a message you sent.
- **Oscar's reasoning:** the panel shows short summaries of it (dimmed), not the model's full reasoning.
- OriginShape records usage (model, token counts, credits) per request, as on the website.
  See OriginShape's privacy policy for how long data is kept.

`SECURITY.md` says what Oscar stores and sends in more detail, and how to report a security problem.

## Development

```sh
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest
```

The tests never touch your keychain, your `~/.originshape` or a real OriginShape server: they run against a fake
OriginShape (OAuth, account, model list, and a gateway that behaves like the real one, Oscar's prompt included) and a
fake SolidCraft tool server, and they drive `python -m oscar_solidcraft` over stdio the way SolidCraft does.

One test uses the real SolidCraft engine. It builds and measures a box with `solidcraft-cli mcp --headless`:

```sh
SOLIDCRAFT_CLI=/path/to/solidcraft-cli .venv/bin/python -m pytest tests/test_solidcraft_real.py
```

`docs/architecture.md` explains how the program is put together, what it expects from SolidCraft and from the
OriginShape server, and the limits it puts on everything it receives.

## License

Apache-2.0. See `LICENSE` and `NOTICE`.
