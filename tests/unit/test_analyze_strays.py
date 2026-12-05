"""`shipgate analyze` stray-ledger detection (D25) — the third coverage hole.

The hook's `open_project_ledger` roots a ledger at whatever `cwd` a payload
carries, so `.shipgate/ledger.db` files have appeared under project
*sub*directories (log dirs, audit dirs, inbox dirs, registered git worktrees)
since the beginning. `discover_ledgers` only looks at the root and its immediate
children, so those ledgers' rows were real evidence the report couldn't see —
"quiet" indistinguishable from "events landed somewhere unlisted."

The tests here prove the disposition that was chosen: **flag, verify, report —
never aggregate.** Each stray is verified with the same read-only machinery as a
project ledger and rendered in its own section with path / status / event and
session counts, with accidental 2-event ledgers readable as shells. Folding
strays into `projects` would conflate distinct session roots — the boundary
this product exists to protect — so a test pins that they never reach the
aggregate.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from rich.console import Console

from shipgate.analyze import (
    analyze,
    discover_ledgers,
    discover_stray_ledgers,
    gather_stray_ledgers,
    render_analyze,
)
from shipgate.ledger.writer import LedgerWriter

pytestmark = pytest.mark.slow  # D19: outside the gate's per-command time budget;
# gated runs `-m "not slow"`, full suite runs on push/PR + nightly CI


def _render(result) -> str:
    console = Console(record=True, width=160)
    render_analyze(result, console)
    return console.export_text()


def _write_ledger(db_path: Path, *, sessions: int = 1, events: int = 0) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with LedgerWriter(db_path) as writer:
        for i in range(sessions):
            sid = f"s{i}"
            writer.insert_session(session_id=sid, project_slug="t", source_dir="t")
        for j in range(events):
            writer.insert_event(
                session_id="s0",
                source_file="t.jsonl",
                source_offset=j,
                transcript_tier="session",
                record_type="tool_use",
                timestamp=f"2026-09-29T00:{j:02d}:00Z",
            )


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_deep_ledger_is_a_stray_shallow_one_is_not(tmp_path):
    _write_ledger(tmp_path / "project_a" / ".shipgate" / "ledger.db")
    _write_ledger(tmp_path / "project_a" / "logs" / ".shipgate" / "ledger.db")

    declared = discover_ledgers([tmp_path])
    strays = discover_stray_ledgers([tmp_path])

    assert len(declared) == 1
    assert strays == [(tmp_path / "project_a" / "logs" / ".shipgate" / "ledger.db").resolve()]


def test_the_roots_own_ledger_is_declared_not_stray(tmp_path):
    _write_ledger(tmp_path / ".shipgate" / "ledger.db")

    assert discover_stray_ledgers([tmp_path]) == []


def test_strays_dedup_across_overlapping_roots(tmp_path):
    deep = tmp_path / "a" / "b" / "c" / ".shipgate" / "ledger.db"
    _write_ledger(deep)

    strays = discover_stray_ledgers([tmp_path, tmp_path / "a"])
    assert strays == [deep.resolve()]


def test_a_ledger_declared_under_any_root_is_not_a_stray(tmp_path):
    """`a/b/.shipgate/ledger.db` is deep under `tmp_path` but is an immediate
    child of root `a` — declared under either framing, never double-counted."""
    db = tmp_path / "a" / "b" / ".shipgate" / "ledger.db"
    _write_ledger(db)

    assert discover_stray_ledgers([tmp_path, tmp_path / "a"]) == []


def test_a_missing_root_is_not_an_error(tmp_path):
    assert discover_stray_ledgers([tmp_path / "does_not_exist"]) == []


def test_pruned_dirs_are_never_walked(tmp_path):
    for pruned in (".git", "node_modules", "venv", ".venv", "__pycache__"):
        _write_ledger(tmp_path / pruned / "inner" / ".shipgate" / "ledger.db")

    assert discover_stray_ledgers([tmp_path]) == []


# ---------------------------------------------------------------------------
# Gather — same verification machinery as project ledgers
# ---------------------------------------------------------------------------


def test_stray_is_verified_with_real_counts(tmp_path):
    _write_ledger(tmp_path / "deep" / "audit" / ".shipgate" / "ledger.db", sessions=2, events=5)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.status == "verified"
    assert stray.session_count == 2
    assert stray.event_count == 5
    assert not stray.is_shell
    assert stray.relative_path.endswith(str(Path("deep") / "audit" / ".shipgate" / "ledger.db"))


def test_a_tiny_stray_reads_as_a_shell(tmp_path):
    _write_ledger(tmp_path / "deep" / "inner" / ".shipgate" / "ledger.db", sessions=1, events=2)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.is_shell


def test_three_events_is_not_a_shell(tmp_path):
    _write_ledger(tmp_path / "deep" / "inner" / ".shipgate" / "ledger.db", sessions=1, events=3)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert not stray.is_shell


def test_a_tampered_stray_reports_its_failure_kind_inline(tmp_path):
    db = tmp_path / "deep" / "inner" / ".shipgate" / "ledger.db"
    _write_ledger(db, sessions=1, events=1)
    import sqlite3

    # Real out-of-band tampering: drop the append-only trigger (the threat model
    # the chain exists for), alter a row, commit — same pattern test_ledger.py uses.
    conn = sqlite3.connect(db)
    conn.execute("DROP TRIGGER events_no_update")
    conn.execute("UPDATE events SET record_type = 'tampered' WHERE event_id = 1")
    conn.commit()
    conn.close()

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.status == "tampered"
    assert stray.event_count == 0
    assert not stray.is_shell


def test_strays_never_reach_the_aggregate(tmp_path):
    """The load-bearing guarantee: stray rows cannot leak into project totals —
    not because render hides them but because they are structurally a different
    list."""
    _write_ledger(tmp_path / "declared" / ".shipgate" / "ledger.db", sessions=1, events=1)
    _write_ledger(tmp_path / "deep" / "x" / ".shipgate" / "ledger.db", sessions=5, events=50)

    result = analyze([tmp_path])
    assert len(result.projects) == 1
    assert len(result.strays) == 1
    assert sum(p.session_count for p in result.projects) == 1  # not 6


# ---------------------------------------------------------------------------
# Linked-checkout labelling (worktree / submodule)
# ---------------------------------------------------------------------------


def _mark_linked_checkout(dir_: Path, gitdir: str) -> None:
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / ".git").write_text(f"gitdir: {gitdir}\n")


def test_stray_inside_a_worktree_is_labelled(tmp_path):
    wt = tmp_path / "worktrees" / "feature_x"
    _mark_linked_checkout(wt, "C:/repos/main/.git/worktrees/feature_x")
    _write_ledger(wt / ".shipgate" / "ledger.db", sessions=1, events=4)

    # the worktree root itself is an immediate child... so put the ledger one
    # level deeper to make it a genuine stray under that worktree
    (wt / ".shipgate" / "ledger.db").unlink()
    _write_ledger(wt / "sub" / ".shipgate" / "ledger.db", sessions=1, events=4)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.linked_checkout == "linked worktree"


def test_stray_inside_a_submodule_is_labelled(tmp_path):
    sub = tmp_path / "vendor" / "lib"
    _mark_linked_checkout(sub, "C:/repos/main/.git/modules/lib")
    _write_ledger(sub / "deep" / ".shipgate" / "ledger.db", sessions=1, events=4)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.linked_checkout == "submodule"


def test_stray_not_inside_a_linked_checkout_has_no_label(tmp_path):
    _write_ledger(tmp_path / "deep" / "inner" / ".shipgate" / "ledger.db", sessions=1, events=4)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.linked_checkout is None


# ---------------------------------------------------------------------------
# Integration through analyze() + render
# ---------------------------------------------------------------------------


def test_analyze_carries_strays_and_stays_non_vacuous_on_strays_only(tmp_path):
    _write_ledger(tmp_path / "deep" / "inner" / ".shipgate" / "ledger.db", sessions=1, events=1)

    result = analyze([tmp_path])
    assert not result.is_vacuous  # something real was observed
    assert result.projects == []
    assert len(result.strays) == 1


def test_nothing_at_all_is_still_vacuous(tmp_path):
    assert analyze([tmp_path]).is_vacuous


def test_render_shows_strays_section_with_counts_and_never_aggregated(tmp_path):
    _write_ledger(tmp_path / "deep" / "audit" / ".shipgate" / "ledger.db", sessions=2, events=9)
    _write_ledger(tmp_path / "deep2" / "inner" / ".shipgate" / "ledger.db", sessions=1, events=1)

    out = _render(analyze([tmp_path]))
    assert "outside project roots" in out
    assert "NEVER aggregated" in out
    assert "session root" in out
    assert "shell" in out
    assert "VERIFIED" in out


def test_vacuous_run_still_shows_strays(tmp_path):
    _write_ledger(tmp_path / "deep" / "inner" / ".shipgate" / "ledger.db", sessions=1, events=1)

    out = _render(analyze([tmp_path]))
    assert "outside project roots" in out


def test_stray_inside_worktree_renders_the_label(tmp_path):
    wt = tmp_path / "wt_a"
    _mark_linked_checkout(wt, "C:/repos/main/.git/worktrees/wt_a")
    _write_ledger(wt / "sub" / ".shipgate" / "ledger.db", sessions=1, events=4)

    out = _render(analyze([tmp_path]))
    assert "inside linked worktree" in out


# ---------------------------------------------------------------------------
# Forked strays get the D28 coverage-only read (founder-ruled 2026-11-11)
# ---------------------------------------------------------------------------
#
# The strays table and the failures table show the same ledger shape, so they
# get the same trust boundary: a fork breaks lineage, not content, so row-level
# "does a hook-sourced row exist, timestamped when" stays answerable and renders
# with the explicit "row-level read, not aggregate-verified" qualifier. Tampered
# and verified strays change nothing — one is never read, the other never had a
# coverage claim to qualify.


def _write_hook_ledger(db_path: Path, events: list[tuple[str, str]]) -> None:
    """A stray ledger seeded with (record_type, timestamp) events — the hook-
    sourced record types are what the coverage read classifies on."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with LedgerWriter(db_path) as writer:
        writer.insert_session(session_id="s0", project_slug="t", source_dir="t")
        for j, (record_type, timestamp) in enumerate(events):
            writer.insert_event(
                session_id="s0",
                source_file="t.jsonl",
                source_offset=j,
                transcript_tier="session",
                record_type=record_type,
                timestamp=timestamp,
            )


