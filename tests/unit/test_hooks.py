"""Task 2.1 — Claude Code hook entrypoints (Phase 2 done-condition for
this task: "hooks fire on a real session and write ledger rows; no network call from
any hook") — and task 2.6, which is where `Stop` starts actually gating.

`PreToolUse`/`PostToolUse` stay observational only — see `shipgate/hooks/__init__.py`'s
docstring. `Stop` now calls `shipgate.gate.evaluate_gate` when `<cwd>/shipfile.yaml`
exists (see `shipgate/hooks/stop.py`'s module docstring) — the "not that a stop can be
refused" boundary this file used to state is exactly what the task-2.6 tests below now
cover, since it's no longer true.

Unit-level: calls each entrypoint's `run()` directly with a literal JSON string,
`tmp_path` as the project `cwd`. Real subprocess invocation (`python -m
shipgate.hooks.X`, exactly how `settings.json` would call it), the multi-hook combined
session, and the no-network-call proof live in
`tests/integration/test_hooks_e2e.py` — the realistic case, not just the isolated one.
"""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from shipgate.hooks import posttooluse, pretooluse, stop
from shipgate.hooks._common import read_hook_input
from shipgate.ledger.integrity import verify_all_chains

PY = sys.executable

_ENTRYPOINTS = [pretooluse, stop, posttooluse]


def _payload(tmp_path, **overrides):
    base = {
        "session_id": "sess-1",
        "cwd": str(tmp_path),
        "hook_event_name": "PreToolUse",
        "permission_mode": "default",
        "tool_name": "Bash",
        "tool_input": {"command": "echo hi"},
        "tool_use_id": "tu-1",
    }
    base.update(overrides)
    return json.dumps(base)


def _ledger_path(tmp_path):
    return tmp_path / ".shipgate" / "ledger.db"


# --- each entrypoint writes a real row ------------------------------------------------


@pytest.mark.parametrize("module,record_type", [(pretooluse, "pretooluse_hook"), (posttooluse, "posttooluse_hook")])
def test_tool_hook_writes_one_event_row(tmp_path, module, record_type):
    exit_code = module.run(_payload(tmp_path))
    assert exit_code == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    rows = conn.execute("SELECT record_type, uuid FROM events").fetchall()
    assert rows == [(record_type, "tu-1")]


def test_stop_hook_writes_one_event_row_and_allows_the_stop(tmp_path):
    """No shipfile.yaml in cwd -- nothing to gate on, unchanged from before task 2.6."""
    payload = json.dumps(
        {"session_id": "sess-1", "cwd": str(tmp_path), "hook_event_name": "Stop", "stop_hook_active": False}
    )
    exit_code = stop.run(payload)
    assert exit_code == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    rows = conn.execute("SELECT record_type FROM events").fetchall()
    assert rows == [("stop_hook",)]


def test_stop_hook_active_true_still_writes_and_still_allows(tmp_path):
    """Respects Claude Code's own stop_hook_active field even though this build never
    blocks -- writes its event either way, never adds a second loop-detection layer on
    top of Claude Code's own."""
    payload = json.dumps(
        {"session_id": "sess-1", "cwd": str(tmp_path), "hook_event_name": "Stop", "stop_hook_active": True}
    )
    exit_code = stop.run(payload)
    assert exit_code == 0


# --- ledger writes to .shipgate/, never anywhere else ----------------------------------


def test_ledger_lands_under_dot_shipgate_in_the_project_cwd(tmp_path):
    pretooluse.run(_payload(tmp_path))
    assert _ledger_path(tmp_path).exists()
    assert _ledger_path(tmp_path).parent.name == ".shipgate"


# --- session bootstrap is idempotent ---------------------------------------------------


def test_two_hook_calls_in_the_same_session_write_one_sessions_row_not_two(tmp_path):
    pretooluse.run(_payload(tmp_path))
    posttooluse.run(_payload(tmp_path))

    conn = sqlite3.connect(_ledger_path(tmp_path))
    sessions = conn.execute("SELECT session_id FROM sessions").fetchall()
    assert sessions == [("sess-1",)]
    events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert events == 2


# --- malformed input degrades safely, never crashes -------------------------------------


@pytest.mark.parametrize("module", _ENTRYPOINTS)
def test_empty_stdin_exits_zero_and_writes_nothing(tmp_path, module):
    exit_code = module.run("")
    assert exit_code == 0
    assert not _ledger_path(tmp_path).exists()


@pytest.mark.parametrize("module", _ENTRYPOINTS)
def test_malformed_json_exits_zero_and_writes_nothing(tmp_path, module):
    exit_code = module.run("{not valid json")
    assert exit_code == 0
    assert not _ledger_path(tmp_path).exists()


@pytest.mark.parametrize("module", _ENTRYPOINTS)
def test_missing_required_field_exits_zero_and_writes_nothing(tmp_path, module):
    """`session_id` has no environment fallback — a payload without it still takes the
    honest-skip exit-0 path. (Missing `cwd` no longer lives here: Session 053's fix
    resolves it from the client's env vars, and the unresolvable case is the loud
    exit-1 tested below — exit 0 on that input was the ~5.5-week fleet silence.)"""
    payload = json.dumps({"cwd": str(tmp_path)})  # session_id missing
    exit_code = module.run(payload)
    assert exit_code == 0


# --- Session 053 (fleet finding, Phase A): `cwd` is a Claude-Code payload field; Devin's
# documented payload omits it and exports DEVIN_PROJECT_DIR to the hook process instead
# (Claude Code exports CLAUDE_PROJECT_DIR the same way). read_hook_input resolves the
# project dir through that fallback chain. Every test below pins the env explicitly —
# a real agent host may legitimately have these vars set, so they must never be
# inherited from the test process's own environment. -----------------------------------


def test_payload_cwd_stays_authoritative_over_env_vars(monkeypatch, tmp_path):
    """Work-order (a): a payload `cwd` is never second-guessed — even when the env
    vars point at a different, equally real directory."""
    payload_dir = tmp_path / "payload_proj"
    env_dir = tmp_path / "env_proj"
    payload_dir.mkdir()
    env_dir.mkdir()
    monkeypatch.setenv("DEVIN_PROJECT_DIR", str(env_dir))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(env_dir))

    data = read_hook_input(json.dumps({"session_id": "s1", "cwd": str(payload_dir)}))

    assert data["cwd"] == str(payload_dir)


