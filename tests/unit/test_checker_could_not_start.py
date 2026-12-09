"""D29: a program that cannot start must not read as "your claim is false".

Design and its addendum: docs/analyst_briefs/D29_design_2026-12-08.md. Every case runs
on Windows and Linux with that platform's own form of the command. The "could not start"
cases first assert the program really is not there; the controls assert that a program
which can run is still run, and that one which ran and failed is still contradicted.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from shipgate.gate import checkers
from shipgate.verdicts import Verdict

_WINDOWS = os.name == "nt"
_PY = f'"{sys.executable}"'
_BOTH = pytest.mark.parametrize("check", ["command_succeeds", "tests_pass"])
_SAYS = "could not start the program for this check"


def _run(check: str, command: str, root: Path):
    fn = {"command_succeeds": checkers.check_command_succeeds, "tests_pass": checkers.check_tests_pass}
    return fn[check]({"id": "c", "type": check, "command": command}, root)


@pytest.fixture
def shell_runs(monkeypatch) -> list[str]:
    ran: list[str] = []
    real = checkers._run_shell_command_bounded

    def _spy(command, **kwargs):
        ran.append(command)
        return real(command, **kwargs)

    monkeypatch.setattr(checkers, "_run_shell_command_bounded", _spy)
    return ran


def _assert_could_not_start(result) -> None:
    assert result.verdict == Verdict.UNVERIFIED, result.reason
    assert result.observed is False and result.timed_out is False
    assert result.evidence_tier is None
    assert _SAYS in result.reason and "says nothing about your code" in result.reason


# --- a path that is not there: not even run --------------------------------------------


@_BOTH
@pytest.mark.parametrize("folder", ["nofolder", "present"], ids=["folder-missing", "folder-present"])
def test_a_missing_program_path_is_not_run(tmp_path, shell_runs, check, folder):
    (tmp_path / "present").mkdir()
    command = f"{folder}\\tool.exe -q" if _WINDOWS else f"{folder}/tool -q"
    assert not list(tmp_path.rglob("tool*"))

    result = _run(check, command, tmp_path)

    _assert_could_not_start(result)
    assert "not run" in result.reason
    assert shell_runs == []


@_BOTH
def test_a_missing_absolute_quoted_path_is_not_run(tmp_path, shell_runs, check):
    missing = tmp_path / "no folder" / "tool.exe"
    assert not missing.exists()

    _assert_could_not_start(_run(check, f'"{missing}" -q', tmp_path))
    assert shell_runs == []


# --- it was handed to the shell, and nothing started ------------------------------------


@_BOTH
def test_a_program_whose_own_interpreter_is_gone(tmp_path, check):
    if _WINDOWS:
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "v")], check=True)
        (tmp_path / "v" / "pyvenv.cfg").write_text("home = C:\\NoSuchPython\n", encoding="utf-8")
        command = "v\\Scripts\\python.exe -c pass"
    else:
        script = tmp_path / "tool"
        script.write_text("#!/no/such/interpreter\n", encoding="utf-8")
        script.chmod(0o755)
        command = "./tool"

    _assert_could_not_start(_run(check, command, tmp_path))


@_BOTH
def test_a_file_that_is_not_a_program(tmp_path, check):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "tool.exe").write_text("this is not a program\n", encoding="utf-8")
    command = "sub\\tool.exe" if _WINDOWS else "sub/tool.exe"  # not executable off Windows

    _assert_could_not_start(_run(check, command, tmp_path))


@_BOTH
@pytest.mark.parametrize(
    "command",
    [
        "no_such_tool_d29 --check",
        f"{_PY} no_such_script.py",
        f"{_PY} -m no_such_module_d29",
        f"{_PY} -m no_such_module_d29.part",
    ],
    ids=["bare-name", "script-missing", "module-missing", "submodule-missing"],
)
def test_the_other_ways_of_not_starting(tmp_path, check, command):
    assert not (tmp_path / "no_such_script.py").exists()

    _assert_could_not_start(_run(check, command, tmp_path))


def test_a_secret_printed_while_failing_to_start_is_masked_in_the_reason(tmp_path):
    key = "sk-ant-api03-" + "A1b2C3d4" * 5
    result = _run("command_succeeds", f"no_such_tool_d29 --api-key={key}", tmp_path)

    _assert_could_not_start(result)
    assert key not in result.reason


# --- ran and failed: still contradicted -------------------------------------------------


@_BOTH
@pytest.mark.parametrize(
    "line",
    [
        "raise SystemExit(1)",
        "open('no_such_input.txt')",
        "import no_such_module_d29",
        "raise RuntimeError('no such file or directory')",
        "raise RuntimeError('No module named thing')",
        "raise RuntimeError('command not found')",
        "raise RuntimeError('ruff: not found')",
        "raise RuntimeError('x is not recognized as an internal or external command')",
    ],
)
def test_a_program_that_ran_and_failed_is_contradicted(tmp_path, check, line):
    (tmp_path / "check.py").write_text(f"open('ran.txt', 'w').close()\n{line}\n", encoding="utf-8")

    result = _run(check, f"{_PY} check.py", tmp_path)

    assert (tmp_path / "ran.txt").exists(), "vacuous: the program never ran"
    assert result.verdict == Verdict.CONTRADICTED, result.reason
    assert result.observed is True


# --- never skip a command the shell can run ---------------------------------------------


def _passing_program(folder: Path) -> None:
    folder.mkdir(exist_ok=True)
    if _WINDOWS:
        (folder / "ok.cmd").write_text("@exit /b 0\n", encoding="utf-8")
    else:
        ok = folder / "ok"
        ok.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        ok.chmod(0o755)


_RUNNABLE = (
    {
        "no-extension": "sub\\ok",
        "dot-folder": ".\\sub\\ok.cmd",
        "quoted-folder-only": '"sub"\\ok.cmd',
        "variable": "%CD%\\sub\\ok.cmd",
        "builtin-glued": "dir/b",
        "fallback": "sub\\missing.exe || exit 0",
        "chained": "cd sub && .\\ok.cmd",
        "bare-in-project": "ok",
        "switch-glued": "ipconfig/all",  # a program with its switch, not a path
    }
    if _WINDOWS
    else {
        "relative": "./sub/ok",
        "plain": "sub/ok",
        "variable": "$PWD/sub/ok",
        "assignment": "A=/x ./sub/ok",
        "escaped": "sub/o\\k",
        "fallback": "sub/missing || true",
        "chained": "cd sub && ./ok",
        "parent": "sub/../sub/ok",
        "quoted-folder-only": '"sub"/ok',
    }
)


@pytest.mark.parametrize("name", list(_RUNNABLE))
def test_a_command_the_shell_can_run_is_run(tmp_path, shell_runs, monkeypatch, name):
    _passing_program(tmp_path / "sub")
    if name == "bare-in-project":
        _passing_program(tmp_path)  # cmd.exe looks in the current folder first...
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # ...unless told not to
    command = _RUNNABLE[name]

    result = _run("command_succeeds", command, tmp_path)

    assert shell_runs == [command]
    assert result.verdict == Verdict.VERIFIED, result.reason


# --- the after-run signs, read from captured output on any platform ---------------------

_NOT_RECOGNISED = (
    "'x' is not recognized as an internal or external command,\noperable program or batch file.\n"
)
_NOT_COMPATIBLE = (
    "This version of C:\\p\\x.exe is not compatible with the version of Windows you're running. "
    "Check your computer's system information and then contact the software publisher.\n"
)


@pytest.mark.parametrize(
    ("windows", "code", "out", "err", "expected"),
    [
        (True, 9009, "", "", True),
        (True, 103, "", "No Python at 'C:\\gone\\python.exe'\n", True),
        (True, 1, "", "The system cannot find the path specified.\n", True),
        (True, 1, "", _NOT_RECOGNISED, True),
        (True, 1, "", _NOT_COMPATIBLE, True),
        (True, 1, "ran 3 checks\n", _NOT_RECOGNISED, False),
        (True, 1, "", "error: boom\n" + _NOT_RECOGNISED, False),
        (True, 103, "", "boom", False),
        (True, 127, "", "", False),
        (False, 127, "", "", True),
        (False, 126, "", "", True),
        (False, 1, "", _NOT_RECOGNISED, False),
        (False, 1, "", "/usr/bin/python3: No module named x\n", True),
        (False, 1, "", "Traceback (most recent call last):\n/usr/bin/python3: No module named x\n", False),
        (False, 1, "", "mytool: No module named x\n", False),
    ],
)
def test_signs_that_nothing_started(tmp_path, windows, code, out, err, expected):
    command = f"{_PY} check.py"  # a first word that exists, so only the signs decide
    assert checkers._could_not_start(command, tmp_path, code, out, err, windows=windows) is expected


# --- tests_pass with a pytest command ----------------------------------------------------


def test_pytest_that_is_not_installed_says_it_could_not_start(tmp_path):
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "v")], check=True)
    python = "v\\Scripts\\python.exe" if _WINDOWS else "v/bin/python"

    result = _run("tests_pass", f"{python} -m pytest -q", tmp_path)

    assert result.verdict == Verdict.UNVERIFIED_VACUOUS  # unchanged class; the words change
    assert result.observed is False
    assert _SAYS in result.reason and "No module named pytest" in result.reason


def test_pytest_interpreter_that_is_not_a_program_is_not_contradicted(tmp_path):
    (tmp_path / "v").mkdir()
    fake = tmp_path / "v" / "python.exe"
    fake.write_text("this is not a program\n", encoding="utf-8")

    result = _run("tests_pass", "v/python.exe -m pytest -q", tmp_path)

    assert result.verdict == Verdict.UNVERIFIED, result.reason
    assert result.observed is False
