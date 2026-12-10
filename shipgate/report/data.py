"""Ship Report data-gathering (task 3.4, Phase 3) — pure functions that
read a project's ledger and return plain dataclasses. Deliberately separate from
`render.py` (the `rich`-based rendering) so a rendering/wording change never risks
changing what's actually true here, and so a future consumer (F1's merge-gate PR
comment, for instance) can reuse this layer without pulling in a terminal-rendering
dependency.

**Reads the MOST RECENTLY RECORDED evaluation — never re-runs
`shipgate.gate.orchestrator.evaluate_gate` live.** A live re-run could disagree with
what actually gated the session (flake, a code edit made since), and a Ship Report's
whole point is to be a receipt of what was decided — independently checkable via the
hash chain (`verify_receipt`, below) — not a fresh opinion recomputed at report time.

**Both requirements below, implemented here:**
(a) the ledger receipt (`gather_ledger_receipt` / `verify_receipt`) is a thin wrapper
around the already-tested `shipgate.ledger.integrity` verification primitives — no new
hashing scheme; (b) the blast-radius count is read the same way every session, whether
zero or not — `render.py` is the layer that renders the caveat, but the count itself
carries no "clean" framing here either, it's just `int`.

**Finding 7 fix (founder review, Session 015, a launch blocker): `verify_receipt` now
re-derives EVERY chained table, not just `verdicts`.** The original version of this
function called `verify_chain(conn, "verdicts")` only, while the banner
(`_latest_gate_evaluation`), the blast-radius count (`_blast_radius_count`), and the
token totals (`_token_totals`) are all read from `events` — a different table, outside
that check's range entirely. The founder demonstrated the consequence directly: drop
`events`' append-only trigger, edit a `gate_evaluation` event's stored payload from
`should_block=True` to `all_dispatchable_green=True`, leave `verdicts` untouched — the
banner renders GREEN, and `--verify` prints VERIFIED underneath it, because VERIFIED was
true of the one table it actually checked. Fixed by calling
`shipgate.ledger.integrity.verify_all_chains` (already built, already tested at task
1.2 — not new machinery, just the whole-ledger entry point instead of the single-table
one) so nothing this module reads to build a report is outside `--verify`'s range. The
wording changed to match: every VERIFIED/TAMPERED sentence now names "the entire ledger
hash chain (events, claims, verdicts)," not an unqualified "the chain," so the sentence
never claims more than what was actually re-derived — see `render.py`'s own Finding 7
note for the second half of this fix, the banner/claims cross-check that catches the
same attack even when `--verify` isn't passed at all.

**The gate-unavailable marker (Session 013's Finding 6), implemented here:**
`read_gate_unavailable_marker` reads `.shipgate/gate_unavailable.json` — the same marker
file and JSON shape `shipgate/hooks/stop.py` writes (Session 013). **Deliberately
duplicates the marker's relative path rather than importing it from
`shipgate.hooks.stop`** — that name is private to the hooks package by its own leading
underscore, the same boundary `shipgate.discipline.session`'s own docstring already
states and follows for `open_project_ledger`/`utc_now_iso`. Three lines, not worth
reaching across a private boundary for.

**Public (not `_`-prefixed) on purpose, unlike this module's other helpers:** reading
the marker does not require the ledger to be open at all — it's a plain sibling file —
which matters because `shipgate.cli`'s `report`/`status` commands need to read it even
when the ledger itself cannot be opened (a live instance of the exact scenario P12
exists for, discovered live while demonstrating this module: a corrupt ledger used to
crash the CLI into a bare traceback instead of reporting the P12 state a stranger
actually needs to see — see `shipgate/cli.py`'s `_open_ledger_or_report_p12`).

**Token counts, not dollar cost — a conscious, stated scope decision, not a silent
gap.** `shipgate/analyze/` is confirmed (by inspection, not assumption) to be an empty
stub package with no price table anywhere in the repo; "cost per verified outcome"
(report §8.1) needs task 1.6's price table, which does not exist. Rendering a dollar
figure here would mean inventing pricing machinery that is explicitly unbuilt Phase-1
scope. What IS true and already on every `events` row: real token counts. This module
reports those, honestly labelled as token counts, not cost — `render.py` states the gap
inline rather than fabricating or silently dropping the line.

Zero Claude-Code-specific imports — core-purity contract, `pyproject.toml`. Depends on
`shipgate.ledger` and `shipgate.verdicts` only.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from shipgate.ledger.condition_key import (
    condition_digest,
    entries_for_condition,
    is_refused_check_id,
)
from shipgate.ledger.integrity import ChainForkedError, ChainTamperedError, verify_all_chains
from shipgate.ledger.writer import LedgerWriter
from shipgate.verdicts import Verdict

#: Duplicated from `shipgate/hooks/stop.py` on purpose — see the module docstring's P12
#: paragraph for why this isn't imported instead.
_GATE_UNAVAILABLE_MARKER_RELPATH = Path(".shipgate") / "gate_unavailable.json"

#: Finding 7 fix — verdict classes `shipgate.gate.orchestrator` never marks
#: `advisory_only` (only `QUARANTINED_FLAKY`, and the `UNVERIFIED` it lifts back to, are
#: ever advisory — see that module's design decision 4). A claim carrying one of these
#: classes is always a real, counted, non-advisory outcome, so it can never legitimately
#: coexist with a stored `all_dispatchable_green=True` on the same session. Lives here
#: (not `render.py`) because this is a fact about the data, not a rendering choice —
#: both `render.py`'s banner and `shipgate.cli`'s exit code depend on it, and an exit
#: code is exactly the kind of "what's actually true" that a wording change must never
#: be able to move.
_INCOMPATIBLE_WITH_GREEN = frozenset(
    {
        Verdict.CONTRADICTED.value,
        Verdict.UNVERIFIED_VACUOUS.value,
        Verdict.TARGET_UNREACHABLE.value,
        Verdict.PENDING_RECHECK.value,
    }
)

#: Which ledger table the Ship Report's receipt is drawn from. `verdicts`, not `events`
#: or `claims` — it's the table a reader actually cares about ("what was decided"), and
#: the one `shipgate.ledger.integrity.verify_chain` already knows how to walk.
RECEIPT_TABLE = "verdicts"

_RECEIPT_ID_COLUMN = {"verdicts": "verdict_id", "claims": "claim_id", "events": "event_id"}


@dataclass(frozen=True)
class ClaimRow:
    """One claim from this session and its current verdict. `verdict is None` means
    the claim has no verdict row yet — the schema's own documented default
    (`Verdict.UNVERIFIED` conceptually, report §5.4) — reported as storage fact here,
    exactly like `LedgerWriter.current_verdict` does, not silently defaulted.

    `verdict_created_at` is when the *current* verdict row was written — for a
    retained verdict (orchestrator design decision 8) that timestamp can be older
    than this session: it is the moment the evidence was actually earned, which is
    exactly what makes a stale retained verdict visible (A4, 2026-11-29)."""

    claim_id: str
    text: str
    verdict: str | None
    evidence_tier: str | None
    reason: str
    verdict_created_at: str | None = None
    condition_ref: str | None = None


@dataclass(frozen=True)
class GateUnavailableInfo:
    """Session 013 / P12's marker, read as-is. `None` (not this dataclass) means no
    marker file exists — the gate has not failed to open its own ledger since the last
    time it healed, or ever."""

    consecutive_failures: int
    last_error: str
    first_seen: str
    last_seen: str
    exhausted: bool


@dataclass(frozen=True)
class LedgerReceipt:
    """P11(a): the checkable range. `first_id`/`last_id` are `None` only when the table
    has zero rows — a brand-new project's ledger before any verdict has ever been
    written; `render.py` states this plainly rather than printing a hash for nothing."""

    table: str
    first_id: int | None
    first_row_hash: str | None
    last_id: int | None
    last_row_hash: str | None


@dataclass(frozen=True)
class VerifyResult:
    """The outcome of actually re-deriving the chain (`shipgate report --verify`), not
    just reading stored hashes. `verified=True` with growth noted is a real, distinct
    outcome from `verified=True` with no growth — both are "not tampered," but they are
    different claims and `detail` says which one this is, never blurred into one word.

    `status` distinguishes the three failure/clean states for rendering: `"verified"`,
    `"forked"` (shared-parent concurrent-append anomaly — every row's hash and
    linkage verifies, but the chain is a tree, not a line; rendered FORKED, never
    TAMPERED — D18, Session 063+), `"tampered"` (a hash/linkage break)."""

    verified: bool
    detail: str
    status: str = "verified"


@dataclass(frozen=True)
class ReportInputScopeItem:
    """Finding 8: one rendered Ship Report input, where it comes from, and whether it
    falls inside `--verify`'s hash-chain re-derivation range. The enumeration is static
    (it describes the report's own architecture), but it is carried on the data object so
    rendering cannot accidentally omit it or invent a different list."""

    input_name: str
    source: str
    covered_by_verify: bool


#: Finding 8 systematic pass — every input rendered by the Ship Report, with its source
#: and whether `--verify` re-derives a hash chain for it. `covered_by_verify=True` means
#: the value is read from a table that `shipgate.ledger.integrity.verify_all_chains`
#: walks (`events`, `claims`, or `verdicts`). `covered_by_verify=False` means the value is
#: read from an unchained ledger table (`sessions`, `supersessions`) or from a plain file
#: outside the ledger (`.shipgate/gate_unavailable.json`). The visible report must say so.
REPORT_INPUT_SCOPE: tuple[ReportInputScopeItem, ...] = (
    ReportInputScopeItem("Session selection", "sessions table", False),
    ReportInputScopeItem("Claims", "claims table", True),
    ReportInputScopeItem("Claim verdicts", "verdicts table", True),
    ReportInputScopeItem("Latest gate evaluation", "events table", True),
    ReportInputScopeItem("Blast radius count", "events table", True),
    ReportInputScopeItem("Token totals", "events table", True),
    ReportInputScopeItem("Ledger receipt", "verdicts table", True),
    ReportInputScopeItem("Gate-unavailable marker", ".shipgate/gate_unavailable.json", False),
    ReportInputScopeItem("Correction log", "supersessions table", False),
)


@dataclass(frozen=True)
class ShipReportData:
    project_dir: Path
    session_id: str
    claims: list[ClaimRow]
    latest_gate_evaluation: dict | None
    gate_unavailable: GateUnavailableInfo | None
    blast_radius_count: int
    tokens_input: int
    tokens_output: int
    tokens_cache_read: int
    ledger_receipt: LedgerReceipt
    verification_scope: tuple[ReportInputScopeItem, ...]


def read_gate_unavailable_marker(project_dir: Path) -> GateUnavailableInfo | None:
    path = project_dir / _GATE_UNAVAILABLE_MARKER_RELPATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return GateUnavailableInfo(
        consecutive_failures=raw.get("consecutive_failures", 0),
        last_error=raw.get("last_error", ""),
        first_seen=raw.get("first_seen", ""),
        last_seen=raw.get("last_seen", ""),
        exhausted=bool(raw.get("exhausted", False)),
    )


def _latest_gate_evaluation(conn: sqlite3.Connection, session_id: str) -> dict | None:
    row = conn.execute(
        "SELECT raw_payload_redacted FROM events WHERE session_id = ? AND record_type = 'gate_evaluation' "
        "ORDER BY event_id DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    if row is None or row[0] is None:
        return None
    return json.loads(row[0])


def _claims_for_session(conn: sqlite3.Connection, session_id: str) -> list[ClaimRow]:
    """Each claim joined against its OWN latest verdict row (a correlated subquery, not
    a plain join against the whole `verdicts` table) — a claim with more than one
    verdict row over its history must not fan out into duplicate report rows."""
    rows = conn.execute(
        "SELECT c.claim_id, c.text, v.verdict, v.evidence_tier, v.reason, v.created_at, "
        "c.shipfile_condition_ref "
        "FROM claims c LEFT JOIN verdicts v ON v.verdict_id = ("
        "  SELECT verdict_id FROM verdicts WHERE claim_id = c.claim_id ORDER BY verdict_id DESC LIMIT 1"
        ") WHERE c.session_id = ? ORDER BY c.created_at, c.claim_id",
        (session_id,),
    ).fetchall()
    return [
        ClaimRow(
            claim_id=r[0],
            text=r[1],
            verdict=r[2],
            evidence_tier=r[3],
            reason=r[4] or "",
            verdict_created_at=r[5],
            condition_ref=r[6],
        )
        for r in rows
    ]


def _blast_radius_count(conn: sqlite3.Connection, session_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM events WHERE session_id = ? AND record_type = 'high_risk_change'",
        (session_id,),
    ).fetchone()
    return row[0]


def _token_totals(conn: sqlite3.Connection, session_id: str) -> tuple[int, int, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(tokens_input), 0), COALESCE(SUM(tokens_output), 0), "
        "COALESCE(SUM(tokens_cache_read), 0) FROM events WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    return row[0], row[1], row[2]


def gather_ledger_receipt(conn: sqlite3.Connection, table: str = RECEIPT_TABLE) -> LedgerReceipt:
    id_col = _RECEIPT_ID_COLUMN[table]
    first = conn.execute(f"SELECT {id_col}, row_hash FROM {table} ORDER BY rowid ASC LIMIT 1").fetchone()
    last = conn.execute(f"SELECT {id_col}, row_hash FROM {table} ORDER BY rowid DESC LIMIT 1").fetchone()
    return LedgerReceipt(
        table=table,
        first_id=first[0] if first else None,
        first_row_hash=first[1] if first else None,
        last_id=last[0] if last else None,
        last_row_hash=last[1] if last else None,
    )


_FORK_DETAIL_MAX_GROUPS = 5


def _fork_corroboration(conn: sqlite3.Connection, exc: ChainForkedError) -> str:
    """The *evidence* behind a fork report, not just the label (fleet ask A1,
    2026-11-29: 'the report output should say why it is safe, not just assert it').

    For each shared-parent group (bounded — a hostile or badly-broken ledger could
    carry thousands), names the children rows, who wrote them, when, and which
    branch survived — the details a reader can check to see *why* the anomaly reads
    as concurrent-append rather than forgery: honest forks carry sibling rows from
    different sessions and/or overlapping timestamps, and the surplus child ends up
    a leaf nothing else chains on. Also states the residual limit plainly: chain
    math verifies internal consistency, not insert provenance (the hash is unkeyed)
    — a forged sibling would surface as an *additional* fork group, so the group
    count and parent ids in this line are the things to compare run-to-run.
    """
    if not exc.fork_groups:
        return ""
    id_col = _RECEIPT_ID_COLUMN.get(exc.table)
    if id_col is None:
        return ""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({exc.table})")}
    sel_extra = [c for c in ("session_id", "timestamp") if c in cols]
    group_bits: list[str] = []
    for group in exc.fork_groups[:_FORK_DETAIL_MAX_GROUPS]:
        child_ids = list(group.child_row_ids)
        placeholders = ", ".join("?" for _ in child_ids)
        sel = f"{id_col}, row_hash" + (", " + ", ".join(sel_extra) if sel_extra else "")
        children = conn.execute(
            f"SELECT {sel} FROM {exc.table} WHERE {id_col} IN ({placeholders}) ORDER BY rowid",
            child_ids,
        ).fetchall()
        sessions = sorted({r[2] for r in children}) if "session_id" in sel_extra else []
        ts_idx = 3 if "session_id" in sel_extra and "timestamp" in sel_extra else (
            2 if "timestamp" in sel_extra else None
        )
        stamps = sorted({r[ts_idx] for r in children if r[ts_idx]}) if ts_idx is not None else []
        leaf_bits: list[str] = []
        for row in children:
            has_descendants = conn.execute(
                f"SELECT 1 FROM {exc.table} WHERE prev_row_hash = ? LIMIT 1", (row[1],)
            ).fetchone()
            leaf_bits.append(
                f"{id_col}={row[0]} ({'mainline — has descendants' if has_descendants else 'orphan leaf — nothing chains on it'})"
            )
        who = f" by {len(sessions)} distinct session(s)" if len(sessions) > 1 else ""
        when = f" at {stamps[0]}" if len(stamps) == 1 else (f" over {stamps[0]}..{stamps[-1]}" if stamps else "")
        group_bits.append(
            f"parent {id_col}={group.parent_row_id} -> children "
            f"{'; '.join(leaf_bits)}{who}{when}"
        )
    omitted = len(exc.fork_groups) - len(group_bits)
    suffix = f" (+{omitted} more group(s))" if omitted > 0 else ""
    return (
        ". Corroboration: "
        + " | ".join(group_bits)
        + suffix
        + ". Honest limits: the hash is unkeyed, so this verifies internal consistency, "
        "not insert provenance — a forged sibling appended later would appear as an "
        "*additional* fork group (compare group count and parent ids run-to-run), and "
        "deleting an orphan leaf leaves no dangling link. Editing an existing row, "
        "dropping a linked parent, or reordering still renders TAMPERED."
    )


def verify_receipt(conn: sqlite3.Connection, receipt: LedgerReceipt) -> VerifyResult:
    """P11(a)'s actual verification work — `shipgate report --verify`.

    **Finding 7 fix:** re-derives the ENTIRE ledger's hash chain — `events`, `claims`,
    AND `verdicts` (`shipgate.ledger.integrity.verify_all_chains`, already built,
    already tested; no new hashing scheme, no new subsystem) — not just the table
    `receipt` happens to be drawn from. The banner, blast-radius count, and token totals
    are all read from `events`; checking only `verdicts` left every one of those numbers
    outside what `--verify` could actually attest to. If `verify_all_chains` doesn't
    raise, every row in every chained table has already been proven to match its
    recomputed hash — so a mismatch in the receipt-row check below can only mean the
    embedded row itself no longer exists at that id, never a value that silently drifted
    without the chain noticing.
    """
    if receipt.last_id is None:
        return VerifyResult(True, f"no {receipt.table} rows exist yet — nothing to verify, honestly reported")

    try:
        verify_all_chains(conn)
    except ChainForkedError as exc:
        # Subclass check first — a fork is not tampering: every row's hash and
        # linkage verifies, but the chain is a tree, not the single line the
        # receipt attests to. Not verified, but distinctly not TAMPERED either.
        return VerifyResult(
            False,
            f"fork anomaly, not tampering: {exc}{_fork_corroboration(conn, exc)}",
            status="forked",
        )
    except ChainTamperedError as exc:
        return VerifyResult(False, str(exc), status="tampered")

    id_col = _RECEIPT_ID_COLUMN[receipt.table]
    row = conn.execute(f"SELECT row_hash FROM {receipt.table} WHERE {id_col} = ?", (receipt.last_id,)).fetchone()
    if row is None or row[0] != receipt.last_row_hash:
        return VerifyResult(
            False,
            f"the row this report's range ends at ({id_col}={receipt.last_id}) no longer matches what was "
            "embedded — the receipt does not match the current ledger",
            status="tampered",
        )

    current = gather_ledger_receipt(conn, receipt.table)
    if current.last_id is not None and current.last_id > receipt.last_id:
        grown_by = current.last_id - receipt.last_id
        return VerifyResult(
            True,
            f"entire ledger hash chain (events, claims, verdicts) intact; the embedded {receipt.table} "
            f"range matches exactly; {grown_by} newer {receipt.table} row(s) have been recorded since "
            "this report was generated",
        )
    return VerifyResult(
        True,
        f"entire ledger hash chain (events, claims, verdicts) intact; the embedded {receipt.table} range "
        "matches the ledger exactly, unchanged",
    )


@dataclass(frozen=True)
class RetainedEvidence:
    """One dispatchable condition whose current verdict the latest evaluation
    *retained* rather than re-observed (orchestrator design decision 8). A retained
    verdict is real evidence — it prevents a false red on an unobservable recheck —
    but it is stale by construction: `earned_at`/`age_days` say how stale, which is
    the visibility the A4 fleet finding (2026-11-29) asked for —
    'retention is not verification' must be visible, not just true. `age_days` is
    `None` when the verdict timestamp can't be parsed (a display gap, never a crash)."""

    condition_id: str
    verdict: str | None
    earned_at: str | None
    age_days: int | None


def retained_evidence(data: ShipReportData, now: datetime | None = None) -> list[RetainedEvidence]:
    """The dispatchable conditions the latest evaluation carried on retained
    verdicts — `verdict_retained=True` in the stored `gate_evaluation` payload —
    joined to each claim's current verdict timestamp so the caller can say *how old*
    the retained evidence is, not just that it exists. Returns [] when the latest
    evaluation re-observed everything (the ordinary case)."""
    evaluation = data.latest_gate_evaluation
    if not evaluation:
        return []
    earned_by_ref = {c.condition_ref: (c.verdict, c.verdict_created_at) for c in data.claims}
    earned_by_digest = {
        condition_digest(ref): earned for ref, earned in earned_by_ref.items() if ref is not None
    }
    if now is None:
        now = datetime.now(UTC)
    out: list[RetainedEvidence] = []
    for cond in evaluation.get("conditions", []):
        if not cond.get("dispatchable") or not cond.get("verdict_retained"):
            continue
        if "id_digest" in cond:
            verdict, earned_at = earned_by_digest.get(cond["id_digest"], (None, None))
        else:  # written before D45
            verdict, earned_at = earned_by_ref.get(cond["id"], (None, None))
        age_days: int | None = None
        if earned_at:
            try:
                earned = datetime.fromisoformat(earned_at)
                age_days = (now - earned).days
            except ValueError:
                age_days = None
        out.append(
            RetainedEvidence(
                condition_id=cond["id"],
                verdict=verdict or cond.get("verdict"),
                earned_at=earned_at,
                age_days=age_days,
            )
        )
    return out


def find_green_inconsistency(data: ShipReportData) -> ClaimRow | None:
    """Finding 7 fix: `None` means the stored evaluation and the claims table agree (the
    ordinary case, including a genuine green). A non-`None` `ClaimRow` means the stored
    `gate_evaluation` event says `all_dispatchable_green=True` while this claim's own
    current verdict is one `_INCOMPATIBLE_WITH_GREEN` says can never be true at the same
    time — the two facts this report is built from disagree, and neither `render.py`'s
    banner nor `shipgate.cli`'s exit code may report GREEN in that state. Returns the
    first disagreeing claim found (deterministic claim ordering, `_claims_for_session`'s
    own `ORDER BY`), not every one — one is enough to prove the report cannot be trusted
    as printed; `--verify` is what names the exact tampered row."""
    evaluation = data.latest_gate_evaluation
    if evaluation is None or not evaluation.get("all_dispatchable_green"):
        return None
    return next((c for c in data.claims if c.verdict in _INCOMPATIBLE_WITH_GREEN), None)


def _without_refused_passes(claims: list[ClaimRow], evaluation: dict | None) -> list[ClaimRow]:
    """D41: where the latest evaluation refused to count an earlier pass, the claim row
    shows that attempt's own result, not the older `verified` row still on record."""
    entries = (evaluation or {}).get("conditions", [])
    shown: list[ClaimRow] = []
    for claim in claims:
        matched = entries_for_condition(entries, claim.condition_ref) if claim.condition_ref else []
        attempt = next((e for e in matched if e.get("kept_verdict_refused") is True), None)
        if attempt is not None:
            claim = replace(
                claim, verdict=attempt["verdict"], evidence_tier=None,
                reason=attempt["reason"], verdict_created_at=None,
            )
        shown.append(claim)
    return shown


def _hide_refused_names(claims: list[ClaimRow]) -> list[ClaimRow]:
    """D55: a claim recorded under a name that holds a secret (a ledger written before
    this rule) is shown without the name and never as a pass. The row itself is not
    touched: the ledger is append-only."""
    shown: list[ClaimRow] = []
    for number, claim in enumerate(claims, start=1):
        if claim.condition_ref and is_refused_check_id(claim.condition_ref):
            hidden = f"check with a refused name (claim {number}, recorded earlier)"
            claim = replace(
                claim, claim_id=hidden, text=hidden, condition_ref=None, evidence_tier=None,
                verdict=Verdict.UNVERIFIED.value, verdict_created_at=None,
                reason="rename the check: its name looks like it holds a secret",
            )
        shown.append(claim)
    return shown


def gather_report_data(project_dir: Path, writer: LedgerWriter, session_id: str) -> ShipReportData:
    conn = writer.connection
    tokens_input, tokens_output, tokens_cache_read = _token_totals(conn, session_id)
    evaluation = _latest_gate_evaluation(conn, session_id)
    return ShipReportData(
        project_dir=project_dir,
        session_id=session_id,
        claims=_hide_refused_names(_without_refused_passes(_claims_for_session(conn, session_id), evaluation)),
        latest_gate_evaluation=evaluation,
        gate_unavailable=read_gate_unavailable_marker(project_dir),
        blast_radius_count=_blast_radius_count(conn, session_id),
        tokens_input=tokens_input,
        tokens_output=tokens_output,
        tokens_cache_read=tokens_cache_read,
        ledger_receipt=gather_ledger_receipt(conn),
        verification_scope=REPORT_INPUT_SCOPE,
    )


__all__ = [
    "RECEIPT_TABLE",
    "REPORT_INPUT_SCOPE",
    "ClaimRow",
    "GateUnavailableInfo",
    "LedgerReceipt",
    "ReportInputScopeItem",
    "RetainedEvidence",
    "ShipReportData",
    "VerifyResult",
    "find_green_inconsistency",
    "gather_ledger_receipt",
    "gather_report_data",
    "read_gate_unavailable_marker",
    "retained_evidence",
    "verify_receipt",
]
