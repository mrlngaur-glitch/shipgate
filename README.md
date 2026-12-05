# ShipGate

**The independent completion gate for AI coding agents — the agent doesn't get to grade its own homework.**

AI coding agents constantly fall into a classic trap: declaring victory the moment code is written to disk, regardless of whether declared done-conditions actually ran or produced evidence. I built ShipGate to close that loop by establishing an independent validation layer—because an AI should never grade its own homework.

**What it does:** Run `shipgate init` to wire Claude Code hooks that write to a local,
append-only ledger. At session end, the gate checks your work against the done-conditions
you declared — blocking false completions, catching vacuous passes, and verifying that
code actually runs, not just exists on disk.

> **Status: pre-launch, Phase 3 substantially built.** The gate, the append-only ledger, the
> hooks that write to it, and the CLI below (`init` / `status` / `report` / `doctor` /
> `declare-task-class` / `analyze`) are real, tested (672 tests, Windows, local, this commit,
> shown running below; CI's own most recently recorded run — Linux, [run
> 34025172117](https://github.com/mrlngaur-glitch/shipgate/actions/runs/34025172117) —
> collected 466, 465 passed and 1 skipped, see the table below for exactly what that run
> covered; this exact commit has not yet been through CI — a push will be the next step). `shipfile.yaml` at the repo
> root defines this repository's own real done-conditions, and **as of a prior session,
> `.claude/settings.json` wires all three hooks in for real — ShipGate now gates itself,
> record-only** (`gate_policy.max_retries: 0`, the same rollout already standing for the three
> pilots — a real `gate_evaluation` is recorded every `Stop`, but the retry cap exhausts on the
> first non-green result, so it can never block this repo's own working sessions). Confirmed by
> directly invoking all three real hook entrypoints against this repo, not by inspection alone:
> real `PreToolUse`/`PostToolUse` events and a real `gate_evaluation` event now exist in
> `.shipgate/ledger.db`. **`hook-installed`'s self-poisoning bug (PHASE_PLAN.md P38 item 3) is
> now fixed, this commit** — `check_runtime_evidence` used to search every recorded event
> indiscriminately, including the gate's own `gate_evaluation` events, whose reason text can
> quote the exact marker being searched for; a real second-evaluation reproduction (a genuine
> failure followed by the gate_evaluation event recording it) was confirmed to render a false
> `verified` before the fix and confirmed `contradicted` after, via an explicit allowlist of
> genuinely-observed record types. One limitation remains, unrelated, not touched this round —
> see the evidence table below: `lint-clean` currently cannot confirm a real green (the venv
> holding `ruff` isn't on `PATH` inside a hook launched via its own absolute-interpreter
> command, so it honestly renders `unverified`, never a false `contradicted`, but also never a
> true `verified`). **This repository is now public, and CI has run for the
> first time and passed** — see the evidence table below for exactly what that run did and
> didn't prove. What is **not** true yet, stated plainly rather than implied: there is no PyPI
> package, no tagged release, no signed artifact, no dollar-cost figure anywhere in this
> project (no price tables exist — `shipgate analyze` is a real, built command, but a
> read-only cross-project ledger aggregator, not a cost calculator). A latency benchmark
> exists and is published (`benchmarks/`). Measured honestly, it does **not** meet the
> originally-stated <10ms p99 target — and that target has since been amended rather than
> chased, because measurement showed it unreachable for *any* fresh-CPython-subprocess
> hook: the bare interpreter floor alone exceeds it. The claim this project now makes is
> the measured floor decomposition — interpreter spawn + imports + hook body — in
> `benchmarks/RESULTS.md` and the evidence table below. Install from source, as
> shown below — that is the only way to run this today.

ShipGate converts rough plain-English requests into machine-checkable contracts, and refuses to
accept an agent's work until its claims are verified against recorded evidence **by a party that
is not the agent**.

**Which model is ShipGate gating?** ShipGate is model-agnostic in the sense that matters to
the gate: the hook payload it reads carries no `model` field (`shipgate/hooks/_common.py`),
so verdicts depend on observed behavior — files touched, tests run, evidence recorded —
not model identity.

For Claude Code, that means it already works underneath any backend Claude Code is pointed
at via existing third-party tools such as [claude-code-router](https://github.com/musistudio/claude-code-router)
or [LiteLLM](https://github.com/BerriAI/litellm) — including free or local models — with
zero ShipGate changes required. For Devin CLI, the supported path is Devin's own agent
sessions: `shipgate init` writes the project-level `.claude/settings.json` wiring Devin
consumes, and `read_hook_input` resolves Devin's missing `cwd` through
`DEVIN_PROJECT_DIR`/`CLAUDE_PROJECT_DIR`. ShipGate's own router (quota-aware,
cross-model fallback) is planned fast-follow work (F4), not yet built.

## Supported agent hosts

| Host | Status | What is verified |
|---|---|---|
| Claude Code | Verified — core supported host | `shipgate init` writes project-level `.claude/settings.json`; `PreToolUse`/`PostToolUse`/`Stop` hooks write ledger rows and the `Stop` hook can block a non-green gate. |
| Devin CLI | Verified, with one named blind spot | Devin consumes the same project-level `.claude/settings.json` wiring. `shipgate/hooks/_common.py` handles Devin payloads that omit `cwd`, and `shipgate/discipline/templates.py` emits the match-all `""` matcher both clients accept. Blind spot: `cognition.ai/local-tools/*` ext_methods bypass the hook pipeline entirely — a session wholly on that bridge is unrecordable. |
| Cursor, Copilot, Gemini, Codex, Windsurf | Adapter roadmap — not built | No supported ShipGate adapter or config writer ships today; do not assume `shipgate init` wires them. |
| Aider, Continue, plain IDE assistants | No hook surface today | No lifecycle-hook surface ShipGate can gate today; post-hoc measurement may be possible where a transcript exists, but hooks cannot block them. |

The `.claude/settings.json` filename is a compatibility path, not a Claude-only claim: it is
a project-level file written by `shipgate init`, consumed by Claude Code and Devin CLI. See
`docs/agent_support.md` for the full support matrix and `docs/troubleshooting.md` if hooks do
not fire.

## Quickstart

Requires Python 3.12. There is no package on PyPI yet — install from a clone.

**Windows (PowerShell) — runtime-verified this session, output below:**

```powershell
git clone https://github.com/mrlngaur-glitch/shipgate.git
cd shipgate
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.lock
.venv\Scripts\python.exe -m pip install -e . --no-deps
```

**macOS / Linux (bash) — the standard equivalent of the same steps. Linux: independently run for
the first time by CI's first real run ([run 32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079))
— see the evidence table below. macOS: still not independently run by this project — no macOS
runner in CI and no macOS dev machine behind this repository today. If the macOS form breaks,
that is new information — say so, don't assume it works because the commands look right:**

```bash
git clone https://github.com/mrlngaur-glitch/shipgate.git
cd shipgate
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install --require-hashes -r requirements.lock
pip install -e . --no-deps
```

Both forms are the same three steps CI runs (`.github/workflows/ci.yml`, "Install
(pinned, hash-verified)") — matched at the level of *what happens* (upgrade pip, install the
hash-verified pinned set, install this package editable with no dependency resolution), not at
the level of literal shell text: CI installs into a bare runner Python with no venv step at all,
and the Windows/macOS forms above differ from each other in the interpreter invocation and the
venv's internal path (`Scripts\` vs. `bin/`). `--require-hashes` refuses to install anything
whose downloaded file doesn't match a hash already recorded in `requirements.lock` — see that
file's own header for exactly which platforms are hash-covered versus which have actually been
run, and `SECURITY.md` for the same distinction stated in full. Do **not** use
`pip install -e ".[dev]"` as a single command — it resolves dependency versions against live PyPI
ranges instead of the pinned, hashed lock file, and has been observed to drift (`Pygments`
2.21.0 resolved against this lock file's pinned 2.20.0, 2026-08-17).

Then run the suite, the same way CI does:

```
pytest
lint-imports        # core purity: no harness-specific imports in the gate/ledger core
ruff check .
```

**Real output, Phase 1.1 publication-set rehearsal (2026-12-05), run on Windows inside the
fresh `git archive`-derived clone — the same tree a stranger would clone — with that clone's
own fresh virtualenv, after the suite grew to 672 tests.** This is the export-set suite run,
not a working-tree run; fresh export evidence is re-measured before every release.

**Historical clone-verification note, kept because it explains why freshness matters: the first
clone-based re-verification owed since Session 048, run against Session 048's own commit
(`19d3db3`), FAILED.** A regression test asserted
`" " in sys.executable`, true only by the accident of the development checkout's own path containing a
space — and false the moment the identical test ran against that clone's own space-free temp
path, exactly the scenario this verification step exists to force. Reproduced directly rather
than patched over: bash's unquoted-word handling doesn't only word-split on spaces, it also
strips bare backslashes as escape characters, so an unquoted Windows interpreter path fails via
bash regardless of whether it contains a space — a more general mechanism than the original
diagnosis (Session 048, pilot project) named, though the shipped fix (quoting) already covered it
either way; nothing in the production code changed. Fixed in `c78b6f0`. The paste below is the
current Session 100 working-tree run, not that historical clone run:

```
$ .venv\Scripts\python.exe -m pytest -q
........................................................................ [ 10%]
........................................................................ [ 21%]
........................................................................ [ 32%]
........................................................................ [ 42%]
........................................................................ [ 53%]
........................................................................ [ 64%]
........................................................................ [ 75%]
........................................................................ [ 85%]
........................................................................ [ 96%]
........................                                                 [100%]
672 passed in 97.59s (0:01:37)

$ .venv\Scripts\lint-imports.exe
╔══╗─────────▶╔╗ ╔╗      ╔╗◀───┐
╚╣╠╝◀─────┐  ╔╝╚╗║║────▶╔╝╚╗   │
 ║║   ╔══╦══╦╩╗╔╝║║  ╔╦═╩╗╔╝╔═╦══╗
 ║║╔══╣╔╗║╔╗║╔╣║ ║║ ╔╬╣╔╗║║ ║│║╔═╝
╔╣╠╣║║║╚╝║╚╝║║║╚╗║╚═╝║║║║║╚╗║═╣║
╚══╩╩╩╣╔═╩══╩╝╚═╝╚═══╩╩╝╚╩═╩╩═╩╝
  └──▶║║                    ▲
      ╚╝────────────────────┘


---------
Contracts
---------

Analyzed 45 files, 71 dependencies.
-----------------------------------

Core is harness-agnostic (no Claude Code imports in 
ledger/gate/verdicts/shipfile) KEPT

Contracts: 1 kept, 0 broken.
```

(`lint-imports` prints an ASCII-art banner some runs and not others — the same pinned 2.13
build, observed both ways across sessions; this paste shows the banner-free form this run
actually produced, not trimmed for aesthetics either way. The file/dependency count rose from
44/66 to 45/71 since the last paste, tracking module growth since Session 048.)

## See it work

`shipgate init` is the first command a real user runs — a minimal interview that writes
`shipfile.yaml` (your project's own machine-checkable done-conditions), a `CLAUDE.md` your coding
agent reads, and project-level `.claude/settings.json` wiring the hooks below into Claude Code
and Devin CLI. Never overwrites an existing file — merges additively, or refuses and says
exactly what it found.

Real output below, this session, against a fresh temp project directory — with that directory's
own absolute path replaced by `<project>` throughout, consistently standing in for the FULL path
each time it appears (a prior version of this block silently dropped part of the real path in
one line while keeping it in another — found and fixed the same way every other stale claim in
this file was: by re-running the real command and diffing against what was pasted):

```
$ shipgate init --project-dir . --intent-summary "..." --test-command "pytest -q"
[+] shipfile.yaml: written — wrote a new shipfile to <project>/shipfile.yaml
[+] CLAUDE.md: written — wrote a new CLAUDE.md
[+] .claude/settings.json: written — wrote a new <project>/.claude/settings.json

Done. Review the generated files, then start your agent session normally.
```

From there, `shipgate` is not something you run by hand — the hooks `init` just wired fire on
their own, on every tool call and at the end of every supported agent session (Claude Code or
Devin CLI), and write to a local, append-only ledger (`.shipgate/ledger.db`, git-ignored) —
every one of its five tables refuses `UPDATE`/`DELETE` outright, and its evidence-bearing
tables (`events`, `claims`, `verdicts`) are additionally hash-chained so a tampered row can be
named exactly (see `SECURITY.md` and `docs/ledger_schema_design.md` for the full scope). What
follows is that real mechanism, driven directly rather than through a live agent session (which
a README can't reproduce) — the exact three hook entrypoints Claude Code and Devin CLI invoke
(`python -m shipgate.hooks.pretooluse` / `.posttooluse` / `.stop`), fed the JSON hook payloads
those hosts send on stdin, run as real subprocesses against a fresh demo project with one
`tests_pass` done-condition (`pytest -q` against one real passing test). Anyone can reproduce
this exactly — the commands are the ones above, run in order.

`shipgate status` — quick, plain, closer to `git status`:

```
$ shipgate status --project-dir .
[verified] tests-pass: 1 passed, 1 collected (command: 'pytest -q')

GATE: GREEN
```

`shipgate report` — the full, screenshot-able Ship Report:

```
$ shipgate report --project-dir .
┌─────────────────────────────────────────────────────────────────────────────┐
│                                 GATE: GREEN                                 │
└─────────────────────────────────────────────────────────────────────────────┘

                                    Claims
┌───────────────────────┬──────────┬──────────────────┬───────────────────────┐
│ Claim                 │ Verdict  │ Tier             │ Reason                │
├───────────────────────┼──────────┼──────────────────┼───────────────────────┤
│ The test suite given  │ verified │ runtime-verified │ 1 passed, 1 collected │
│ to `shipgate init`    │          │                  │ (command: 'pytest     │
│ actually runs and     │          │                  │ -q')                  │
│ passes.               │          │                  │                       │
└───────────────────────┴──────────┴──────────────────┴───────────────────────┘

Blast radius: 0 high-risk change(s) self-declared this session (self-declared
only — ShipGate cannot detect an undeclared one).
Tokens this session: 0 in / 0 out / 0 cache-read (no price table exists
anywhere in this project — no command computes a dollar cost).

Ledger receipt (verdicts): #1 (8ff41cddfa0f…) through #1 (8ff41cddfa0f…) — this
project's entire claim history.
--verify: VERIFIED — entire ledger hash chain (events, claims, verdicts)
intact; the embedded verdicts range matches the ledger exactly, unchanged
```

`--verify` (on by default) independently recomputes and checks every hash-chained table
(`events`, `claims`, `verdicts`) before rendering the banner above it — a tampered row renders `GATE: INCONSISTENT — do not trust
this report` and names the disagreeing claim, not a silently vouched-for green (the taxonomy
behind `verified`/`unverified`/`unverified-vacuous`/the other four verdict classes is explained
in `docs/verdicts_explainer.md`).

The token line above reads zero because this demo drove the hooks directly rather than through a
real agent session — a real session's real token counts populate that line the same way when the
host records them. The "no price table" clause next to it is real, not a placeholder: no price
table exists anywhere in this codebase and no command computes a dollar cost — the report states
that plainly next to the one real number it does have (tokens), rather than inventing a figure or
dropping the line silently.

### See it work without an agent host

The walkthrough above deliberately drives the three hook entrypoints directly with `stdin` JSON,
described narratively rather than pasted verbatim — a real Claude Code or Devin CLI session builds
and sends that JSON automatically once `shipgate init` has wired the hooks in, but a README can't
reproduce a live multi-turn agent session, so the literal payload shape was left implicit above.
Two scripts in this repo's own root close that gap explicitly, one per platform, doing exactly
what's narrated above end to end — including the literal JSON on `stdin` for the `Stop` hook call —
against a disposable demo project:

```powershell
# Windows (PowerShell)
.\demo_scenario.ps1
```

```bash
# macOS / Linux
./demo_scenario.sh
```

Both scripts: create a fresh temp project, write one passing test, run `shipgate init`, print the
generated `shipfile.yaml`/`.claude/settings.json`, run the test suite, fire a real `Stop` hook with
its literal JSON `stdin` payload shown in the script source, then run `shipgate status` and
`shipgate report` — the same sequence as above, runnable end to end without a live agent host or
any out-of-band knowledge of the hook payload shape. `docs/QUICKSTART.md` walks through the
same sequence as a step-by-step guide rather than a single script, for a reader who wants to run
each command by hand and see what it does.

## What's built, what isn't — every claim above, one evidence class each

| # | Claim | Evidence class | Basis |
|---|---|---|---|
| 1 | The Windows install (three `pip` commands above) works end-to-end | `runtime-verified` | Run in a genuinely fresh venv this session; `pytest`/`lint-imports` output pasted above, unedited |
| 2 | The macOS/Linux install works the same way — narrowly true for the three `pip` lines only, not for `git clone` / `python3.12 -m venv .venv` / `source .venv/bin/activate` | `runtime-verified` (Linux, the three `pip` lines) / not run anywhere (Linux, the other two lines) / `disk-verified` (macOS, the whole block) | CI's first real run ([run 32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079)) runs `actions/checkout` (not `git clone`) and `actions/setup-python` (not `python3.12 -m venv .venv`, and no `source activate`), then this block's three `pip` commands — so only those three are CI-verified on Linux. Fair to this project's own other work: `ci.yml:158`'s audit step does run `python -m venv "$RUNNER_TEMP/auditenv"` on this same Ubuntu runner, so the `venv` *module* is demonstrably not broken on CI's Python; what's untested is the `python3.12` binary name on a stock Ubuntu (`ensurepip` ships separately as the `python3.12-venv` package there — a real, plausible failure, not a pedantic one) and the activation line. macOS: nothing in this block has run anywhere |
| 3 | Tests pass — **672, Windows, local, this commit**, and separately, **465 passed / 1 skipped of 466 collected, Linux, CI, [run 34025172117](https://github.com/mrlngaur-glitch/shipgate/actions/runs/34025172117) — not this commit**, since a push hasn't happened since this commit was made and CI only runs on push; the numerical gap is 206 tests (672 - 466) added since that run (39 already counted the last time this row was updated — see git history for that breakdown — plus 8 in Session 043: `tests/unit/test_hook_wiring.py` — fleet-rollout D-3 defect: `shipgate doctor` now also verifies hook wiring, not just shipfile staleness, after `shipgate status` was found reporting `GATE: GREEN` on a project whose hooks were all silently dead — plus 2 in Session 044: an end-to-end regression proving a wiring failure now forces exit code 1 even when the shipfile is vacuous, D-3's own follow-up F-2 — plus 1 in Session 045: a project with a clean shipfile but no ShipGate hooks installed at all now renders exit 3, not a silent 0 — plus 1 in Session 046: the hook-wiring freshness signal now comes from the ledger's own hook-sourced rows, not the ledger file's mtime, after a CLI-only write was found making a fully-dead-hooks project look freshly active — plus 4 in Session 048: the hook-command interpreter path was never quoted, so every hook in the fleet has been failing silently at the Git Bash shell layer since install; `doctor` gained a real shell-execution check that runs the exact configured command through the actual resolved Git Bash, not a bare `bash` off PATH, which was itself proven live to resolve to Windows' WSL launcher on this machine's real PATH — plus 11 in Session 053: the Phase-A fleet hook-silence fix — `read_hook_input`'s cwd env-fallback (DEVIN_PROJECT_DIR/CLAUDE_PROJECT_DIR, Devin payloads carry no cwd) and the matcher '*' -> '' repair (invalid regex under Devin), 7 pins in test_hooks.py + 4 in test_discipline_init.py — plus 16 in Session 063+: D18 Phase B — `BEGIN IMMEDIATE` serialized chained writes + fork-vs-tamper chain classification + the D26 runtime_evidence marker fix; 11 in test_ledger.py, 2 in test_analyze.py, 1 in test_report.py, 2 in test_checkers.py — plus 9 in Session 064+: C2 — the long-key redaction guard is now shape-aware (compound identifiers survive, free text/blobs/secrets still die), 9 in test_redaction.py — plus 9 in Session 064+: D3 — stop-gate failure recording (gate_failure/gate_progress/enriched gate_incomplete + next-hook surfacing), 9 in test_hooks.py — plus 5 in Session 064+ P2: D2 — declare-task-class binds session identity to the caller's own PreToolUse pointer row or an explicit --session/SHIPGATE_SESSION_ID, never newest-row-wins, 5 in test_cli_declare_task_class.py — plus 2 in Session 064+ P2: D5 — analyze excludes supersession-marked rows from gate-evaluation inputs, 2 in test_analyze.py — plus 1 in Session 065 (backtest week 0): C1 proof — a secret planted inside `last_assistant_message` prose is redacted through the real Stop-hook write path and the field survives scrubbed, 1 in test_hooks.py — plus 23 in Session 070: D23/D27 coverage model — enrolment-complement gap detection and unrecordable-path (Devin local-tools bridge) warning in `analyze`, 23 in test_analyze_coverage.py — plus 19 in Session 071+: D25 stray-ledger discovery — recursive pruned walk for `.shipgate/ledger.db` outside declared project locations, verified read-only and reported separately, never aggregated, 19 in test_analyze_strays.py — plus 12 in Session 076: D28 tri-state hook-coverage class — hooked-live / hooked-silent / not-recordable in `analyze`, 12 in test_analyze_coverage.py � plus 5 in Session 078: D28 forked-ledger coverage-only read (founder-ruled 'allow') � forked ledgers classified from row-level reads rendered beside FORKED with an explicit 'not aggregate-verified' qualifier, tampered never read, 5 in test_analyze_coverage.py — plus 4 in Session 079: D28-ext stray-fork coverage-only read (founder-ruled 'allow') — the same boundary extended to the strays table, 4 in test_analyze_strays.py — plus 3 in Session 084: fleet relay — `doctor` now renders an enrolled-but-unwired project (shipfile.yaml present, no ShipGate hook config in settings.json) as a first-class `fail`/exit 1 instead of tier-3 vacuous, and `WiringReport.is_vacuous` can no longer mask a real recorded `fail`, 3 in test_hook_wiring.py — plus 18 in Session 085: D31 provenance lens — borrowed-cwd vs home-session classification from transcript_path payloads, rendered in analyze --roots, 18 in test_analyze_provenance.py — plus 2 in Session 086: D36 unobservable-recheck verdict retention, 2 in test_gate_orchestrator.py — plus 7 in Session 089: fleet consolidated work order — A2 interpreter-substitution lint in `doctor` (5 in test_doctor.py) + A4 retained-evidence surfacing in report/status (2 in test_report.py) — plus 4 in Session 095: platform-aware interpreter-lint examples, 4 in test_checkers.py — plus 22 in Sessions 098–100: `tests_pass` JUnit evidence-file mode regressions across test_checkers/test_shipfile (a per-condition `timeout_seconds` override was built in the same WIP, ruled out by the founder — ruling C stands, the shipfile command is the knob — and removed before commit) — plus 5 in Session 101: `reconcile_abandoned_gates` cross-session closure/progress scoping plus `_record_gate_failure`'s session-scoped progress lookup, regressions in `test_hooks.py`), not a platform difference | `runtime-verified` (both, against their own stated scope) | Windows: pasted above, this session, this commit. Linux/CI: run 34025172117 — 466 collected (minimum 466 at that commit), 465 passed, 1 skipped; the skip is `tests/integration/test_hooks_e2e.py`'s Windows-only `icacls` ACL test (`skipif(os.name != "nt")`) — the same honest platform skip CI has always shown, not a vacuous pass |
| 4 | `shipgate init` writes `shipfile.yaml` / `CLAUDE.md` / `.claude/settings.json`, never overwrites | `runtime-verified` | Real run, this session, pasted above; the never-overwrite behavior is separately tested (`tests/`) |
| 5 | The hooks write real ledger rows via the same entrypoints supported agent hosts invoke | `runtime-verified` | Real subprocess run of all three hook modules this session, JSON on stdin, feeding the `status`/`report` output above |
| 6 | `shipgate report` renders a verdict per claim, a blast-radius line, a token line, and a self-verifying ledger receipt | `runtime-verified` | Pasted above, unedited, this session |
| 7 | No hook makes a network call | `runtime-verified`, Windows local **and** Linux CI | `tests/integration/test_hooks_e2e.py` passes locally on Windows; CI's first real run ([run 32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079), Linux) executed the same test and passed. State plainly what that proves and no more: CI confirmed this one claim, end-to-end, on Linux — it did not additionally exercise the Windows-only `icacls` test, which CI itself honestly skips (see row 3) |
| 8 | Dependencies are pinned and hash-verified for the dev/CI install | `runtime-verified` (Windows, local; Linux, CI) / `disk-verified` (other hash-covered platforms) | `requirements.lock`'s own header states exactly which platforms are hash-covered vs. tested; CI's first real run ([run 32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079)) installed with `--require-hashes` on Linux and it succeeded, before the suite ran; `SECURITY.md` states the same split for the published-package install path |
| 9 | This project gates its own repository under the rules it ships | **True as of a prior session, record-only, with one named limitation remaining** | `.claude/settings.json` wires all three real hook entrypoints; `shipfile.yaml`'s `gate_policy.max_retries` is `0` (record-only — the same rollout already standing for the three pilots). `runtime-verified` by directly invoking `PreToolUse`/`PostToolUse`/`Stop` against this repo: real events and a real `gate_evaluation` now exist in `.shipgate/ledger.db`; `Stop` released without blocking, as designed. **`hook-installed`'s self-poisoning bug (PHASE_PLAN.md P38 item 3) is fixed, this commit** — see row 3's own breakdown; `check_runtime_evidence` now searches only an explicit allowlist of genuinely-observed record types, never the gate's own `gate_evaluation`/`gate_shipfile_invalid`/`high_risk_change`/`high_risk_change_refused` commentary. **One real limitation remains, found live in a prior session, not touched this round:** `lint-clean` (`command_succeeds`, `ruff check .`) cannot currently confirm a true `verified` — the venv holding `ruff` isn't on `PATH` inside a hook launched via its own absolute-interpreter `settings.json` command, so it honestly renders `unverified` (the Sixth-founder-finding fix working as intended — not a false `contradicted`, but also not a green). |
| 10 | A published hook-latency benchmark exists — the original <10ms p99 target was **amended 2026-11-30** after measurement proved it unreachable for any fresh-CPython-subprocess hook | **Built and published (`benchmarks/`); misses the original target — target amended, not chased** | `runtime-verified`, Windows local + WSL2 diagnostic — `benchmarks/latency_bench.py` measures the real `python -m shipgate.hooks.<name>` subprocess end-to-end (not an in-process call), with a vacuous-pass guard proven to fire against a real no-op process (`tests/unit/test_latency_bench.py`). Windows local runs: worst-path p99 has measured ~115–594 ms across runs on this shared dev machine (~12–59x the original target — the spread is machine noise, per the harness's own variance note in `benchmarks/RESULTS.md`), the most recently committed run (`benchmarks/RESULTS.md`) measured 205.966 ms. **Why the target was amended rather than optimized toward:** a floor diagnostic on Ubuntu 26.04/WSL2 (Python 3.12.13) measured the bare fresh-CPython-subprocess floor at ~20.5 ms p50 / ~27.5 ms p99 *before a single ShipGate module loads* — no subprocess-per-call hook can total under 10 ms on that hardware class. The measured decomposition: interpreter spawn ~20.5 ms + hook-module imports ~22.6 ms + ShipGate's own hook body ~1.9 ms (median) + chained ledger write ~0.5 ms; WSL2 p99 for the real PreToolUse hook measured 94.697 ms (500-sample benchmark). Wired into `ci.yml` as an advisory step — full breakdown in `benchmarks/RESULTS.md`. Not yet CI-measured: no push has happened since this landed, so CI's own number does not exist yet |
| 11 | A dollar-cost figure appears on the Ship Report | **Does not exist** | No price tables exist anywhere in this codebase — `shipgate analyze` is now built (a read-only cross-project ledger aggregator over this project's own ledger files) but does not compute cost and isn't planned to; the report states the gap inline (see above) rather than inventing a number |
| 12 | This project has run in CI, has a tagged release, or is on PyPI | **Does not exist yet** | Pre-launch; install from source only, as shown above |

## Why this matters

I built this because I kept watching agents commit three distinct classes of quiet failures:

The Ghost Success: An agent creates or updates a file on disk, assumes the job is done, and marks the task complete without ever attempting to execute it.

The Partial Fix: An agent modifies a script to solve an edge case, but breaks existing core functionality because it never re-ran the verification suite.

The Hallucinated Verification: An agent outputting "all tests passed" in its response prose while the actual CLI logs underneath show unhandled exceptions or failed assertions.

Without an independent gate recording hash-chained proof, these failures drift into production undetected, draining human developer hours to debug phantom completions.

## How it works

A shipfile (`shipfile.yaml`) declares what "done" means for a project, in machine-checkable
`done_conditions` — not prose. Three hooks (`PreToolUse`, `PostToolUse`, `Stop`) write every
observed event to a local, append-only ledger; its evidence-bearing tables (`events`,
`claims`, `verdicts`) are additionally hash-chained, so a tampered row can be named exactly
(`shipgate report --verify`, on by default). Every claim renders one of seven frozen verdict
classes — `verified` (with a disk/runtime tier), `unverified`, `unverified-vacuous`,
`contradicted`, `quarantined-flaky`, `pending-recheck`, `target-unreachable` — explained in
plain language in `docs/verdicts_explainer.md`. Deterministic checkers (`tests_pass`,
`file_exists`, `forbidden_pattern_absent`, `command_succeeds`, `inventory_complete`,
`runtime_evidence`) decide each verdict from recorded evidence, never from an LLM's own
opinion of its work.

### Long-running test suites

`tests_pass` normally executes its `command` inside the gate's run budget. Some suites
genuinely cannot finish inside it — a large integration suite, an end-to-end run. For
those, `tests_pass` supports an evidence-file mode: run the suite yourself on your own
cadence, emit a JUnit XML report (e.g. `pytest --junitxml=reports/junit.xml`), and
declare:

```yaml
done_conditions:
  - id: suite-passes
    type: tests_pass
    command: pytest -q --junitxml=reports/junit.xml   # provenance only — never executed
    junit_report: reports/junit.xml
    max_age: 48h        # report mtime must be younger than this (<int><m|h|d|w>)
    min_tests: 100      # anti-vacuous floor on the report's own test count
```

The gate then validates the report instead of running the command: the file must exist
inside the project root, be fresh by file mtime (`max_age`), parse as JUnit XML, record
at least `min_tests` tests, and show zero failures and zero errors. `junit_report` cannot
be used alone — all three fields are required together, and `command` stays required as
the provenance record of what produced the report.

Honest caveat: freshness and contents are verified; provenance is recorded, not
cryptographically bound. A green verdict means a fresh, real, passing JUnit report
exists — evidence the suite ran, not proof of who ran it or that the file wasn't edited
after the fact.

Failure mapping: a missing, stale, malformed, or below-`min_tests` report renders
`unverified`; a report showing failures or errors renders `contradicted`.

## Security

See `SECURITY.md` — how to report a vulnerability, what's actually enforced today versus
disk-verified-but-CI-unconfirmed, and the known limitations this project states about
itself rather than leaves for someone else to find. In brief: pinned + hash-verified
dependencies for the dev/CI install, no hook makes a network call (tested, CI-confirmed),
and secrets are redacted before anything reaches the ledger — by value or by dict key,
adversarially tested, not just confirmed against the shapes it was built to catch.

## Repository map

| Path | What it is |
|---|---|
| `shipgate/` | The core package — ledger, gate, verdict taxonomy, checkers, hooks, CLI |
| `tests/` | 672 tests (unit + integration) — the real evidence behind every `runtime-verified` row above. 672 pass / 0 skipped locally on Windows, this commit; CI's own most recently recorded run (run 34025172117, not this commit — see the evidence table above) saw 465 pass / 1 skipped of 466 collected on Linux (the Windows-only `icacls` test) |
| `reporters/` | Per-test-runner reporters (`pytest` today; the vacuous-pass detection `tests_pass` relies on) |
| `docs/verdicts_explainer.md` | The 7-class verdict taxonomy, plain-language, frozen since Gate A |
| `docs/shipfile_worked_example.yaml` (+ `.md`) | A fuller worked `shipfile.yaml` than `shipgate init` generates |
| `docs/ledger_schema_design.md` | How the append-only ledger (and its hash-chained tables) is structured |
| `docs/jsonl_format_notes.md` | Notes on the Claude Code JSONL transcript format from the Phase 0 spike |
| `docs/QUICKSTART.md` | Step-by-step install → init → first session → status/report walkthrough, expanding on this README's own Quickstart |
| `docs/agent_support.md` | Supported agent-host matrix and evidence labels |
| `docs/troubleshooting.md` | Hook-wiring diagnostics, latency expectations, and platform notes |
| `demo_scenario.ps1` / `demo_scenario.sh` | Scripted, reproducible run of the same sequence — see "See it work without an agent host" above; includes the literal hook `stdin` JSON this README describes narratively |
| `shipfile.yaml` | This repo's own shipfile, defining real done-conditions — **wired live in the development checkout, record-only** (see evidence table row 9): `.claude/settings.json` is generated per machine by `shipgate init`, `gate_policy.max_retries` is `0` |
| `SECURITY.md` | Threat model, what's enforced today and how to verify it yourself, known limitations stated rather than hidden |

## What's next

Ships Now: Core CLI engine, shipfile.yaml parsing, independent verification runner, hash-chained append-only execution ledger, local verification reports, and cross-project ledger aggregation through shipgate analyze.

Ships Later: Signed release artifacts with GitHub attestation, dollar-cost attribution with price tables for verification runs, and a persistent-helper hook architecture — the only path under the interpreter-spawn floor. The original <10 ms p99 hook-latency target was retired 2026-11-30: measurement showed the bare CPython spawn cost alone exceeds it, so the published claim is now the measured floor decomposition in `benchmarks/RESULTS.md`, not a number the architecture cannot reach.

## Licence

Apache-2.0. See `LICENSE`.

Built by Laxmi Narayan, FRM — after 100 days auditing an AI coding agent's output on a
long project, and finding it graded its own homework.

## Contributing

Contributions are welcome—if you find a bug or want to support additional done_conditions, open an issue or submit a pull request.
