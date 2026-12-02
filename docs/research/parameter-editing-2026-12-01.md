# Natural-language parameter editing — implementation & verification report
### (Master prompt "OSCAR — INTELLIGENT PARAMETER MANAGEMENT AND NATURAL-LANGUAGE MODEL EDITING")

**Date:** 2026-12-01 · **Status:** implemented (doctrine + regression suite), all ten cases green against the installed SolidCraft 0.53.0 binary; nothing committed. The scripted-model caveat of the earlier harnesses applies: these runs prove the pipeline and the pattern; the model's own language judgement is the live panel run.

---

## 1. What was already there (probe-verified — this feature needed no new production code)

Every capability the prompt asks for is a SolidCraft 0.53.0 feature that Oscar already relays; what was missing was the *doctrine* that tells the model how to use them, and tests that pin the pattern. Verified live before writing anything (`D:\tmp\master-audit-20261201\p10_params.json`, `p11_fillet_failure.json`):

| Prompt requirement | SolidCraft capability (verified) |
|---|---|
| Discover parameters, values, units, expressions | `inspect_design` → `params: [{name, comment, expression, value, unit, error, model}]`; `parameters.list` adds `used_by` (the features each parameter drives), `uses`, `favorite`, `source` — the full dependency mapping |
| Human-readable display names, persistent, identifier preserved | the parameter **comment** field (`parameters.add/change {comment}`) — it persists in the design file and resurfaces in `inspect_design` and `parameters.list` after save/reopen; the identifier is never touched |
| Controlled batch update, one rebuild | `parameters.change {changes: {name: value, …}}` — "checked together and rebuilt once, all or nothing" (verified: `{changed: {W: 120, T: 12}, recomputed: 2}`); `set_parameter` is the one-name tool form |
| Identify the exact failed feature and the reason | the change reply's `errors` list: setting a fillet radius to an impossible value replies `errors: [{feature: "Corner fillet", error: "invalid input: fillet: the size must be positive and finite"}]` and the body falls back to the last good state (volume returns to the un-filleted plate) |
| Undo/redo | `undo`/`redo` reply `{undone: "Change Parameters"}` and the geometry follows (measured) |
| Persistence | `save` → `open` keeps parameters, comments, expressions, values (W=200 after reopen), and they stay editable |
| Try without keeping | `check_parameters {set: {…}, report: ["measure"]}` — reports, then `restored: true` |

**Notably absent, and reported honestly:** nothing accepts relative values ("by 2 mm") — the tools set absolute values, so the *model* computes them (the doctrine says so); oversized-but-valid values do not fail (a Ø300 hole on a 120-wide plate simply swallows the profile — the kernel clips); genuine failures come from degenerate values (zero/negative), and they are reported precisely.

## 2. What was implemented

