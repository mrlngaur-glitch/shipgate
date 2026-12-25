# ShipGate

**The independent completion gate for AI coding agents — the agent doesn't get to grade its own homework.**

**Why this exists:** [read the essay](docs/why-shipgate.md).

> **Not on PyPI: do not run `pip install shipgate`.** It installs a different, unrelated project
> that has the same name. Install this one from a clone, as shown in the [Quickstart](#quickstart).

AI coding agents constantly fall into a classic trap: declaring victory the moment code is written to disk, regardless of whether declared done-conditions actually ran or produced evidence. I built ShipGate to close that loop by establishing an independent validation layer—because an AI should never grade its own homework.

**What it does:** Run `shipgate init` to wire Claude Code hooks that write to a local,
append-only ledger. At session end, the gate checks your work against the done-conditions
you declared — blocking false completions, catching vacuous passes, and verifying that
code actually runs, not just exists on disk.

> **Status: public and early (pre-1.0).** Releases are listed on the
> [Releases page](https://github.com/mrlngaur-glitch/shipgate/releases).
>
> **What exists:** the gate, the append-only ledger, the hooks that write to it, and the CLI
> (`init` / `status` / `report` / `doctor` / `declare-task-class` / `analyze`), tested (880 tests, Windows, local, this commit).
> This repository also gates itself, record-only: results are recorded and never block (evidence
> table below, row 9).
>
> **What does not exist yet:** a package published to PyPI by this project (install from
> source, as shown below), or a dollar-cost figure
> (`shipgate analyze` reads ledgers; it does not calculate cost). The original <10 ms hook-latency
> target is not met and has been retired; `benchmarks/RESULTS.md` has the measurements.
>
> **CI:** the suite runs on Linux for pushes to `main`, pull requests and a nightly schedule. See
> the [Actions tab](https://github.com/mrlngaur-glitch/shipgate/actions/workflows/ci.yml). On
> `main`, CI also builds a wheel and attests its build provenance; that wheel is a temporary CI
> artifact. From `v0.1.3`, publishing a release starts a separate workflow that builds the wheel
> from the tagged commit, attests it and attaches it to the release. To check a download:
> `gh attestation verify <file>.whl -R mrlngaur-glitch/shipgate`. `v0.1.2` and earlier releases
> carry no wheel.
>
> **Read the [known issues](#known-issues-2026-12-09) before relying on the gate.** If you used
> any version before `v0.1.3`, your ledger may hold a secret unmasked (issues 2, 11 and 12).

## Known issues (2026-12-09)

Issues 1 and 2 are fixed in `v0.1.1` (2026-12-08). Issues 3 and 5 are fixed in `v0.1.2`. Issue 4
is by design. Issues 6 to 10 are limits that still apply to `v0.1.3`. Issues 11 and 12 are partly
fixed in `v0.1.3` (new records only); each says what remains and what to do. Issues 13 and 14
were added on 2026-12-25 and apply to every version so far.

1. **Fixed in `v0.1.1` (2026-12-08): a pass could outlive its evidence.** In `v0.1.0`, after a
   check had passed once in a session, a later re-check that observed nothing still counted as a
   pass (for example: all tests deleted, or a broken `conftest.py`). Now an earlier pass counts
   only when the re-check ran out of time (issue 4). Any other re-check that observes nothing is
   not green.
2. **Fixed in `v0.1.1` (2026-12-08): a secret in a check's output was stored unmasked.** The
   reason text of a check result, claim text and the gate's messages are now masked before they are
   written or shown. Masking recognises known secret shapes; a secret that matches none of them is
   not caught. Masking can also hide ordinary text that looks like a secret, such as a long folder
   path or check name with a number in it; on Linux the Python path in a message can show partly as
   `[REDACTED]`. **Ledgers written by `v0.1.0` are not rewritten:** they may still hold unmasked
   check reasons (in the `verdicts` and `supersessions` tables), and `shipgate report` and
   `shipgate analyze` print those rows as stored. Do not share or commit such a ledger, read report
   output before you paste it anywhere, and replace any secret it holds.
3. **Fixed in `v0.1.2`: `shipgate init` did not git-ignore the ledger.** ShipGate now writes a
   `.gitignore` containing `*` inside its own `.shipgate/` folder, so git no longer offers the
   ledger to be added. Your project's own `.gitignore` is not touched. Two things this does not do:
   a ledger that is already committed stays tracked (`git rm -r --cached .shipgate` stops tracking
   it; it stays in your git history, so replace any secret it could hold), and a stray `.shipgate/`
   folder made by an earlier version in a subfolder gets no such note (add `.shipgate/` to your
   `.gitignore` yourself, or delete the stray folder).
4. **By design: a time-out keeps an earlier pass.** After a check has passed once in a session, a
   re-check that runs out of time keeps that pass. This also happens if a change makes your tests
   hang.
5. **Fixed in `v0.1.2`: a check that never started could read as failed.** If a check's program
   cannot start (for example, a missing folder or interpreter), ShipGate now reports it as
   `unverified` with the words "could not start the program for this check, so nothing was checked",
   not as `contradicted`. It never counts as a pass. Records written before `v0.1.2` are not
   rewritten: an old `contradicted` on a command check may mean it never started. Read the reason
   line and check the path in the check's `command`. The same release also fixes an interpreter
   path written without `.exe` on Windows (`venv\Scripts\python -m pytest`): it used to be called
   missing although the shell would run it; it now runs.
6. **A turn that ends in a folder outside your project is not checked.** If an agent finishes its
   turn in a folder that is not inside your project and has no `shipfile.yaml` above it (a temp
   folder, an unrelated project), ShipGate finds no shipfile there and does not gate that turn.
   Since `v0.1.2`, a turn that ends in a subfolder of your project is checked against the
   project's shipfile; only turns ending outside the project are not.
7. **On Windows, `echo x && missing_program` reads as failed.** When a check's command chains
   steps and a later step's program is missing, ShipGate cannot tell "never started" from "ran and
   failed", so it can still report `contradicted`. Check each step's program is installed.
8. **Windows messages in other languages are not recognised.** ShipGate recognises "program not
   found" by the English Windows wording. On a Windows set to another language, a missing program
   can still read as failed rather than `unverified`.
9. **Stray `.shipgate/` folders from before `v0.1.2` get no ignore note.** See issue 3.
10. **A ledger that is already committed stays tracked.** See issue 3.
11. **Partly fixed in `v0.1.3` (new records only): a secret written in a check name was stored in plain
    text.** Ledgers written by `v0.1.0`, `v0.1.1` and `v0.1.2` hold every check's full name,
    unmasked, in the `claims` and `verdicts` tables; masking covered only the event records. So a
    secret in a check name, short or long, can be read from such a ledger. Since `v0.1.1` the ledger
    also stores, for every check, the first 16 characters of an unsalted hash of the name. **Old
    ledgers are not rewritten** (the ledger is append-only): replace any secret you put in a check
    name, and do not share or commit that ledger.

    From `v0.1.3`, a check whose name holds a recognisable secret (a vendor API key, a private-key
    block, a `user:password@` URL, or a secret-named `NAME=value` or `NAME: value`) is not run and
    never passes. ShipGate records it only as "refused check at done_conditions position N" and
    asks you to rename it; your other checks are gated as before. **What this does not cover:** a
    secret in no recognisable form (a bare password used as a name) is still stored in plain text,
    and the 16-character hash is still stored for every check. Keep secrets out of check names.
12. **Partly fixed in `v0.1.3` (new records only): a password in the middle of a recorded command was stored
    unmasked.** Up to `v0.1.2`, a secret-named `NAME=value` was masked only at the start of a line,
    unless it also looked like a long random token. Short passwords in commands such as
    `docker run -e POSTGRES_PASSWORD=...`, `mysql --password=...` or a `X-API-KEY: ...` header were
    stored as typed. **Ledgers written before `v0.1.3` are not rewritten:** replace any such
    secret, and do not share or commit that ledger.

    **Still not recognised:** a value after a space (`--password VALUE`), a value glued to a short
    flag (`-pVALUE`), `-u user:VALUE`, a quoted JSON key inside a string (`"password": "VALUE"`),
    `PWD=VALUE`, `Authorization: Basic ...`, and `db_pass: VALUE` in the middle of a line. The new
    rule also hides some ordinary text, for example whatever follows `token:` or `token_count=`.
    If a `runtime_evidence` check looks for a marker written as a secret-named assignment, it will
    no longer find it in new records.
13. **Open: `tests_pass` can show `verified` when your tests did not pass.** The check looks for
    failures and does not require a pass. It can show `verified` when every test is skipped or
    marked `xfail`; when pytest exits with an error but reports no failed test (for example, your
    coverage threshold is not met, or pytest is set not to write its results file); and, with
    `junit_report`, when the tests in the report were all skipped. Until this is fixed, do not
    rely on a `tests_pass` green alone: run your tests yourself and check how many passed and
    that pytest exited with code 0.
14. **By design for now: editing `shipfile.yaml` changes what "done" means.** The gate trusts the
    shipfile as it finds it. An agent that relaxes or removes a done-condition during a session
    gets a green against the weaker condition. Review changes to `shipfile.yaml` as you would
    review code. See `SECURITY.md`, "Known limitations".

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

Requires Python 3.12. This project has not published a package to PyPI yet — install from a clone.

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

**Real output, export-set run (2026-12-09), run on Windows inside the
fresh `git archive`-derived tree — the same files a stranger would clone — with that tree's
own fresh virtualenv, after the suite grew to 880 tests.** This is the export-set suite run,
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
2026-12-09 export-set run, not that historical clone run:

```
$ .venv\Scripts\python.exe -m pytest -q
........................................................................ [  8%]
........................................................................ [ 16%]
........................................................................ [ 24%]
........................................................................ [ 32%]
........................................................................ [ 40%]
........................................................................ [ 49%]
........................................................................ [ 57%]
........................................................................ [ 65%]
........................................................................ [ 73%]
........................................................................ [ 81%]
........................................................................ [ 90%]
........................................................................ [ 98%]
................                                                         [100%]
880 passed in 355.44s (0:05:55)

$ .venv\Scripts\lint-imports.exe

---------
Contracts
---------

Analyzed 47 files, 84 dependencies.
-----------------------------------

Core is harness-agnostic (no Claude Code imports in 
ledger/gate/verdicts/shipfile) KEPT

Contracts: 1 kept, 0 broken.
```

(`lint-imports` prints an ASCII-art banner some runs and not others — the same pinned 2.13
build, observed both ways across sessions; this paste leaves the banner out. The dependency count rose from
71 to 84, and the file count from 45 to 47, with the redaction, check-key and state-folder imports added
2026-12-08 and the check-name imports added 2026-12-09.)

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
Devin CLI), and write to a local, append-only ledger (`.shipgate/ledger.db`, which ShipGate keeps out of git with a
`.gitignore` inside `.shipgate/` — see [known issue 3](#known-issues-2026-12-09)) —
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
| 3 | Tests pass — **880, Windows, local, this commit**; the same suite also runs on Linux in CI | `runtime-verified` (Windows, local) | Re-run it yourself: `python -m pytest`. On Linux, `.github/workflows/ci.yml` runs the suite on pushes to `main`, on pull requests and nightly, and fails if it collects fewer tests than its stated minimum; eight tests are Windows-only and are skipped there. For the Linux result of the commit you are using, read that commit's run in the Actions tab |
| 4 | `shipgate init` writes `shipfile.yaml` / `CLAUDE.md` / `.claude/settings.json`, never overwrites | `runtime-verified` | Real run, this session, pasted above; the never-overwrite behavior is separately tested (`tests/`) |
| 5 | The hooks write real ledger rows via the same entrypoints supported agent hosts invoke | `runtime-verified` | Real subprocess run of all three hook modules this session, JSON on stdin, feeding the `status`/`report` output above |
| 6 | `shipgate report` renders a verdict per claim, a blast-radius line, a token line, and a self-verifying ledger receipt | `runtime-verified` | Pasted above, unedited, this session |
| 7 | No hook makes a network call | `runtime-verified`, Windows local **and** Linux CI | `tests/integration/test_hooks_e2e.py` passes locally on Windows; CI's first real run ([run 32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079), Linux) executed the same test and passed. State plainly what that proves and no more: CI confirmed this one claim, end-to-end, on Linux — it did not additionally exercise the Windows-only `icacls` test, which CI itself honestly skips (see row 3) |
| 8 | Dependencies are pinned and hash-verified for the dev/CI install | `runtime-verified` (Windows, local; Linux, CI) / `disk-verified` (other hash-covered platforms) | `requirements.lock`'s own header states exactly which platforms are hash-covered vs. tested; CI's first real run ([run 32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079)) installed with `--require-hashes` on Linux and it succeeded, before the suite ran; `SECURITY.md` states the same split for the published-package install path |
| 9 | This project gates its own repository under the rules it ships | **True, record-only** | `.claude/settings.json` wires all three real hook entrypoints; `shipfile.yaml`'s `gate_policy.max_retries` is `0` (record-only — the same rollout already standing for the three pilots). `runtime-verified` by directly invoking `PreToolUse`/`PostToolUse`/`Stop` against this repo: real events and a real `gate_evaluation` now exist in `.shipgate/ledger.db`; `Stop` released without blocking, as designed. **`hook-installed`'s self-poisoning bug (PHASE_PLAN.md P38 item 3) was fixed** — `check_runtime_evidence` now searches only an explicit allowlist of genuinely-observed record types, never the gate's own `gate_evaluation`/`gate_shipfile_invalid`/`high_risk_change`/`high_risk_change_refused` commentary. **An earlier limitation, not seen in the latest check:** in a prior session `lint-clean` (`command_succeeds`, `ruff check .`) rendered `unverified`, because the venv holding `ruff` wasn't on `PATH` inside the hook. As of 2026-12-08 the latest gate result in the development checkout shows `lint-clean: verified` (command exited 0). Why it changed was not investigated. |
| 10 | A published hook-latency benchmark exists — the original <10ms p99 target was **amended 2026-11-30** after measurement proved it unreachable for any fresh-CPython-subprocess hook | **Built and published (`benchmarks/`); misses the original target — target amended, not chased** | `runtime-verified`, Windows local + WSL2 diagnostic — `benchmarks/latency_bench.py` measures the real `python -m shipgate.hooks.<name>` subprocess end-to-end (not an in-process call), with a vacuous-pass guard proven to fire against a real no-op process (`tests/unit/test_latency_bench.py`). Windows local runs: worst-path p99 has measured ~115–594 ms across runs on this shared dev machine (~12–59x the original target — the spread is machine noise, per the harness's own variance note in `benchmarks/RESULTS.md`), the most recently committed run (`benchmarks/RESULTS.md`) measured 205.966 ms. **Why the target was amended rather than optimized toward:** a floor diagnostic on Ubuntu 26.04/WSL2 (Python 3.12.13) measured the bare fresh-CPython-subprocess floor at ~20.5 ms p50 / ~27.5 ms p99 *before a single ShipGate module loads* — no subprocess-per-call hook can total under 10 ms on that hardware class. The measured decomposition: interpreter spawn ~20.5 ms + hook-module imports ~22.6 ms + ShipGate's own hook body ~1.9 ms (median) + chained ledger write ~0.5 ms; WSL2 p99 for the real PreToolUse hook measured 94.697 ms (500-sample benchmark). Wired into `ci.yml` as an advisory step — full breakdown in `benchmarks/RESULTS.md`. CI runs the same benchmark on Linux as an advisory step; its table is in that step's log in the Actions tab and differs from the Windows figures above |
| 11 | A dollar-cost figure appears on the Ship Report | **Does not exist** | No price tables exist anywhere in this codebase — `shipgate analyze` is now built (a read-only cross-project ledger aggregator over this project's own ledger files) but does not compute cost and isn't planned to; the report states the gap inline (see above) rather than inventing a number |
| 12 | This project has run in CI, has a tagged release, or is on PyPI | **CI: yes. Tagged release: yes. PyPI: not published by this project** | `runtime-verified` against GitHub on 2026-12-08: the repository is public, CI runs there, and release `v0.1.0` was published on 2026-12-05, `v0.1.1` on 2026-12-08 and `v0.1.2` on 2026-12-09, none of those three has an attached file (checked again 2026-12-09). From `v0.1.3`, `.github/workflows/release.yml` is written to build, attest and attach a wheel: that part is `disk-verified` here, because this text was written before its first run, so check the release page. Neither workflow has a PyPI publish step; install from source, as shown above |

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
and secrets the redactor recognises are masked in recorded tool calls before they reach the
ledger — in a value or in a dict key: vendor key shapes, private-key blocks, `user:password@` URLs,
secret-named fields, and (anywhere in a line since `v0.1.3`) secret-named `NAME=value` assignments.
It cannot recognise every secret. Check-result reasons are redacted too since `v0.1.1`, and a check
whose name holds a recognisable secret is refused since `v0.1.3`. Older ledgers may hold unmasked
secrets (see [known issues 2, 11 and 12](#known-issues-2026-12-09)).

## Repository map

| Path | What it is |
|---|---|
| `shipgate/` | The core package — ledger, gate, verdict taxonomy, checkers, hooks, CLI |
| `tests/` | 880 tests (unit + integration) — the real evidence behind every `runtime-verified` row above. 880 pass / 0 skipped locally on Windows, this commit; on Linux, CI skips the eight Windows-only tests (one `icacls`, two drive-letter, five for interpreter paths written without `.exe`) (results in the Actions tab) |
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

Ships Now: Core CLI engine, shipfile.yaml parsing, independent verification runner, hash-chained append-only execution ledger, local verification reports, cross-project ledger aggregation through shipgate analyze, and, from `v0.1.3`, a release workflow that attaches an attested wheel.

Ships Later: Dollar-cost attribution with price tables for verification runs, and a persistent-helper hook architecture — the only path under the interpreter-spawn floor. The original <10 ms p99 hook-latency target was retired 2026-11-30: measurement showed the bare CPython spawn cost alone exceeds it, so the published claim is now the measured floor decomposition in `benchmarks/RESULTS.md`, not a number the architecture cannot reach.

## Licence

Apache-2.0. See `LICENSE`.

Built by Laxmi Narayan, FRM — after 100 days auditing an AI coding agent's output on a
long project, and finding it graded its own homework.

## Contributing

Contributions are welcome—if you find a bug or want to support additional done_conditions, open an issue or submit a pull request.
