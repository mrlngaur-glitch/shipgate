"""D31 (2026-11-22, founder-ratified) — the borrowed-cwd provenance lens.

Field finding (fleet relay): hook rows are attributed to the ledger at the
payload's `cwd` — where the work happened — but the session's transcript may be
homed under another project's corpus dir, making a project's evidence base
partly or wholly foreign-session work. These tests pin the lens: classification
of home / borrowed / mixed / unobserved sessions, the event-level foreign count,
cwd-mismatch detection, home-label resolution, and the same read on a forked
ledger's row-level coverage path.

Note on fixture payloads: `transcript_path` dir names here use the short,
digit-free flattened shape the real corpus actually carries (`c--Projects-Beta`). Long digit-bearing flattenings get eaten by `redact_json`'s
generic secret-run rule at WRITE time — a real production bound (a redacted
home name still classifies borrowed correctly; only its label degrades to
`[REDACTED]`), and the reason classification tests drive `_session_provenance`
with an explicit `project_dir` rather than flattening pytest's tmp paths.
"""

import sqlite3
from pathlib import Path

import pytest
from rich.console import Console

from shipgate.analyze import analyze, render_analyze
from shipgate.analyze.coverage import (
    SessionProvenance,
    provenance_detail,
    provenance_key,
    transcript_home_dirname,
)
from shipgate.analyze.data import _session_provenance
from shipgate.ledger.writer import LedgerWriter

pytestmark = pytest.mark.slow  # same class as the rest of the analyze suite

#: A realistic fabricated project dir for `_session_provenance` — matches the
#: typical corpus layout, and its flattening is short enough to survive the
#: writer's redactor unchanged.
_PROJ = Path("C:\\Projects\\Alpha")
_PROJ_HOME = "c--Projects-Alpha"  # _flatten(_PROJ), corpus-shaped


def _make_project(root: Path, slug: str) -> Path:
    ledger_dir = root / slug / ".shipgate"
    ledger_dir.mkdir(parents=True)
    return ledger_dir / "ledger.db"


def _write_session(
    writer: LedgerWriter,
    session_id: str,
    *,
    cwd: str | None = None,
    homes: dict[str, int] | None = None,
    payloadless_events: int = 0,
) -> None:
    """One session with `homes` = {transcript home dir name: event count}.
    `payloadless_events` writes events carrying no transcript_path key at all
    (the Devin-CLI payload shape)."""
    writer.insert_session(
        session_id=session_id,
        project_slug="proj",
        source_dir=".",
        cwd=cwd,
    )
    offset = 0
    for dirname, count in (homes or {}).items():
        for _ in range(count):
            writer.insert_event(
                session_id=session_id,
                source_file="proj/s.jsonl",
                source_offset=offset,
                transcript_tier="session",
                record_type="posttooluse_hook",
                timestamp="2026-11-20T00:00:00Z",
                raw_payload={
                    "cwd": cwd,
                    "transcript_path": (
                        f"C:\\Users\\U\\.claude\\projects\\{dirname}\\s.jsonl"
                    ),
                },
            )
            offset += 1
    for _ in range(payloadless_events):
        writer.insert_event(
            session_id=session_id,
            source_file="proj/s.jsonl",
            source_offset=offset,
            transcript_tier="session",
            record_type="pretooluse_hook",
            timestamp="2026-11-20T00:00:00Z",
            raw_payload={"cwd": cwd},
        )
        offset += 1


def _prov(db_path: Path, **kwargs) -> SessionProvenance:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return _session_provenance(conn, **kwargs)
    finally:
        conn.close()


# --- pure helpers ------------------------------------------------------------


def test_transcript_home_dirname_extracts_the_parent_dir_name():
    assert (
        transcript_home_dirname(
            "C:\\Users\\U\\.claude\\projects\\c--Projects-Beta\\abc.jsonl"
        )
        == "c--Projects-Beta"
    )
    # posix separators accepted too; the filename is never part of the result
    assert transcript_home_dirname("/home/u/.claude/projects/d--x/s.jsonl") == "d--x"


