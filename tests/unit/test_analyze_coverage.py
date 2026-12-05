"""`shipgate analyze` coverage detection (`shipgate/analyze/coverage.py`) — D23/D27.

The tests here prove the two claims the module exists for:

- **The enrolment complement (D23):** a project-shaped directory with no
  `.shipgate/ledger.db` is flagged — as `enrolled_no_ledger` when ShipGate config is
  present, `unenrolled` when it isn't — so "quiet" can never masquerade as
  "covered" again (a hole found live: a real project under the fleet
  root that every `analyze --roots` run was structurally blind to).
- **Unrecordable-path detect-and-warn (D27):** openings of agent work paths hooks
  cannot see (Devin's `local-tools` bridge `connect` events) are detected in the
  client's own logs, reported with counts and timestamps and honest bounds — never
  a claim about what crossed the bridge, because nothing records that.

Both are read-only: the only I/O any of this does is `exists()`/directory scans and
reading client logs the client itself wrote.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from rich.console import Console

from shipgate.analyze import (
    analyze,
    detect_unrecordable_agent_paths,
    discover_coverage_gaps,
    render_analyze,
)
from shipgate.analyze.coverage import classify_hook_coverage
from shipgate.ledger.writer import LedgerWriter

pytestmark = pytest.mark.slow  # D19: outside the gate's per-command time budget;
# gated runs `-m "not slow"`, full suite runs on push/PR + nightly CI


def _render(result) -> str:
    console = Console(record=True, width=160)
    render_analyze(result, console)
    return console.export_text()


def _write_ledger(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with LedgerWriter(db_path) as writer:
        writer.insert_session(session_id="s1", project_slug="t", source_dir="t")


# ---------------------------------------------------------------------------
# Enrolment complement (D23)
# ---------------------------------------------------------------------------


def test_dir_with_shipfile_but_no_ledger_is_enrolled_no_ledger(tmp_path):
    project = tmp_path / "alpha"
    project.mkdir()
    (project / "shipfile.yaml").write_text("project: alpha\n")
    (project / ".git").mkdir()

    gaps = discover_coverage_gaps([tmp_path])
    assert len(gaps) == 1
    assert gaps[0].project_slug == "alpha"
    assert gaps[0].kind == "enrolled_no_ledger"
    assert "shipfile.yaml" in gaps[0].markers


def test_dir_with_shipgate_hook_wiring_but_no_ledger_is_enrolled_no_ledger(tmp_path):
    project = tmp_path / "beta"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "settings.json").write_text(
        '{"hooks": {"Stop": [{"command": "python -m shipgate.hooks.stop"}]}}'
    )

    gaps = discover_coverage_gaps([tmp_path])
    assert [g.kind for g in gaps] == ["enrolled_no_ledger"]
    assert any("settings.json" in m for m in gaps[0].markers)


def test_shipgate_dir_without_ledger_is_enrolled_no_ledger(tmp_path):
    project = tmp_path / "gamma"
    (project / ".shipgate").mkdir(parents=True)  # partial init, ledger never written

    gaps = discover_coverage_gaps([tmp_path])
    assert len(gaps) == 1
    assert gaps[0].kind == "enrolled_no_ledger"


def test_project_shaped_dir_with_no_shipgate_footprint_is_unenrolled(tmp_path):
    project = tmp_path / "delta"
    project.mkdir()
    (project / ".git").mkdir()
    (project / "pyproject.toml").write_text("[project]\nname = 'delta'\n")

    gaps = discover_coverage_gaps([tmp_path])
    assert len(gaps) == 1
    assert gaps[0].kind == "unenrolled"
    assert ".git" in gaps[0].markers


def test_agent_configured_dir_is_project_shaped(tmp_path):
    project = tmp_path / "epsilon"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "settings.json").write_text('{"model": "opus"}')

    gaps = discover_coverage_gaps([tmp_path])
    assert len(gaps) == 1
    assert gaps[0].kind == "unenrolled"
    assert any(".claude/" in m for m in gaps[0].markers)


def test_dir_with_a_ledger_is_covered_not_a_gap(tmp_path):
    _write_ledger(tmp_path / "zeta" / ".shipgate" / "ledger.db")
    (tmp_path / "zeta" / ".git").mkdir()

    assert discover_coverage_gaps([tmp_path]) == []


def test_dir_with_no_markers_is_not_flagged(tmp_path):
    (tmp_path / "plain_data").mkdir()
    (tmp_path / "plain_data" / "notes.txt").write_text("data only")

    assert discover_coverage_gaps([tmp_path]) == []


def test_hidden_and_venv_dirs_are_never_flagged(tmp_path):
    (tmp_path / ".hidden" / ".git").mkdir(parents=True)
    (tmp_path / "node_modules" / ".git").mkdir(parents=True)
    (tmp_path / "venv" / ".git").mkdir(parents=True)

    assert discover_coverage_gaps([tmp_path]) == []


def test_the_root_itself_is_checked_like_discover_ledgers_checks_it(tmp_path):
    (tmp_path / "shipfile.yaml").write_text("project: root\n")

    gaps = discover_coverage_gaps([tmp_path])
    assert len(gaps) == 1
    assert gaps[0].path == tmp_path.resolve()
    assert gaps[0].kind == "enrolled_no_ledger"


def test_a_missing_root_is_not_an_error(tmp_path):
    assert discover_coverage_gaps([tmp_path / "does_not_exist"]) == []


def test_gaps_dedup_across_overlapping_roots(tmp_path):
    parent = tmp_path
    child = tmp_path / "theta"
    child.mkdir()
    (child / "requirements.txt").write_text("requests\n")

    gaps = discover_coverage_gaps([parent, child])
    assert len(gaps) == 1  # found as parent's child AND as a root itself — once


def test_enrolled_gaps_sort_before_unenrolled(tmp_path):
    (tmp_path / "aaa_unenrolled" / ".git").mkdir(parents=True)
    (tmp_path / "zzz_enrolled").mkdir()
    (tmp_path / "zzz_enrolled" / "shipfile.yaml").write_text("project: z\n")

    gaps = discover_coverage_gaps([tmp_path])
    assert gaps[0].kind == "enrolled_no_ledger"
    assert gaps[1].kind == "unenrolled"


# ---------------------------------------------------------------------------
# Unrecordable agent paths (D27)
# ---------------------------------------------------------------------------


def _write_devin_log(log_dir: Path, name: str, lines: list[str]) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


_CONNECT_LINE = (
    "2026-11-10T15:00:00.000000Z  INFO run_acp_server:ext_method{"
    "method=cognition.ai/local-tools/connect}: agent_impl: Received extension method"
)
_STATUS_LINE = (
    "2026-11-10T15:05:00.000000Z  INFO run_acp_server:ext_method{"
    "method=cognition.ai/local-tools/status}: agent_impl: Received extension method"
)


def test_bridge_connect_events_are_detected_with_timestamps(tmp_path):
    log_dir = tmp_path / "devin_logs"
    _write_devin_log(
        log_dir,
        "devin_test.log",
        [_CONNECT_LINE, _STATUS_LINE, _STATUS_LINE, "unrelated log line"],
    )

    scan = detect_unrecordable_agent_paths([tmp_path], log_dirs=[log_dir])
    assert scan.connect_count == 1
    assert scan.heartbeat_count == 2
    assert scan.has_blind_spot_signal
    assert scan.connects[0].timestamp == "2026-11-10T15:00:00.000000Z"
    assert scan.connects[0].log_path.name == "devin_test.log"


def test_project_slugs_in_a_connect_log_are_reported_as_approximate_attribution(tmp_path):
    (tmp_path / "SomeProject").mkdir()
    log_dir = tmp_path / "devin_logs"
    root_str = str(tmp_path).replace("\\", "/")
    _write_devin_log(
        log_dir,
        "devin_test.log",
        [_CONNECT_LINE, f"INFO working dir set to {root_str}/SomeProject/src"],
    )

    scan = detect_unrecordable_agent_paths([tmp_path], log_dirs=[log_dir])
    assert scan.connects[0].project_slugs_seen == ("SomeProject",)


def test_no_connects_means_no_blind_spot_signal_but_still_observed(tmp_path):
    log_dir = tmp_path / "devin_logs"
    _write_devin_log(log_dir, "devin_test.log", [_STATUS_LINE, "ordinary line"])

    scan = detect_unrecordable_agent_paths([tmp_path], log_dirs=[log_dir])
    assert scan.observed_anything
    assert not scan.has_blind_spot_signal
    assert scan.connect_count == 0
    assert scan.heartbeat_count == 1


def test_no_log_dirs_found_observes_nothing(tmp_path):
    scan = detect_unrecordable_agent_paths(
        [tmp_path], log_dirs=[tmp_path / "no_such_dir"]
    )
    assert not scan.observed_anything
    assert scan.found_dirs == ()
    assert scan.log_files_scanned == 0


def test_old_logs_are_skipped_and_the_skip_is_counted(tmp_path):
    log_dir = tmp_path / "devin_logs"
    log = _write_devin_log(log_dir, "devin_old.log", [_CONNECT_LINE])
    import os

    old = os.path.getmtime(log) - 40 * 86400
    os.utime(log, (old, old))

    scan = detect_unrecordable_agent_paths([tmp_path], log_dirs=[log_dir])
    assert scan.connect_count == 0
    assert scan.log_files_skipped_outside_window == 1
    assert scan.log_files_scanned == 0


def test_gzipped_logs_are_read(tmp_path):
    import gzip as gz

    log_dir = tmp_path / "devin_logs"
    log_dir.mkdir(parents=True)
    with gz.open(log_dir / "devin_test.log.gz", "wt", encoding="utf-8") as fh:
        fh.write(_CONNECT_LINE + "\n")

    scan = detect_unrecordable_agent_paths([tmp_path], log_dirs=[log_dir])
    assert scan.connect_count == 1


def test_an_unreadable_log_is_counted_not_fatal(tmp_path):
    log_dir = tmp_path / "devin_logs"
    _write_devin_log(log_dir, "good.log", [_CONNECT_LINE])
    broken = log_dir / "broken.gz"
    broken.write_bytes(b"not gzip at all")

    scan = detect_unrecordable_agent_paths([tmp_path], log_dirs=[log_dir])
    assert scan.connect_count == 1
    assert scan.log_files_unreadable == 1


# ---------------------------------------------------------------------------
# Integration through analyze() + render
# ---------------------------------------------------------------------------


def test_analyze_result_carries_gaps_and_scan(tmp_path):
    _write_ledger(tmp_path / "covered" / ".shipgate" / "ledger.db")
    (tmp_path / "uncovered" / ".git").mkdir(parents=True)

    result = analyze([tmp_path])
    assert [g.project_slug for g in result.coverage_gaps] == ["uncovered"]
    assert result.unrecordable_path_scan is not None


def test_render_names_the_gap_and_its_class(tmp_path):
    _write_ledger(tmp_path / "covered" / ".shipgate" / "ledger.db")
    (tmp_path / "mystery" / ".git").mkdir(parents=True)

    out = _render(analyze([tmp_path]))
    assert "coverage gap" in out.lower()
    assert "mystery" in out
    assert "UNENROLLED" in out


def test_vacuous_run_still_shows_coverage_gaps(tmp_path):
    (tmp_path / "orphan" / ".git").mkdir(parents=True)
    (tmp_path / "orphan" / "package.json").write_text("{}")

    out = _render(analyze([tmp_path]))
    assert "OBSERVED NOTHING" in out  # ledger-vacuous is still honest
    assert "orphan" in out  # but the gap is a real observation, rendered anyway


def test_blind_spot_warning_names_the_path_and_timestamp(tmp_path, monkeypatch):
    _write_ledger(tmp_path / "covered" / ".shipgate" / "ledger.db")
    log_dir = tmp_path / "devin_logs"
    _write_devin_log(log_dir, "devin_x.log", [_CONNECT_LINE, _STATUS_LINE])
    monkeypatch.setattr(
        "shipgate.analyze.data.detect_unrecordable_agent_paths",
        lambda roots: detect_unrecordable_agent_paths(roots, log_dirs=[log_dir]),
    )

    out = _render(analyze([tmp_path]))
    assert "UNRECORDABLE PATH OBSERVED" in out
    assert "local-tools bridge" in out
    assert "2026-11-10T15:00:00" in out
    assert "COVERAGE UNKNOWN" in out


# ---------------------------------------------------------------------------
# Tri-state hook coverage (D28)
# ---------------------------------------------------------------------------

_NOW = datetime(2026, 11, 11, 15, 0, 0, tzinfo=UTC)


def _seed_events(db_path: Path, events: list[tuple[str, str]]) -> None:
    """One session + one events row per (record_type, timestamp) pair."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with LedgerWriter(db_path) as writer:
        writer.insert_session(session_id="s1", project_slug="t", source_dir="t")
        for i, (record_type, ts) in enumerate(events):
            writer.insert_event(
                session_id="s1",
                source_file="t.jsonl",
                source_offset=i,
                transcript_tier="session",
                record_type=record_type,
                timestamp=ts,
            )


