"""D52: on Windows an interpreter path written without `.exe` counts as present when the
shell would find it (the same rule D29 uses for the first word of a command).

Before the fix `venv\\Scripts\\python -m pytest` was reported as "interpreter does not exist"
and never run. Real-run cases are Windows-only; the lookup rule itself is checked on every
platform with a fake `.exe` file.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from shipgate.gate import checkers
from shipgate.gate.checkers import check_tests_pass, lint_command_interpreter
from shipgate.verdicts import Verdict

_WINDOWS = os.name == "nt"
_windows_only = pytest.mark.skipif(not _WINDOWS, reason="a missing .exe is only forgiven on Windows")


def _without_exe() -> str:
    exe = sys.executable
    assert exe.lower().endswith(".exe")
    return exe[: -len(".exe")]


# --- the lookup rule, any platform ------------------------------------------------------


def test_lookup_finds_a_program_written_without_its_extension(tmp_path, monkeypatch):
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    (tmp_path / "py.EXE").write_bytes(b"")
    found = checkers.find_program_file(tmp_path / "py", windows=True)
    assert found == tmp_path / "py.EXE"


def test_lookup_does_not_forgive_a_missing_extension_off_windows(tmp_path):
    (tmp_path / "py.EXE").write_bytes(b"")
    assert checkers.find_program_file(tmp_path / "py", windows=False) is None


def test_lookup_returns_none_when_nothing_is_there(tmp_path):
    assert checkers.find_program_file(tmp_path / "nothing", windows=True) is None


def test_lookup_ignores_a_folder_with_the_program_name(tmp_path):
    (tmp_path / "py").mkdir()
    assert checkers.find_program_file(tmp_path / "py", windows=True) is None


def test_lookup_prefers_the_exact_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PATHEXT", ".EXE")
    (tmp_path / "py").write_bytes(b"")
    (tmp_path / "py.EXE").write_bytes(b"")
    assert checkers.find_program_file(tmp_path / "py", windows=True) == tmp_path / "py"


# --- the gate, Windows real runs --------------------------------------------------------


@_windows_only
def test_tests_pass_runs_an_interpreter_named_without_exe(tmp_path):
    (tmp_path / "test_x.py").write_text("def test_a():\n    assert True\n")
    command = f'"{_without_exe()}" -m pytest -q'
    result = check_tests_pass({"id": "c", "type": "tests_pass", "command": command}, tmp_path)
    assert result.verdict == Verdict.VERIFIED, result.reason
    assert result.observed is True


@_windows_only
def test_tests_pass_without_exe_still_reports_a_failing_test(tmp_path):
    (tmp_path / "test_x.py").write_text("def test_a():\n    assert False\n")
    command = f'"{_without_exe()}" -m pytest -q'
    result = check_tests_pass({"id": "c", "type": "tests_pass", "command": command}, tmp_path)
    assert result.verdict == Verdict.CONTRADICTED, result.reason


@_windows_only
def test_lookup_resolves_a_relative_venv_path_without_exe(tmp_path):
    """The shape from the report: a venv folder inside the project."""
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    # a real, runnable interpreter copy is not needed: only the lookup is under test
    (scripts / "python.exe").write_bytes(b"")
    assert checkers.find_program_file(checkers._resolve_named_interpreter(r"venv\Scripts\python", tmp_path), windows=True) == scripts / "python.exe"


def test_tests_pass_interpreter_that_is_really_missing_stays_unverified(tmp_path):
    (tmp_path / "test_x.py").write_text("def test_a():\n    assert True\n")
    command = str(Path("NO") / "SUCH" / "python") + " -m pytest -q"
    result = check_tests_pass({"id": "c", "type": "tests_pass", "command": command}, tmp_path)
    assert result.verdict == Verdict.UNVERIFIED
    assert result.observed is False
    assert "does not exist" in result.reason


# --- the advisory lint ------------------------------------------------------------------


@_windows_only
def test_lint_does_not_warn_about_an_interpreter_that_resolves_without_exe(tmp_path):
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "python.exe").write_bytes(b"")
    assert lint_command_interpreter(r"venv\Scripts\python -m pytest -q", tmp_path) is None
    assert lint_command_interpreter(r"venv\Scripts\python tools\build.py", tmp_path) is None


def test_lint_still_warns_when_the_interpreter_is_really_missing(tmp_path):
    warning = lint_command_interpreter(str(Path("venv") / "Scripts" / "python") + " -m pytest -q", tmp_path)
    assert warning is not None and "does not resolve" in warning
