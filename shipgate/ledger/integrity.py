"""Hash-chain verification (Task 1.2 done-condition: "alter one row → chain
verification fails and names the row — `runtime-verified`, output pasted").

Walks a chained table (`events`, `claims`, or `verdicts` — see `hashing.py` for which
tables are chained and why) in SQLite `rowid` order and recomputes each row's hash from
its stored content, comparing against what's stored. The first mismatch — either the
row's own `row_hash` not matching its recomputed value, or its `prev_row_hash` not
matching the previous row's `row_hash` — is reported by the table's own id column
(`event_id` / `claim_id` / `verdict_id`), not by `rowid`, so the report names the row
the way a human (or a Ship Report) would refer to it.

This is what catches tampering the append-only triggers (`schema.py`) don't: a write
that bypasses SQLite entirely (direct file editing, a connection with triggers
disabled, `PRAGMA writable_schema`). The triggers are the first line of defense against
an ordinary `UPDATE`/`DELETE`; this is the second line against out-of-band tampering.

**Fork vs. tamper (D18, Session 063+).** Before this fix, `verify_chain` walked rows
in strict `rowid` order and required each row's `prev_row_hash` to equal the
*immediately preceding* row's `row_hash`. That made an ordinary concurrent-append
fork — two writers reading the same tail and each appending a sibling child — report
as `ChainTamperedError`, crying wolf at fleet scale (65 shared-parent fork groups
across 10 ledgers, all rendered TAMPERED). A fork is now classified on what actually
holds, not on insertion-order linearity:

- **fork** — every row's `row_hash` recomputes correctly from its own stored content
  and `prev_row_hash`, and every non-`NULL` `prev_row_hash` resolves to a real,
  earlier-inserted row. The chain is then a valid *tree* (siblings share a parent),
  just not a single line. `ChainForkedError` (a `ChainTamperedError` subclass, so
  any `except ChainTamperedError` caller still treats a fork as not-verified rather
  than silently passing it) reports it as a fork, and `analyze` renders `FORKED`
  distinctly from `TAMPERED`. A fork is an anomaly worth surfacing — ordering is
  ambiguous — but nothing is forged.
- **tamper** — any of: a row's `row_hash` not matching its recomputed content;
  a non-`NULL` `prev_row_hash` matching *no* row in the table (missing parent —
  deleted or forged); or `prev_row_hash` resolving to a row inserted *later*
  (rowid ordering violated — no honest append can produce that). Still
  `ChainTamperedError`, still names the row.

**Counting convention, frozen for fleet reporting (D18).** Three distinct numbers,
named so the fleet baseline stays interpretable:

- *shared-parent groups* — `GROUP BY prev_row_hash HAVING COUNT(*) > 1` (`NULL`
  prev included as a parent key — multiple genesis rows are a fork at the root).
  The number of fork *points*.
- *surplus children* — `Σ(group_size − 1)` over those groups: rows that are
  "extra" children of a shared parent. **This is the frozen "fork" count** — the
  fleet baseline is **65 across 10 ledgers** (Session 052/053 recount; the
  per-ledger figures are surplus counts, e.g. one ledger: 38 across 36 groups).
- *walk anomalies* — rows whose `prev_row_hash` does not equal the *immediately
  preceding* `rowid` row's `row_hash` — the count a strict rowid-linear walk
  flags. Always ≥ surplus children: an interleaved continuation row on the
  "losing" branch breaks the walk too even though it isn't itself a surplus
  child. The fleet baseline: **69 across the same 10 ledgers.**

Zero Claude-Code-specific imports — core-purity contract, `pyproject.toml`.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from .hashing import CHAINED_TABLES, ID_COLUMN, compute_row_hash


class UnchainedTableError(ValueError):
    """Raised if `verify_chain` is asked to verify a table that isn't chained."""


@dataclass
class ChainTamperedError(ValueError):
    """Raised by `verify_chain` on the first broken link. Names the row via the
    table's own id column, per the done-condition."""

    table: str
    id_column: str
    row_id: object
    reason: str

    def __str__(self) -> str:
        return (
            f"hash chain broken in {self.table!r} at {self.id_column}={self.row_id!r}: "
            f"{self.reason}"
        )


