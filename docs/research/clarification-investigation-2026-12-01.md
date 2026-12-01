# Intelligent clarification, unit detection & parameter classification — investigation & change plan
### (Master prompt §24–26: investigate before implementing; this document was the approval gate)

**Date:** 2026-12-01 · Probe evidence: `D:\tmp\master-audit-20261201\p13_units.json`, `probe14_features.py` output · All facts below are live-verified against installed SolidCraft 0.53.0.

**Status: implemented and green the same day (plan approved).** `DOCTRINE_MAX` 8000 → 12000; the three doctrine sections (Ask or act / Units / Classifying features) shipped in `solidcraft_assistant.md`; `tests/test_clarify_headless.py` runs the ten scenarios (A1–A4, B1–B4, D1–D2) against the installed binary — **10/10 subtests pass** (~20 s); full suite 349 passed with the two documented pre-existing environment failures. The §19 interactive subset joins the pending manual panel run. Nothing committed.

---

## 1. Part A audit — clarification infrastructure (§3, items 1–14)

| # | Item | Finding |
|---|---|---|
| 1 | ACP question/answer handling | **Conversational only**: the model ends its turn (`end_turn`) with a question in text; the user's next `session/prompt` message is the answer. There is **no** `session/request_permission`/elicitation/question method in Oscar's ACP surface (`acp.py:140-149` handler table) and none in `agentCapabilities` (`acp.py:248-263`). |
| 2 | Multiple-choice support | As **text**: the model writes the choices; no structured choice UI exists anywhere in the chain (the panel renders text). A structured question bar would be a SolidCraft panel feature, not an Oscar one. |
| 3 | Custom-answer support | Free text — always available (the answer is just the next message). |
| 4 | Free-text handling | Same channel. |
| 5 | Question ownership by conversation/run | Per-session in-memory history (`Session.history`); separate chats are separate sessions/processes — answers cannot cross chats. A stale answer inside one chat is judged against the current question by the model (doctrine matter). |
| 6 | Backend waiters | **None needed** — turn-based: there is no pending-question state between turns; the design state lives in the MCP server for the whole session. |
| 7 | Answer validation | The model validates (doctrine: check plausibility/units); the tools then schema-check every value it applies. |
| 8 | Timeout handling | N/A for the same reason: no waiter, nothing to time out. A new prompt while a turn runs cancels that turn first (app rule, `acp.py:409-411`) — the "old question" cannot be answered by a new prompt's turn. |
| 9 | Cancellation / stop | `session/cancel` during the asking turn works (HTTP socket shut, MCP call cancelled, `stopReason: "cancelled"` — tested). |
| 10 | Assistant-panel integration | The panel shows the model's text question and the user types the answer — the same surface as every other reply. Live confirmation is part of the pending panel run. |
| 11 | Question-bar frontend | **Does not exist** in Oscar's protocol surface; nothing to integrate with. Recommendation: do not invent one (it would need SolidCraft-side UI); text questions meet the prompt's requirements. |
| 12 | How the model initiates questions | Ends its turn with the question — already proven in the parameter suite's ambiguous-hole scenario (question, zero edits) and in today's live session. |
| 13 | How answers return | The next user message joins the history; the following turn sees question + answer. |
| 14 | How execution resumes | The next turn continues against the same live design and full history — **live-proven today**: session `b1b9be09` in `oscar.log` ran a turn at 11:28, then a second prompt at 14:14 continued in the same session with preserved history. |

**Conclusion:** the mechanics of Part A (pause, preserve, resume, ownership, cancellation) already exist and work; what is missing is the *policy* — when to ask, how to present choices, how to treat answers — which is doctrine content, not code. No new machinery, no duplicate workflows (per §24).

## 2. Part B audit — units (§7–9, live-probed)

| Capability | 0.53.0 fact (verified) |
|---|---|
| Source units on import | `file.insert_mesh {units: mm\|cm\|m\|in\|ft}` — the same STL imported as mm gives 30×20×10; as cm gives 300×200×100 mm (measured). 3MF/glTF carry their own. |
| Unit expressions | `set_parameter {expression: "2 in"}` → value **50.8** (mm); `"1.5 cm"` → **15.0**. So "make it 2 inches thick" passes straight through as an expression — no Oscar-side conversion, no double scaling. |
| Display units | `document.units {units: mm\|cm\|m\|in\|ft}` — "display and unit-less parameters; **values keep their meaning**": verified — bbox and volume unchanged after switching to inches. Physical geometry never rescales. |
| Document/parameter units | `inspect_design` reports the design's units; every parameter carries a `unit` field (mm, deg, …). |
| Ambiguity | STL/OBJ/PLY carry no metadata — the unit is the importer's choice. Inference from plausibility (feature sizes, standard hole diameters) is model judgement. |