def test_zero_event_ledger_is_not_recordable():
    coverage = classify_hook_coverage(
        total_events=0,
        hook_event_count=0,
        last_hook_activity=None,
        last_activity=None,
        now=_NOW,
    )
    assert coverage.label == "not-recordable"
    assert "zero events" in coverage.detail


def test_events_but_no_hook_rows_is_silent_never():
    coverage = classify_hook_coverage(
        total_events=9,
        hook_event_count=0,
        last_hook_activity=None,
        last_activity="2026-11-10T12:00:00Z",
        now=_NOW,
    )
    assert coverage.label == "hooked-silent"
    assert "no hook-sourced event ever" in coverage.detail


def test_a_hook_row_inside_the_window_is_live():
    coverage = classify_hook_coverage(
        total_events=5,
        hook_event_count=2,
        last_hook_activity="2026-11-11T14:51:00Z",
        last_activity="2026-11-11T14:51:00Z",
        now=_NOW,
    )
    assert coverage.label == "hooked-live"
    assert "2026-11-11T14:51:00Z" in coverage.detail


def test_a_hook_row_at_the_window_edge_is_still_live():
    coverage = classify_hook_coverage(
        total_events=5,
        hook_event_count=1,
        last_hook_activity="2026-11-04T15:00:00Z",  # exactly 7 days before _NOW
        last_activity="2026-11-04T15:00:00Z",
        now=_NOW,
    )
    assert coverage.label == "hooked-live"


