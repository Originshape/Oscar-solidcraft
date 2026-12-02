# Oscar General CAD Assistant — Investigation & Implementation Plan
### (Master prompt "OSCAR GENERAL CAD ASSISTANT USING NATIVE SOLIDCRAFT CAPABILITIES", Part 10 deliverable)

**Date:** 2026-12-01 · **Status:** investigation complete; **Phases 0–2 of the plan were approved and implemented the same day** (doctrine block + tests, the real-engine test fix, the acceptance harness — 12/12 scenarios green against installed 0.53.0; full suite 348 passed with only the two pre-existing environment failures). Phase 3 (the live-app run) and Phase 4 remain. Nothing is committed: the changes sit in the working tree (`git status`: 4 modified files, +70/−19; new `doctrine.py`, `doctrine/`, `test_doctrine.py`, `support/acceptance.py`, `test_acceptance_headless.py`; reports in `docs/research/`, acceptance artifact in `out/acceptance-2026-12-01/`).

Companion to the capability audit: [`master-audit-2026-12-01.md`](master-audit-2026-12-01.md) (same directory). All runtime evidence cited below is from this machine, read-only.

---

## 1. The ten investigation questions, answered with evidence

**Q1. How does SolidCraft launch Oscar?**
SolidCraft 0.53.0's Assistant panel (right-docked `solidcraft.assistant` panel — `C:\Users\amrut\AppData\Roaming\SolidCraft\data\app.ron`) holds a user-configured custom agent:
```json
"agents": [{ "command": "D:\\oscar-solidcraft\\.venv\\Scripts\\oscar-solidcraft.exe",
             "id": "custom-1", "kind": "acp", "name": "Oscar",
             "request_timeout_s": 300, ... }],
"ai_features": true, "ai_permissions": "all"
```
The app spawns one Oscar process per design tab over stdio (ACP/JSON-RPC), closes stdin then SIGTERMs the group 1.2 s later on exit (contract: `D:\Oscar-solidcraft\docs\architecture.md` §"What SolidCraft expects"). **Verified live today:** `C:\Users\amrut\.originshape\oscar-solidcraft\logs\oscar.log` — `initialize` with `client: "solidcraft", client_version: "0.53.0"`, multiple process starts (pids 12552, 11808, 16492, 2384, 30572) between 11:00 and 14:58.

