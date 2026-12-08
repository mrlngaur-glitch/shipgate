"""`shipgate analyze` — read-only cross-project ledger aggregation.

**Founder-authorized scope addition**, not part of the original Launch Month plan --
authorized directly by the founder as a read-only, cross-project reporting layer over
ledgers this project already writes, not built silently as if it had always been in
scope.

Reads OTHER projects' own `.shipgate/ledger.db` files — ledgers this process did not
write and never opens for write. Every project's ledger stays sealed and independently
hash-chained; there is no central database, no writer, and this module creates nothing
(hard constraint 1). "Read-only" is enforced structurally, not by writer-method
discipline alone: `open_ledger_readonly` connects via a SQLite `mode=ro` URI, which
SQLite itself refuses to accept a write through — see that function's own docstring, and
`tests/unit/test_analyze.py`'s mtime-and-hash-unchanged regression, which is what this
module's hard constraint 1 is actually proven against, not just asserted.

**Every ledger found is independently hash-chain-verified before anything is read from
it for real** (`shipgate.ledger.integrity.verify_all_chains`, already built, already
tested — no new hashing scheme). A tampered or unreadable ledger is reported as its own
`LedgerFailure`, never silently skipped and never folded into the aggregate totals (hard
constraint 2) — `analyze()`'s own return shape (`projects` and `failures` as two
separate lists) makes accidentally merging the two a type error, not just a discipline
a future call site has to remember. The one bounded exception (D28, founder-ruled
2026-11-11): a *forked* ledger — where every row's hash verifies and only lineage is
broken — also gets a coverage-only row read, so its hook evidence can still be
classified; rendered explicitly as "row-level read, not aggregate-verified," never
promoted into `projects` or any total. Tampered ledgers are never read past the
failure itself: a fabricated row could fabricate coverage, the unsafe direction.

**The vacuous-pass rule applies here too** (hard constraint 3): `AnalyzeResult.is_vacuous`
is `True` when no ledger was found under any given root at all. A ledger that was found,
opened, and verified but has zero sessions recorded is reported honestly as zero, not
hidden — but it does not by itself make the WHOLE run vacuous the way finding nothing at
all does; `render.py` states each empty project's own "nothing recorded yet" plainly
rather than blending a real zero into a summary table that could be misread as clean.

**Never reads `raw_payload_redacted` for display, only to extract the few fields it has
no structured column for** (hard constraint 4): the `should_block` /
`all_dispatchable_green` / `exhausted` booleans on `gate_evaluation` events, and — for
session-provenance classification only (D31, founder-ratified 2026-11-22) — the parent
directory *name* of `transcript_path`, the client's marker for which project a session
is homed at; no structured column carries it (`sessions.source_dir` is `"."` for live
hook rows). Verdict reasons come from `verdicts.reason`, a first-class column, not from
parsing payload JSON. Nothing in this module ever prints, logs, or returns the payload
text itself — the provenance read returns a directory name, never payload content.

No writer, no daemon, no network — the only I/O is read-only SQLite queries against
the named ledgers, plus the read-only coverage scan in `coverage.py` (filesystem
marker checks + agent-client log reads — D23/D27, 2026-11-10: the complement that
keeps "quiet" from ever masquerading as "covered"), plus the D25 stray-ledger walk
(2026-11-11): a pruned recursive filesystem scan for `.shipgate/ledger.db` files
outside declared project locations, each verified with this same read-only
machinery and reported in its own section — never aggregated into project totals,
because each one is a valid ledger for a session root the model doesn't list and
merging them would conflate distinct session roots.

Not part of the `import-linter` core-purity contract (that covers `ledger`/`gate`/
`verdicts`/`shipfile` only), but written to the same standard anyway: depends on
`shipgate.ledger` and `shipgate.verdicts` only, zero Claude-Code-specific imports.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from shipgate.ledger.integrity import ChainForkedError, ChainTamperedError, verify_all_chains
from shipgate.verdicts import ALL_VERDICTS, Verdict

from .coverage import (
    HOOK_SOURCED_RECORD_TYPES,
    CoverageGap,
    HookCoverageFacts,
    SessionProvenance,
    UnrecordablePathScan,
    _iter_project_candidates,
    detect_unrecordable_agent_paths,
    discover_coverage_gaps,
    provenance_key,
    transcript_home_dirname,
)

#: Verdict classes that can never legitimately coexist with a green gate — the same
#: semantics as `shipgate.report.data`'s own `_INCOMPATIBLE_WITH_GREEN`, kept as a
#: separate, analyze-local copy rather than importing a private name across a package
#: boundary (the same convention `shipgate.report.data` itself follows for
#: `_GATE_UNAVAILABLE_MARKER_RELPATH`). `QUARANTINED_FLAKY` is deliberately excluded —
#: advisory-only by design (`CLAUDE.md` §3.6), never a real failure signal — and so is
#: `UNVERIFIED`, the default "no evidence either way" state, not itself a failure.
FAILURE_VERDICT_CLASSES: frozenset[str] = frozenset(
    {
        Verdict.CONTRADICTED.value,
        Verdict.UNVERIFIED_VACUOUS.value,
        Verdict.TARGET_UNREACHABLE.value,
        Verdict.PENDING_RECHECK.value,
    }
)


@dataclass(frozen=True)
class TokenMetric:
    """One token counter (input / output / cache-read) — `total` alone is not the whole
    claim. Founder finding: `events.tokens_input`/`tokens_output`/`tokens_cache_read`
    are `NULL` on every event this codebase has ever written — grepped, not assumed:
    none of the 8 `insert_event` call sites in `shipgate/hooks/` or `shipgate/gate/`
    passes a token count; that data doesn't exist yet (a future transcript-ingest task,
    not built). Rendering `0` there reads as "measured, and it was zero" — the exact
    vacuous-pass shape hard constraint 3 exists to catch, just at the per-metric level
    instead of the whole-command level. `recorded` is `True` only if at least one event
    actually carried a non-`NULL` value for this counter; `total` is the real sum over
    whatever *was* recorded, honest either way — `render.py` is what decides how to
    word the difference, this dataclass only carries the fact."""

    total: int
    recorded: bool


@dataclass(frozen=True)
class VerdictReasonCount:
    """One (verdict class, reason text) pair and how many times it was recorded.
    Grouped, not listed — per the founder's own framing: "grouping identical reasons
    and counting them matters more than listing them.\""""

    verdict: str
    reason: str
    count: int


@dataclass(frozen=True)
class ProjectStats:
    """One successfully-read, hash-chain-verified project ledger.

    `looks_synthetic` — see `_looks_synthetic`'s own docstring for the rule and why it
    exists (founder-found defect: a perf-testing fixture with 2000 fabricated sessions,
    all sharing one identical timestamp, rendered as an ordinary "100% green" project —
    exactly the statistics-integrity failure this product exists to prevent, one layer
    up from the ledger it's built to audit)."""

    ledger_path: Path
    project_slug: str
    session_count: int
    events_by_record_type: dict[str, int]
    claim_count: int
    verdicts_by_class: dict[str, int]  # all 7 keys always present, zero-filled
    tokens_input: TokenMetric
    tokens_output: TokenMetric
    tokens_cache_read: TokenMetric
    first_activity: str | None
    last_activity: str | None
    gate_evaluations_total: int
    gate_evaluations_green: int
    looks_synthetic: bool
    failure_reason_counts: list[VerdictReasonCount] = field(default_factory=list)
    # D41: not-green attempts that refused to count an earlier pass. Those write no
    # verdict row, so `failure_reason_counts` alone would not explain them.
    gate_evaluations_pass_refused: int = 0
    # D5 (2026-11-10): supersession-marked rows, surfaced explicitly — the raw counts
    # above still include them (nothing is deleted), but verdict inputs
    # (`_gate_evaluations`) exclude them. Reported, never silently subtracted, so a
    # filtered baseline can never be mistaken for "the rows were never there."
    superseded_events: int = 0
    superseded_sessions: int = 0
    # D28 (2026-11-11): the raw facts the tri-state hook-coverage class
    # (`coverage.classify_hook_coverage`) is computed from — how many events only
    # a client-fired hook process could have written, and when the last one
    # landed. `last_activity` above stays the all-types window; this field is the
    # hook-channel-specific one, so "CLI declares still arriving while hooks are
    # dead" is visible instead of being flattened into one recency number.
    hook_event_count: int = 0
    last_hook_activity: str | None = None
    # D31 (2026-11-22): the borrowed-cwd lens — where this ledger's sessions were
    # actually homed (see `SessionProvenance` in coverage.py). `None` only if the
    # read itself failed; a ledger with zero sessions still carries a real
    # `SessionProvenance` (sessions_total=0) — an honest zero, not an absence.
    provenance: SessionProvenance | None = None


@dataclass(frozen=True)
class LedgerFailure:
    """A ledger that was FOUND but could not be trusted or read — reported separately,
    on its own, never folded into `ProjectStats` totals (hard constraint 2)."""

    ledger_path: Path
    project_slug: str
    kind: str  # "tampered" | "forked" | "unreadable" — "forked" is a shared-parent
    # concurrency anomaly (every row's hash/linkage verifies), distinctly NOT
    # tampering; still excluded from the aggregate totals like any untrusted ledger.
    detail: str
    # D28 (2026-11-11, founder-ruled): for kind == "forked" only, the coverage-only
    # row read — a fork breaks lineage, not content, so "does a hook-sourced row
    # exist, and when" stays answerable at row level. `None` for tampered (a
    # fabricated row could fabricate a live label) and unreadable ledgers. The
    # failure stays a failure: this never promotes the ledger into `projects` or
    # any aggregate; render labels it explicitly "row-level read, not
    # aggregate-verified".
    coverage_facts: HookCoverageFacts | None = None


@dataclass(frozen=True)
class AnalyzeResult:
    roots: list[Path]
    projects: list[ProjectStats]
    failures: list[LedgerFailure]
    # D23/D27 (2026-11-10): the coverage complement — what no ledger can contain.
    # `coverage_gaps` = project-shaped dirs under the roots with no ledger at all
    # (enrolled-but-never-recorded, or wholly unenrolled — a hole found live).
    # `unrecordable_path_scan` = client-log evidence of work paths hooks cannot see
    # (Devin's local-tools bridge — D27). Both are advisory: they never change exit
    # codes or totals, they exist so silence can no longer masquerade as coverage.
    coverage_gaps: list[CoverageGap] = field(default_factory=list)
    unrecordable_path_scan: UnrecordablePathScan | None = None
    # D25 (2026-11-11): ledgers found under the roots but NOT at a declared project
    # location — `.shipgate/ledger.db` files rooted at whatever `cwd` a payload
    # carried (subdirs, worktrees, log/audit/inbox dirs). Verified with the same
    # read-only machinery as project ledgers, rendered in their own section, and
    # structurally never aggregated: they live in a separate list, so folding them
    # into `projects` is a type error, not a discipline a call site must remember —
    # the same shape `projects`/`failures` already uses for hard constraint 2.
    strays: list[StrayLedger] = field(default_factory=list)

    @property
    def is_vacuous(self) -> bool:
        """`True` only when nothing at all was found under any given root — no ledger
        file, tampered or not, readable or not, at a declared location or a stray
        one. Finding ledgers that turn out to be tampered/unreadable is NOT vacuous
        (something real was observed, even if it's bad news); neither is finding
        only stray ledgers (real evidence, just outside the declared model).
        Finding a genuinely empty-but-healthy project is reported honestly
        per-project by `render.py`, not collapsed into this flag."""
        return not self.projects and not self.failures and not self.strays


def discover_ledgers(roots: list[Path]) -> list[Path]:
    """`<root>/.shipgate/ledger.db` (the root IS the project) plus
    `<root>/*/.shipgate/ledger.db` (the root's immediate subdirectories are projects)
    for every root given, deduplicated (the same resolved path found under two
    different `--roots` values, or matched by both patterns, counts once) and sorted
    for deterministic output.

    **Founder-found defect, fixed:** the original version only matched subdirectories
    of a root, never the root's own ledger — so `--roots <single-project-dir>`, the
    single most obvious first invocation a user would try, returned nothing at all.
    Reproduced directly: `shipgate analyze --roots "<a real single-project checkout>"`
    rendered the vacuous-pass message even though that checkout's own
    `.shipgate/ledger.db` existed and had real, non-empty content.

    A root that doesn't exist is silently skipped at this layer — an empty glob is not
    an error here; `AnalyzeResult.is_vacuous` is what applies the vacuous-pass rule to
    the final zero-ledgers-found case, once across all roots together, not per root."""
    found: set[Path] = set()
    for raw_root in roots:
        root = Path(raw_root)
        if not root.is_dir():
            continue
        direct = root / ".shipgate" / "ledger.db"
        if direct.is_file():
            found.add(direct.resolve())
        for candidate in root.glob("*/.shipgate/ledger.db"):
            if candidate.is_file():
                found.add(candidate.resolve())
    return sorted(found)


# ---------------------------------------------------------------------------
# Stray ledgers (D25)
# ---------------------------------------------------------------------------
#
# The third coverage hole, found live on the real fleet (2026-11-10): the hook's
# `open_project_ledger` roots a ledger at whatever `cwd` a payload carries — which
# has silently produced `.shipgate/ledger.db` files under project *sub*directories
# since the beginning (log dirs, audit dirs, inbox dirs, registered git worktrees).
# `discover_ledgers` structurally cannot see them (it only looks at the root and
# its immediate children), so their rows were evidence the model couldn't read:
# "quiet" indistinguishable from "events landed somewhere unlisted."
#
# Disposition — flag, verify, report; NEVER aggregate. These aren't misplaced
# ledgers: each is a valid hash-chained ledger for a *session root* the model
# doesn't list. Folding their rows into a parent project's totals would conflate
# distinct session roots — the exact boundary violation this product exists to
# prevent — so they get their own list, their own section, and no path into
# `projects`.

#: Directory names the recursive stray walk never descends into. `.git` is the
#: load-bearing entry (a repo's object store can dwarf the whole working tree and
#: provably never holds a `.shipgate` dir); the rest are the same heavy-but-
#: evidence-free trees `_SKIP_DIR_NAMES` already excludes for coverage gaps.
#: Rendered verbatim in the report footer so the bound is inspectable, never silent.
STRAY_WALK_PRUNE_DIRS: frozenset[str] = frozenset(
    {".git", ".hg", ".svn", "node_modules", "__pycache__", "venv", ".venv"}
)

#: A stray this small is almost certainly a tool's `cwd` briefly landing in a
#: subdirectory, not a real session root. Verified on the live fleet: the stray
#: population bifurcates at exactly this line (16 shells ≤2 events/≤1 session vs
#: 47 ledgers carrying real session-root evidence, e.g. 192 events in one).
_SHELL_MAX_EVENTS = 2
_SHELL_MAX_SESSIONS = 1


@dataclass(frozen=True)
class StrayLedger:
    """One `.shipgate/ledger.db` found under an analyzed root but NOT at a
    declared project location — i.e., deeper than `<root>/<child>/.shipgate`.

    `status` mirrors `LedgerFailure.kind` plus `"verified"`, so a stray that fails
    verification is reported with its failure kind inline rather than folded into
    `result.failures` (whose "project ledger" framing would mislabel it).
    `linked_checkout` is `"linked worktree"`/`"submodule"` when an ancestor dir —
    up to and including the analyzed root — carries a `.git` *file* (the linked-
    checkout marker; a normal checkout's `.git` is a directory), else `None`.
    `is_shell` marks the ≤`_SHELL_MAX_EVENTS`-events/≤`_SHELL_MAX_SESSIONS`-
    session accidental-ledger shape so the report can read noise as noise.
    `coverage_facts` carries the D28 coverage-only read for a `"forked"` stray
    (founder-ruled 2026-11-11 — the same boundary project ledgers get, extended
    to strays so the two tables don't treat an identical ledger differently);
    `None` for every other status — tampered rows could fabricate a live label,
    so they are never read."""

    ledger_path: Path
    relative_path: str  # display path relative to the root it was found under
    status: str  # "verified" | "tampered" | "forked" | "unreadable"
    detail: str  # failure detail; "" when verified
    event_count: int
    session_count: int
    is_shell: bool
    linked_checkout: str | None
    coverage_facts: HookCoverageFacts | None = None


def _linked_checkout_kind(project_dir: Path, root: Path) -> str | None:
    """Whether `project_dir` sits inside a linked checkout (git worktree or
    submodule). Detected by a `.git` *file* in `project_dir` or an ancestor up to
    and including `root` — the file's own `gitdir:` line disambiguates worktrees
    (`.../worktrees/<name>`) from submodules (`.../modules/<name>`). A `.git`
    *directory* is a normal checkout's store and does not trigger this."""
    current = project_dir
    while True:
        marker = current / ".git"
        if marker.is_file():
            try:
                head = marker.read_text(encoding="utf-8", errors="replace")[:512]
            except OSError:
                return "linked worktree/submodule"
            normalized = head.replace("\\", "/")
            if "worktrees/" in normalized:
                return "linked worktree"
            if "modules/" in normalized:
                return "submodule"
            return "linked worktree/submodule"
        if current == root or current.parent == current:
            return None
        current = current.parent


def _stray_root_for(path: Path, roots: list[Path]) -> Path | None:
    """The analyzed root `path` lives under (first match — the same dedup rule
    `discover_ledgers` applies to overlapping roots)."""
    for root in roots:
        if path == root or root in path.parents:
            return root
    return None


def discover_stray_ledgers(roots: list[Path]) -> list[Path]:
    """Every `.shipgate/ledger.db` anywhere under every root that
    `discover_ledgers` does NOT already return — i.e., deeper than the declared
    project locations (`<root>` and `<root>/<child>`).

    Pruned `os.walk`: never descends into `STRAY_WALK_PRUNE_DIRS`, into a found
    `.shipgate` dir, or follows symlinks (`followlinks=False` — a junction loop
    must not turn a bounded scan into an infinite one). Deduplicated across
    overlapping roots and sorted for deterministic output. Read-only: the only
    I/O is directory enumeration and `is_file()` checks."""
    declared = set(discover_ledgers(roots))
    resolved_roots = [Path(r).resolve() for r in roots if Path(r).is_dir()]
    found: set[Path] = set()
    for root in resolved_roots:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in STRAY_WALK_PRUNE_DIRS]
            if Path(dirpath).name == ".shipgate":
                dirnames[:] = []  # never look inside a .shipgate dir
                if "ledger.db" in filenames:
                    candidate = Path(dirpath) / "ledger.db"
                    resolved = candidate.resolve()
                    if resolved not in declared:
                        found.add(resolved)
    return sorted(found)