def _plant_fork_children(db_path: Path, record_type: str, timestamp: str) -> None:
    """Two sibling events sharing one prev_row_hash with correctly computed
    hashes — the fleet's concurrent-writer fork shape (same helper as
    test_analyze_coverage.py's, duplicated rather than imported across test
    modules)."""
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
                    "session_id": "s0",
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


def test_a_forked_stray_gets_the_coverage_only_read(tmp_path):
    recent = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    db = tmp_path / "deep" / "audit" / ".shipgate" / "ledger.db"
    _write_hook_ledger(db, [("pretooluse_hook", "2026-11-01T10:00:00Z")])
    _plant_fork_children(db, "posttooluse_hook", recent)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.status == "forked"
    assert stray.coverage_facts is not None
    assert stray.coverage_facts.hook_event_count == 3  # seed + 2 fork children
    assert stray.coverage_facts.last_hook_activity == recent

    out = _render(analyze([tmp_path]))
    assert "FORKED" in out
    assert "hooked-live" in out
    assert "row-level" in out and "aggregate-verified" in out
    assert "NEVER aggregated" in out


def test_a_forked_stray_with_no_hook_rows_reads_silent_with_qualifier(tmp_path):
    db = tmp_path / "deep" / "audit" / ".shipgate" / "ledger.db"
    _write_hook_ledger(db, [("high_risk_change", "2026-11-05T08:00:00Z")])
    _plant_fork_children(db, "fork_child", "2026-11-06T08:00:00Z")

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.status == "forked"
    assert stray.coverage_facts is not None
    assert stray.coverage_facts.hook_event_count == 0

    out = _render(analyze([tmp_path]))
    assert "hooked-silent" in out
    assert "row-level" in out and "aggregate-verified" in out


