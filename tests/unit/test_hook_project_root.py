"""D49: a turn that ends in a subfolder of a project used to be ungated.

The hooks looked for `shipfile.yaml` only in the folder the agent happened to be in, so
the same project, one folder down, had no gate and got a stray `.shipgate/` of its own.
All three hooks now walk up to the nearest `shipfile.yaml` and use that folder for the
rules, the ledger and the checks (plan: docs/analyst_briefs/D49_plan_2026-12-08.md).
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from shipgate.cli import app
from shipgate.hooks import posttooluse, pretooluse, stop
from shipgate.ledger.writer import LedgerWriter

_SESSION = "d49-sess"

_windows_only = pytest.mark.skipif(os.name != "nt", reason="drive letters exist on Windows only")


@pytest.fixture(autouse=True)
def _no_session_override(monkeypatch):
    monkeypatch.delenv("SHIPGATE_SESSION_ID", raising=False)


def _project(folder: Path, *, condition_id: str = "always-red", exit_code: int = 1) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
        "task_classes": {
            "high_risk_change": {
                "risk_tier": "high",
                "starting_model_tier": "frontier",
                "max_tokens": 100000,
                "gate_strictness": "strict",
            }
        },
        "done_conditions": [
            {
                "id": condition_id,
                "type": "command_succeeds",
                "command": f'"{sys.executable}" -c "import sys; sys.exit({exit_code})"',
            }
        ],
        "routing": {},
        "budgets": {},
        "context_policy": {},
        "intent": {"summary": "d49 test shipfile"},
        "gate_policy": {"max_retries": 3},
        "session_policy": {"max_high_risk_changes_per_session": 3},
    }
    (folder / "shipfile.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return folder


def _payload(cwd: Path | str, **extra) -> str:
    return json.dumps({"session_id": _SESSION, "cwd": str(cwd), **extra})


def _tool_payload(cwd: Path, command: str = "ls") -> str:
    return _payload(cwd, tool_name="Bash", tool_input={"command": command})


def _stop(cwd: Path | str, capsys) -> dict | None:
    capsys.readouterr()
    assert stop.run(_payload(cwd)) == 0
    out = capsys.readouterr().out.strip()
    return json.loads(out) if out else None


def _rows(project: Path, sql: str) -> list[tuple]:
    db = project / ".shipgate" / "ledger.db"
    assert db.is_file(), f"no ledger at {db}"
    conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _record_types(project: Path) -> list[str]:
    return [row[0] for row in _rows(project, "SELECT record_type FROM events ORDER BY event_id")]


def _ledger_folders(root: Path) -> list[str]:
    return sorted(p.parent.relative_to(root).as_posix() for p in root.rglob(".shipgate"))


def _other_drive_case(path: Path) -> str:
    text = str(path)
    assert text[1] == ":", text
    return text[0].swapcase() + text[1:]


# --- the defect -----------------------------------------------------------------------


def test_stop_in_a_subfolder_is_gated_and_recorded_in_the_project_ledger(tmp_path, capsys):
    project = _project(tmp_path / "proj")
    deeper = project / "sub" / "deeper"
    deeper.mkdir(parents=True)

    decision = _stop(deeper, capsys)

    assert decision is not None and decision["decision"] == "block"
    assert "always-red" in decision["reason"]
    types = _record_types(project)
    assert "stop_hook" in types and "gate_evaluation" in types
    assert _ledger_folders(tmp_path) == ["proj"]


def test_tool_hooks_in_a_subfolder_write_to_the_project_ledger_only(tmp_path, monkeypatch):
    project = _project(tmp_path / "proj")
    sub = project / "sub"
    sub.mkdir()
    handed_to_ledger: list[str] = []
    real_insert = LedgerWriter.insert_event

    def _insert(self, **kwargs):
        handed_to_ledger.append(kwargs["raw_payload"]["cwd"])
        return real_insert(self, **kwargs)

    monkeypatch.setattr(LedgerWriter, "insert_event", _insert)

    assert pretooluse.run(_tool_payload(sub)) == 0
    assert posttooluse.run(_tool_payload(sub)) == 0

    assert _ledger_folders(tmp_path) == ["proj"]
    assert _record_types(project) == ["pretooluse_hook", "posttooluse_hook"]
    # the folder the agent was really in still goes into the row's own payload. Checked
    # before masking: the ledger's secret masking can blank a long temporary path.
    assert handed_to_ledger == [str(sub)] * 2


def test_nested_project_the_nearest_shipfile_wins(tmp_path, capsys):
    outer = _project(tmp_path / "outer", condition_id="outer-check", exit_code=0)
    inner = _project(outer / "inner", condition_id="inner-check", exit_code=1)
    sub = inner / "sub"
    sub.mkdir()

    decision = _stop(sub, capsys)

    assert decision is not None and decision["decision"] == "block"
    assert "inner-check" in decision["reason"]
    assert _ledger_folders(tmp_path) == ["outer/inner"]


def test_session_row_names_the_project_folder(tmp_path):
    project = _project(tmp_path / "proj")
    sub = project / "sub"
    sub.mkdir()

    assert pretooluse.run(_tool_payload(sub)) == 0

    assert _rows(project, "SELECT cwd, project_slug FROM sessions") == [(str(project), "proj")]


def test_broken_project_ledger_marker_is_written_at_the_project(tmp_path, capsys):
    project = _project(tmp_path / "proj")
    (project / ".shipgate").mkdir()
    (project / ".shipgate" / "ledger.db").write_bytes(b"not a sqlite database")
    sub = project / "sub"
    sub.mkdir()

    _stop(sub, capsys)

    assert (project / ".shipgate" / "gate_unavailable.json").is_file()
    assert _ledger_folders(tmp_path) == ["proj"]


def test_declare_task_class_finds_a_tool_call_made_in_a_subfolder(tmp_path):
    project = _project(tmp_path / "proj")
    sub = project / "sub"
    sub.mkdir()
    command = "shipgate declare-task-class high_risk_change x"
    assert pretooluse.run(_tool_payload(sub, command)) == 0

    result = CliRunner().invoke(
        app, ["declare-task-class", "high_risk_change", "x", "--project-dir", str(project)]
    )

    assert result.exit_code == 0, result.output
    assert _SESSION in result.output


@pytest.mark.slow
def test_real_stop_subprocess_blocks_a_turn_that_ends_in_a_subfolder(tmp_path):
    project = _project(tmp_path / "proj")
    sub = project / "sub"
    sub.mkdir()

    result = subprocess.run(
        [sys.executable, "-m", "shipgate.hooks.stop"],
        input=_payload(sub),
        cwd=sub,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip(), "the stop was allowed: nothing gated it"
    assert json.loads(result.stdout)["decision"] == "block"
    assert _ledger_folders(tmp_path) == ["proj"]


@_windows_only
def test_walk_up_works_with_the_other_drive_letter_case(tmp_path, capsys):
    """Real hook payloads carry both `c:\\...` and `C:\\...` for one folder."""
    project = _project(tmp_path / "proj")
    sub = project / "sub"
    sub.mkdir()

    decision = _stop(_other_drive_case(sub), capsys)

    assert decision is not None and decision["decision"] == "block"
    assert _ledger_folders(tmp_path) == ["proj"]


# --- controls: where the walk must NOT reach ------------------------------------------


def test_folder_outside_any_project_is_ungated_and_keeps_its_own_ledger(tmp_path, capsys):
    """Founder decision 1 = (a): unchanged, so its ledger is still written there."""
    folder = tmp_path / "loose" / "deeper"
    folder.mkdir(parents=True)

    assert _stop(folder, capsys) is None

    assert _ledger_folders(tmp_path) == ["loose/deeper"]
    assert _record_types(folder) == ["stop_hook"]


@pytest.mark.parametrize("shipfile_at", ["home", "above-home"])
def test_a_shipfile_in_the_home_folder_or_above_does_not_gate_below(
    tmp_path, capsys, monkeypatch, shipfile_at
):
    home = tmp_path / "users" / "someone"
    folder = home / "work"
    folder.mkdir(parents=True)
    _project(home if shipfile_at == "home" else home.parent)
    monkeypatch.setattr(Path, "home", lambda: home)

    assert _stop(folder, capsys) is None

    assert _ledger_folders(tmp_path) == ["users/someone/work"]


def test_the_home_folder_itself_is_still_gated_by_its_own_shipfile(tmp_path, capsys, monkeypatch):
    home = _project(tmp_path / "home")
    monkeypatch.setattr(Path, "home", lambda: home)

    decision = _stop(home, capsys)

    assert decision is not None and decision["decision"] == "block"


@_windows_only
def test_home_folder_shipfile_not_adopted_when_drive_letter_case_differs(
    tmp_path, capsys, monkeypatch
):
    home = _project(tmp_path / "home")
    folder = home / "work"
    folder.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)

    assert _stop(_other_drive_case(folder), capsys) is None

    assert _ledger_folders(tmp_path) == ["home/work"]


def test_a_cwd_that_does_not_exist_is_refused_and_nothing_is_created(tmp_path, capsys):
    project = _project(tmp_path / "proj")

    assert _stop(project / "gone" / "deeper", capsys) is None

    assert not (project / "gone").exists()
    assert _ledger_folders(tmp_path) == []


# --- the resolver itself (new function: these have no "before") ------------------------


def test_the_walk_stops_before_the_filesystem_root(tmp_path, monkeypatch):
    from shipgate.hooks import _common

    root = Path(tmp_path.anchor)
    monkeypatch.setattr(_common, "_has_shipfile", lambda folder: folder == root)

    assert _common.resolve_project_root(str(tmp_path)) == str(tmp_path)


def test_a_parent_that_cannot_be_read_counts_as_having_no_shipfile(tmp_path, monkeypatch):
    from shipgate.hooks import _common

    project = _project(tmp_path / "proj")
    locked = project / "locked"
    sub = locked / "sub"
    sub.mkdir(parents=True)
    real_exists = Path.exists

    def _exists(self, *args, **kwargs):
        if self == locked / "shipfile.yaml":
            raise PermissionError("denied")
        return real_exists(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", _exists)

    assert _common.resolve_project_root(str(sub)) == str(project)


def test_hooks_and_gate_agree_on_the_shipfile_name():
    from shipgate.gate import DEFAULT_SHIPFILE_FILENAME
    from shipgate.hooks import _common

    assert _common._SHIPFILE_FILENAME == DEFAULT_SHIPFILE_FILENAME
