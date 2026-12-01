# All-tools MCP surface in Oscar — implementation & verification report
### (Master prompt "ENABLE ALL SOLIDCRAFT MCP TOOLS IN OSCAR", Phases 1–7)

**Date:** 2026-12-01 · **Status:** implemented and verified against the installed binary; the **live Assistant-panel run is the one step that needs a person at the GUI** (see §8) — per the prompt's own rule, all-tools is not claimed "verified in the panel" until that check is done. Nothing committed; all changes in the working tree.

---

## 1. Root cause of the 8-tool limitation

The app hands Oscar one stdio server per session — `solidcraft-app` = `solidcraft-cli mcp --connect 127.0.0.1:PORT` (today's live evidence: `C:\Users\amrut\.originshape\oscar-solidcraft\logs\oscar.log`, `"mcp" "started" server: "solidcraft-app" tools: 8` ×3 sessions) — **without SolidCraft's all-tools switch**. Oscar's MCP client started exactly what it was given (`mcp.py:_start`: `env = {**os.environ, **spec.env}`), so the server's default — the 8 core tools — was what the model got. The app itself has no all-tools preference (its settings carry only `mcp_compact: false`; `app.ron` has no `all_tools` key anywhere), and the wider set is opt-in per process via SolidCraft's documented switches: the `--all-tools` CLI argument or the `SOLIDCRAFT_MCP_ALL_TOOLS=1` environment variable.

The integration point is therefore the one place between "the app decides the command" and "the process exists": **the environment Oscar builds for the child** — Oscar spawns the server (it is Oscar's child process), so Oscar can set the officially supported variable without touching the app, the command, the arguments, or the ACP protocol.

## 2. Files changed, and why

| File | Change | Why |
|---|---|---|
| `src/oscar_solidcraft/mcp.py` | `ALL_TOOLS_ENV`/`ALL_TOOLS_OFF` constants + `_child_env(spec)`; `_start()` uses it; module docstring | The smallest safe change: the child env gets `SOLIDCRAFT_MCP_ALL_TOOLS=1` **unless something already decided it** — the app's own entry env, the operator's environment (`setdefault`, so an explicit `0` stays `0`), or Oscar's off switch `OSCAR_MCP_ALL_TOOLS=off`. A server that doesn't read the variable ignores it, so a future SolidCraft handing over a different command is unaffected; no tool is hardcoded, faked or duplicated; discovery stays dynamic (`tools/list`) |
| `tests/test_mcp.py` | `test_the_child_environment_turns_solidcrafts_all_tools_on` | Unit: injects by default; never overrides an explicit value; `OSCAR_MCP_ALL_TOOLS=off`/`0`/`no` leaves the choice to the environment |
| `tests/test_solidcraft_real.py` | restructured | The default run now sees the wide set **because Oscar injects it** (no `--all-tools` in the entry — the feature itself is what's tested); `OSCAR_MCP_ALL_TOOLS=off` documents the core-8 path |
| `tests/test_solidcraft_all_tools.py` | new (Phases 4 + 6) | The functional integration test: the ten representative operations through Oscar's real MCP connection against the installed binary (below) |
| `docs/architecture.md` | one row | the `mcp.py` row now states the injection |

Unchanged: the app and its binaries, the entry format the app sends, the ACP protocol, dynamic discovery, the relay, permissions, `turn.py`/doctrine (from the previous phase, still uncommitted), and all engine code.

## 3. Exact launch configuration

- **What the app supplies (unchanged):** `{"name": "solidcraft-app", "command": "…solidcraft-cli", "args": ["mcp", "--connect", "127.0.0.1:PORT", …], "env": […port/token…]}` in ACP `session/new`.
- **What Oscar now adds:** `SOLIDCRAFT_MCP_ALL_TOOLS=1` in the child's environment (the variable SolidCraft's own CLI documents as equivalent to `--all-tools`), unless the entry, the operator's environment, or `OSCAR_MCP_ALL_TOOLS=off` decided otherwise.
- **Off switch:** `OSCAR_MCP_ALL_TOOLS=off` (also `0`/`false`/`no`) returns to the server's default 8-tool set — used by the core-mode test run.

## 4. Tool discovery — actual counts

| Where | Tools | Evidence |
|---|---|---|
| Server, headless, **without** the switch | **8** core (find_commands, call_command, batch, inspect_design, measure, body_topology, pending, skill_reference) | probe `D:\tmp\master-audit-20261201\p1_tools_list.json`; today's live `oscar.log` ("tools: 8" ×3) |
| Server, headless, **with** the switch (as Oscar now starts it) | **35** — the 8 core + version, list_commands, describe_command, execute, set_parameter, check_parameters, screenshot, compare_picture, export, crash_reports, documents, quit_app, preferences, agent_cursor, assistant_list, assistant_read, assistant_send, assistant_stop, assistant_reset, assistant_wait, running, cancel, undo, redo, new_design, open, save | `tests/test_solidcraft_all_tools.py` (asserts all 27 additions + the 8 core); probe `p9_all_tools_schemas.json` |
| What the **model** is offered | **34** — all 35 minus `crash_reports`, kept out by Oscar's existing catalogue filter because SolidCraft's own chat gate blocks `diagnostics.*` (`tools.py`; unchanged, deliberate) | the tests' `offered` assertions |
| **The live Assistant panel** | **NOT TESTED — needs a person** (the mechanism is identical: Oscar builds the same child env for the app-supplied entry) | §8 |

## 5. Functional test results (through Oscar's real MCP connection, installed 0.53.0, disposable designs)

`tests/test_solidcraft_all_tools.py` — one session, a 40×30 plate whose extrusion follows a `height` parameter plus a 10 mm cube; every round checks the previous round's real results before continuing:

| # | Operation | Call | Result | Status |
|---|---|---|---|---|
| 1 | version | `version {}` | version present, `mode: headless` | **PASS** |
| 2 | list_commands | `list_commands {prefix: "solid.", compact: true, limit: 3}` | catalogue entries with `solid.*` ids | **PASS** |
| 3 | describe_command | `describe_command {id: "solid.extrude"}` | parameter docs incl. `distance` | **PASS** |
| 4 | execute | `execute {command: "solid.box", params: {10,10,10}, expect: {volume_mm3: 13000}}` | body created; the expect check passed (total 13 000 mm³) | **PASS** |
| 5 | screenshot | `screenshot {}` | the render reaches the model as an image content block | **PASS** |
| 6 | set_parameter | create `height` 10 mm, later change to 15 mm | `value: 10/15`, `recomputed ≥ 1`; volume 12 000 → 19 000 mm³ | **PASS** |
| 7 | check_parameters | `check_parameters {set: {height: "8 mm"}, report: ["measure"]}` | trial measure 10 600 mm³, `restored: true`, design back at 19 000 | **PASS** |
| 8 | undo / redo | `undo {}` → 13 000 mm³; `redo {}` → 19 000 mm³ | history reverted and re-applied exactly | **PASS** |
| 9 | save / open | `save {path}` → `open {path}` (a `.sc`) | saved with bytes; reopened `errors: 0, features: 3`; volume 19 000 persists | **PASS** |
| 10 | cancel | `running {}` + `cancel {}` | `running` → `{"running": []}`; `cancel` → a clear tool error returned to the agent: *"nothing can be cancelled in headless mode: each call runs to its end before it returns"* | **PASS** (headless semantics; live cancellation is the app run) |

Also re-verified after the change: the box-build real test (PASS in the default all-tools mode and in `OSCAR_MCP_ALL_TOOLS=off` core mode) and the 12-scenario acceptance harness (PASS — the core tools it uses are unaffected).

## 6. Test suite results

| Suite | Result |
|---|---|
| `tests/test_mcp.py` (incl. the new env unit test) | 9 passed |
| `tests/test_solidcraft_all_tools.py` (new) | 1 passed |
| `tests/test_solidcraft_real.py` (default: all tools via the injection) | 1 passed |
| `tests/test_solidcraft_real.py` (`OSCAR_MCP_ALL_TOOLS=off`: core-8) | 1 passed |
| `tests/test_acceptance_headless.py` (12 scenarios) | 12/12 subtests passed |
| **Full suite** | **348 passed, 3 failed, 5 skipped** — the three failures are the documented pre-existing environment ones (streaming-cancel timing ×2, real-browser spawn), unrelated to this change; the 5 skips are the env-gated real tests plus the two baseline skips |

## 7. Error handling and safety (Phase 5)

- **Missing tools:** a session without a tool simply does not offer it; the model sees only `tools/list`'s answer (discovery stays dynamic, nothing hardcoded).
- **Failed MCP start:** `McpStartError` → the session starts without its tools and the first prompt says so (unchanged, tested).
- **Tool errors:** returned to the agent as failed tool results — `cancel`'s headless error above is the live example, asserted in the test.
- **Cancellation:** client side unchanged and tested (`notifications/cancelled`, "stopped" results, `stopReason: "cancelled"`); the server-side `cancel` tool only has something to do in the app.
- **Destructive actions:** `quit_app` and `documents … close` are now offerable — the app's Allow/Deny (currently `ai_permissions: "all"`) is the gate; flagged as a risk below. `crash_reports` stays filtered from the model by Oscar's existing rule.
- **Long-running:** `pending` bridges `still running:` replies; the 360 s call limit is unchanged; `running` now lets the model ask what is busy before repeating a call.
- **Core-tool compatibility:** the 8 core tools are asserted present in every mode; the acceptance harness (built on them) passes unchanged.

## 8. Limitations, risks, and the one open step

1. **The live panel run (NOT TESTED).** The mechanism is identical for the app-supplied entry — Oscar builds the same child environment — but per the prompt's rule it is not "verified in the panel" until a chat is opened in the Assistant panel of the running app. The check: open a chat in the panel and send any message, then read `C:\Users\amrut\.originshape\oscar-solidcraft\logs\oscar.log` — that session's `"mcp" "started" … "tools":` line must say **35** (today's said 8). `documents` is app-only by design and will error headless — expected there, working in the app.
2. **`quit_app` is now offerable to the model** (it was not, in the 8-tool set). With the app's permissions at `all`, a model could quit the application. The doctrine tells it to use tools responsibly, but if this is a concern, the filter list in `tools.py` is the place to add it — deliberately left unchanged to keep this change minimal.
3. **Token cost:** 34 tool definitions ride on every request instead of 8; `cache_control` absorbs most of it after the first round (the functional test's rounds showed cached prefixes throughout).
4. **Version skew:** the switch is SolidCraft's own; a future SolidCraft that renames it falls back to that version's default tool set (discovery stays dynamic), and an app that one day passes `--all-tools` itself simply wins (`setdefault` only adds).
5. **Session restart:** covered — every `session/new` re-spawns the server through the same `_child_env` path (today's live log shows the app re-spawning per session; the tests cover repeated starts).

## 9. How to run the verification

```bash
CLI="C:/Program Files/SolidCraft/solidcraft-cli.exe"
SOLIDCRAFT_CLI="$CLI" .venv/Scripts/python -m pytest tests/test_solidcraft_all_tools.py -v    # the 10 operations
SOLIDCRAFT_CLI="$CLI" .venv/Scripts/python -m pytest tests/test_solidcraft_real.py -v         # default: all tools
SOLIDCRAFT_CLI="$CLI" OSCAR_MCP_ALL_TOOLS=off .venv/Scripts/python -m pytest tests/test_solidcraft_real.py -v
```