def test_a_tampered_stray_gets_no_coverage_read(tmp_path):
    """The boundary that makes the weaker claim safe: content that fails row
    verification could fabricate a live label, so a tampered stray carries no
    coverage facts and renders no label — same rule as project ledgers."""
    import sqlite3

    db = tmp_path / "deep" / "audit" / ".shipgate" / "ledger.db"
    _write_hook_ledger(db, [("pretooluse_hook", datetime.now(UTC).isoformat())])
    conn = sqlite3.connect(db)
    try:
        conn.execute("DROP TRIGGER events_no_update")
        conn.execute("UPDATE events SET record_type = 'tampered' WHERE event_id = 1")
        conn.commit()
    finally:
        conn.close()

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.status == "tampered"
    assert stray.coverage_facts is None

    out = _render(analyze([tmp_path]))
    assert "TAMPERED" in out
    assert "row-level" not in out  # no coverage label, qualified or not


def test_a_verified_stray_renders_no_coverage_label(tmp_path):
    """The qualifier is the forked-read's signature — a verified stray's
    coverage cell stays `—`; the stray section's verified ledgers must never
    carry the weaker-claim qualifier."""
    _write_ledger(tmp_path / "deep" / "audit" / ".shipgate" / "ledger.db", sessions=1, events=4)

    (stray,) = gather_stray_ledgers([tmp_path])
    assert stray.status == "verified"
    assert stray.coverage_facts is None

    out = _render(analyze([tmp_path]))
    assert "row-level" not in out and "aggregate-verified" not in out
