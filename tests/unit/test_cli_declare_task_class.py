"""Gate B condition 5's wiring (Decisions log P10) — the agent declares
its own task class via `shipgate declare-task-class`, a thin CLI wrapper around the
already-tested `record_high_risk_change`. Every test here uses a real shipfile on disk
and a real ledger; the "current session" lookup is exercised against a real Claude Code
hook subprocess firing first (combined-realistic: the actual sequence a live session
produces), not a hand-inserted session row, at least once, per this project's own stated
preference for the messy realistic case over the isolated one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from shipgate.cli import app
from shipgate.discipline.session import (
    NoSessionRecordedError,
    current_session_id,
    open_project_ledger,
    resolve_declaring_session,
)

runner = CliRunner()

_NOW = "2026-08-15T00:00:00Z"


def _write_shipfile(project: Path, *, max_high_risk: int = 3) -> None:
    doc = {
        "task_classes": {
            "high_risk_change": {
                "risk_tier": "high",
                "starting_model_tier": "frontier",
                "max_tokens": 200000,
                "gate_strictness": "strict",
            },
            "docs": {
                "risk_tier": "low",
                "starting_model_tier": "cheap",
                "max_tokens": 50000,
                "gate_strictness": "advisory",
            },
        },
        "done_conditions": [],
        "routing": {},
        "budgets": {},
        "context_policy": {},
        "intent": {"summary": "test"},
        "gate_policy": {},
        "session_policy": {"max_high_risk_changes_per_session": max_high_risk},
    }
    (project / "shipfile.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def _fire_real_pretooluse_hook(
    project: Path,
    session_id: str,
    command: str = "python -m shipgate.cli declare-task-class high_risk_change x",
) -> None:
    """A real `python -m shipgate.hooks.pretooluse` subprocess — the exact mechanism
    that creates the `sessions` row `declare-task-class` depends on in live use.
    `command` defaults to a declare-task-class invocation because that is what the
    real PreToolUse payload for such a call carries; tests that want a non-declare
    tool call pass their own."""
    payload = {
        "session_id": session_id,
        "cwd": str(project),
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    result = subprocess.run(
        [sys.executable, "-m", "shipgate.hooks.pretooluse"],
        input=json.dumps(payload),
        cwd=project,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr


# --- shipgate.discipline.session, directly --------------------------------------------


def test_no_session_recorded_raises_a_specific_named_error(tmp_path: Path):
    with open_project_ledger(tmp_path) as writer, pytest.raises(NoSessionRecordedError):
        current_session_id(writer, tmp_path)


def test_no_session_recorded_message_names_the_unresolvable_cwd_possibility(tmp_path: Path):
    """Requirement (c): 'no session yet' and 'the gate could not run here' must not
    collapse into one falsely-confident message. This code cannot positively detect an
    unresolvable-cwd refusal (nothing durable gets written near project_root when cwd
    never resolved -- see ProjectRootUnresolvableError's docstring), so the honest fix is
    naming the ambiguity rather than asserting "hooks just haven't fired yet" as fact."""
    with open_project_ledger(tmp_path) as writer:
        try:
            current_session_id(writer, tmp_path)
            pytest.fail("expected NoSessionRecordedError")
        except NoSessionRecordedError as exc:
            message = str(exc)
            assert "cannot tell you which" in message
            assert "didn't resolve to this directory" in message
            assert "the gate did not run for this event" in message


def test_current_session_id_is_the_most_recently_recorded_session(tmp_path: Path):
    """`current_session_id` survives as the DISPLAY default for status/report — it is
    no longer used for declaration attribution (D2)."""
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(tmp_path, "session-A")
    _fire_real_pretooluse_hook(tmp_path, "session-B")

    with open_project_ledger(tmp_path) as writer:
        assert current_session_id(writer, tmp_path) == "session-B"


# --- CLI: no session yet --------------------------------------------------------------


def test_declare_before_any_hook_fired_fails_with_a_clear_message_not_a_crash(tmp_path: Path):
    _write_shipfile(tmp_path)

    result = runner.invoke(
        app, ["declare-task-class", "high_risk_change", "a change", "--project-dir", str(tmp_path)]
    )

    assert result.exit_code == 3
    assert "no ShipGate session has been recorded" in result.output


def test_declare_with_no_shipfile_fails_clearly(tmp_path: Path):
    result = runner.invoke(
        app, ["declare-task-class", "high_risk_change", "a change", "--project-dir", str(tmp_path)]
    )
    assert result.exit_code == 2
    assert "shipgate init" in result.output


# --- CLI: real session exists, real declaration recorded -------------------------------


def test_declare_after_a_real_hook_fired_is_recorded_in_the_real_ledger(tmp_path: Path):
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(tmp_path, "sess-1")

    result = runner.invoke(
        app,
        [
            "declare-task-class",
            "high_risk_change",
            "a real high-risk change",
            "--project-dir",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0
    assert "recorded" in result.output

    with open_project_ledger(tmp_path) as writer:
        count = writer.connection.execute(
            "SELECT COUNT(*) FROM events WHERE record_type = 'high_risk_change'"
        ).fetchone()[0]
    assert count == 1


def test_declare_unknown_task_class_fails_clearly_not_silently(tmp_path: Path):
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(tmp_path, "sess-1")

    result = runner.invoke(
        app, ["declare-task-class", "no_such_class", "x", "--project-dir", str(tmp_path)]
    )

    assert result.exit_code == 2
    assert "no_such_class" in result.output


def test_declare_a_low_risk_task_class_is_not_counted(tmp_path: Path):
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(tmp_path, "sess-1")

    result = runner.invoke(app, ["declare-task-class", "docs", "typo fix", "--project-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert "not counted" in result.output


# --- CLI: the founder's exact scenario -- 4th refused, override recorded ---------------


def test_the_founders_exact_scenario_4th_high_risk_change_refused_then_overridden(tmp_path: Path):
    _write_shipfile(tmp_path, max_high_risk=3)
    _fire_real_pretooluse_hook(tmp_path, "sess-1")

    for i in range(3):
        result = runner.invoke(
            app,
            ["declare-task-class", "high_risk_change", f"change {i}", "--project-dir", str(tmp_path)],
        )
        assert result.exit_code == 0

    fourth = runner.invoke(
        app, ["declare-task-class", "high_risk_change", "change 4", "--project-dir", str(tmp_path)]
    )
    assert fourth.exit_code == 1
    assert "refused" in fourth.output

    overridden = runner.invoke(
        app,
        [
            "declare-task-class",
            "high_risk_change",
            "change 4",
            "--project-dir",
            str(tmp_path),
            "--override-reason",
            "founder approved in chat",
        ],
    )
    assert overridden.exit_code == 0
    assert "OVERRIDE" in overridden.output

    with open_project_ledger(tmp_path) as writer:
        recorded = writer.connection.execute(
            "SELECT COUNT(*) FROM events WHERE record_type = 'high_risk_change'"
        ).fetchone()[0]
        refused = writer.connection.execute(
            "SELECT COUNT(*) FROM events WHERE record_type = 'high_risk_change_refused'"
        ).fetchone()[0]
    assert recorded == 4  # 3 normal + 1 override
    assert refused == 1


# --- D2: session identity bound to the calling session, never "newest row" -------------


def test_declare_attaches_to_the_calling_session_not_the_newest_row(tmp_path: Path):
    """The misattribution bug, reproduced and fixed: session-B holds the newest sessions
    row, but session-A is the one whose PreToolUse just fired for THIS declare call.
    Pre-fix this attached to B; now it must attach to A."""
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(tmp_path, "session-B", command="echo hi")
    _fire_real_pretooluse_hook(
        tmp_path, "session-A", command="python -m shipgate.cli declare-task-class high_risk_change x"
    )

    result = runner.invoke(
        app,
        ["declare-task-class", "high_risk_change", "a real change", "--project-dir", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "session-A" in result.output
    assert "hook_pretooluse" in result.output
    with open_project_ledger(tmp_path) as writer:
        row = writer.connection.execute(
            "SELECT session_id, raw_payload_redacted FROM events "
            "WHERE record_type = 'high_risk_change'"
        ).fetchone()
    assert row[0] == "session-A"
    payload = json.loads(row[1])
    assert payload["session_id_source"] == "hook_pretooluse"
    assert payload["evidence_event_id"] is not None


def test_declare_refuses_when_only_unrelated_fresh_hook_rows_exist(tmp_path: Path):
    """Hooks fire fine for OTHER sessions/commands, but nothing identifies THIS call —
    the quiet-caller case. Refusal beats misattribution (fleet field report)."""
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(tmp_path, "session-B", command="pytest -q")

    result = runner.invoke(
        app,
        ["declare-task-class", "high_risk_change", "a change", "--project-dir", str(tmp_path)],
    )

    assert result.exit_code == 3
    assert "cannot determine which session" in result.output
    assert "--session" in result.output
    with open_project_ledger(tmp_path) as writer:
        count = writer.connection.execute(
            "SELECT COUNT(*) FROM events WHERE record_type = 'high_risk_change'"
        ).fetchone()[0]
    assert count == 0  # refused declarations write nothing


def test_declare_refuses_when_hook_rows_are_stale(tmp_path: Path):
    """A declare-task-class pointer row older than the freshness window does not
    count — dead-hook callers must not inherit another session's old pointer."""
    _write_shipfile(tmp_path)
    with open_project_ledger(tmp_path) as writer:
        writer.insert_session(
            session_id="session-old", project_slug="p", source_dir=".", started_at="2026-01-01T00:00:00Z"
        )
        writer.insert_event(
            session_id="session-old",
            source_file="<live-hook:PreToolUse>",
            source_offset=0,
            transcript_tier="session",
            record_type="pretooluse_hook",
            timestamp="2026-01-01T00:00:00Z",
            raw_payload={
                "session_id": "session-old",
                "hook_event_name": "PreToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "python -m shipgate.cli declare-task-class high_risk_change x"},
            },
        )

    result = runner.invoke(
        app,
        ["declare-task-class", "high_risk_change", "a change", "--project-dir", str(tmp_path)],
    )

    assert result.exit_code == 3
    assert "cannot determine which session" in result.output


def test_declare_session_flag_binds_explicitly_and_creates_the_row(tmp_path: Path):
    """`--session` is the honest path when hooks never fire for the caller (dead hooks):
    the row is created CLI-side and the payload records how the id was obtained."""
    _write_shipfile(tmp_path)

    result = runner.invoke(
        app,
        [
            "declare-task-class", "high_risk_change", "a change",
            "--project-dir", str(tmp_path), "--session", "sess-explicit",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "sess-explicit" in result.output
    assert "explicit_flag" in result.output
    with open_project_ledger(tmp_path) as writer:
        row = writer.connection.execute(
            "SELECT session_id, raw_payload_redacted FROM events "
            "WHERE record_type = 'high_risk_change'"
        ).fetchone()
    assert row[0] == "sess-explicit"
    payload = json.loads(row[1])
    assert payload["session_id_source"] == "explicit_flag"
    assert payload["session_row_existed"] is False


def test_declare_env_var_binds_session(monkeypatch, tmp_path: Path):
    """SHIPGATE_SESSION_ID is the manual carrier for wrappers that know their id."""
    _write_shipfile(tmp_path)
    monkeypatch.setenv("SHIPGATE_SESSION_ID", "sess-env")

    result = runner.invoke(
        app,
        ["declare-task-class", "high_risk_change", "a change", "--project-dir", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "env_var" in result.output
    with open_project_ledger(tmp_path) as writer:
        row = writer.connection.execute(
            "SELECT session_id FROM events WHERE record_type = 'high_risk_change'"
        ).fetchone()
    assert row[0] == "sess-env"


def test_a_declare_command_carrying_a_secret_still_binds_to_its_session(tmp_path: Path):
    """D56 masks more of a recorded command; the session pointer must survive it."""
    _write_shipfile(tmp_path)
    _fire_real_pretooluse_hook(
        tmp_path,
        "sess-with-secret",
        command='API_TOKEN=abc123 python -m shipgate.cli declare-task-class high_risk_change "x"',
    )

    with open_project_ledger(tmp_path) as writer:
        resolved = resolve_declaring_session(writer, tmp_path)
        stored = writer.connection.execute("SELECT raw_payload_redacted FROM events").fetchone()[0]

    assert resolved.session_id == "sess-with-secret"
    assert "abc123" not in stored