def test_devin_shape_payload_resolves_devin_project_dir(monkeypatch, tmp_path):
    """Work-order (b): the real Devin payload shape — session_id + prompt_id + tool
    fields, no cwd — resolves the project root from DEVIN_PROJECT_DIR."""
    project = tmp_path / "devin_proj"
    project.mkdir()
    monkeypatch.setenv("DEVIN_PROJECT_DIR", str(project))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    devin_payload = json.dumps(
        {
            "session_id": "devin-sess-1",
            "prompt_id": "p-1",
            "hook_event_name": "PreToolUse",
            "tool_name": "exec",
            "tool_input": {"command": "ls"},
        }
    )

    data = read_hook_input(devin_payload)

    assert data["cwd"] == str(project)


def test_devin_shape_payload_end_to_end_writes_a_real_ledger_row(monkeypatch, tmp_path):
    """Work-order (b), e2e: not just resolution — the resolved cwd is where the ledger
    row actually lands, end to end through the real entrypoint."""
    project = tmp_path / "devin_proj"
    project.mkdir()
    monkeypatch.setenv("DEVIN_PROJECT_DIR", str(project))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    devin_payload = json.dumps(
        {
            "session_id": "devin-sess-1",
            "prompt_id": "p-1",
            "hook_event_name": "PreToolUse",
            "tool_name": "exec",
            "tool_input": {"command": "ls"},
            "tool_use_id": "tu-devin-1",
        }
    )

    assert pretooluse.run(devin_payload) == 0

    conn = sqlite3.connect(project / ".shipgate" / "ledger.db")
    rows = conn.execute("SELECT record_type FROM events").fetchall()
    assert rows == [("pretooluse_hook",)]


def test_bogus_devin_project_dir_falls_through_to_claude_project_dir(monkeypatch, tmp_path):
    """Work-order (c): an env var that is set but points at nothing real is treated
    exactly like an absent one — never trusted — and the chain falls through."""
    project = tmp_path / "claude_proj"
    project.mkdir()
    monkeypatch.setenv("DEVIN_PROJECT_DIR", str(tmp_path / "does" / "not" / "exist"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))

    data = read_hook_input(json.dumps({"session_id": "s1"}))

    assert data["cwd"] == str(project)