@dataclass
class ChainForkedError(ChainTamperedError):
    """Raised by `verify_chain` when a chained table is not a single line but a valid
    tree: every row verifies, yet one or more parents have multiple children. A
    `ChainTamperedError` subclass deliberately — an un-updated caller must still
    treat a fork as "not verified," never as silently clean; `row_id` names the
    shared parent of the first fork group (the fork *point*, not a child)."""

    fork_groups: tuple[ForkGroup, ...] = ()

    def __str__(self) -> str:
        return (
            f"hash chain forked in {self.table!r} at {self.id_column}={self.row_id!r}: "
            f"{self.reason}"
        )


@dataclass(frozen=True)
class ForkGroup:
    """One shared-parent group: `child_row_ids` (in insertion order) all declare the
    same `prev_row_hash`. `parent_row_hash`/`parent_row_id` are `None` when the
    shared parent is the chain's empty root — multiple genesis rows, a fork at the
    root."""

    parent_row_hash: str | None
    parent_row_id: object | None
    child_row_ids: tuple


@dataclass(frozen=True)
class ChainInspection:
    """The full picture for one chained table: `status` is `"tampered"` (at least one
    row fails content-hash or linkage — `tampered` names the first such row, in
    `rowid` order), `"forked"` (every row verifies but shared-parent groups exist),
    or `"intact"` (a single unbroken line). Tamper outranks fork by design: a table
    that is both reports the tamper — `fork_groups` is only populated for tables
    whose content and linkage are all valid."""

    table: str
    status: str
    tampered: ChainTamperedError | None = None
    fork_groups: tuple[ForkGroup, ...] = field(default_factory=tuple)
    walk_anomaly_count: int = 0

    @property
    def fork_count(self) -> int:
        """Surplus children — `Σ(group_size − 1)`, the frozen fleet "fork" counting
        convention (baseline 65 across 10 ledgers)."""
        return sum(len(group.child_row_ids) - 1 for group in self.fork_groups)

    @property
    def walk_anomalies(self) -> int:
        """Rows a strict `rowid`-linear walk would flag — the frozen convention's
        second number (baseline 69; ≥ `fork_count`, because interleaved
        continuation rows on a losing branch also break the linear walk)."""
        return self.walk_anomaly_count