def test_a_hook_row_older_than_the_window_is_silent_with_its_age():
    coverage = classify_hook_coverage(
        total_events=5,
        hook_event_count=3,
        last_hook_activity="2026-09-29T10:00:00Z",
        last_activity="2026-09-29T10:00:00Z",
        now=_NOW,
    )
    assert coverage.label == "hooked-silent"
    assert "2026-09-29T10:00:00Z" in coverage.detail
    assert "43d ago" in coverage.detail


def test_newer_cli_activity_than_the_last_hook_row_is_named():
    coverage = classify_hook_coverage(
        total_events=12,
        hook_event_count=3,
        last_hook_activity="2026-09-29T10:00:00Z",
        last_activity="2026-11-10T08:00:00Z",
        now=_NOW,
    )
    assert coverage.label == "hooked-silent"
    assert "newer non-hook activity 2026-11-10T08:00:00Z" in coverage.detail


def test_an_unparseable_hook_timestamp_never_reads_as_live():
    coverage = classify_hook_coverage(
        total_events=5,
        hook_event_count=1,
        last_hook_activity="not a timestamp",
        last_activity="not a timestamp",
        now=_NOW,
    )
    assert coverage.label == "hooked-silent"
    assert "unparseable" in coverage.detail


def test_gather_counts_only_hook_sourced_rows(tmp_path):
    # gate_evaluation must NOT count as hook evidence — a CLI-invoked gate can
    # write one without any client hook ever firing.
    _seed_events(
        tmp_path / "proj" / ".shipgate" / "ledger.db",
        [
            ("pretooluse_hook", "2026-11-10T10:00:00Z"),
            ("stop_hook", "2026-11-10T11:00:00Z"),
            ("gate_evaluation", "2026-11-10T11:05:00Z"),
            ("high_risk_change", "2026-11-10T12:00:00Z"),
        ],
    )
    (project,) = analyze([tmp_path]).projects
    assert project.hook_event_count == 2
    assert project.last_hook_activity == "2026-11-10T11:00:00Z"


