"""D42: a secret in a check's output or command line never reaches disk or the screen.

Everything here goes through the real `python -m shipgate.hooks.stop` subprocess and a
real ledger file. Each fake key is first shown to be one the redactor masks, so a test
cannot pass by planting something that was never detectable.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from shipgate.ledger.integrity import verify_all_chains
from shipgate.ledger.redaction import redact_json
from tests.integration.test_hooks_e2e import _real_shipfile, _run_hook

pytestmark = pytest.mark.slow

_TABLES = ("sessions", "events", "claims", "verdicts", "supersessions")
_KEYS = {
    "aws": "AKIA" + "IOSFODNN7EXAMPLE",
    "github": "ghp_" + "FAKEfake0123456789FAKEfake0123456789",
}


def _stop(cwd: Path):
    result = _run_hook("shipgate.hooks.stop", {"session_id": "d42", "cwd": str(cwd)}, cwd)
    assert result.returncode == 0, result.stderr
    return result


def _script_check(cwd: Path, max_retries: int = 3) -> Path:
    _real_shipfile(cwd, f'"{sys.executable}" check.py', max_retries=max_retries)
    script = cwd / "check.py"
    script.write_text("raise SystemExit(0)\n", encoding="utf-8")
    return script


def _fail_with(script: Path, stderr_text: str) -> None:
    script.write_text(
        f"import sys\nsys.stderr.write({stderr_text!r})\nraise SystemExit(1)\n", encoding="utf-8"
    )


def _rows(cwd: Path, table: str) -> list[tuple]:
    conn = sqlite3.connect(cwd / ".shipgate" / "ledger.db")
    try:
        return conn.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        conn.close()


def _assert_nowhere_on_disk(cwd: Path, needle: str) -> None:
    for table in _TABLES:
        assert needle not in str(_rows(cwd, table)), f"secret in clear in table {table}"
    files = [p for p in (cwd / ".shipgate").rglob("*") if p.is_file()]
    assert files, "vacuous: nothing under .shipgate/ to inspect"
    for path in files:
        assert needle.encode() not in path.read_bytes(), f"secret in clear in {path.name}"


def _cli_output(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "shipgate.cli", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "400"},
        check=False,
    )
    assert result.stdout.strip(), f"vacuous: {args} printed nothing: {result.stderr}"
    return result.stdout


@pytest.mark.parametrize("shape", sorted(_KEYS))
def test_a_key_printed_by_a_failing_check_never_reaches_disk_or_screen(tmp_path, shape):
    key = _KEYS[shape]
    assert key not in redact_json(f"seen {key} here")[0], "vacuous: the redactor does not mask this"
    script = _script_check(tmp_path)
    assert _stop(tmp_path).stdout.strip() == ""  # a real pass first, so the failure supersedes it

    _fail_with(script, f"boom {key} end")
    blocked = _stop(tmp_path)

    assert '"block"' in blocked.stdout
    assert "[REDACTED]" in blocked.stdout  # the output did reach the reason, masked
    assert key not in blocked.stdout and key not in blocked.stderr
    assert len(_rows(tmp_path, "supersessions")) == 1, "vacuous: no supersession row was exercised"
    _assert_nowhere_on_disk(tmp_path, key)
    assert key not in _cli_output(tmp_path, "report", "--project-dir", ".")
    assert key not in _cli_output(tmp_path, "analyze", "--roots", str(tmp_path))
    conn = sqlite3.connect(tmp_path / ".shipgate" / "ledger.db")
    verify_all_chains(conn)
    conn.close()


def test_a_key_cut_in_half_by_the_300_character_limit_is_still_masked(tmp_path):
    key = _KEYS["aws"]
    stderr_text = "." * 289 + " " + key
    assert key[:8] in stderr_text[:300] and key not in stderr_text[:300], "vacuous: not cut"
    _fail_with(_script_check(tmp_path), stderr_text)

    blocked = _stop(tmp_path)

    assert '"block"' in blocked.stdout
    assert key[:8] not in blocked.stdout
    _assert_nowhere_on_disk(tmp_path, key[:8])


def test_a_key_typed_into_a_passing_command_line_is_not_stored(tmp_path):
    key = _KEYS["github"]
    _real_shipfile(tmp_path, f'"{sys.executable}" -c "raise SystemExit(0)" {key}')

    assert _stop(tmp_path).stdout.strip() == ""

    assert "[REDACTED]" in str(_rows(tmp_path, "verdicts")), "vacuous: command not in the reason"
    _assert_nowhere_on_disk(tmp_path, key)


def test_the_retry_cap_release_message_is_masked_too(tmp_path):
    key = _KEYS["aws"]
    _fail_with(_script_check(tmp_path, max_retries=0), f"boom {key} end")

    released = _stop(tmp_path)

    assert released.stdout.strip() == "" and "retry cap exhausted" in released.stderr
    assert "[REDACTED]" in released.stderr and key not in released.stderr
    _assert_nowhere_on_disk(tmp_path, key)


def test_an_ordinary_failure_reason_survives_unchanged(tmp_path):
    message = "AssertionError: expected 3 rows, got 2 (see report.txt)"
    assert redact_json(message) == (message, False)
    _fail_with(_script_check(tmp_path), message)

    blocked = _stop(tmp_path)

    assert message in blocked.stdout
    assert any(message in str(row) for row in _rows(tmp_path, "verdicts"))
