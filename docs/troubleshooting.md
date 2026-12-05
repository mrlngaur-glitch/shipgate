# Troubleshooting ShipGate hooks

Start with the built-in diagnostic before changing agent settings:

```bash
shipgate doctor --project-dir .
```

`doctor` checks shipfile staleness and whether the hook wiring recorded in
`.claude/settings.json` still resolves to a real interpreter and importable hook module.
It is the first stop for "the gate did not fire" reports.

## Hooks are not firing

1. Confirm `shipgate init` ran in the project root and produced:
   - `shipfile.yaml`
   - `CLAUDE.md`
   - project-level `.claude/settings.json`
2. Run `shipgate doctor --project-dir .`.
3. If the configured interpreter path is stale, re-run:

   ```bash
   shipgate init --project-dir . --intent-summary "<same summary>" --test-command "<same test command>"
   ```

   `init` updates its own hook entries in place; it does not overwrite `shipfile.yaml`
   and only replaces the marked ShipGate block inside `CLAUDE.md`.
4. Check the agent host's own hook-error output. A hook that cannot resolve a project
   directory exits non-zero without blocking the agent; the gate simply did not run for
   that event.

## The virtualenv moved or was recreated

`.claude/settings.json` records the absolute interpreter path that ran `shipgate init`.
If you move, delete, or recreate the venv, re-run `shipgate init` from the new
interpreter so the hook commands point at the live Python again.

## Devin CLI sessions produce no rows

Two different cases matter:

- **Normal Devin sessions** consume the same project-level `.claude/settings.json`
  wiring as Claude Code. If `cwd` is absent from the payload, ShipGate resolves the
  project directory from `DEVIN_PROJECT_DIR` or `CLAUDE_PROJECT_DIR`.
- **`cognition.ai/local-tools/*` ext_methods bypass the hook pipeline entirely.** A
  session wholly on that local-tools bridge writes zero hook rows and is unrecordable
  by design today. If only part of a session uses the bridge, the hook-covered parts
  still record; if the whole session uses it, ShipGate cannot see it.

## Latency expectations

ShipGate hooks are fresh Python subprocesses. Measured on this project's own hardware,
the honest decomposition is approximately:

- bare CPython subprocess floor: ~20.5 ms p50 / ~27.5 ms diagnostic p99 on Ubuntu/WSL2
  before ShipGate code runs
- hook-module imports: ~22.6 ms
- ShipGate hook body: ~1.9 ms median
- chained ledger event write: ~0.5 ms median
- real `PreToolUse` diagnostic run: ~44.9 ms p50 / ~62.2 ms p99 on Ubuntu/WSL2

The originally stated `<10 ms` p99 hook-overhead target was retired after measurement
showed the interpreter floor alone exceeds it. Do not expect sub-10 ms hook overhead;
the published claim is the measured floor decomposition, not a number the current
architecture cannot reach.

## `tests_pass` renders `unverified` on a `junit_report` condition

When a `tests_pass` condition declares `junit_report`, the gate validates the report
file instead of running `command`. Each `unverified` reason names exactly which check
failed:

- **Report does not exist** — the suite never ran, or `junit_report` points at the wrong
  path. Run the suite with JUnit output (e.g. `pytest --junitxml=reports/junit.xml`)
  and check the declared path is relative to the project root.
- **Report is stale** — its file mtime is older than `max_age`. Re-run the suite so a
  fresh report is produced; old evidence cannot verify the current tree.
- **Report is below `min_tests`** — the anti-vacuous floor fired. Check the suite
  actually collected tests (a collection error or empty run produces a tiny report);
  a report that small is not evidence for your suite.
- **Report is malformed** — the file isn't parseable JUnit XML with `<testsuite>`
  counts. Re-run the suite with a working `--junitxml` output; a truncated or
  hand-edited file is no evidence.
- **Missing `max_age` or `min_tests`** — `junit_report` mode requires all three fields
  together; the condition is refused rather than trusted.

A report showing failures or errors is not `unverified` — it renders `contradicted`,
which is the gate working as intended: fresh, real, failing evidence.

## Platform notes

Verified paths include Windows local install/test flows, Linux install lines exercised
by CI, and Ubuntu/WSL2 userland rehearsals. macOS and bare-metal Linux are not claimed
as fully verified for every documented flow. If you are on macOS or a bare-metal Linux
distribution, treat first-run issues as possible platform gaps: capture the exact
command, `shipgate doctor` output, and OS/Python version before assuming the hook
contract itself failed.
