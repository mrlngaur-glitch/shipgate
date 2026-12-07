# ShipGate — external tester instruction sheet (cold-install test)

You are testing whether a stranger can install ShipGate and reach a first honest
verdict **with zero help from us**. That is the whole point of the test: we want
the cold-path truth, not a guided tour.

## Rules of the test — read first

1. **Do NOT ask the ShipGate team for help mid-test.** If you get stuck, that is
   exactly what we want to know. Record where you got stuck, verbatim, and either
   push through on your own or stop and report the blocker. Asking us anything
   mid-test invalidates the result.
2. **Time yourself.** Start the clock at `git clone`, stop it when you first see
   `GATE: GREEN`. Report the total minutes.
3. **Copy every stumble verbatim** — every error message, every confusing moment,
   every command you had to retype, every step where these instructions were wrong
   or unclear. Paste the real terminal text, not a paraphrase.
4. Don't read the repo's docs beyond this sheet unless you would naturally — if
   you do, note which doc you needed and why.

## What you need

- A machine with Python 3.12 (check: `python --version` or `py -3.12 --version`).
- git.
- Windows PowerShell **or** macOS/Linux bash — either is fine, tell us which.

## Steps

### 1. Clone and install

```bash
git clone https://github.com/mrlngaur-glitch/shipgate.git
cd shipgate
```

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install --require-hashes -r requirements.lock
pip install -e . --no-deps
```

macOS / Linux bash:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install --require-hashes -r requirements.lock
pip install -e . --no-deps
```

### 2. Create a tiny demo project (anywhere outside the clone)

Windows PowerShell:

```powershell
mkdir "$env:TEMP\sg_cold_demo\tests" -Force
cd "$env:TEMP\sg_cold_demo"
@'
def add(a, b):
    return a + b

def test_add():
    assert add(2, 3) == 5
'@ | Set-Content tests\test_example.py -Encoding ascii
```

macOS / Linux bash:

```bash
mkdir -p /tmp/sg_cold_demo/tests && cd /tmp/sg_cold_demo
cat > tests/test_example.py << 'PYEOF'
def add(a, b):
    return a + b

def test_add():
    assert add(2, 3) == 5
PYEOF
```

### 3. Initialize ShipGate in the demo project

```bash
shipgate init --project-dir . --intent-summary "Cold test" --test-command "python -m pytest -q"
```

Expected: three lines about `shipfile.yaml`, `CLAUDE.md`, `.claude/settings.json`
being written, plus a WARNING about the test command naming no explicit project
interpreter. **That warning is expected in this demo** (the demo has no venv of
its own, so ShipGate's own python is the right interpreter here) — note it, don't
fix it. The warning's example is platform-aware: on Windows it shows a
`venv\Scripts\python.exe -m pytest ...` shape; on macOS/Linux it shows a
`.venv/bin/python -m pytest ...` shape. Treat the example as illustrative — for
this demo, do not change the initialized test command.

### 4. Run the tests once yourself

```bash
python -m pytest -q
```

Expected: `1 passed`.

### 5. Fire the Stop hook once (this is what produces a verdict)

Windows PowerShell:

```powershell
$json = @{
    session_id = "cold-test-001"
    cwd = (Get-Location).Path
    hook_event_name = "Stop"
    transcript_path = ""
    permission_mode = "tool"
    stop_hook_active = $false
} | ConvertTo-Json -Compress
$u8 = New-Object System.Text.UTF8Encoding $false
$savedIn = [Console]::InputEncoding; $savedOut = $OutputEncoding
try {
    [Console]::InputEncoding = $u8; $OutputEncoding = $u8
    $json | python -m shipgate.hooks.stop
} finally {
    [Console]::InputEncoding = $savedIn; $OutputEncoding = $savedOut
}
```

(The encoding dance is needed because Windows PowerShell can prepend a BOM that
the hook correctly rejects — if you hit anything weird here, paste it verbatim.)

macOS / Linux bash:

```bash
printf '{"session_id":"cold-test-001","cwd":"%s","hook_event_name":"Stop","transcript_path":"","permission_mode":"tool","stop_hook_active":false}' "$(pwd)" | python -m shipgate.hooks.stop
```

Expected stderr line: `shipgate Stop hook: gate green — 1 condition(s) evaluated`.

### 6. Read your verdict

```bash
shipgate status --project-dir .
shipgate report --project-dir .
```

Expected: `GATE: GREEN`, one `verified` claim, and at the bottom of the report
`--verify: VERIFIED — entire ledger hash chain ... intact`.

**Stop the clock.** That moment is your time-to-verdict.

**If you try it on a project of your own:** the test check gives up after 60 seconds
by default. With a slower suite you will see `tests-pass: unverified` and
`pytest did not finish within 60s`, the Stop hook answers `"decision": "block"`, and
`shipgate status` shows `GATE: RED`. That is expected behaviour, not a broken install:
ShipGate saw no result, so it will not call it a pass. For this test, use the demo
project above. No setting lengthens the limit. For a slow suite, run the tests yourself
with `--junitxml=report.xml`, then add `junit_report: report.xml`, `max_age: 1h` and
`min_tests:` (a floor close to your real test count) to that condition in
`shipfile.yaml`; the gate then checks the report instead of running the tests.

## What to report back

Send us, in any format:

1. **Time-to-verdict** in minutes, honestly rounded up.
2. **OS + version, shell, Python version** (`python --version`).
3. **Every stumble verbatim** — copy-pasted terminal text, in order. Include the
   ones you solved yourself. Especially include the ones you didn't.
4. Whether you reached `GATE: GREEN` and the final `--verify` line.
5. One sentence: what was the single most confusing moment?

Send it to whoever handed you this sheet. Thank you — the stumbles are the product
feedback; a smooth run tells us almost nothing.

---

## Maintainer verification note — not part of the cold test

The bash variant above was runtime-verified by the ShipGate analyst on 2026-11-30 in
native **Ubuntu 26.04 LTS on WSL2** with Python 3.12.13, against a local
archive-derived clone of the 107-regular-file launch shape. Result: `1 passed`, Stop
hook `gate green — 1 condition(s) evaluated`, `GATE: GREEN`, and `--verify: VERIFIED`.
At the time of that pre-release rehearsal, the public export had not yet occurred, so
the clone source was necessarily the local archive materialization rather than the
public GitHub URL; every later bash step ran as written. This analyst rehearsal
supersedes the earlier Git-Bash-on-Windows adaptation as Linux evidence, but it is
still **not** the required independent external cold test.
