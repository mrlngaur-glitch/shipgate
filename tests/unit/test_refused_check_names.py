"""D55 — a check whose name holds a secret is refused on its own.

The refusal is per check: never green, every other check gated as before, the shipfile
still valid, and the refused name written nowhere (ledger, messages, status, report).
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from shipgate.cli import app
from shipgate.discipline.templates import render_shipfile
from shipgate.gate.orchestrator import evaluate_gate
from shipgate.ledger.condition_key import (
    condition_digest,
    is_refused_check_id,
    refused_check_label,
    refused_check_reason,
)
from shipgate.ledger.redaction import redact_text
from shipgate.ledger.writer import LedgerWriter
from shipgate.report.data import gather_report_data
from shipgate.shipfile import Shipfile
from shipgate.verdicts import EvidenceTier, Verdict

PY = sys.executable
NOW = "2026-12-09T00:00:00Z"
SECRET_ID = "DB_PASSWORD=hunter2"
REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "check_id",
    [
        SECRET_ID,
        "api_key: abc123def",
        "run mysql --password=hunter2",
        "curl-with-token-ghp_abcdefghij0123456789",
        "uses AKIAABCDEFGHIJKLMNOP",
        "push https://deployer:hunter2@example.com/repo",
        "-----BEGIN PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----",
        "sends Bearer abc123abc123abc123abc123",
    ],
    ids=["assignment", "colon", "mid-name", "github", "aws", "url", "pem", "bearer"],
)
def test_a_strict_secret_shape_in_a_check_name_is_refused(check_id):
    assert is_refused_check_id(check_id)


@pytest.mark.parametrize(
    "check_id",
    [
        "unit_tests_for_billing_v1",
        "suite-passes",
        "tests-pass",
        "tests_pass: billing",
        "no-secrets-committed",
        "password-reset-flow-works",
        "token-refresh-tests",
        "max_tokens=4096",
        "bearer authentication-middleware-works",
        "disk-spaceisnotexhaustedonthebuildhost",
    ],
)
def test_an_honest_check_name_is_not_refused(check_id):
    assert not is_refused_check_id(check_id)


def test_no_shipped_or_project_shipfile_has_a_refused_name():
    documents = [
        (REPO / "shipfile.yaml").read_text(encoding="utf-8") if (REPO / "shipfile.yaml").exists() else "",
        (REPO / "docs" / "shipfile_worked_example.yaml").read_text(encoding="utf-8"),
        render_shipfile(intent_summary="x", test_command="python -m pytest"),
    ]
    ids = [c["id"] for d in documents if d for c in yaml.safe_load(d)["done_conditions"]]

    assert len(ids) >= 8, "vacuous: no names were read"
    assert [i for i in ids if is_refused_check_id(i)] == []


def test_the_label_and_reason_are_stored_as_written():
    assert redact_text(refused_check_label(2)) == refused_check_label(2)
    assert redact_text(refused_check_reason(2)) == refused_check_reason(2)
    assert "rename the check at done_conditions position 2" in refused_check_reason(2)


# --- the gate ------------------------------------------------------------------------------


def _exit(check_id: str, code: int = 0) -> dict:
    return {"id": check_id, "type": "command_succeeds", "command": f'"{PY}" -c "import sys; sys.exit({code})"'}


def _marker_command(check_id: str) -> dict:
    return {"id": check_id, "type": "command_succeeds", "command": f'"{PY}" -c "open(\'ran\', \'w\')"'}


def _ledger(tmp_path: Path) -> LedgerWriter:
    db_path = tmp_path / ".shipgate" / "ledger.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    writer = LedgerWriter(db_path, corpus_root=tmp_path)
    writer.insert_session(session_id="s1", project_slug="proj", source_dir=".")
    return writer


def _evaluate(tmp_path, writer, conditions):
    shipfile = Shipfile(raw={"gate_policy": {"max_retries": 3}, "done_conditions": conditions})
    return evaluate_gate(shipfile, tmp_path, "s1", writer, now=NOW)


def _ledger_bytes(tmp_path: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted((tmp_path / ".shipgate").glob("ledger.db*")))


def _assert_name_written_nowhere(text: str | bytes) -> None:
    data = text.encode("utf-8") if isinstance(text, str) else text
    for part in (b"hunter2", b"DB_PASSWORD", condition_digest(SECRET_ID).encode()):
        assert part not in data


def test_only_the_refused_check_is_refused_and_it_is_never_run_or_green(tmp_path):
    conditions = [_exit("first"), _marker_command(SECRET_ID), _exit("third")]
    with _ledger(tmp_path) as writer:
        evaluation = _evaluate(tmp_path, writer, conditions)

    results = [(o.condition_id, o.check_result.verdict) for o in evaluation.conditions]
    assert results == [
        ("first", Verdict.VERIFIED),
        (refused_check_label(2), Verdict.UNVERIFIED),
        ("third", Verdict.VERIFIED),
    ]
    assert not (tmp_path / "ran").exists()
    assert evaluation.all_dispatchable_green is False
    assert evaluation.should_block is True
    assert "rename the check at done_conditions position 2" in evaluation.block_reason
    _assert_name_written_nowhere(evaluation.block_reason)
    _assert_name_written_nowhere(_ledger_bytes(tmp_path))


def test_a_refused_check_stays_unverified_across_turns_and_clears_after_a_rename(tmp_path):
    with _ledger(tmp_path) as writer:
        _evaluate(tmp_path, writer, [_exit(SECRET_ID)])
        again = _evaluate(tmp_path, writer, [_exit(SECRET_ID)])
        rows = writer.connection.execute("SELECT COUNT(*) FROM verdicts").fetchone()[0]
        renamed = _evaluate(tmp_path, writer, [_exit("database-reachable")])
        data = gather_report_data(tmp_path, writer, "s1")

    assert again.conditions[0].check_result.verdict is Verdict.UNVERIFIED
    assert rows == 1
    assert renamed.all_dispatchable_green is True
    assert data.latest_gate_evaluation["all_dispatchable_green"] is True


@pytest.mark.parametrize(
    "refused",
    [
        {"id": SECRET_ID, "ears": "WHEN x THE SYSTEM SHALL y"},
        {"id": SECRET_ID, "type": "inventory_complete", "grep_pattern": "x", "required_dispositions": ["updated"]},
    ],
    ids=["ears", "inventory-without-claims"],
)
def test_a_refused_entry_with_nothing_to_run_stays_out_of_the_decision(tmp_path, refused):
    with _ledger(tmp_path) as writer:
        evaluation = _evaluate(tmp_path, writer, [_exit("first"), refused])

    assert evaluation.all_dispatchable_green is True
    assert evaluation.conditions[1].dispatchable is False
    assert evaluation.conditions[1].condition_id == refused_check_label(2)
    _assert_name_written_nowhere(_ledger_bytes(tmp_path))


def test_a_description_that_repeats_the_name_is_not_recorded(tmp_path):
    condition = {**_exit(SECRET_ID), "description": f"checks {SECRET_ID}"}
    with _ledger(tmp_path) as writer:
        _evaluate(tmp_path, writer, [condition])

    _assert_name_written_nowhere(_ledger_bytes(tmp_path))


def test_a_pass_recorded_under_a_refused_name_before_this_rule_is_not_shown(tmp_path):
    with _ledger(tmp_path) as writer:
        writer.insert_claim(
            claim_id=f"s1:{SECRET_ID}", session_id="s1", text=f"command_succeeds: {SECRET_ID}",
            source="shipfile_condition", shipfile_condition_ref=SECRET_ID, created_at=NOW,
        )
        writer.insert_verdict(
            claim_id=f"s1:{SECRET_ID}", verdict=Verdict.VERIFIED, evidence_tier=EvidenceTier.RUNTIME_VERIFIED,
            reason="command exited 0", created_at=NOW,
        )
        data = gather_report_data(tmp_path, writer, "s1")

    claim = data.claims[0]
    assert claim.verdict == Verdict.UNVERIFIED.value
    _assert_name_written_nowhere(" ".join(str(v) for v in vars(claim).values()))


# --- the real hook and commands ------------------------------------------------------------


def _write_project(tmp_path: Path, conditions: list[dict]) -> None:
    document = yaml.safe_load(render_shipfile(intent_summary="x", test_command="python -m pytest"))
    document["done_conditions"] = conditions
    (tmp_path / "shipfile.yaml").write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _stop(tmp_path: Path) -> subprocess.CompletedProcess:
    payload = {"session_id": "s1", "cwd": str(tmp_path), "hook_event_name": "Stop"}
    return subprocess.run(
        [PY, "-m", "shipgate.hooks.stop"], input=json.dumps(payload), cwd=tmp_path,
        capture_output=True, text=True, encoding="utf-8", check=False,
    )


@pytest.mark.parametrize("max_retries", [0, 3], ids=["release", "block"])
def test_stop_status_and_report_never_print_the_refused_name(tmp_path, max_retries):
    _write_project(tmp_path, [_exit("first"), _exit(SECRET_ID)])
    document = yaml.safe_load((tmp_path / "shipfile.yaml").read_text(encoding="utf-8"))
    document["gate_policy"] = {"max_retries": max_retries}
    (tmp_path / "shipfile.yaml").write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")

    stop = _stop(tmp_path)
    status = CliRunner().invoke(app, ["status", "--project-dir", str(tmp_path)])
    report = CliRunner().invoke(app, ["report", "--project-dir", str(tmp_path)])

    said = stop.stdout + stop.stderr
    assert "position 2" in said
    assert "invalid shipfile" not in said
    assert "[unverified] refused check at done_conditions position 2" in status.output
    assert "[verified] first" in status.output
    assert status.exit_code == report.exit_code == 1
    for output in (said, status.output, report.output):
        _assert_name_written_nowhere(output)
    _assert_name_written_nowhere(_ledger_bytes(tmp_path))


def test_doctor_names_the_position_and_never_the_name(tmp_path):
    (tmp_path / "present.txt").write_text("x", encoding="utf-8")
    _write_project(
        tmp_path,
        [
            {"id": "present", "type": "file_exists", "path": "present.txt"},
            {"id": SECRET_ID, "type": "file_exists", "path": "absent.txt"},
        ],
    )

    result = CliRunner().invoke(app, ["doctor", "--project-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "rename the check at done_conditions position 2" in result.output
    assert "Clean —" not in result.output
    _assert_name_written_nowhere(result.output)


@pytest.mark.parametrize(
    "shipfile_text",
    [
        pytest.param(None, id="duplicate-name"),
        pytest.param(f'done_conditions:\n  - id: "{SECRET_ID}\n    type: file_exists\n', id="broken-yaml"),
    ],
)
def test_an_invalid_shipfile_error_does_not_carry_the_name(tmp_path, shipfile_text):
    if shipfile_text is None:
        _write_project(tmp_path, [_exit(SECRET_ID), _exit(SECRET_ID)])
    else:
        (tmp_path / "shipfile.yaml").write_text(shipfile_text, encoding="utf-8")

    stop = _stop(tmp_path)
    doctor = CliRunner().invoke(app, ["doctor", "--project-dir", str(tmp_path)])

    assert "invalid shipfile" in stop.stderr
    for output in (stop.stderr, doctor.output):
        assert "hunter2" not in output
    assert b"hunter2" not in _ledger_bytes(tmp_path)