def _content_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Every column except the id column, `row_hash`, and `prev_row_hash` — the same
    set `writer.py` hashed at insert time, in the table's declared order (irrelevant
    for the hash itself, since `hashing.canonical_json` sorts keys, but kept consistent
    for readability)."""
    id_col = ID_COLUMN[table]
    cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [row[1] for row in cols if row[1] not in (id_col, "row_hash", "prev_row_hash")]


def inspect_chain(conn: sqlite3.Connection, table: str) -> ChainInspection:
    """Inspect `table`'s hash chain without raising on the outcome — classifies it
    `intact` / `forked` / `tampered` per the module docstring's taxonomy.

    Per-row checks run in `rowid` order, tamper first: every row's `row_hash` is
    recomputed from its stored `prev_row_hash` and content (content altered after
    write → tamper, naming the row), and every non-`NULL` `prev_row_hash` must
    resolve to a real, earlier-inserted row's `row_hash` (missing parent → tamper;
    parent appearing later in insertion order → tamper — no honest append can write
    either shape). Only if every row passes does fork classification run:
    `prev_row_hash` groups with more than one child are shared-parent fork groups.
    """
    if table not in CHAINED_TABLES:
        raise UnchainedTableError(f"{table!r} is not a chained table; chained tables are {CHAINED_TABLES}")

    id_col = ID_COLUMN[table]
    content_cols = _content_columns(conn, table)
    select_cols = ", ".join(["rowid", id_col, "row_hash", "prev_row_hash", *content_cols])
    rows = conn.execute(f"SELECT {select_cols} FROM {table} ORDER BY rowid").fetchall()

    # row_hash -> (earliest rowid, row id). Earliest wins: a duplicated row_hash
    # (two identical-content rows — possible in principle, never produced by the
    # writer in practice) resolves references leniently to the earlier instance,
    # the only interpretation consistent with honest appends.
    hash_to_row: dict[str, tuple[int, object]] = {}
    for row in rows:
        rowid, row_id, row_hash = row[0], row[1], row[2]
        if row_hash is not None and row_hash not in hash_to_row:
            hash_to_row[row_hash] = (rowid, row_id)

    # Strict rowid-linear walk anomalies — the metric the pre-fix walk effectively
    # flagged: every row whose prev_row_hash is not the immediately preceding
    # row's row_hash (the first row expects NULL; anything else is an anomaly).
    # Computed for every table (intact, forked, tampered alike) so the number is
    # always meaningful, not just in the fork path.
    walk_anomalies = 0
    expected_prev: str | None = None
    for row in rows:
        if row[3] != expected_prev:
            walk_anomalies += 1
        expected_prev = row[2]

    children_by_parent: dict[str | None, list[object]] = defaultdict(list)
    for row in rows:
        rowid, row_id = row[0], row[1]
        stored_row_hash = row[2]
        stored_prev_hash = row[3]
        content = dict(zip(content_cols, row[4:], strict=True))

        if stored_prev_hash is not None:
            parent = hash_to_row.get(stored_prev_hash)
            if parent is None:
                return ChainInspection(
                    table=table,
                    status="tampered",
                    walk_anomaly_count=walk_anomalies,
                    tampered=ChainTamperedError(
                        table=table,
                        id_column=id_col,
                        row_id=row_id,
                        reason=(
                            f"stored prev_row_hash {stored_prev_hash!r} matches no "
                            "row's row_hash in this table — the parent row is "
                            "missing (deleted, or the link was forged)"
                        ),
                    ),
                )
            if parent[0] >= rowid:
                return ChainInspection(
                    table=table,
                    status="tampered",
                    walk_anomaly_count=walk_anomalies,
                    tampered=ChainTamperedError(
                        table=table,
                        id_column=id_col,
                        row_id=row_id,
                        reason=(
                            f"stored prev_row_hash points to {id_col}={parent[1]!r}, "
                            "which appears later in insertion order — append order "
                            "violated; no honest writer can produce this linkage"
                        ),
                    ),
                )
            children_by_parent[stored_prev_hash].append(row_id)
        else:
            children_by_parent[None].append(row_id)

        recomputed = compute_row_hash(stored_prev_hash, content)
        if recomputed != stored_row_hash:
            return ChainInspection(
                table=table,
                status="tampered",
                walk_anomaly_count=walk_anomalies,
                tampered=ChainTamperedError(
                    table=table,
                    id_column=id_col,
                    row_id=row_id,
                    reason=(
                        f"stored row_hash {stored_row_hash!r} does not match the hash "
                        f"recomputed from this row's current content ({recomputed!r}) — "
                        "the row's content was altered after it was written"
                    ),
                ),
            )

    fork_groups = tuple(
        ForkGroup(
            parent_row_hash=parent_hash,
            parent_row_id=hash_to_row[parent_hash][1] if parent_hash is not None else None,
            child_row_ids=tuple(child_ids),
        )
        for parent_hash, child_ids in children_by_parent.items()
        if len(child_ids) > 1
    )
    return ChainInspection(
        table=table,
        status="forked" if fork_groups else "intact",
        fork_groups=fork_groups,
        walk_anomaly_count=walk_anomalies,
    )


def inspect_all_chains(conn: sqlite3.Connection) -> list[ChainInspection]:
    """`inspect_chain` for every chained table, in `CHAINED_TABLES` order —
    non-raising; each table's own classification is reported independently."""
    return [inspect_chain(conn, table) for table in CHAINED_TABLES]


def verify_chain(conn: sqlite3.Connection, table: str) -> None:
    """Verify `table`'s hash chain from the first row to the last.

    Returns `None` (silently) only if the chain is intact — a single unbroken line.
    Raises `ChainTamperedError` on the first tampered row, `ChainForkedError` (a
    `ChainTamperedError` subclass) if every row verifies but the chain is a tree
    rather than a line. Raises `UnchainedTableError` if `table` isn't one of the
    chained tables at all.
    """
    inspection = inspect_chain(conn, table)
    if inspection.status == "tampered":
        raise inspection.tampered
    if inspection.status == "forked":
        first = inspection.fork_groups[0]
        raise ChainForkedError(
            table=table,
            id_column=ID_COLUMN[table],
            row_id=first.parent_row_id,
            reason=(
                f"{len(inspection.fork_groups)} shared-parent group(s), "
                f"{inspection.fork_count} surplus child row(s), "
                f"{inspection.walk_anomalies} walk anomalie(s); every row's hash "
                "and linkage verifies — a concurrent-append anomaly, not tampering"
            ),
            fork_groups=inspection.fork_groups,
        )


def verify_all_chains(conn: sqlite3.Connection) -> None:
    """Verify every chained table. Raises on the first tampered or forked table
    found (in `CHAINED_TABLES` order); returns `None` only if all are intact."""
    for table in CHAINED_TABLES:
        verify_chain(conn, table)