def gather_stray_ledgers(
    roots: list[Path], *, known_homes: dict[str, str] | None = None
) -> list[StrayLedger]:
    """Verifies and counts every stray ledger read-only — `gather_one_ledger`
    does all the work, so a stray gets exactly the trust check a project ledger
    gets (open `mode=ro`, `verify_all_chains`, typed failure on any of the three
    ways it can go wrong). Never raises; one bad stray never affects another's
    own result."""
    resolved_roots = [Path(r).resolve() for r in roots]
    strays: list[StrayLedger] = []
    for path in discover_stray_ledgers(resolved_roots):
        root = _stray_root_for(path, resolved_roots)
        relative = str(path.relative_to(root)) if root is not None else str(path)
        linked = _linked_checkout_kind(path.parent.parent, root) if root else None
        outcome = gather_one_ledger(path, known_homes=known_homes)
        if isinstance(outcome, LedgerFailure):
            strays.append(
                StrayLedger(
                    ledger_path=path,
                    relative_path=relative,
                    status=outcome.kind,
                    detail=outcome.detail,
                    event_count=0,
                    session_count=0,
                    is_shell=False,
                    linked_checkout=linked,
                    coverage_facts=outcome.coverage_facts,
                )
            )
            continue
        event_count = sum(outcome.events_by_record_type.values())
        strays.append(
            StrayLedger(
                ledger_path=path,
                relative_path=relative,
                status="verified",
                detail="",
                event_count=event_count,
                session_count=outcome.session_count,
                is_shell=(
                    event_count <= _SHELL_MAX_EVENTS
                    and outcome.session_count <= _SHELL_MAX_SESSIONS
                ),
                linked_checkout=linked,
            )
        )
    return strays


