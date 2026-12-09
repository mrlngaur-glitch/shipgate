"""D43: `.shipgate/` showed up in `git status` as files to be added.

`init` and the hooks never told git to leave ShipGate's own folder alone, so a project
that ran `git add .` committed its ledger. Wherever ShipGate creates or opens
`.shipgate/` it now writes `.shipgate/.gitignore` containing `*` if there is none. The
project's own `.gitignore` is never touched.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from shipgate.cli import app
from shipgate.hooks import posttooluse, pretooluse, stop

_SESSION = "d43-sess"


@pytest.fixture(autouse=True)
def _no_session_override(monkeypatch):
    monkeypatch.delenv("SHIPGATE_SESSION_ID", raising=False)


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=folder, capture_output=True, text=True, check=True
    )
    return done.stdout


def _repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "--quiet")
    return folder


def _status(folder: Path) -> list[str]:
    return _git(folder, "status", "--porcelain", "--untracked-files=all").splitlines()


def _init(project: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["init", "--project-dir", str(project), "--intent-summary", "d43", "--test-command", "x"],
    )
    assert result.exit_code == 0, result.output


def _payload(cwd: Path) -> str:
    return json.dumps(
        {"session_id": _SESSION, "cwd": str(cwd), "tool_name": "Bash", "tool_input": {"command": "ls"}}
    )


def _note(project: Path) -> Path:
    return project / ".shipgate" / ".gitignore"


def test_after_init_and_a_hook_run_from_a_subfolder_git_lists_no_shipgate_folder(tmp_path):
    project = _repo(tmp_path / "proj")
    sub = project / "sub"
    sub.mkdir()

    _init(project)

    assert _note(project).read_text(encoding="utf-8").strip() == "*"
    assert not [line for line in _status(project) if ".shipgate" in line]

    assert pretooluse.run(_payload(sub)) == 0

    assert (project / ".shipgate" / "ledger.db").is_file()  # there is something to hide
    listed = _status(project)
    assert any("shipfile.yaml" in line for line in listed)  # git is really looking
    assert not [line for line in listed if ".shipgate" in line]


@pytest.mark.parametrize("hook", [pretooluse, posttooluse, stop], ids=["pre", "post", "stop"])
def test_an_existing_install_gets_the_note_from_each_hook(tmp_path, hook):
    project = _repo(tmp_path / "proj")
    (project / ".shipgate").mkdir()  # enrolled before D43: folder there, no note

    assert hook.run(_payload(project)) == 0

    assert _note(project).read_text(encoding="utf-8").strip() == "*"
    assert not [line for line in _status(project) if ".shipgate" in line]


def test_a_command_that_opens_the_ledger_writes_the_note(tmp_path):
    project = _repo(tmp_path / "proj")

    CliRunner().invoke(app, ["status", "--project-dir", str(project)])

    assert (project / ".shipgate" / "ledger.db").is_file()
    assert _note(project).read_text(encoding="utf-8").strip() == "*"


def test_a_note_that_is_already_there_is_left_as_it_is(tmp_path):
    project = _repo(tmp_path / "proj")
    (project / ".shipgate").mkdir()
    _note(project).write_text("ledger.db\n", encoding="utf-8")

    _init(project)
    assert pretooluse.run(_payload(project)) == 0

    assert _note(project).read_text(encoding="utf-8") == "ledger.db\n"


def test_the_projects_own_gitignore_is_never_edited(tmp_path):
    project = _repo(tmp_path / "proj")
    own = project / ".gitignore"
    own.write_bytes(b"*.pyc\n")

    _init(project)
    assert pretooluse.run(_payload(project)) == 0

    assert own.read_bytes() == b"*.pyc\n"


def test_a_note_that_cannot_be_written_does_not_stop_the_hook_recording(tmp_path, monkeypatch):
    project = _repo(tmp_path / "proj")
    tried: list[str] = []
    real_open = io.open

    def _open(file, mode="r", *args, **kwargs):
        if str(file).endswith(".gitignore") and set(mode) & set("wxa"):
            tried.append(str(file))
            raise PermissionError("denied by the test")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _open)
    monkeypatch.setattr(io, "open", _open)

    assert pretooluse.run(_payload(project)) == 0

    assert tried, "the note was never attempted, so this test observed nothing"
    assert not _note(project).exists()
    assert (project / ".shipgate" / "ledger.db").stat().st_size > 0


def _deny_writes(folder: Path):
    """Makes `folder` refuse new files; returns the undo."""
    if os.name == "nt":
        user = os.environ["USERNAME"]
        subprocess.run(["icacls", str(folder), "/deny", f"{user}:(W)"], capture_output=True, check=True)
        return lambda: subprocess.run(
            ["icacls", str(folder), "/remove:d", user], capture_output=True, check=False
        )
    folder.chmod(0o500)
    return lambda: folder.chmod(0o700)


@pytest.mark.slow
def test_real_hooks_survive_a_shipgate_folder_that_cannot_be_written_to(tmp_path):
    project = _repo(tmp_path / "proj")
    state = project / ".shipgate"
    state.mkdir()
    undo = _deny_writes(state)
    try:
        with pytest.raises(OSError):  # the folder really is closed
            (state / "probe").write_text("x", encoding="utf-8")
        results = [
            subprocess.run(
                [sys.executable, "-m", f"shipgate.hooks.{name}"],
                input=_payload(project),
                capture_output=True,
                text=True,
                cwd=project,
                check=False,
                timeout=60,
            )
            for name in ("pretooluse", "posttooluse", "stop")
        ]
    finally:
        undo()

    for result in results:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == ""
        assert "Traceback" not in result.stderr
    assert not _note(project).exists()