**Conclusion:** every §9 behaviour is already supported by the engine; what is missing is doctrine guidance (use the source unit metadata; pass unit expressions through verbatim; `document.units` for display changes only; state units in every measurement; ask only when the source has no units and the scale is materially ambiguous).

## 3. Parts C/E audit

Implemented in the previous phase (doctrine "Editing parameters in natural language" + `tests/test_parameters_headless.py`, 10/10 green): dynamic discovery, comment-as-display-name, to/by/% interpretation, bulk changes, ambiguity questions, `errors`-list failure validation, undo/redo, persistence. Parameter *type* classification (diameter vs radius vs angle…) follows from the comment/expression/`used_by` the same way — a doctrine sentence, not machinery.

## 4. Part D audit — feature classification evidence (live-probed)

| Evidence source | What it proves |
|---|---|
| `inspect.hole_stacks` | per hole: `d_mm`, `depth_mm`, axis, position, slot shape — **through vs blind is inferable** (depth equals the body's extent along the axis → through; less → blind), stacks group aligned holes, slots flagged. |
| `model.faces` | surface types with exact fitted parameters — coaxial cylinders of different radii → counterbore; cone + cylinder → countersink; planes/cylinders/cones/spheres/tori enumerated. |
| The timeline | typed features (`ExtrudeFeature`, `FilletFeature`, `Sketch`…) — for native models, classification is literally in the tree. |
| `solid.hole` creation | counterbores/countersinks build through the standards form (`clearance: "M6"` + `head: "ISO 4762"`/`"ISO 10642"`, sizes pinned with `cb_diameter`/`cb_depth`/`cs_*`) — per its schema; the plain `cb_diameter` without clearance was silently ignored in my probe, so the doctrine points at the standards form. |

**Honest limits (unchanged from the master audit):** no pattern detector, no segmentation of raw scans; classification of *imported* geometry rests on face/stack evidence only, and the doctrine must say "measured / inferred / estimated / ambiguous", never claiming what the geometry does not prove.

---

## 5. Change plan (file-by-file, for approval)

| File | Change | Why |
|---|---|---|
| `src/oscar_solidcraft/doctrine.py` | `DOCTRINE_MAX: 8000 → 12000` | the doctrine is one shipped text block; the additions below need ~3 500 chars. Cost ≈ +900 tokens per conversation, cache-control'd (the last system block is the cache breakpoint). Nothing else in the loader changes. |
| `src/oscar_solidcraft/doctrine/solidcraft_assistant.md` | three additions: **(a) Ask vs act** — the Case A–D policy: decide and execute when evidence suffices (never interrupt); with a reasonable estimate, state it and proceed unless the error would be material; with several interpretations, one question at a time, concise choices with the recommended one marked and a "or tell me" custom line; never edit the wrong feature on a guess; an answer to an earlier question applies only to what it was asked about. **(b) Units** — read the import's unit metadata; pass unit expressions ("2 in", "20 cm") straight into parameter values (the engine converts); `document.units` changes display only and never rescales; state the unit with every measurement; ask about units only when the source carries none and the wrong choice would change the model materially. **(c) Classifying features** — holes from `inspect.hole_stacks` (depth against the body's extent ⇒ through/blind; stacks; slots), counterbores/countersinks from coaxial cylinder/cone faces in `model.faces`, native models from the typed timeline; label every claim measured / inferred / estimated / ambiguous; counterbore/countersink creation through `solid.hole`'s clearance/head standards form. | all of Parts A/B/C/D/E that is missing is policy; every mechanical capability is verified present |
| `tests/test_doctrine.py` | extend the shipped-text assertions (new keywords: "one question", "in", "document.units"…) | keep the content pinned |
| `tests/test_clarify_headless.py` (new, opt-in `SOLIDCRAFT_CLI`) | scripted-model scenarios in the parameter suite's pattern: **A:** multiple-choice question with recommendation + custom line and zero edits; question → custom free-text answer → applied and validated; invalid answer → validated and re-asked; resume across turns (design from turn 1 still present in turn 2); one question at a time with two unknowns. **B:** "2 inches thick" via expression → 50.8 mm; "20 cm" → 200 mm; import as mm vs cm (scale verified); `document.units` switch leaves bbox/volume unchanged. **D:** through vs blind read from `hole_stacks` depths; a standards counterbore built and recognised from coaxial faces; timeline feature types. | the prompt's §19–22 headless-testable subset; the interactive/live subset is the panel run |
| nothing else | no `turn.py`/`mcp.py`/`acp.py`/`tools.py` changes | the mechanics already exist; §24 forbids duplicate machinery |

**Explicitly not planned:** a structured question/permission API (protocol + panel change, out of scope, unnecessary); any unit-conversion code in Oscar (the engine converts via expressions — Oscar-side math would risk double scaling); any new MCP tools; any SolidCraft-side change.

After approval: implement, run the new suite + the full regression, and fold the interactive subset (§19's panel items) into the pending manual panel run alongside the five live parameter tests.