@pytest.mark.parametrize(
    "bad", [None, 123, "", "bare-filename.jsonl", "  "]
)
def test_transcript_home_dirname_returns_none_on_unusable_input(bad):
    assert transcript_home_dirname(bad) is None


def test_provenance_key_makes_flattening_irrelevant():
    # the real corpus pair: dir name vs the path it encodes
    assert provenance_key("c--Projects-Beta") == provenance_key(
        "C:\\Projects\\Beta"
    )
    # case and separator drift are invisible to the key
    assert provenance_key("C--Projects-Delta-ops") == provenance_key(
        "c\\projects\\delta_ops"
    )
    # a different drive or tail still differs
    assert provenance_key("d--Projects-Beta") != provenance_key(
        "C:\\Projects\\Beta"
    )


def test_provenance_detail_words_each_class():
    prov = SessionProvenance(
        sessions_total=4,
        sessions_home=1,
        sessions_borrowed=2,
        sessions_mixed=0,
        sessions_unobserved=1,
        observed_events=39,
        borrowed_events=38,
        cwd_mismatch_sessions=0,
        borrowed_homes=("Beta", "Gamma Ops"),
    )
    text = provenance_detail(prov)
    assert "4 session(s)" in text
    assert "1 home" in text
    assert "2 borrowed" in text
    assert "1 unobserved" in text
    assert "Beta" in text and "Gamma Ops" in text
    assert "38 of 39" in text
    assert "unknowable" in text


# --- the gather ---------------------------------------------------------------


def test_home_session_classifies_home(tmp_path):
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer, "s1", cwd=str(_PROJ), homes={_PROJ_HOME: 3}
        )
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.sessions_total == 1
    assert prov.sessions_home == 1
    assert prov.sessions_borrowed == prov.sessions_mixed == 0
    assert prov.observed_events == 3
    assert prov.borrowed_events == 0
    assert prov.borrowed_homes == ()


def test_borrowed_session_is_the_field_shape(tmp_path):
    """Exactly the field finding: cwd inside this project, transcripts homed at
    siblings — the session AND its events both count borrowed."""
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer,
            "s1",
            cwd=str(_PROJ),
            homes={"c--Projects-Beta": 19, "c--Projects-Gamma-Ops": 19},
        )
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.sessions_borrowed == 1
    assert prov.sessions_home == 0
    assert prov.observed_events == 38
    assert prov.borrowed_events == 38
    assert prov.borrowed_homes == (
        "c--Projects-Beta",
        "c--Projects-Gamma-Ops",
    )


def test_unobserved_session_is_never_assumed_home(tmp_path):
    """Devin-CLI payloads omit transcript_path — the honest class is
    'unknowable', not a flattering 'home'."""
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        _write_session(writer, "s1", cwd=str(_PROJ), payloadless_events=5)
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.sessions_unobserved == 1
    assert prov.sessions_home == prov.sessions_borrowed == 0
    assert prov.observed_events == 0


def test_mixed_session_gets_its_own_count(tmp_path):
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer, "s1", cwd=str(_PROJ), homes={_PROJ_HOME: 2, "c--elsewhere": 1}
        )
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.sessions_mixed == 1
    assert prov.sessions_borrowed == 0
    # the foreign event still counts at event level
    assert prov.borrowed_events == 1
    assert prov.borrowed_homes == ("c--elsewhere",)


def test_cwd_mismatch_is_counted_separately(tmp_path):
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer, "s1", cwd="C:\\Somewhere\\Else", homes={_PROJ_HOME: 1}
        )
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.cwd_mismatch_sessions == 1
    assert prov.sessions_home == 1  # cwd anomaly doesn't change the home class


def test_known_homes_resolve_to_project_names(tmp_path):
    """A borrowed home that normalizes to a known project dir renders by name;
    anything else keeps its raw transcript dir name — both honest outputs."""
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer,
            "s1",
            cwd=str(_PROJ),
            homes={"c--Projects-Beta": 4, "c--unresolved-home": 2},
        )
    finally:
        writer.close()

    known = {provenance_key("C:\\Projects\\Beta"): "Beta"}
    prov = _prov(db, project_dir=_PROJ, known_homes=known)
    assert prov.sessions_borrowed == 1
    assert "Beta" in prov.borrowed_homes  # resolved
    assert "c--unresolved-home" in prov.borrowed_homes  # raw fallback