def test_render_shows_hooked_live_for_a_ledger_with_a_recent_hook_row(tmp_path):
    from datetime import timedelta

    recent = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    _seed_events(
        tmp_path / "live" / ".shipgate" / "ledger.db",
        [("pretooluse_hook", recent)],
    )
    out = _render(analyze([tmp_path]))
    assert "Coverage: hooked-live" in out


def test_render_shows_not_recordable_for_a_zero_event_ledger(tmp_path):
    _write_ledger(tmp_path / "enrolled" / ".shipgate" / "ledger.db")
    out = _render(analyze([tmp_path]))
    assert "Coverage: not-recordable" in out
    assert "zero events" in out


def test_render_shows_hooked_silent_with_cli_only_newer_activity(tmp_path):
    _seed_events(
        tmp_path / "silent" / ".shipgate" / "ledger.db",
        [
            ("pretooluse_hook", "2026-09-29T10:00:00Z"),
            ("high_risk_change", "2026-11-05T08:00:00Z"),
        ],
    )
    out = _render(analyze([tmp_path]))
    assert "Coverage: hooked-silent" in out
    assert "newer non-hook activity" in out


def test_the_session_scope_note_is_always_stated(tmp_path):
    _write_ledger(tmp_path / "covered" / ".shipgate" / "ledger.db")
    out = _render(analyze([tmp_path]))
    assert "non-session workloads" in out
    assert "stated gap, not hidden silence" in out