def open_ledger_readonly(db_path: Path) -> sqlite3.Connection:
    """Opens `db_path` via a SQLite `mode=ro` URI connection — refused at the SQLite/OS
    level if anything ever attempted a write through it, not merely "nothing in this
    module happens to call an insert method." This is hard constraint 1's actual
    enforcement mechanism; `tests/unit/test_analyze.py` proves it by asserting the
    ledger file's mtime and sha256 are byte-identical before and after a full `analyze()`
    run, not by asserting on this function's implementation.

    `immutable=0` (SQLite's default) is left as-is deliberately: `mode=ro` alone is
    already proven sufficient by that same regression test; `immutable=1` would
    additionally disable SQLite's own change-detection locking, an extra assumption not
    worth taking for a read pass that already never intends to write.
    """
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _project_slug_from_ledger_path(ledger_path: Path) -> str:
    """`<root>/<slug>/.shipgate/ledger.db` -> `<slug>`."""
    return ledger_path.parent.parent.name


def _verdicts_by_class(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = dict.fromkeys((v.value for v in ALL_VERDICTS), 0)
    rows = conn.execute("SELECT verdict, COUNT(*) FROM verdicts GROUP BY verdict").fetchall()
    for verdict, count in rows:
        counts[verdict] = count
    return counts


def _events_by_record_type(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT record_type, COUNT(*) FROM events GROUP BY record_type ORDER BY record_type"
    ).fetchall()
    return {record_type: count for record_type, count in rows}


def _token_totals(conn: sqlite3.Connection) -> tuple[TokenMetric, TokenMetric, TokenMetric]:
    """`COUNT(col)` — not `COUNT(*)` — counts only the non-`NULL` rows for that column,
    which is exactly "was this ever recorded at all," distinct from `SUM`'s "what did
    the recorded rows add up to." See `TokenMetric`'s own docstring for why this
    distinction is load-bearing here and not just a style choice."""
    row = conn.execute(
        "SELECT COALESCE(SUM(tokens_input), 0), COUNT(tokens_input), "
        "COALESCE(SUM(tokens_output), 0), COUNT(tokens_output), "
        "COALESCE(SUM(tokens_cache_read), 0), COUNT(tokens_cache_read) FROM events"
    ).fetchone()
    return (
        TokenMetric(total=row[0], recorded=row[1] > 0),
        TokenMetric(total=row[2], recorded=row[3] > 0),
        TokenMetric(total=row[4], recorded=row[5] > 0),
    )


def _activity_window(conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """First/last activity — **deliberately `events.timestamp`, not `sessions.
    started_at`/`ended_at`.** Founder finding, confirmed against a real hook-written
    ledger (`sessions.started_at`/`ended_at` both `NULL` in every row): `shipgate.
    hooks._common.ensure_session` — the one production code path that ever inserts a
    `sessions` row — calls `insert_session` without either column, so on every ledger
    this project's own hooks have ever written, both are `NULL`, always, structurally,
    not occasionally. The original version of this function read them anyway and
    passed only because its own test hand-seeded `started_at` directly via
    `LedgerWriter` — a state production cannot reach. Root-caused, not papered over:
    the smaller of the two possible fixes (`data.py`-only vs. teaching `ensure_session`
    to record `started_at`, a hook-write-behaviour change) was chosen because it closes
    the gap completely, not partially — every one of this codebase's 8 `insert_event`
    call sites was enumerated (`shipgate/hooks/pretooluse.py`, `posttooluse.py`,
    `stop.py` x2, `shipgate/gate/orchestrator.py`, `shipgate/gate/blast_radius.py` x3)
    and every one of them passes a real `timestamp` explicitly — `events.timestamp` is
    not just a workaround, it is a strictly richer signal than `sessions.started_at`/
    `ended_at` ever were: every event in a session bounds the window, not just its
    first and last hook fire."""
    row = conn.execute("SELECT MIN(timestamp), MAX(timestamp) FROM events WHERE timestamp IS NOT NULL").fetchone()
    return row[0], row[1]


def _superseded_row_ids(conn: sqlite3.Connection, target_table: str) -> set[str]:
    """Row ids marked by append-only supersession (D5). Scoped to `target_table` —
    today `verdicts`-table supersessions are the routine verdict-chain mechanism
    (counting them is existing, validated behavior and is NOT changed here), while
    `events`/`sessions` supersessions are the known-bad-row markings this exclusion
    exists for."""
    rows = conn.execute(
        "SELECT superseded_row_id FROM supersessions WHERE target_table = ?", (target_table,)
    ).fetchall()
    return {str(r[0]) for r in rows}


def _gate_evaluations(conn: sqlite3.Connection) -> tuple[int, int]:
    """Total `gate_evaluation` events recorded, and how many were green — read from each
    event's own structured fields (`should_block` / `exhausted` / `all_dispatchable_
    green`), the same fields `shipgate.cli`'s `status`/`report` commands already key
    off of. **Never returns or prints the payload text itself** (hard constraint 4) —
    only the two booleans this module has no other structured column to read them from.
    A payload that fails to parse as JSON still counts toward the total (something was
    recorded) but not toward green (unproven, not assumed green).

    Superseded events are excluded (D5): a test-plant or stale-path `gate_evaluation`
    is not a verdict input, though the row itself stays in the ledger."""
    superseded = _superseded_row_ids(conn, "events")
    rows = conn.execute(
        "SELECT event_id, raw_payload_redacted FROM events WHERE record_type = 'gate_evaluation' "
        "AND raw_payload_redacted IS NOT NULL"
    ).fetchall()
    total = 0
    green = 0
    for event_id, payload_text in rows:
        if str(event_id) in superseded:
            continue
        total += 1
        try:
            payload = json.loads(payload_text)
        except (TypeError, ValueError):
            continue
        is_green = (
            bool(payload.get("all_dispatchable_green"))
            and not payload.get("should_block")
            and not payload.get("exhausted")
        )
        if is_green:
            green += 1
    return total, green


def _pass_refused_evaluations(conn: sqlite3.Connection) -> int:
    """How many recorded, non-superseded gate evaluations refused an earlier pass (D41).
    A count only: no payload text is returned or printed."""
    superseded = _superseded_row_ids(conn, "events")
    count = 0
    for event_id, payload_text in conn.execute(
        "SELECT event_id, raw_payload_redacted FROM events WHERE record_type = 'gate_evaluation' "
        "AND raw_payload_redacted IS NOT NULL"
    ):
        if str(event_id) in superseded:
            continue
        try:
            conditions = json.loads(payload_text).get("conditions", [])
        except (TypeError, ValueError, AttributeError):
            continue
        count += any(c.get("kept_verdict_refused") is True for c in conditions)
    return count


def _hook_activity(conn: sqlite3.Connection) -> tuple[int, str | None]:
    """Count + newest timestamp over the record_types only a client-fired hook
    process can write (`HOOK_SOURCED_RECORD_TYPES` — see its own docstring for
    why `gate_*` types are excluded). The classifier in `coverage.py` consumes
    these two facts raw; nothing here decides the label."""
    placeholders = ", ".join("?" for _ in HOOK_SOURCED_RECORD_TYPES)
    row = conn.execute(
        f"SELECT COUNT(*), MAX(timestamp) FROM events WHERE record_type IN ({placeholders})",
        sorted(HOOK_SOURCED_RECORD_TYPES),
    ).fetchone()
    return row[0], row[1]


def _session_provenance(
    conn: sqlite3.Connection,
    *,
    project_dir: Path,
    known_homes: dict[str, str] | None,
) -> SessionProvenance:
    """The borrowed-cwd lens (D31): where the sessions recorded in this ledger
    were actually *homed* — the session's own transcript dir — versus where they
    were *attributed* (the ledger at payload `cwd`, this `project_dir`).

    Sessions and events classify separately on purpose:

    - A **session** is classified by the SET of transcript-home dir names its
      events carried: `{own}` → home; own absent → borrowed; own present among
      others → mixed; no usable `transcript_path` anywhere → unobserved (Devin
      CLI payloads omit the field — "unknowable," never assumed home).
    - An **event** is counted borrowed iff its own payload's transcript home
      fails the own-key match — the per-event evidence-base read the field report flagged.

    The own-key comparison is `provenance_key` on the ledger's own project dir,
    immune to the client's flattening details (see its docstring). `known_homes`
    (provenance-key → display name over the analyzed roots' project dirs) only
    prettifies borrowed-home labels; the raw transcript dir name is the fallback
    and loses nothing. Bounded: the payload scan is a LIKE-prefiltered single
    pass, and only the parent directory NAME of `transcript_path` is read out of
    each payload — the constraint-4 extraction, stated in the module docstring.
    """
    own_key = provenance_key(str(project_dir))
    homes_by_session: dict[str, set[str]] = {}
    observed_events = borrowed_events = 0
    for session_id, payload in conn.execute(
        "SELECT session_id, raw_payload_redacted FROM events "
        "WHERE raw_payload_redacted LIKE '%transcript_path%'"
    ):
        try:
            dirname = transcript_home_dirname(
                json.loads(payload).get("transcript_path")
            )
        except (ValueError, TypeError, AttributeError):
            continue
        if dirname is None:
            continue
        observed_events += 1
        homes_by_session.setdefault(session_id, set()).add(dirname)
        if provenance_key(dirname) != own_key:
            borrowed_events += 1

    sessions = conn.execute("SELECT session_id, cwd FROM sessions").fetchall()
    home = borrowed = mixed = unobserved = cwd_mismatch = 0
    foreign_dirnames: set[str] = set()
    for session_id, cwd in sessions:
        dirnames = homes_by_session.get(session_id, set())
        keys = {provenance_key(d) for d in dirnames}
        if not dirnames:
            unobserved += 1
        elif keys == {own_key}:
            home += 1
        elif own_key in keys:
            mixed += 1
        else:
            borrowed += 1
        foreign_dirnames |= {d for d in dirnames if provenance_key(d) != own_key}
        if cwd and provenance_key(cwd) != own_key:
            cwd_mismatch += 1

    labels = tuple(
        sorted(
            {(known_homes or {}).get(provenance_key(d), d) for d in foreign_dirnames},
            key=str.lower,
        )
    )
    return SessionProvenance(
        sessions_total=len(sessions),
        sessions_home=home,
        sessions_borrowed=borrowed,
        sessions_mixed=mixed,
        sessions_unobserved=unobserved,
        observed_events=observed_events,
        borrowed_events=borrowed_events,
        cwd_mismatch_sessions=cwd_mismatch,
        borrowed_homes=labels,
    )


def _known_home_labels(roots: list[Path]) -> dict[str, str]:
    """`{provenance_key(abs project dir): display name}` for every project dir the
    analyzed roots declare — the same shallow enumeration the coverage-gap
    discovery uses (the root plus its immediate non-skipped children), so a
    transcript home that normalizes to a real project under the roots renders as
    that project's name instead of its raw flattened dir name."""
    labels: dict[str, str] = {}
    for root in roots:
        for candidate in _iter_project_candidates(root):
            labels.setdefault(provenance_key(str(candidate)), candidate.name)
    return labels


def _coverage_facts_for_forked(
    conn: sqlite3.Connection,
    *,
    project_dir: Path,
    known_homes: dict[str, str] | None,
) -> HookCoverageFacts | None:
    """The coverage-only read for a FORKED ledger (D28, founder-ruled 2026-11-11;
    provenance added D31, founder-ratified 2026-11-22 — same row-level trust
    class: every row's hash verifies, so where sessions were homed stays
    answerable at row level).

    A fork means every row's own hash and linkage verifies — the break is in
    lineage (siblings sharing one parent), not in content — so row existence can
    still honestly answer "does a hook-sourced row exist, timestamped when."
    Deliberately never called for `tampered` (a forged row could forge a live
    label — the unsafe direction) or `unreadable` (nothing to read). Bounded to
    the four facts `classify_hook_coverage` consumes plus the provenance read;
    a mid-read error degrades to `None` — the fork is still reported, just
    without a coverage label."""
    try:
        total_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        _first, last_activity = _activity_window(conn)
        hook_event_count, last_hook_activity = _hook_activity(conn)
    except sqlite3.Error:
        return None
    try:
        provenance = _session_provenance(
            conn, project_dir=project_dir, known_homes=known_homes
        )
    except sqlite3.Error:
        provenance = None
    return HookCoverageFacts(
        total_events=total_events,
        hook_event_count=hook_event_count,
        last_hook_activity=last_hook_activity,
        last_activity=last_activity,
        provenance=provenance,
    )


def _looks_synthetic(session_count: int, first_activity: str | None, last_activity: str | None) -> bool:
    """A property of the data, not a directory name or path exclusion (the founder's
    own explicit constraint on the fix). Real usage across more than one session
    essentially never lands on one exactly-identical instant — genuine sessions start
    and end at different times by construction. More than one session sharing a single
    identical first/last-activity timestamp is the same shape a hand-rolled perf
    fixture produces (every row stamped with one constant time to make the fixture fast
    to generate), and is exactly what was found live: a 2000-session fixture directory
    (`scratch_perf2/`, untracked local perf-testing leftover, not part of the shipped
    repository) with `first_activity == last_activity == '2026-08-17T00:00:00Z'` for
    every one of its 2000 sessions.

    Deliberately conservative: `session_count <= 1` is never flagged, because one
    session naturally has identical first and last activity when it recorded only one
    event, or when a project is brand new — that is real, ordinary data, not a
    fixture's signature. The signature is specifically *multiple* sessions collapsing
    onto one instant."""
    return session_count > 1 and first_activity is not None and first_activity == last_activity


def _failure_reason_counts(conn: sqlite3.Connection) -> list[VerdictReasonCount]:
    """Grouped `(verdict, reason)` counts, restricted to `FAILURE_VERDICT_CLASSES` — see
    that constant's own docstring for which classes and why."""
    placeholders = ", ".join("?" for _ in FAILURE_VERDICT_CLASSES)
    rows = conn.execute(
        f"SELECT verdict, reason, COUNT(*) AS n FROM verdicts WHERE verdict IN ({placeholders}) "
        "GROUP BY verdict, reason ORDER BY n DESC, verdict, reason",
        tuple(FAILURE_VERDICT_CLASSES),
    ).fetchall()
    return [VerdictReasonCount(verdict=v, reason=r or "", count=n) for v, r, n in rows]


def gather_one_ledger(
    ledger_path: Path, *, known_homes: dict[str, str] | None = None
) -> ProjectStats | LedgerFailure:
    """Opens, verifies, and reads exactly one ledger, read-only throughout. Returns a
    `LedgerFailure` — never raises, never silently returns a zeroed `ProjectStats` — for
    every way this can go wrong: the file isn't a SQLite database at all, one of the
    five tables is missing, or the hash chain itself is broken.

    `known_homes` (see `_known_home_labels`) is the fleet-local lookup that lets a
    borrowed session's transcript home render as a sibling project's name; `None`
    leaves the raw flattened dir name — the read itself never depends on it."""
    slug = _project_slug_from_ledger_path(ledger_path)
    project_dir = ledger_path.parent.parent
    try:
        conn = open_ledger_readonly(ledger_path)
        conn.execute("SELECT 1").fetchone()  # mode=ro connections open lazily; force it now
    except sqlite3.Error as exc:
        return LedgerFailure(ledger_path=ledger_path, project_slug=slug, kind="unreadable", detail=str(exc))

    try:
        try:
            verify_all_chains(conn)
        except ChainForkedError as exc:
            # Fork before tamper — ChainForkedError IS a ChainTamperedError subclass;
            # the checks must run in this order or the fork is mislabeled tampered
            # again, which is the exact defect this fix exists to close.
            # The coverage-only read happens here, on the still-open mode=ro
            # connection — rows verify at row level, so hook evidence stays
            # countable even though the ledger can never be aggregated.
            return LedgerFailure(
                ledger_path=ledger_path,
                project_slug=slug,
                kind="forked",
                detail=str(exc),
                coverage_facts=_coverage_facts_for_forked(
                    conn, project_dir=project_dir, known_homes=known_homes
                ),
            )
        except ChainTamperedError as exc:
            return LedgerFailure(ledger_path=ledger_path, project_slug=slug, kind="tampered", detail=str(exc))
        except sqlite3.Error as exc:
            # The file opened, but isn't shaped like a ShipGate ledger (missing a
            # table, wrong schema) — unreadable, never silently treated as "0 rows".
            return LedgerFailure(ledger_path=ledger_path, project_slug=slug, kind="unreadable", detail=str(exc))

        try:
            session_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            claim_count = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            events_by_type = _events_by_record_type(conn)
            verdicts_by_class = _verdicts_by_class(conn)
            tokens_input, tokens_output, tokens_cache_read = _token_totals(conn)
            first_activity, last_activity = _activity_window(conn)
            gate_total, gate_green = _gate_evaluations(conn)
            pass_refused = _pass_refused_evaluations(conn)
            failure_reasons = _failure_reason_counts(conn)
            superseded_events = len(_superseded_row_ids(conn, "events"))
            superseded_sessions = len(_superseded_row_ids(conn, "sessions"))
            hook_event_count, last_hook_activity = _hook_activity(conn)
            provenance = _session_provenance(
                conn, project_dir=project_dir, known_homes=known_homes
            )
        except sqlite3.Error as exc:
            return LedgerFailure(ledger_path=ledger_path, project_slug=slug, kind="unreadable", detail=str(exc))
    finally:
        conn.close()

    return ProjectStats(
        ledger_path=ledger_path,
        project_slug=slug,
        session_count=session_count,
        events_by_record_type=events_by_type,
        claim_count=claim_count,
        verdicts_by_class=verdicts_by_class,
        tokens_input=tokens_input,
        tokens_output=tokens_output,
        tokens_cache_read=tokens_cache_read,
        first_activity=first_activity,
        last_activity=last_activity,
        gate_evaluations_total=gate_total,
        gate_evaluations_green=gate_green,
        looks_synthetic=_looks_synthetic(session_count, first_activity, last_activity),
        failure_reason_counts=failure_reasons,
        gate_evaluations_pass_refused=pass_refused,
        superseded_events=superseded_events,
        superseded_sessions=superseded_sessions,
        hook_event_count=hook_event_count,
        last_hook_activity=last_hook_activity,
        provenance=provenance,
    )


def analyze(roots: list[Path]) -> AnalyzeResult:
    """The entry point. Discovers every ledger under every given root, reads each one
    independently (one failure never affects another ledger's own result), and returns
    the full, ungrouped set — `render.py` decides how to display it, this function only
    gathers what's true."""
    ledger_paths = discover_ledgers(roots)
    resolved_roots = [Path(r).resolve() for r in roots]
    known_homes = _known_home_labels(resolved_roots)
    projects: list[ProjectStats] = []
    failures: list[LedgerFailure] = []
    for path in ledger_paths:
        outcome = gather_one_ledger(path, known_homes=known_homes)
        if isinstance(outcome, LedgerFailure):
            failures.append(outcome)
        else:
            projects.append(outcome)
    return AnalyzeResult(
        roots=[Path(r) for r in roots],
        projects=projects,
        failures=failures,
        coverage_gaps=discover_coverage_gaps(resolved_roots),
        unrecordable_path_scan=detect_unrecordable_agent_paths(resolved_roots),
        strays=gather_stray_ledgers(resolved_roots, known_homes=known_homes),
    )


@dataclass(frozen=True)
class AggregatedTokenMetric:
    """Cross-project sum of one token counter — summed only over the projects that
    actually recorded it, never silently blending an unrecorded project in as a real
    zero. `recorded_project_count`/`total_project_count` let `render.py` distinguish
    "not recorded anywhere," "recorded everywhere," and "recorded in some but not all"
    — collapsing those three into one number would repeat Finding 2's own mistake one
    level up, at the cross-project rollup instead of the per-project reading."""

    total: int
    recorded_project_count: int
    total_project_count: int


def aggregate_token_metric(projects: list[ProjectStats], attr: str) -> AggregatedTokenMetric:
    metrics: list[TokenMetric] = [getattr(project, attr) for project in projects]
    recorded = [m for m in metrics if m.recorded]
    return AggregatedTokenMetric(
        total=sum(m.total for m in recorded),
        recorded_project_count=len(recorded),
        total_project_count=len(metrics),
    )


def aggregate_verdicts_by_class(projects: list[ProjectStats]) -> dict[str, int]:
    totals: dict[str, int] = dict.fromkeys((v.value for v in ALL_VERDICTS), 0)
    for project in projects:
        for verdict, count in project.verdicts_by_class.items():
            totals[verdict] += count
    return totals


def aggregate_failure_reasons(
    projects: list[ProjectStats], *, limit: int | None = None
) -> list[VerdictReasonCount]:
    """Cross-project grouped failure reasons — the same `(verdict, reason)` merged
    across every project, not one list per project concatenated. `limit=None` (the
    default) returns every distinct reason; a caller that limits display rows is
    responsible for saying how many were left out (no silent caps — `CLAUDE.md`'s own
    inventory rule, applied to this module's own output)."""
    merged: dict[tuple[str, str], int] = {}
    for project in projects:
        for item in project.failure_reason_counts:
            key = (item.verdict, item.reason)
            merged[key] = merged.get(key, 0) + item.count
    ordered = sorted(
        (VerdictReasonCount(verdict=v, reason=r, count=n) for (v, r), n in merged.items()),
        key=lambda item: (-item.count, item.verdict, item.reason),
    )
    return ordered[:limit] if limit is not None else ordered


__all__ = [
    "FAILURE_VERDICT_CLASSES",
    "STRAY_WALK_PRUNE_DIRS",
    "AggregatedTokenMetric",
    "AnalyzeResult",
    "CoverageGap",
    "HookCoverageFacts",
    "LedgerFailure",
    "ProjectStats",
    "SessionProvenance",
    "StrayLedger",
    "TokenMetric",
    "UnrecordablePathScan",
    "VerdictReasonCount",
    "aggregate_failure_reasons",
    "aggregate_token_metric",
    "aggregate_verdicts_by_class",
    "analyze",
    "discover_ledgers",
    "discover_stray_ledgers",
    "gather_one_ledger",
    "gather_stray_ledgers",
    "open_ledger_readonly",
]