def test_session_with_zero_events_is_unobserved(tmp_path):
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        writer.insert_session(
            session_id="s-empty", project_slug="proj", source_dir=".", cwd=None
        )
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.sessions_total == 1
    assert prov.sessions_unobserved == 1
    assert prov.observed_events == 0


def test_payload_without_transcript_dir_does_not_count(tmp_path):
    """An event whose payload mentions transcript_path only as a bare filename
    or non-string contributes nothing — never guessed."""
    db = _make_project(tmp_path, "proj")
    writer = LedgerWriter(db)
    try:
        writer.insert_session(
            session_id="s1", project_slug="proj", source_dir=".", cwd=str(_PROJ)
        )
        writer.insert_event(
            session_id="s1",
            source_file="f.jsonl",
            source_offset=0,
            transcript_tier="session",
            record_type="pretooluse_hook",
            timestamp="2026-11-20T00:00:00Z",
            raw_payload={"transcript_path": "bare.jsonl"},
        )
        writer.insert_event(
            session_id="s1",
            source_file="f.jsonl",
            source_offset=1,
            transcript_tier="session",
            record_type="pretooluse_hook",
            timestamp="2026-11-20T00:00:00Z",
            raw_payload={"transcript_path": None},
        )
    finally:
        writer.close()

    prov = _prov(db, project_dir=_PROJ, known_homes=None)
    assert prov.sessions_unobserved == 1
    assert prov.observed_events == 0


# --- end-to-end through gather_one_ledger / analyze ---------------------------


def test_borrowed_ledger_renders_provenance_end_to_end(tmp_path):
    """The full path: fixture ledger at a real tmp project dir, borrowed-home
    session, analyze() -> rendered Provenance line."""
    proj = tmp_path / "Alpha"
    db = _make_project(tmp_path, "Alpha")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer,
            "s1",
            cwd=str(proj),
            homes={"c--Projects-Beta": 4},
        )
    finally:
        writer.close()

    result = analyze([tmp_path])
    prov = result.projects[0].provenance
    assert prov.sessions_borrowed == 1
    assert prov.borrowed_homes == ("c--Projects-Beta",)

    console = Console(record=True, width=160)
    render_analyze(result, console)
    text = console.export_text()
    assert "Provenance:" in text
    assert "borrowed" in text
    assert "c--Projects-Beta" in text


def test_forked_ledger_carries_provenance_in_coverage_facts(tmp_path):
    """The same row-level read as D28's coverage facts: a fork breaks lineage,
    not content, so 'where were sessions homed' stays answerable."""
    from shipgate.ledger.hashing import compute_row_hash
    from shipgate.ledger.writer import _EVENT_COLUMNS

    db = _make_project(tmp_path, "Alpha")
    writer = LedgerWriter(db)
    try:
        _write_session(
            writer,
            "s1",
            cwd=str(tmp_path / "Alpha"),
            homes={"c--Projects-Beta": 3},
        )
    finally:
        writer.close()

    conn = sqlite3.connect(db)
    try:
        tail = conn.execute(
            "SELECT row_hash FROM events ORDER BY rowid DESC LIMIT 1"
        ).fetchone()[0]
        for i in range(2):
            content = dict.fromkeys(_EVENT_COLUMNS)
            content.update(
                {
                    "session_id": "s1",
                    "source_file": "f.jsonl",
                    "source_offset": 500 + i,
                    "transcript_tier": "session",
                    "record_type": "fork_child",
                    "timestamp": "2026-11-20T00:02:00Z",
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

    result = analyze([tmp_path])
    assert len(result.failures) == 1
    facts = result.failures[0].coverage_facts
    assert facts is not None and facts.provenance is not None
    assert facts.provenance.sessions_borrowed == 1
    # unresolvable under tmp_path — the raw artifact is the honest label
    assert facts.provenance.borrowed_homes == ("c--Projects-Beta",)