1. **Doctrine** (`src/oscar_solidcraft/doctrine/solidcraft_assistant.md`, new section "Editing parameters in natural language", 7 590 chars total, still under the cap): discover first (`inspect_design`, `parameters.list`); the comment is the display name — derive one from the expression and `used_by` when missing and write it back through the comment field, never renaming the identifier; interpret "to/by/%" against current values and compute the absolute number; several parameters in one request go in one `parameters.change` `changes` call; a phrase matching several parameters gets one focused question, never a guess; the change reply is the validation (`recomputed`/`restored`/`errors` — a changed value with a failed feature is not a success); then `measure` and check the bounding box; `check_parameters` for trials, `undo` for recovery, persistence across reopen.
2. **Regression suite** (`tests/test_parameters_headless.py`, opt-in `SOLIDCRAFT_CLI`): the ten cases of the prompt §9, each a fresh session that builds a disposable parametric plate — sketch, holes and fillet all expression-bound to `W/H/T/eD/sD/hm/fr` with comments — then answers one natural-language request with a scripted doctrine-following model. **Nothing about the plate is built into Oscar** (the prompt's §9 rule: no Base.STL hardcoding; the Base.STL-style abbreviations and comments live in the test design only, discovered at runtime in every scenario).

## 3. The ten regression cases — results

| # | Case | Request (as scripted) | Verified | Status |
|---|---|---|---|---|
| 1 | single change | "Increase the plate thickness to 15 mm." | `T` 10→15, `recomputed ≥ 1`, volume = W·H·T − holes − fillet to 0.1 %, answer states found→set | **PASS** |
| 2 | multiple changes | "Make the overall width 200 mm, height 220 mm and thickness 15 mm." | one `parameters.change` `changes` call, `changed` dict exact, one rebuild, volume 657 799 mm³ (= the formula), answer reports all three | **PASS** |
| 3 | relative change | "Increase the height by 10 mm." | model computes 80+10 → sets 90; volume matches | **PASS** |
| 4 | abbreviation | "Increase eD to 20 mm." | `eD` 12→20 via the id directly | **PASS** |
| 5 | descriptive name | "Make the ear hole diameter 20 mm." | maps "ear hole diameter" → `eD` through the comment; same edit; answer names the id | **PASS** |
| 6 | ambiguous request | "Increase the hole size." | **no edit at all** — the session's only cards are the design's setup batch and `inspect_design`; the answer is one question naming both candidates with current values | **PASS** |
| 7 | dependents | "Make the plate thickness 16 mm." | `T` set; the expression parameter `hm` follows to 8.0 in the next `inspect_design`; extrude and fillet recomputed; volume matches | **PASS** |
| 8 | feature failure | "Set the ear fillet radius to 0 mm." | reply `errors: [{feature: "Corner fillet", error: "…positive and finite"}]`; the body falls back to the un-filleted volume (measured); the answer reports the failure by feature name and proposes undo/repair | **PASS** |
| 9 | undo / redo | "Set the width to 150 mm." | set → undo → redo with a `measure` after each; final volume = the W=150 formula | **PASS** |
| 10 | reopen | "Set the thickness to 12 mm, then save and reopen the design." | saved file on disk; reopened `inspect_design` shows `T` 12.0 **with its comment**; a further `W`→110 edit works and the volume matches | **PASS** |

Suite: `1 passed, 10 subtests passed` (~20 s, real 0.53.0 engine). Full Oscar suite after everything: **349 passed, 2 failed** (the documented pre-existing environment failures), 6 skipped (the env-gated real tests + 2 baseline).

## 4. Acceptance criterion (prompt §10)

"Make the overall width 200 mm, height 220 mm and thickness 15 mm." — case 2 above: parameters identified from the design (with the mapping stated in the answer), all values applied in one rebuild, dependents recomputed, result validated by measurement, dimensions reported. The user needs no ids or command names — the scripted model demonstrates exactly the flow the doctrine prescribes for the live model.

## 5. Limitations

- **Scripted model:** the suite proves the tools, the replies to read, the failure reporting and the persistence; natural-language *comprehension* is the live model's job (the doctrine now tells it how; the panel run is the next verification, as with the earlier phases).
- **Oversized-but-valid values don't fail:** a hole wider than the plate silently swallows the profile (kernel clipping). The doctrine's "measure and check the bounding box" step is the guard: the volume/bbox check catches such outcomes even though no `errors` entry appears.
- **Base.STL itself was not tested** (it is the user's model; the prompt forbids hardcoding it). Its abbreviation set (W, bw, eh, …) behaves exactly like the test plate's (W, T, eD, …): ids with comments, expressions and `used_by` — the general mechanism covers it; per-model display names come from the design's own comments or are derived and written back at runtime.
- Nothing new is offerable to the model that was not already there — `set_parameter`, `parameters.*`, `undo`/`redo`, `save`/`open`, `measure`, `inspect_design` (all in the all-tools set from the previous phase; the core-8 path reaches them through `call_command`).

## 6. How to run

```bash
SOLIDCRAFT_CLI="C:/Program Files/SolidCraft/solidcraft-cli.exe" \
  .venv/Scripts/python -m pytest tests/test_parameters_headless.py -v
```