**Q2. Which MCP configuration does SolidCraft supply?**
Exactly one stdio server per session, named **`solidcraft-app`** — `solidcraft-cli mcp --connect 127.0.0.1:PORT` (the running app's live document), handed over inside ACP `session/new` (`src/oscar_solidcraft/mcp.py:3-5`, `acp.py:382`). The server's stderr (`logs/mcp-solidcraft-app.log`) shows its per-session file policy: the app's recovery folder + a per-session temp dir (`Temp/solidcraft-mcp-<pid>-<hash>`) + folders of designs opened/saved; one of today's sessions additionally had `D:\` and `C:\` allow-paths. Two early `session_new` events show `servers: []` — the Assistant **Test button** (it sends `mcpServers: []`, by design).

**Q3. Which tools does Oscar currently discover?**
**Exactly 8, in every live session** — the same core set as headless: `find_commands, call_command, batch, inspect_design, measure, body_topology, pending, skill_reference` (`oscar.log`: `"mcp" "started" server: "solidcraft-app" tools: 8` × 3 sessions; matches my headless probe `p1_tools_list.json`). **The 35-tool all-tools set is NOT active in the app** (no `--all-tools` in the app's launch). The 444+ engine commands sit behind `call_command`/`batch`.

**Q4. Does command discovery work dynamically?**
Yes. Nothing in Oscar hard-codes commands; the catalog is searched at runtime by the *model* through the `find_commands` MCP tool (word query → ids + labels + parameter docs; `detail: true` for full schemas), and `call_command` validates arguments against each command's schema before execution (probed live: wrong keys return "unknown key … did you mean …?" with a find_commands hint). The engine command `find_commands` also exists behind `call_command` for the model to chain. Risk: discovery quality depends on the model actually calling `find_commands` — driven by prompts (see Q7).

**Q5. Are command schemas passed correctly to the model?**
Yes, two layers: (a) MCP `tools/list` inputSchemas are relayed into the Anthropic request's `tools` (validated, clipped, capped by `tools.py:83-152`; verified by the passing real-engine test where a scripted model issues a schema-correct `batch`); (b) per-command parameter docs arrive as `find_commands` result text. Both were exercised in today's live 12-round turn (large tool results at rounds 4 and 9 in `oscar.log` are `find_commands`/`inspect_design`-sized payloads).

**Q6. Are tool calls and results relayed correctly?**
Yes. Proven three ways: the real-engine integration test (`tests/test_solidcraft_real.py` + `SOLIDCRAFT_CLI` → **passes with `SOLIDCRAFT_MCP_ALL_TOOLS=1`**: batch of 4 commands, `measure` returns 24 000 mm³, `screenshot` returns as an image block); my headless probes (full reconstruction sequence, exact STEP round-trip); and today's live session — 12 rounds of tool calls with **zero transport/MCP errors** in `oscar.log` before the user cancelled at 14:15:56.

**Q7. Does the model receive adequate SolidCraft instructions?**
**Partially — this is the main gap.** Two channels exist: (a) the MCP server's `instructions` (initialize result, injected as system block 2, ≤16 000 chars, `turn.py:91-94`) — captured headlessly: a competent *modeling* doctrine (skill_reference first, plan numbers, batch, name features) but **no reconstruction/inspection doctrine**; (b) the OriginShape server's app prompt (system block 1, injected gateway-side per ADR 0013) — **content not in this repository, UNVERIFIED**; only the test fake models it. Evidence that instruction is incomplete in practice: the SolidCraft-bundled skills (`solidcraft-modeling` etc., no scan/RE skill) and the capability audit's finding that no RE playbook is served on 0.53.0. Also verified today: the app's own usage stats (`app.ron` → `usage_statistics`) record the agent having run `mesh.convert`, `sketch.create`, `sketch.fit_curves_to_section` — the user was driving a real reconstruction attempt through this pipeline when the turn was cancelled.

**Q8. Do approval, progress, cancellation, and errors work?**
Client side: **yes, tested** — `pending` tool (bridges `still running:` results), streamed `agent_message_chunk`/`agent_thought_chunk`, tool cards pending→in_progress→completed/failed, `session/cancel` → HTTP socket shut + MCP `notifications/cancelled` + "stopped" results for unanswered calls + `stopReason: "cancelled"`; error mapping incl. the "auth" sanitizer. Live today: a clean cancel at 14:15:56 (`acp cancel` → `turn cancelled`, no stray errors) and continuous auth refreshes (every ~14.5 min, all `ok`). App side: the gate is currently `ai_permissions: "all"` (no per-call Allow/Deny friction observed); tools work only inside a `session/prompt` (by design, and Oscar never calls outside a turn).

**Q9. Is the default MCP tool set sufficient?**
**Sufficient to execute, insufficient for the full assistant bar.** The 8 core tools reach all 444+ commands (execution, discovery, batch, inspection, measurement) — the audit's verified reconstruction sequence needs nothing else. Missing from the live set (all exist only with `--all-tools`, which the app does not set): `screenshot` (the only channel that shows the model the geometry — proven to work as image content), `undo`/`redo` (safe recovery from a bad edit), `set_parameter`/`check_parameters` (first-class parameter ops), `execute`/`list_commands`/`describe_command`, `documents`/`new_design`/`open`/`save`. Per the master prompt's own rule, Oscar must not change SolidCraft's MCP configuration — so the doctrine must treat these as *opportunistic* (use when present) and the app-side decision to enable all-tools belongs to the user/SolidCraft.

**Q10. Are any additional SolidCraft tools genuinely required?**
Only `screenshot` (visual verification) and `undo` (error recovery) materially improve the assistant; both are app-launch decisions, not Oscar changes. No additional *commands* are required: the master prompt's workflows A–G map onto verified commands (`file.insert_mesh`, `mesh.convert`, `mesh.section_stack`, `scan.align`, `sketch.create`/`fit_curves_to_section`/`auto_constrain`/`constraint.*`/`dimension`, `solid.extrude`/`revolve`/`sweep`/`loft`/`hole`/`combine`/`fillet`/`chamfer`/`pattern.*`, `model.faces`, `inspect.hole_stacks`, `inspect.compare`, `pointcloud.deviation`, `parameters.*`, `timeline.*`, `file.export_step` — all confirmed present on 0.53.0 in the audit).

---

## 2. Existing implementation — what is already in place

| Capability needed by the master prompt | Oscar status | Evidence |
|---|---|---|
| ACP communication (initialize/authenticate/session/prompt/cancel) | **Working (live today)** | `oscar.log`; tests `test_acp_e2e/sessions` |
| MCP connection management (spawn, handshake, paging, teardown) | **Working** | `mcp.py:135-273`; live `mcp started … tools: 8` |
| Dynamic tool discovery (tools/list; no hard-coded catalog) | **Working** | `tools.py:83-152`; live sessions |
| Command selection & dispatch (sequential, loop guard, caps) | **Working** | `turn.py:253-348`; real-engine test |
| Tool-result relay (text, images, cards, errors) | **Working** | real-engine test (image block proven) |
| Model gateway (SSE, retries, thinking, caching) | **Working (live today: 12 clean rounds)** | `oscar.log` usage lines |
| Approval handling (`pending`, 360 s calls) | **Working** | `mcp.py:11-13`, tests |
| Progress updates / cancellation / errors | **Working** | live cancel today; tests |
| Conversation context (history, picture budget) | **Working, memory-only** | `conversation.py` |
| **Assistant doctrine (the master prompt's behavior rules)** | **MISSING in Oscar** — delegated to an UNVERIFIED server-side prompt (ADR 0013) | audit + fake-only tests |
| Capability classification & honest-limitation reporting | **MISSING** (no code, no prompt) | grep: zero reconstruction terms in `src/` |
| Acceptance harness for the 12 natural-language tests | **MISSING** (only one scripted box test, currently red by default against 0.53 core tools) | `test_solidcraft_real.py` |

---

## 3. Verified / partially integrated / missing (summary)

- **Verified working:** the entire transport stack; live sessions against SolidCraft 0.53.0 with 8 tools; today's real 12-round tool-using turn (cancelled by the user, no errors); auth (signed in 11:09, refreshes all ok); heartbeat.
- **Partially integrated:** model instruction (MCP `instructions` arrive; server app prompt unverified; no RE/inspection doctrine anywhere the model can see); validation practice (tools exist and were used once live — `mesh.convert`/`sketch.*` — but no enforced validation ladder or export-after-validation rule).
- **Missing:** the assistant doctrine (intent classes A–G, discovery-first loop, capability classification, validation requirements, honest limitation handling, parametric-quality rules); the acceptance harness; a green-by-default real-engine test; (optional) API-key login wiring.

---

## 4. Implementation plan (for approval — nothing below has been started)

**Guiding decisions.** (1) All CAD work stays in SolidCraft — Oscar only orchestrates (per master prompt §9). (2) The doctrine ships **in Oscar** as a system-prompt block: it is the only layer this repository controls, it makes behavior deterministic regardless of the unverified server prompt (they compose — Oscar's block is appended after), and it is content the master prompt explicitly specifies. (3) No hard-coded command catalog: the doctrine carries the audit's *candidate* command ids with the mandatory runtime-verification rule (§4 of the master prompt), and the model re-discovers via `find_commands` each session. (4) Nothing changes in SolidCraft's MCP configuration.

### Phase 0 — Doctrine (Oscar-side, ~1 day)
1. New file `src/oscar_solidcraft/doctrine/solidcraft_assistant.md` distilling the master prompt: the A–G intent classes with their workflows; the discovery-first loop (find_commands → schema → validate args → execute → inspect result); the capability ladder (Verified / Available-but-unverified / Partially supported / Unavailable / Blocked); the validation ladder (closure, volume, topology, constraint status, recompute, deviation/compare, STEP read-back before export-after-validation); the honest-limitation rules (no invented commands; no claims of healing/segmentation/RANSAC unless found at runtime; distinguish observed geometry from inferred intent; classify reconstruction results); parametric-quality rules (native features, names, parameters, preserve imports); opportunistic-tool note (use `screenshot`/`undo` if the session offers them).
2. `src/oscar_solidcraft/doctrine.py`: load + inject as the **last system block** in `turn.system_blocks()` (so the existing cache breakpoint policy still hits it); size cap (≈6 000 chars); `OSCAR_DOCTRINE=off` and `OSCAR_DOCTRINE_FILE=path` overrides.
3. Tests: block presence/order/caps/off-switch; no behavior change when off; system-block shape assertions in `test_turn.py` style.

### Phase 1 — Fix the real-engine test (~0.5 day)
4. `tests/test_solidcraft_real.py`: accept 0.53.0's core-8 tool list (assert the 8, not the 0.26-era 19) and run the rich assertions when `SOLIDCRAFT_MCP_ALL_TOOLS=1`; document the env in the test docstring. Add it to CI instructions (env-gated).

### Phase 2 — Acceptance harness (~1–2 days)
5. `tests/test_acceptance_headless.py` + `scripts/acceptance_report.py`: the master prompt's 12 natural-language requests, each driven by a scripted model through the **real** headless MCP (`SOLIDCRAFT_CLI`), asserting: only discovered commands are called with schema-valid arguments; validation tools are called before export; limitation text is present where capabilities are missing (mesh healing etc.); results recorded per request into the §12 evidence table (request / intent / commands / args / results / validation / missing / status) as JSON+Markdown.
6. Optional, env-gated `OSCAR_REAL_MODEL=1`: same 12 requests with the **real model** through Oscar's own turn loop (signed-in session — costs credits; documented; off by default). This is the only way to test true natural-language understanding end to end.

### Phase 3 — Live-app acceptance (with the user, ~half a day)
7. Run the 12 requests in the real SolidCraft Assistant panel; capture evidence from `oscar.log` + the harness report format; confirm the doctrine's behavior in the live 8-tool session; decide whether to recommend enabling all-tools in the app for `screenshot`/`undo`.

### Phase 4 — Optional hardening (separate approvals)
8. `login --api-key` wiring for `use_api_key()` (enables testing without OAuth; tests exist already).
9. ACP `loadSession` + history persistence (needs protocol work + server support).

**Risks & dependencies.** Doctrine adds ~1.5–3 k tokens per turn (cached — it becomes the cache-control'd last system block); possible overlap/conflict with the server-injected app prompt (mitigation: complementary process-rules content, off-switch, verify in Phase 3; the stale-thinking-signature retry already covers mid-session system changes); the 8-tool live set may change with app updates (doctrine never assumes specific tools); Phase 6 real-model tests spend credits (env-gated, off by default); **no engine changes required for any phase**; nothing to commit or push without separate explicit authorization (per standing workflow rules).

---

## 5. Reproduction steps (evidence in this report)

- Live session log: `C:\Users\amrut\.originshape\oscar-solidcraft\logs\oscar.log` (today's starts, 8-tool `solidcraft-app`, 12-round turn, cancel); `logs/mcp-solidcraft-app.log` (path policies).
- Agent registration: `C:\Users\amrut\AppData\Roaming\SolidCraft\data\app.ron` → `agents` entry + `usage_statistics` (agent-run `mesh.convert`, `sketch.create`, `sketch.fit_curves_to_section` today).
- Headless MCP verification: `D:\tmp\master-audit-20261201\` (p1–p8 logs; reconstructed.step; screenshots).
- Real-engine test: `cd D:\Oscar-solidcraft && SOLIDCRAFT_CLI="C:\Program Files\SolidCraft\solidcraft-cli.exe" [SOLIDCRAFT_MCP_ALL_TOOLS=1] .venv\Scripts\python.exe -m pytest tests/test_solidcraft_real.py -q`.