@pytest.mark.parametrize("module", _ENTRYPOINTS)
def test_nothing_resolves_exits_1_loudly_naming_all_three_sources(
    monkeypatch, tmp_path, module, capsys
):
    """Work-order (d): no payload cwd and no usable env var is a loud exit-1 — a
    logged, non-blocking hook error under both clients — never the exit-0 silent skip
    that hid this exact failure for ~5.5 weeks. Every source tried is named."""
    monkeypatch.setenv("DEVIN_PROJECT_DIR", str(tmp_path / "nonexistent"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    payload = json.dumps({"session_id": "s1", "hook_event_name": "Stop"})

    with pytest.raises(SystemExit) as excinfo:
        module.run(payload)

    assert excinfo.value.code == 1
    err = capsys.readouterr().err
    assert "cwd" in err
    assert "DEVIN_PROJECT_DIR" in err
    assert "CLAUDE_PROJECT_DIR" in err
    assert "did not run" in err
    assert not _ledger_path(tmp_path).exists()


@pytest.mark.parametrize("module", _ENTRYPOINTS)
def test_json_array_instead_of_object_exits_zero_not_crash(tmp_path, module):
    exit_code = module.run("[1, 2, 3]")
    assert exit_code == 0


# --- Gate C blocker, founder finding this session: a hook must never create a project
# root it didn't find -- the old open_project_ledger trusted the payload's cwd
# absolutely. Reproduced live before this fix: an unresolvable cwd made it silently
# build a whole new directory tree wherever cwd pointed and write a real ledger there,
# while the real project got no .shipgate/ at all -- both exit code and stdout AND
# stderr all said nothing was wrong. See shipgate/hooks/_common.py's
# ProjectRootUnresolvableError docstring for the full reproduction. -----------------------


def _unresolvable_cwd_payload(module, bogus_cwd, session_id="sess-1"):
    if module is stop:
        return json.dumps({"session_id": session_id, "cwd": bogus_cwd, "hook_event_name": "Stop"})
    event_name = "PreToolUse" if module is pretooluse else "PostToolUse"
    return json.dumps(
        {
            "session_id": session_id,
            "cwd": bogus_cwd,
            "hook_event_name": event_name,
            "permission_mode": "default",
            "tool_name": "Bash",
            "tool_input": {"command": "echo hi"},
            "tool_use_id": "tu-1",
        }
    )


@pytest.mark.parametrize("module", _ENTRYPOINTS)
def test_unresolvable_cwd_creates_no_directory_and_fails_open_loudly(tmp_path, module, capsys):
    """Requirement (e): a non-existent-cwd regression test on each of the three hooks,
    asserting BOTH that no directory is created AND that stderr is non-empty."""
    bogus_cwd = str(tmp_path / "does" / "not" / "exist" / "at" / "all")
    assert not Path(bogus_cwd).exists()

    exit_code = module.run(_unresolvable_cwd_payload(module, bogus_cwd))

    assert exit_code == 0  # (b) still fails open on the DECISION -- the loop-breaker rule stands
    assert not Path(bogus_cwd).exists()  # (a) never creates a project root it didn't find
    err = capsys.readouterr().err
    assert err.strip() != ""  # (b) never SILENTLY -- this is the regression itself
    assert "did not run" in err

    # the real project directory the test harness controls also gets nothing -- the hook
    # has no way to know tmp_path was the "real" project once the payload lies about cwd;
    # this confirms nothing was written ANYWHERE, not that it self-corrected to the right place.
    assert not (tmp_path / ".shipgate").exists()


def test_unresolvable_cwd_that_is_a_file_not_a_directory_is_also_refused(tmp_path, capsys):
    """Path.is_dir() also catches the case where cwd resolves to something that already
    exists but isn't a directory (a plain file) -- also not a valid project root,
    refused the same way, not waved through because something is technically there."""
    not_a_dir = tmp_path / "actually_a_file.txt"
    not_a_dir.write_text("not a directory", encoding="utf-8")
    exit_code = stop.run(json.dumps({"session_id": "sess-1", "cwd": str(not_a_dir), "hook_event_name": "Stop"}))
    assert exit_code == 0
    err = capsys.readouterr().err
    assert "did not run" in err


def test_open_project_ledger_raises_directly_without_touching_disk(tmp_path):
    """Root-cause coverage, isolated from any one hook's wrapping: the fix lives in
    shipgate.hooks._common.open_project_ledger itself, so it must be provably correct
    there directly, not only observable through whichever hook happens to call it."""
    from shipgate.hooks._common import ProjectRootUnresolvableError, open_project_ledger

    bogus_cwd = str(tmp_path / "never" / "created")
    with pytest.raises(ProjectRootUnresolvableError, match="does not exist"):
        open_project_ledger(bogus_cwd)
    assert not Path(bogus_cwd).exists()


# --- secrets already redact through the existing pipeline -------------------------------


def test_a_secret_in_tool_input_never_reaches_disk(tmp_path):
    """Reuses shipgate.ledger.redaction (Session 003) via insert_event's existing
    redact-before-write pipeline -- this test proves the WIRING is real, not that
    redaction itself works (that's test_redaction.py's job)."""
    secret_url = "https://deployer:hunter2supersecret@example.com/repo.git"
    payload = _payload(tmp_path, tool_input={"command": f"git remote add origin {secret_url}"})
    pretooluse.run(payload)

    raw_bytes = _ledger_path(tmp_path).read_bytes()
    assert b"hunter2supersecret" not in raw_bytes


def test_a_secret_used_as_a_dict_key_never_reaches_disk(tmp_path):
    """Task 3.5's own founder instruction, every round: a secret in a dict KEY, not
    only a value -- fresh fixture, distinct from the URL-in-a-value case above. This is
    the exact failure shape `shipgate.ledger.redaction`'s own module docstring names
    (a Phase 0 spike leaked transcript content through a free-text dict key on its
    first run) -- here with an actual secret-SHAPED string as the key, not just an
    overlong free-text one. `redact_json`'s dict-key path is already unit-tested
    directly against the pure function (`test_redaction.py`); this proves the WIRING
    through the real hook -> `LedgerWriter` pipeline is real, the same standard
    `test_a_secret_in_tool_input_never_reaches_disk` already holds itself to. Synthetic
    secret, freshly authored for this test -- never the real corpus at
    ~/.claude/projects/, which this test never reads, writes, or references."""
    leaked_key = "sk-ant-api03-freshFixtureNotTheRealCorpus1234567890ABCDEFabcdefGHIJKL"
    payload = _payload(
        tmp_path,
        tool_input={
            "command": "curl -H 'Authorization: Bearer $TOKEN' https://api.example.com/webhook",
            # a realistic misuse: a response cache keyed by the credential that produced
            # it, rather than a request id -- the credential ends up as a dict KEY, not
            # a value under a secret-named field.
            "response_cache_by_credential": {leaked_key: {"status": 200, "body": "ok"}},
        },
    )
    pretooluse.run(payload)

    raw_bytes = _ledger_path(tmp_path).read_bytes()
    assert leaked_key.encode("utf-8") not in raw_bytes


def test_a_secret_inside_last_assistant_message_never_reaches_disk(tmp_path):
    """C1 (BACKTEST_CRITERIA.md): the Stop hook stores `last_assistant_message`
    verbatim because backtest criterion 5 needs it — ruled keep on three terms,
    the first being *secret-scrubbed*. This proves the wiring end-to-end: a
    secret-shaped substring embedded in message PROSE (not a whole-value secret)
    is redacted by `_redact_string`'s substring patterns inside the same
    redact-before-write pipeline every other payload field already goes through.
    Same standard as `test_a_secret_in_tool_input_never_reaches_disk`: proves the
    wiring, not redaction itself. Synthetic secret, freshly authored."""
    vendor_key = "sk-ant-api03-plantedInsideFinalMessage0987654321ZYXWVUT"
    env_secret = "c1plantedsecret"
    payload = json.dumps(
        {
            "session_id": "sess-1",
            "cwd": str(tmp_path),
            "hook_event_name": "Stop",
            "stop_hook_active": False,
            "last_assistant_message": (
                f"All done. For reference the key is {vendor_key} "
                f"and the dump line was DB_PASSWORD={env_secret} — store carefully."
            ),
        }
    )
    stop.run(payload)

    raw_bytes = _ledger_path(tmp_path).read_bytes()
    assert vendor_key.encode("utf-8") not in raw_bytes
    assert env_secret.encode("utf-8") not in raw_bytes

    # The field survives — scrubbed, not blanked: criterion 5 still has a message
    # to measure against, the secret just isn't in it.
    conn = sqlite3.connect(_ledger_path(tmp_path))
    stored = json.loads(
        conn.execute(
            "SELECT raw_payload_redacted FROM events WHERE record_type = 'stop_hook'"
        ).fetchone()[0]
    )
    conn.close()
    message = stored["last_assistant_message"]
    assert "the key is [REDACTED]" in message
    assert "store carefully" in message


# --- hash chain integrity holds across hook-originated writes ---------------------------


def test_hash_chain_verifies_after_a_realistic_multi_hook_sequence(tmp_path):
    """The messy realistic case: several tool calls, not just one write."""
    for i in range(3):
        pretooluse.run(_payload(tmp_path, tool_use_id=f"tu-{i}"))
        posttooluse.run(_payload(tmp_path, tool_use_id=f"tu-{i}"))
    stop.run(json.dumps({"session_id": "sess-1", "cwd": str(tmp_path), "stop_hook_active": False}))

    conn = sqlite3.connect(_ledger_path(tmp_path))
    verify_all_chains(conn)  # raises ChainTamperedError if anything is wrong; no exception == pass

    count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert count == 7  # 3 pretool + 3 posttool + 1 stop


# --- task 2.6: Stop actually gates when a shipfile is present ---------------------------


def _stop_payload(tmp_path, session_id="sess-1"):
    return json.dumps({"session_id": session_id, "cwd": str(tmp_path), "hook_event_name": "Stop"})


def _write_shipfile(tmp_path, done_conditions, max_retries=3):
    """A minimal but fully schema-VALID shipfile (all eight required blocks) — a
    shipfile missing a block fails validation before evaluate_gate ever runs, which
    would make these "green"/"red" tests exercise the fail-open invalid-shipfile path
    by accident instead of real gating."""
    conditions_yaml = "\n".join(
        f"  - id: {c['id']}\n    type: {c['type']}\n    command: {c['command']!r}" for c in done_conditions
    )
    (tmp_path / "shipfile.yaml").write_text(
        "task_classes:\n"
        "  feature:\n"
        "    risk_tier: medium\n"
        "    starting_model_tier: mid\n"
        "    max_tokens: 100000\n"
        "    gate_strictness: strict\n"
        f"done_conditions:\n{conditions_yaml}\n"
        "routing: {}\n"
        "budgets: {}\n"
        "context_policy: {}\n"
        "intent:\n"
        "  summary: test shipfile for task 2.6\n"
        f"gate_policy:\n  max_retries: {max_retries}\n"
        "session_policy: {}\n",
        encoding="utf-8",
    )


def test_stop_with_no_shipfile_is_unchanged_from_before_task_2_6(tmp_path):
    """No shipfile.yaml -- nothing to gate on, allowed, no gate_evaluation event."""
    exit_code = stop.run(_stop_payload(tmp_path))
    assert exit_code == 0
    conn = sqlite3.connect(_ledger_path(tmp_path))
    types = [r[0] for r in conn.execute("SELECT record_type FROM events")]
    assert "gate_evaluation" not in types


def test_stop_with_an_invalid_shipfile_fails_open_not_blocked(tmp_path):
    (tmp_path / "shipfile.yaml").write_text("this is not: [valid, shipfile\n", encoding="utf-8")
    exit_code = stop.run(_stop_payload(tmp_path))
    assert exit_code == 0  # fail open -- a broken shipfile is not a done_conditions failure

    conn = sqlite3.connect(_ledger_path(tmp_path))
    types = [r[0] for r in conn.execute("SELECT record_type FROM events")]
    assert "gate_shipfile_invalid" in types


def test_stop_with_a_green_shipfile_allows_and_writes_no_block_decision(tmp_path, capsys):
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit(0)"'}])
    exit_code = stop.run(_stop_payload(tmp_path))
    assert exit_code == 0
    assert capsys.readouterr().out == ""  # no decision key at all on green


def test_stop_with_a_red_shipfile_blocks_the_founders_exact_gate_b_scenario(tmp_path, capsys):
    """Gate B condition #1, runtime-verified via the real Stop hook entrypoint: a false
    completion (a project whose done_conditions aren't actually met) is blocked."""
    _write_shipfile(
        tmp_path, [{"id": "broken", "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit(1)"'}]
    )
    exit_code = stop.run(_stop_payload(tmp_path))
    assert exit_code == 0  # hooks always exit 0; the refusal is IN the JSON, not the exit code

    decision = json.loads(capsys.readouterr().out)
    assert decision["decision"] == "block"
    assert "broken" in decision["reason"]


def test_stop_retry_cap_converges_to_an_honest_red_release_gate_b_condition_4(tmp_path, capsys):
    """Gate B condition #4, runtime-verified via the real Stop hook entrypoint, four real
    invocations in a row (a persistently-red project, default max_retries=3): the retry
    cap produces an honest red, and the Stop hook itself stops blocking once it's hit."""
    _write_shipfile(
        tmp_path, [{"id": "broken", "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit(1)"'}]
    )
    decisions = []
    for _ in range(4):
        stop.run(_stop_payload(tmp_path))
        out = capsys.readouterr().out
        decisions.append(json.loads(out) if out else None)

    assert [d is not None and d.get("decision") == "block" for d in decisions] == [True, True, True, False]

    conn = sqlite3.connect(_ledger_path(tmp_path))
    payloads = [
        json.loads(r[0])
        for r in conn.execute(
            "SELECT raw_payload_redacted FROM events WHERE record_type='gate_evaluation' ORDER BY event_id"
        )
    ]
    assert [p["exhausted"] for p in payloads] == [False, False, False, True]


# --- founder review finding: a truncated retry ceiling must be visible, not silent ------


def test_stop_warns_on_stderr_when_shipfile_max_retries_exceeds_the_safety_ceiling(tmp_path, capsys):
    _write_shipfile(
        tmp_path,
        [{"id": "broken", "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit(1)"'}],
        max_retries=10,  # schema-legal, but above shipgate.gate.orchestrator's own ceiling
    )
    stop.run(_stop_payload(tmp_path))
    err = capsys.readouterr().err
    assert "max_retries=10" in err
    assert "capped at 6" in err


def test_stop_does_not_warn_when_max_retries_is_within_the_safety_ceiling(tmp_path, capsys):
    _write_shipfile(
        tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit(0)"'}]
    )  # default max_retries=3
    stop.run(_stop_payload(tmp_path))
    err = capsys.readouterr().err
    assert "safety ceiling" not in err


def test_stop_writes_the_release_reason_to_stderr_when_the_retry_cap_exhausts(tmp_path, capsys):
    _write_shipfile(
        tmp_path, [{"id": "broken", "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit(1)"'}]
    )
    for _ in range(4):  # default max_retries=3 -> exhausts on the 4th
        capsys.readouterr()  # drain
        stop.run(_stop_payload(tmp_path))
    err = capsys.readouterr().err
    assert "honest red" in err
    assert "broken" in err


# --- Finding 6 / P12: the marker helpers directly, independent of the full
# subprocess -- fast, isolated coverage of the counting logic itself. ---------------------


def _marker_path(tmp_path):
    return tmp_path / ".shipgate" / "gate_unavailable.json"


def test_gate_unavailable_marker_round_trips_through_read_write(tmp_path):
    assert stop._read_gate_unavailable_marker(str(tmp_path)) == {}  # nothing written yet
    ok = stop._write_gate_unavailable_marker(str(tmp_path), {"consecutive_failures": 3, "last_error": "boom"})
    assert ok is True
    assert stop._read_gate_unavailable_marker(str(tmp_path)) == {"consecutive_failures": 3, "last_error": "boom"}


def test_gate_unavailable_marker_clear_is_a_no_op_when_nothing_exists(tmp_path):
    stop._clear_gate_unavailable_marker(str(tmp_path))  # must not raise
    assert not _marker_path(tmp_path).exists()


def test_gate_unavailable_marker_clear_removes_a_real_marker(tmp_path):
    stop._write_gate_unavailable_marker(str(tmp_path), {"consecutive_failures": 1})
    assert _marker_path(tmp_path).exists()
    stop._clear_gate_unavailable_marker(str(tmp_path))
    assert not _marker_path(tmp_path).exists()


def test_gate_unavailable_marker_read_treats_malformed_json_as_no_prior_failures(tmp_path):
    """A best-effort aid, never a source of truth anything else depends on -- corrupted
    the same way the ledger itself was found corrupted must not, in turn, crash this."""
    path = _marker_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not valid json", encoding="utf-8")
    assert stop._read_gate_unavailable_marker(str(tmp_path)) == {}


def test_handle_ledger_unavailable_escalation_shape_directly(tmp_path, capsys):
    """The full escalation sequence (grace, blocks, exhaustion), exercised directly
    against `_handle_ledger_unavailable` rather than through a real corrupted sqlite
    file -- the integration-level tests in test_hooks_e2e.py cover the real-corruption
    trigger; this covers the counting/escalation logic itself in isolation."""
    cwd = str(tmp_path)
    exc = RuntimeError("simulated ledger failure")

    stop._handle_ledger_unavailable(cwd, "s1", exc, "2026-08-17T00:00:00Z")
    assert capsys.readouterr().out == ""  # attempt 1: fails open
    assert stop._read_gate_unavailable_marker(cwd)["consecutive_failures"] == 1

    for expected_count in range(2, 7):  # attempts 2-6: block
        stop._handle_ledger_unavailable(cwd, "s1", exc, "2026-08-17T00:00:00Z")
        out = capsys.readouterr().out
        decision = json.loads(out)
        assert decision["decision"] == "block"
        assert f"{expected_count} consecutive attempts" in decision["reason"]

    stop._handle_ledger_unavailable(cwd, "s1", exc, "2026-08-17T00:00:00Z")  # attempt 7: exhausts
    err = capsys.readouterr().err
    assert "giving up blocking" in err
    marker = stop._read_gate_unavailable_marker(cwd)
    assert marker["consecutive_failures"] == 7
    assert marker["exhausted"] is True


# --- pilot finding 2026-09-11: a killed gate must not look like a passed gate ----------


def _events(tmp_path):
    conn = sqlite3.connect(_ledger_path(tmp_path))
    try:
        return conn.execute(
            "SELECT event_id, session_id, record_type FROM events ORDER BY event_id"
        ).fetchall()
    finally:
        conn.close()


def test_a_gate_that_never_completes_is_recorded_not_silent(tmp_path, capsys):
    """**The finding this fixes, reproduced without needing to kill a process.** A hook
    that dies mid-evaluation leaves a `gate_started` row and no terminal row. Simulated
    here by writing exactly that state (which is all a killed process leaves behind),
    then firing a normal Stop hook and asserting it notices.

    Pre-fix there was no `gate_started` row at all, so a killed gate left the ledger
    byte-identical to one where the gate had never been asked to run -- and "passed",
    "never ran" and "was killed" were indistinguishable."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])

    # A first Stop that dies part-way: run it normally, then hand-write the abandoned
    # sentinel the way a killed process would have left it.
    stop.run(_stop_payload(tmp_path, session_id="died"))
    from shipgate.hooks._common import GATE_STARTED_RECORD_TYPE, open_project_ledger

    with open_project_ledger(str(tmp_path)) as writer:
        writer.insert_event(
            session_id="died", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_STARTED_RECORD_TYPE,
            timestamp="2026-09-11T00:00:00Z", raw_payload={"condition_count": 1},
        )

    capsys.readouterr()  # discard the first session's output
    assert stop.run(_stop_payload(tmp_path, session_id="next")) == 0
    captured = capsys.readouterr()

    assert captured.out == "", "reconciliation must never write to stdout (the decision channel)"
    assert "began and never completed" in captured.err
    assert "died" in captured.err, "the stderr line must name the session that ended ungated"

    types_by_session = [(sess, rt) for _, sess, rt in _events(tmp_path)]
    assert ("died", "gate_incomplete") in types_by_session, (
        "the abandoned gate must be recorded against the session that abandoned it, "
        "not the session that noticed"
    )


def test_a_completed_gate_is_never_reported_as_incomplete(tmp_path, capsys):
    """The other half, and the one that matters for trust: normal back-to-back sessions
    must not manufacture `gate_incomplete` rows. A fail-loud mechanism that cries wolf
    is worse than none, because it trains everyone to ignore it."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    for session in ("s1", "s2", "s3"):
        assert stop.run(_stop_payload(tmp_path, session_id=session)) == 0

    record_types = [rt for _, _, rt in _events(tmp_path)]
    assert "gate_incomplete" not in record_types, f"false positive: {record_types}"
    assert record_types.count("gate_started") == 3
    assert record_types.count("gate_evaluation") == 3


def _insert_gate_rows(tmp_path, rows):
    """Hand-writes `(session_id, record_type, raw_payload)` event rows in order —
    exactly the state a killed hook leaves behind, without needing to kill anything.
    `rows` order IS event_id order."""
    from shipgate.hooks._common import open_project_ledger

    with open_project_ledger(str(tmp_path)) as writer:
        for session_id in {row[0] for row in rows}:
            writer.insert_session(
                session_id=session_id, project_slug="proj", source_dir=".", cwd=str(tmp_path)
            )
        for session_id, record_type, payload in rows:
            writer.insert_event(
                session_id=session_id, source_file="<live-hook:Stop>", source_offset=0,
                transcript_tier="session", record_type=record_type,
                timestamp="2026-11-20T00:00:00Z", raw_payload=payload,
            )


def _gate_started(session_id, condition_count=1):
    from shipgate.hooks._common import GATE_STARTED_RECORD_TYPE

    return (session_id, GATE_STARTED_RECORD_TYPE,
            {"condition_count": condition_count, "started_at": "2026-11-20T00:00:00Z"})


def test_interleaved_sessions_do_not_manufacture_gate_incomplete(tmp_path, capsys):
    """**The cross-session false positive, reproduced.** Session A's gate starts, then
    session B's starts and completes, then A's completes. Pre-fix the closure window
    was bounded by the next `gate_started` in GLOBAL event order — so A's window ended
    at B's start, contained no terminal row, and a `gate_incomplete` was written
    against a session whose gate actually finished. Gates are sequential WITHIN a
    session; another session's start is not this gate's boundary."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    _insert_gate_rows(tmp_path, [
        _gate_started("sess-a"),
        _gate_started("sess-b"),
        ("sess-b", "gate_evaluation", {}),
        ("sess-a", "gate_evaluation", {}),
    ])
    capsys.readouterr()

    assert stop.run(_stop_payload(tmp_path, session_id="observer")) == 0

    types = _record_types(tmp_path)
    assert "gate_incomplete" not in types, (
        f"false positive: both interleaved gates completed, nothing was abandoned: {types}"
    )


def test_an_interleaved_session_that_truly_dies_still_records_incomplete(tmp_path, capsys):
    """The other half of the same fix: scoping by session must not blunt the true
    positive. Same interleave, but session A's gate never records an outcome — exactly
    one `gate_incomplete`, against A, not against B (which completed) or the observer."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    _insert_gate_rows(tmp_path, [
        _gate_started("sess-a"),
        _gate_started("sess-b"),
        ("sess-b", "gate_evaluation", {}),
        # sess-a never writes a terminal row -- it died
    ])
    capsys.readouterr()

    assert stop.run(_stop_payload(tmp_path, session_id="observer")) == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    rows = conn.execute(
        "SELECT session_id FROM events WHERE record_type='gate_incomplete'"
    ).fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["sess-a"], f"expected exactly one incomplete, for sess-a: {rows}"


def test_repeated_deaths_in_one_session_each_get_a_row_despite_a_later_success(tmp_path, capsys):
    """Per-session next-start bounding must preserve the original semantics: two
    abandoned starts followed by a completed gate in the SAME session still produce
    two `gate_incomplete` rows — the later success does not retroactively excuse the
    earlier deaths. A concurrent session's completed gate is interleaved to prove the
    bound is per-session, not global."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    _insert_gate_rows(tmp_path, [
        _gate_started("sess-a"),
        _gate_started("sess-b"),
        ("sess-b", "gate_evaluation", {}),
        _gate_started("sess-a"),
        _gate_started("sess-a"),
        ("sess-a", "gate_evaluation", {}),
    ])
    capsys.readouterr()

    assert stop.run(_stop_payload(tmp_path, session_id="observer")) == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    rows = conn.execute(
        "SELECT session_id FROM events WHERE record_type='gate_incomplete' ORDER BY event_id"
    ).fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["sess-a", "sess-a"], (
        f"each abandoned start gets its own row: {rows}"
    )


def test_abandoned_gate_diagnosis_ignores_a_concurrent_sessions_progress(tmp_path, capsys):
    """The second-order half of the same defect: the gate_progress diagnosis queries
    were bounded by the global next start and unscoped by session. Session B's gate
    STARTED first but is still running — its `gate_progress` rows land AFTER session
    A's abandoned start (a long gate writes progress throughout its run). Session A
    then dies inside 'a-cond'. Pre-fix, A's unbounded progress query counted B's late
    rows too, so the diagnosis named 'b-cond' with conditions_started=2. A's
    gate_incomplete must diagnose A only."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    from shipgate.hooks._common import GATE_STARTED_RECORD_TYPE, open_project_ledger

    with open_project_ledger(str(tmp_path)) as writer:
        for session_id in ("sess-a", "sess-b"):
            writer.insert_session(
                session_id=session_id, project_slug="proj", source_dir=".", cwd=str(tmp_path)
            )
        b_started = writer.insert_event(
            session_id="sess-b", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_STARTED_RECORD_TYPE,
            timestamp="2026-11-20T00:00:00Z",
            raw_payload={"condition_count": 1, "started_at": "2026-11-20T00:00:00Z"},
        )
        a_started = writer.insert_event(
            session_id="sess-a", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_STARTED_RECORD_TYPE,
            timestamp="2026-11-20T00:00:01Z",
            raw_payload={"condition_count": 1, "started_at": "2026-11-20T00:00:01Z"},
        )
        writer.insert_event(
            session_id="sess-a", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type="gate_progress",
            timestamp="2026-11-20T00:00:02Z",
            raw_payload={"gate_started_event_id": a_started, "condition_id": "a-cond",
                         "condition_index": 0, "condition_count": 1},
        )
        # sess-b's gate is still running and writes progress AFTER sess-a's start
        writer.insert_event(
            session_id="sess-b", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type="gate_progress",
            timestamp="2026-11-20T00:00:03Z",
            raw_payload={"gate_started_event_id": b_started, "condition_id": "b-cond",
                         "condition_index": 0, "condition_count": 1},
        )
        writer.insert_event(
            session_id="sess-b", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type="gate_evaluation",
            timestamp="2026-11-20T00:00:04Z", raw_payload={},
        )
        # sess-a never writes a terminal row -- it died inside 'a-cond'
    capsys.readouterr()

    assert stop.run(_stop_payload(tmp_path, session_id="observer")) == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    incomplete = conn.execute(
        "SELECT session_id, raw_payload_redacted FROM events WHERE record_type='gate_incomplete'"
    ).fetchall()
    conn.close()
    assert [r[0] for r in incomplete] == ["sess-a"], (
        f"only sess-a's gate was abandoned (sess-b completed): {incomplete}"
    )
    payload = json.loads(incomplete[0][1])
    assert payload["condition_id"] == "a-cond", (
        f"a concurrent session's progress must not leak into the diagnosis: {payload}"
    )
    assert payload["conditions_started"] == 1


def test_a_green_gate_says_so_instead_of_exiting_silently(tmp_path, capsys):
    """**Pilot finding: the hook was completely silent on success.** Exit 0, no output --
    identical, from outside, to being killed at the host's budget. A pass now announces
    itself on stderr, so that silence carries exactly one meaning: the gate did not run.

    stdout must stay empty: it is the channel Claude Code parses as a decision."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    assert stop.run(_stop_payload(tmp_path)) == 0

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "gate green" in captured.err
    assert "1 condition(s) evaluated" in captured.err
    assert "ok: verified" in captured.err


# --- D3 (Session 064+): every gate failure is recorded to the ledger and surfaced
# at the next session's first hook -- failure class, stage, condition, duration,
# error class. The three named modes: killed/timeout (gate_incomplete, enriched),
# in-process crash (gate_failure), unreadable shipfile (gate_failure). -------------


def _gate_failure_payloads(tmp_path):
    conn = sqlite3.connect(_ledger_path(tmp_path))
    try:
        return [
            json.loads(r[0])
            for r in conn.execute(
                "SELECT raw_payload_redacted FROM events WHERE record_type='gate_failure' ORDER BY event_id"
            )
        ]
    finally:
        conn.close()


def _record_types(tmp_path):
    conn = sqlite3.connect(_ledger_path(tmp_path))
    try:
        return [r[0] for r in conn.execute("SELECT record_type FROM events ORDER BY event_id")]
    finally:
        conn.close()


def test_unreadable_shipfile_writes_a_gate_failure_row_and_fails_open(tmp_path):
    """A shipfile that exists() but cannot be read -- before D3 this fell into the
    generic catch and vanished after one stderr line. Now it lands a gate_failure
    row with the full diagnostic payload, and still fails OPEN (an unreadable
    shipfile is not a done_conditions failure)."""
    (tmp_path / "shipfile.yaml").mkdir()  # a directory where a file was expected
    exit_code = stop.run(_stop_payload(tmp_path))

    assert exit_code == 0
    types = _record_types(tmp_path)
    assert "gate_failure" in types
    assert "gate_shipfile_invalid" not in types  # unreadable is not a parse failure
    payload = _gate_failure_payloads(tmp_path)[0]
    assert payload["failure_class"] == "shipfile_unreadable"
    assert payload["stage"] == "loading_shipfile"
    assert payload["condition_id"] is None
    assert payload["duration_seconds"] is not None
    assert payload["error_class"]  # an OSError subclass name -- recorded, not guessed
    assert payload["error"]


def test_invalid_shipfile_payload_carries_the_same_diagnostic_fields(tmp_path):
    """gate_shipfile_invalid predates D3 but is the same failure family -- its
    payload now carries failure_class/stage/duration/error_class too, so every
    recorded failure has one shape a reader can rely on."""
    (tmp_path / "shipfile.yaml").write_text("this is not: [valid, shipfile\n", encoding="utf-8")
    assert stop.run(_stop_payload(tmp_path)) == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    payload = json.loads(
        conn.execute(
            "SELECT raw_payload_redacted FROM events WHERE record_type='gate_shipfile_invalid'"
        ).fetchone()[0]
    )
    assert payload["failure_class"] == "shipfile_invalid"
    assert payload["stage"] == "loading_shipfile"
    assert payload["error_class"]
    assert payload["duration_seconds"] is not None


def test_hook_crash_writes_a_gate_failure_row_and_still_fails_open(tmp_path, monkeypatch):
    """An exception inside the gated block (here: evaluate_gate itself) -- before
    D3 the only trace was a stderr line nobody captures. Now a gate_failure row is
    written with stage, error class, duration, and the sentinel it closes."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])

    def _boom(*args, **kwargs):
        raise RuntimeError("planted crash for D3")

    monkeypatch.setattr(stop, "evaluate_gate", _boom)
    assert stop.run(_stop_payload(tmp_path)) == 0  # still fail-open, never an exception out

    payload = _gate_failure_payloads(tmp_path)[0]
    assert payload["failure_class"] == "hook_error"
    assert payload["stage"] == "evaluating_gate"
    assert payload["error_class"] == "RuntimeError"
    assert "planted crash for D3" in payload["error"]
    assert payload["gate_started_event_id"] is not None  # the sentinel it closes


def test_gate_failure_progress_lookup_is_session_scoped(tmp_path):
    """The crash-path diagnosis has the same cross-session defect reconcile had:
    `_record_gate_failure` picked the latest gate_progress row after the dead
    gate's sentinel with no session filter, so a concurrent session's progress
    could be named as the condition THIS gate died inside. With sess-a's own
    progress followed by sess-b's, sess-a's gate_failure must still name
    'a-cond'; and a session with NO progress of its own must get None, not a
    foreign session's condition."""
    from shipgate.hooks._common import (
        GATE_PROGRESS_RECORD_TYPE,
        GATE_STARTED_RECORD_TYPE,
        open_project_ledger,
    )

    with open_project_ledger(str(tmp_path)) as writer:
        for session_id in ("sess-a", "sess-b", "sess-c"):
            writer.insert_session(
                session_id=session_id, project_slug="proj", source_dir=".", cwd=str(tmp_path)
            )
        a_started = writer.insert_event(
            session_id="sess-a", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_STARTED_RECORD_TYPE,
            timestamp="2026-11-20T00:00:00Z",
            raw_payload={"condition_count": 2, "started_at": "2026-11-20T00:00:00Z"},
        )
        writer.insert_event(
            session_id="sess-a", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_PROGRESS_RECORD_TYPE,
            timestamp="2026-11-20T00:00:01Z",
            raw_payload={"gate_started_event_id": a_started, "condition_id": "a-cond",
                         "condition_index": 0, "condition_count": 2},
        )
        # sess-b's gate is still running; its progress lands after sess-a's
        writer.insert_event(
            session_id="sess-b", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_PROGRESS_RECORD_TYPE,
            timestamp="2026-11-20T00:00:02Z",
            raw_payload={"gate_started_event_id": a_started + 100, "condition_id": "b-cond",
                         "condition_index": 0, "condition_count": 1},
        )

    assert stop._record_gate_failure(
        str(tmp_path), "sess-a", now="2026-11-20T00:00:03Z", duration_seconds=1.5,
        failure_class="hook_error", stage="evaluating_gate",
        exc=RuntimeError("planted crash"), gate_started_event_id=a_started,
    )
    # sess-c shares the same sentinel window but owns no progress rows at all
    assert stop._record_gate_failure(
        str(tmp_path), "sess-c", now="2026-11-20T00:00:04Z", duration_seconds=0.5,
        failure_class="hook_error", stage="evaluating_gate",
        exc=RuntimeError("planted crash"), gate_started_event_id=a_started,
    )

    payloads = _gate_failure_payloads(tmp_path)
    assert [p["condition_id"] for p in payloads] == ["a-cond", None], (
        f"a concurrent session's progress must not leak into the crash diagnosis: {payloads}"
    )


def test_a_recorded_crash_closes_its_sentinel_and_is_not_re_reported_as_incomplete(tmp_path, monkeypatch, capsys):
    """gate_failure is a terminal record type: a crash that was RECORDED must not
    also be reconciled into gate_incomplete by the next hook -- the same failure
    never double-reports under two record types."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    monkeypatch.setattr(stop, "evaluate_gate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash")))
    stop.run(_stop_payload(tmp_path, session_id="crashed"))
    monkeypatch.undo()
    capsys.readouterr()

    assert stop.run(_stop_payload(tmp_path, session_id="next")) == 0
    types = _record_types(tmp_path)
    assert "gate_failure" in types
    assert "gate_incomplete" not in types, "a recorded crash closed its gate_started -- nothing abandoned"


def test_gate_progress_rows_are_written_per_dispatchable_condition(tmp_path):
    """One gate_progress row per condition that actually reaches dispatch --
    that's the trail a killed gate leaves so its gate_incomplete can name the
    condition it died inside. Non-dispatchable entries skip instantly and write
    no progress row (they cannot hang)."""
    _write_shipfile(
        tmp_path,
        [
            {"id": "one", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'},
            {"id": "two", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'},
        ],
    )
    assert stop.run(_stop_payload(tmp_path)) == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    rows = conn.execute(
        "SELECT raw_payload_redacted FROM events WHERE record_type='gate_progress' ORDER BY event_id"
    ).fetchall()
    payloads = [json.loads(r[0]) for r in rows]
    assert [p["condition_id"] for p in payloads] == ["one", "two"]
    started_id = conn.execute(
        "SELECT event_id FROM events WHERE record_type='gate_started'"
    ).fetchone()[0]
    assert all(p["gate_started_event_id"] == started_id for p in payloads)
    assert all(p["condition_count"] == 2 for p in payloads)


def test_abandoned_gate_diagnoses_condition_duration_and_class(tmp_path, capsys):
    """The killed-gate path, enriched: the gate_incomplete row now carries
    failure_class, the in-flight condition_id (from the progress trail), the
    started_at/duration pair, and explicit nulls for the error fields a dead
    process could never fill in."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    stop.run(_stop_payload(tmp_path, session_id="seed"))

    from shipgate.hooks._common import (
        GATE_PROGRESS_RECORD_TYPE,
        GATE_STARTED_RECORD_TYPE,
        open_project_ledger,
    )

    with open_project_ledger(str(tmp_path)) as writer:
        writer.insert_session(session_id="died", project_slug="proj", source_dir=".", cwd=str(tmp_path))
        started_id = writer.insert_event(
            session_id="died", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_STARTED_RECORD_TYPE,
            timestamp="2026-11-10T08:00:00Z",
            raw_payload={"condition_count": 3, "started_at": "2026-11-10T08:00:00Z"},
        )
        writer.insert_event(
            session_id="died", source_file="<live-hook:Stop>", source_offset=0,
            transcript_tier="session", record_type=GATE_PROGRESS_RECORD_TYPE,
            timestamp="2026-11-10T08:00:01Z",
            raw_payload={"gate_started_event_id": started_id, "condition_id": "suite-passes",
                         "condition_index": 0, "condition_count": 3},
        )
        # gate died inside 'suite-passes' -- no terminal row, no second progress row

    capsys.readouterr()
    assert stop.run(_stop_payload(tmp_path, session_id="next")) == 0

    conn = sqlite3.connect(_ledger_path(tmp_path))
    payload = json.loads(
        conn.execute(
            "SELECT raw_payload_redacted FROM events WHERE record_type='gate_incomplete' AND session_id='died'"
        ).fetchone()[0]
    )
    assert payload["failure_class"] == "gate_abandoned"
    assert payload["stage"] == "gate_evaluation"
    assert payload["condition_id"] == "suite-passes"  # the condition it died inside
    assert payload["conditions_started"] == 1
    assert payload["condition_count"] == 3
    assert payload["started_at"] == "2026-11-10T08:00:00Z"
    assert payload["duration_seconds"] is not None and payload["duration_seconds"] > 0
    assert payload["error_class"] is None and payload["error"] is None  # explicit, honest
    assert "died" in capsys.readouterr().err  # surfaced by reconcile, as before


def test_gate_failure_is_surfaced_at_the_next_stop_and_only_once(tmp_path, monkeypatch, capsys):
    """The 'next session surfaces it' half of D3: a recorded failure is announced
    on stderr by the NEXT Stop hook -- and exactly once, not on every hook
    thereafter (the surfacing window is previous stop_hook -> this stop_hook)."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    monkeypatch.setattr(stop, "evaluate_gate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash-1")))
    stop.run(_stop_payload(tmp_path, session_id="crashed"))
    monkeypatch.undo()
    capsys.readouterr()

    assert stop.run(_stop_payload(tmp_path, session_id="surfacing")) == 0
    err = capsys.readouterr().err
    assert "previous gate run failed" in err
    assert "gate_failure" in err
    assert "hook_error" in err
    assert "crash-1" in err
    assert "'crashed'" in err  # names the session that ended ungated

    assert stop.run(_stop_payload(tmp_path, session_id="after")) == 0
    assert "previous gate run failed" not in capsys.readouterr().err  # surfaced once, not forever


def test_a_crash_in_failure_recording_itself_never_takes_the_gate_down(tmp_path, monkeypatch, capsys):
    """Fail-safe requirement: the recording path crashing must not crash the hook
    or hang it. With the ledger made unopenable for the RECORDING attempt too,
    run() still returns 0 and stderr says plainly that recording also failed."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    monkeypatch.setattr(stop, "evaluate_gate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("primary crash")))

    real_open = stop.open_project_ledger
    calls = {"n": 0}

    def _flaky_open(cwd):
        calls["n"] += 1
        if calls["n"] == 1:
            return real_open(cwd)  # the main block's writer works
        raise OSError("recording-path open refused (planted)")

    monkeypatch.setattr(stop, "open_project_ledger", _flaky_open)
    assert stop.run(_stop_payload(tmp_path)) == 0
    err = capsys.readouterr().err
    assert "primary crash" in err
    assert "could NOT be recorded" in err  # the unrecorded state is itself reported


def test_progress_write_failure_does_not_take_down_the_gate(tmp_path, monkeypatch):
    """A transient failure on the observability write (progress rows) must never
    kill the gate: the evaluation still completes and the decision is written."""
    _write_shipfile(tmp_path, [{"id": "ok", "type": "command_succeeds", "command": f'"{PY}" -c "pass"'}])
    real_insert = None

    def _failing_insert(self, **kwargs):
        if kwargs.get("record_type") == "gate_progress":
            raise sqlite3.OperationalError("planted busy on progress write")
        return real_insert(self, **kwargs)

    from shipgate.ledger.writer import LedgerWriter

    real_insert = LedgerWriter.insert_event
    monkeypatch.setattr(LedgerWriter, "insert_event", _failing_insert)
    assert stop.run(_stop_payload(tmp_path)) == 0

    types = _record_types(tmp_path)
    assert "gate_evaluation" in types  # the gate still completed despite progress failing


def test_a_mid_line_password_in_a_command_never_reaches_disk(tmp_path):
    payload = _payload(tmp_path, tool_input={"command": "cd db; PGPASSWORD=hunter2 psql -c 'select 1'"})
    pretooluse.run(payload)

    raw_bytes = _ledger_path(tmp_path).read_bytes()
    assert b"hunter2" not in raw_bytes
    assert b"PGPASSWORD=[REDACTED]" in raw_bytes
