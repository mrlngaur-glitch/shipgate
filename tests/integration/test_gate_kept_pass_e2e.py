"""D41: a pass outlives its evidence only when the re-check ran out of time.

Through the real Stop hook subprocess. Every case first proves the first stop really was
green and that the damage really was done, so it cannot pass against an unchanged tree.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from shipgate.gate.checkers import check_command_succeeds, check_tests_pass
from shipgate.ledger import LedgerWriter
from shipgate.ledger.redaction import redact_text
from shipgate.report.data import gather_report_data, retained_evidence
from tests.integration.test_hooks_e2e import _real_shipfile_conditions

pytestmark = pytest.mark.slow

_SESSION = "d41"
#: The real Stop hook with only the per-check time limit shortened.
_SHORT_LIMIT_STOP = (
    "import functools, sys, shipgate.hooks.stop as s; "
    "s.evaluate_gate = functools.partial(s.evaluate_gate, timeout=4); "
    "sys.exit(s.run(sys.stdin.read()))"
)


@pytest.fixture(autouse=True)
def _no_stale_bytecode(monkeypatch):
    # A same-size edit within a second can otherwise run the old .pyc and hide the change.
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")


def _stop(cwd: Path, *, short_limit: bool = False) -> bool:
    """Returns True if the real Stop hook blocked."""
    args = ["-c", _SHORT_LIMIT_STOP] if short_limit else ["-m", "shipgate.hooks.stop"]
    result = subprocess.run(
        [sys.executable, *args],
        input=json.dumps({"session_id": _SESSION, "cwd": str(cwd)}),
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "internal error" not in result.stderr, result.stderr
    if not result.stdout.strip():
        return False
    assert json.loads(result.stdout)["decision"] == "block"
    return True


def _cli(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "shipgate.cli", *args],
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "400"},
    )
    return result.stdout


def _last_condition(cwd: Path) -> dict:
    conn = sqlite3.connect(cwd / ".shipgate" / "ledger.db")
    row = conn.execute(
        "SELECT raw_payload_redacted FROM events WHERE record_type = 'gate_evaluation' "
        "ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    return json.loads(row[0])["conditions"][0]


def _verdict_rows(cwd: Path) -> list[str]:
    conn = sqlite3.connect(cwd / ".shipgate" / "ledger.db")
    rows = [r[0] for r in conn.execute("SELECT verdict FROM verdicts ORDER BY verdict_id")]
    conn.close()
    return rows


def _pytest_project(cwd: Path) -> Path:
    (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (cwd / "conftest.py").write_text("", encoding="utf-8")
    test_file = cwd / "test_calc.py"
    test_file.write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8"
    )
    _real_shipfile_conditions(
        cwd,
        [{"id": "checks", "type": "tests_pass",
          "command": f'"{sys.executable}" -m pytest -q -p no:cacheprovider'}],
    )
    return test_file


def _command_project(cwd: Path) -> Path:
    script = cwd / "check.py"
    script.write_text("raise SystemExit(0)\n", encoding="utf-8")
    _real_shipfile_conditions(
        cwd, [{"id": "checks", "type": "command_succeeds", "command": f'"{sys.executable}" check.py'}]
    )
    return script


def _delete_all_tests(cwd: Path) -> None:
    (cwd / "test_calc.py").unlink()
    assert not list(cwd.rglob("test_*.py"))


def _break_conftest(cwd: Path) -> None:
    (cwd / "conftest.py").write_text("def broken(:\n", encoding="utf-8")


def _syntax_error_in_code(cwd: Path) -> None:
    (cwd / "calc.py").write_text("def add(a, b:\n", encoding="utf-8")


def _test_file_cannot_import(cwd: Path) -> None:
    (cwd / "test_calc.py").write_text(
        "import module_that_does_not_exist\n\n\ndef test_add():\n    assert True\n", encoding="utf-8"
    )


def _command_fails_on_a_missing_file(cwd: Path) -> None:
    (cwd / "check.py").write_text("open('no_such_input.txt')\n", encoding="utf-8")
    assert not (cwd / "no_such_input.txt").exists()


def _script_is_gone(cwd: Path) -> None:
    (cwd / "check.py").unlink()
    assert not (cwd / "check.py").exists()


_TOOL = "tool.cmd" if os.name == "nt" else "tool"


def _program_project(cwd: Path) -> Path:
    tool = cwd / "bin" / _TOOL
    tool.parent.mkdir()
    tool.write_text("@exit /b 0\n" if os.name == "nt" else "#!/bin/sh\nexit 0\n", encoding="utf-8")
    tool.chmod(0o755)
    command = f"bin\\{_TOOL}" if os.name == "nt" else f"bin/{_TOOL}"
    _real_shipfile_conditions(cwd, [{"id": "checks", "type": "command_succeeds", "command": command}])
    return tool


def _program_is_gone(cwd: Path) -> None:
    (cwd / "bin" / _TOOL).unlink()
    assert not list(cwd.rglob(_TOOL))


@pytest.mark.parametrize(
    ("build", "damage"),
    [
        (_pytest_project, _delete_all_tests),
        (_pytest_project, _break_conftest),
        (_pytest_project, _syntax_error_in_code),
        (_pytest_project, _test_file_cannot_import),
        (_command_project, _script_is_gone),
        (_program_project, _program_is_gone),
    ],
    ids=["tests-deleted", "broken-conftest", "code-syntax-error", "test-import-error",
         "script-gone", "program-gone"],
)
def test_a_recheck_that_sees_nothing_does_not_keep_the_pass(tmp_path, build, damage):
    build(tmp_path)
    assert _stop(tmp_path) is False
    assert _verdict_rows(tmp_path) == ["verified"], "vacuous: the first stop was not a real pass"

    damage(tmp_path)

    assert _stop(tmp_path) is True
    condition = _last_condition(tmp_path)
    assert condition["observed"] is False, "vacuous: this was an observed failure, not an unseen one"
    assert condition["kept_verdict_refused"] is True
    assert condition["verdict"] != "verified" and condition["verdict_retained"] is False
    assert _verdict_rows(tmp_path) == ["verified"]  # the ledger's history is untouched

    status = _cli(tmp_path, "status", "--project-dir", ".")
    assert "GATE: RED" in status and "[verified]" not in status and "no longer counts" in status
    with LedgerWriter(tmp_path / ".shipgate" / "ledger.db") as writer:
        claim = gather_report_data(tmp_path, writer, _SESSION).claims[0]
    assert claim.verdict != "verified" and claim.evidence_tier is None
    assert "no longer counts" in claim.reason
    assert "GATE: RED" in _cli(tmp_path, "report", "--project-dir", ".")
    assert "earlier pass was refused" in _cli(tmp_path, "analyze", "--roots", str(tmp_path))


def test_a_real_failure_that_names_a_missing_file_is_contradicted(tmp_path):
    """D29: before it, a traceback saying "No such file" read as "could not run"."""
    _command_project(tmp_path)
    assert _stop(tmp_path) is False

    _command_fails_on_a_missing_file(tmp_path)

    assert _stop(tmp_path) is True
    condition = _last_condition(tmp_path)
    assert condition["observed"] is True and condition["verdict"] == "contradicted"
    assert _verdict_rows(tmp_path) == ["verified", "contradicted"]


def _hang(cwd: Path, script_name: str, body_prefix: str) -> None:
    (cwd / script_name).write_text(
        "import time\nfrom pathlib import Path\n" + body_prefix
        + "    Path('started.txt').write_text('x')\n    time.sleep(40)\n"
        + "    Path('finished.txt').write_text('x')\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("kind", ["command", "pytest"])
def test_a_time_out_after_a_pass_still_releases(tmp_path, kind):
    if kind == "command":
        _command_project(tmp_path)
        assert _stop(tmp_path, short_limit=True) is False
        _hang(tmp_path, "check.py", "if True:\n")
    else:
        _pytest_project(tmp_path)
        assert _stop(tmp_path, short_limit=True) is False
        _hang(tmp_path, "test_calc.py", "def test_add():\n")
    assert _verdict_rows(tmp_path) == ["verified"]

    assert _stop(tmp_path, short_limit=True) is False

    condition = _last_condition(tmp_path)
    assert (tmp_path / "started.txt").exists() and not (tmp_path / "finished.txt").exists()
    assert condition["timed_out"] is True and "did not finish within 4" in condition["raw_reason"]
    assert condition["verdict"] == "verified" and condition["verdict_retained"] is True
    assert condition["kept_verdict_refused"] is False


def test_a_refused_pass_stays_refused_through_a_later_time_out(tmp_path):
    script = _command_project(tmp_path)
    assert _stop(tmp_path, short_limit=True) is False
    _script_is_gone(tmp_path)
    assert _stop(tmp_path, short_limit=True) is True

    _hang(tmp_path, "check.py", "if True:\n")
    assert _stop(tmp_path, short_limit=True) is True
    condition = _last_condition(tmp_path)
    assert condition["timed_out"] is True and condition["kept_verdict_refused"] is True

    script.write_text("raise SystemExit(0)  # really passes again\n", encoding="utf-8")
    assert _stop(tmp_path, short_limit=True) is False
    assert _last_condition(tmp_path)["kept_verdict_refused"] is False


def test_control_an_ordinary_failing_test_blocks(tmp_path):
    _pytest_project(tmp_path)
    assert _stop(tmp_path) is False
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    assert _stop(tmp_path) is True

    condition = _last_condition(tmp_path)
    assert condition["verdict"] == "contradicted" and condition["observed"] is True
    assert condition["kept_verdict_refused"] is False


@pytest.mark.parametrize(
    ("checker", "command"),
    [
        (check_tests_pass, "{py} -m pytest -q test_slow.py"),
        (check_tests_pass, "{py} test_slow.py"),
        (check_command_succeeds, "{py} test_slow.py"),
    ],
    ids=["tests-pass-pytest", "tests-pass-other-runner", "command-succeeds"],
)
def test_every_time_out_site_marks_the_result(tmp_path, checker, command):
    (tmp_path / "test_slow.py").write_text(
        "import time\ntime.sleep(30)\n\n\ndef test_x():\n    pass\n", encoding="utf-8"
    )
    condition = {"id": "c", "command": command.format(py=f'"{sys.executable}"')}

    result = checker(condition, tmp_path, timeout=1)

    assert result.timed_out is True and result.observed is False


# D45: check names that mask to the same "[REDACTED]" must still be told apart.
_LOOK_ALIKES = ("unit_tests_for_billing_v1", "unit_tests_for_billing_v2")
_PLAIN = ("billing_v1", "billing_v2")


def _two_checks(cwd: Path, names: tuple[str, str]) -> None:
    for name in names:
        (cwd / f"{name}.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    _real_shipfile_conditions(
        cwd,
        [{"id": name, "type": "command_succeeds", "command": f'"{sys.executable}" {name}.py'} for name in names],
    )


def _entry(cwd: Path, index: int) -> dict:
    conn = sqlite3.connect(cwd / ".shipgate" / "ledger.db")
    row = conn.execute(
        "SELECT raw_payload_redacted FROM events WHERE record_type = 'gate_evaluation' "
        "ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    return json.loads(row[0])["conditions"][index]


def _report(cwd: Path):
    with LedgerWriter(cwd / ".shipgate" / "ledger.db") as writer:
        return gather_report_data(cwd, writer, _SESSION)


def _shown(cwd: Path) -> dict[str, str]:
    return {claim.condition_ref: claim.verdict for claim in _report(cwd).claims}


@pytest.mark.parametrize("names", [_LOOK_ALIKES, _PLAIN], ids=["names-mask-alike", "control"])
def test_a_refused_pass_stays_refused_when_another_check_masks_alike(tmp_path, names):
    healthy, broken = names
    assert (redact_text(healthy) == redact_text(broken)) is (names == _LOOK_ALIKES), "vacuous setup"
    _two_checks(tmp_path, names)
    assert _stop(tmp_path, short_limit=True) is False
    assert _shown(tmp_path) == {healthy: "verified", broken: "verified"}

    (tmp_path / f"{broken}.py").unlink()
    assert _stop(tmp_path, short_limit=True) is True
    assert _entry(tmp_path, 1)["kept_verdict_refused"] is True
    assert _shown(tmp_path)[healthy] == "verified"
    assert _shown(tmp_path)[broken] != "verified"

    _hang(tmp_path, f"{broken}.py", "if True:\n")
    assert _stop(tmp_path, short_limit=True) is True
    assert _entry(tmp_path, 1)["timed_out"] is True
    assert _entry(tmp_path, 1)["kept_verdict_refused"] is True
    assert _shown(tmp_path)[healthy] == "verified"
    assert _shown(tmp_path)[broken] != "verified"


def test_a_look_alikes_refusal_does_not_block_a_healthy_checks_time_out(tmp_path):
    broken, healthy = _LOOK_ALIKES
    _two_checks(tmp_path, _LOOK_ALIKES)
    assert _stop(tmp_path, short_limit=True) is False
    (tmp_path / f"{broken}.py").unlink()
    assert _stop(tmp_path, short_limit=True) is True
    assert _entry(tmp_path, 0)["kept_verdict_refused"] is True

    _hang(tmp_path, f"{healthy}.py", "if True:\n")
    assert _stop(tmp_path, short_limit=True) is True  # the broken one still blocks

    entry = _entry(tmp_path, 1)
    assert entry["timed_out"] is True and entry["kept_verdict_refused"] is False
    assert entry["verdict"] == "verified" and entry["verdict_retained"] is True
    assert _shown(tmp_path)[healthy] == "verified"
    assert _shown(tmp_path)[broken] != "verified"
    (age,) = retained_evidence(_report(tmp_path))
    assert age.earned_at is not None and age.age_days == 0

    (tmp_path / f"{broken}.py").write_text("raise SystemExit(0)  # passes again\n", encoding="utf-8")
    assert _stop(tmp_path, short_limit=True) is False  # nothing left to block on
    assert _entry(tmp_path, 1)["timed_out"] is True