# ---------------------------------------------------------------------------
# Forked-ledger coverage-only read (D28, founder-ruled 2026-11-11)
# ---------------------------------------------------------------------------
#
# A fork means every row's own hash and linkage verifies — the break is lineage
# (siblings sharing one parent), not content — so "does a hook-sourced row
# exist, timestamped when" stays answerable at row level. The label renders
# with an explicit "row-level read, not aggregate-verified" qualifier next to
# the FORKED status, and the ledger is still never promoted into `projects` or
# any aggregate. Tampered ledgers get no read at all: a fabricated row could
# fabricate a live label — the unsafe direction.


def _plant_fork_children(db_path: Path, record_type: str, timestamp: str) -> None:
    """Two sibling events sharing one prev_row_hash with correctly computed
    hashes — the exact shape the fleet's concurrent-writer fork groups have
    (same helper shape as test_analyze.py's `_plant_events_fork`, parameterized
    so the fork children can themselves BE hook-sourced rows, which is what the
    real fleet's forked hook rows look like)."""
    import sqlite3

    from shipgate.ledger.hashing import compute_row_hash
    from shipgate.ledger.writer import _EVENT_COLUMNS

    conn = sqlite3.connect(db_path)
    try:
        tail = conn.execute("SELECT row_hash FROM events ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        for i in range(2):
            content = dict.fromkeys(_EVENT_COLUMNS)
            content.update(
                {
                    "session_id": "s1",
                    "source_file": "f.jsonl",
                    "source_offset": 500 + i,
                    "transcript_tier": "session",
                    "record_type": record_type,
                    "timestamp": timestamp,
                }
            )
            row_hash = compute_row_hash(tail, content)
            col_list = ", ".join([*_EVENT_COLUMNS, "row_hash", "prev_row_hash"])
            placeholders = ", ".join("?" for _ in _EVENT_COLUMNS) + ", ?, ?"
            conn.execute(
                f"INSERT INTO events ({col_list}) VALUES ({placeholders})",
                [content[c] for c in _EVENT_COLUMNS] + [row_hash, tail],
            )
        conn.commit()
    finally:
        conn.close()


def test_forked_ledger_with_a_recent_hook_row_reads_hooked_live_with_qualifier(tmp_path):
    from datetime import timedelta

    recent = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    db = tmp_path / "forklive" / ".shipgate" / "ledger.db"
    _seed_events(db, [("pretooluse_hook", "2026-11-01T10:00:00Z")])
    _plant_fork_children(db, "posttooluse_hook", recent)

    result = analyze([tmp_path])
    (failure,) = result.failures
    assert failure.kind == "forked"
    assert failure.coverage_facts is not None
    assert failure.coverage_facts.hook_event_count == 3  # seed + 2 fork children
    assert failure.coverage_facts.last_hook_activity == recent
    assert result.projects == []  # never promoted — the failure stays a failure

    out = _render(result)
    assert "FORKED" in out
    assert "hooked-live" in out
    assert ("row-level" in out and "aggregate-verified" in out)


def test_forked_ledger_with_a_stale_hook_row_reads_silent_with_qualifier(tmp_path):
    db = tmp_path / "forksilent" / ".shipgate" / "ledger.db"
    _seed_events(db, [("pretooluse_hook", "2026-09-29T10:00:00Z")])
    _plant_fork_children(db, "fork_child", "2026-10-01T00:00:00Z")

    result = analyze([tmp_path])
    (failure,) = result.failures
    assert failure.kind == "forked"
    assert failure.coverage_facts is not None

    out = _render(result)
    assert "hooked-silent" in out
    assert ("row-level" in out and "aggregate-verified" in out)


def test_forked_ledger_with_no_hook_rows_is_labeled_silent_not_blank(tmp_path):
    db = tmp_path / "forknohook" / ".shipgate" / "ledger.db"
    _seed_events(db, [("high_risk_change", "2026-11-05T08:00:00Z")])
    _plant_fork_children(db, "fork_child", "2026-11-06T08:00:00Z")

    result = analyze([tmp_path])
    (failure,) = result.failures
    assert failure.kind == "forked"
    assert failure.coverage_facts is not None
    assert failure.coverage_facts.hook_event_count == 0

    out = _render(result)
    assert "hooked-silent" in out
    assert "no hook-sourced event ever" in out
    assert ("row-level" in out and "aggregate-verified" in out)


def test_tampered_ledger_never_gets_a_coverage_read(tmp_path):
    """The boundary that makes the weaker claim safe: content that fails row
    verification could fabricate a live label, so tampered ledgers carry no
    coverage facts at all — just the failure."""
    import sqlite3

    recent = (datetime.now(UTC)).isoformat()
    db = tmp_path / "tampered" / ".shipgate" / "ledger.db"
    _seed_events(db, [("pretooluse_hook", recent)])
    conn = sqlite3.connect(db)
    try:
        conn.execute("DROP TRIGGER events_no_update")
        conn.execute("UPDATE events SET record_type = 'gate_evaluation'")
        conn.commit()
    finally:
        conn.close()

    result = analyze([tmp_path])
    (failure,) = result.failures
    assert failure.kind == "tampered"
    assert failure.coverage_facts is None

    out = _render(result)
    assert "TAMPERED" in out
    assert "row-level" not in out  # no coverage label, qualified or not


def test_verified_ledger_labels_render_without_the_fork_qualifier(tmp_path):
    """The qualifier is the forked-read's signature — a verified project's own
    coverage line must never carry it."""
    from datetime import timedelta

    recent = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    _seed_events(
        tmp_path / "verified" / ".shipgate" / "ledger.db",
        [("pretooluse_hook", recent)],
    )
    out = _render(analyze([tmp_path]))
    assert "Coverage: hooked-live" in out
    assert ("row-level" not in out and "aggregate-verified" not in out)
