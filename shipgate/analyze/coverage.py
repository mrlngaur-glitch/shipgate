"""Coverage detection for `shipgate analyze` — the complement of ledger aggregation.

**The rule this module exists to enforce: silence is not coverage.** `data.py` reports
what ledgers contain; this module reports what ledgers can never contain — work that
happened outside every ledger's sight. Two distinct hole shapes, both found live in
the fleet before this module existed:

1. **The enrolment complement (D23).** `discover_ledgers` finds projects that HAVE a
   `.shipgate/ledger.db`. It cannot see a project that was never enrolled — no
   shipfile, no hook wiring, no ledger — which is exactly the hole a real fleet
   project once sat in: invisible to every `analyze --roots` run,
   its silence indistinguishable from "covered and quiet." `discover_coverage_gaps`
   enumerates the directories `discover_ledgers` structurally cannot return and
   separates two classes:
   - `enrolled_no_ledger` — ShipGate config is present (`shipfile.yaml`, hook wiring
     that names shipgate, or a `.shipgate/` dir that never got its first write) but
     no ledger exists yet: enrolment happened, no session has ever been recorded.
   - `unenrolled` — project-shaped (source manifests, a VCS dir, agent config) with
     no ShipGate footprint at all. This is advisory by nature: the markers are
     honest about *why* the directory was flagged, and the caller decides whether
     each one should have been gated.

2. **Unrecordable agent paths (D27, detect-and-warn).** Some agent clients expose a
   work path ShipGate structurally cannot record — hooks never fire for it, so a
   session run wholly on that path writes zero ledger rows and is
   indistinguishable from no session at all. Found live (Sessions 062–063): Devin's
   `cognition.ai/local-tools/*` ext_methods run on the local-machine bridge
   completely outside the hook pipeline — zero hook evaluations, zero ledger rows.
   `detect_unrecordable_agent_paths` scans the client's own on-disk logs for the
   observable part of that path — the bridge *connect* events the client logs when a
   session opens it — and reports exactly what was seen: counts and timestamps,
   never a claim about what crossed the bridge, because nothing anywhere records
   that. What the warning buys: when a fleet project shows silence overlapping a
   bridge-connect timestamp, that silence reads as **coverage unknown**, not
   "covered and quiet" — the entire point of the detection.

Same constraints as the rest of this package: read-only everywhere (nothing here
opens any file for write, creates no `.shipgate`, no central database, no daemon,
no network). Per-call filesystem reads are bounded — client logs are only scanned
inside a recency window, and every cap this module applies is reported in the
result, never silently (`CLAUDE.md`'s inventory rule applied to its own output).
"""

from __future__ import annotations

import gzip
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

# ---------------------------------------------------------------------------
# Enrolment complement (D23)
# ---------------------------------------------------------------------------

#: Filenames/dirnames whose presence makes an immediate child of a `--roots` value
#: "project-shaped" — worth asking "should this have been gated?" about. Deliberately
#: a marker list, not a language sniff: each flagged directory reports WHICH markers
#: fired, so a false positive is inspectable rather than hidden behind a heuristic.
_PROJECT_MARKERS: tuple[str, ...] = (
    ".git",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "requirements.txt",
    "setup.py",
    "pom.xml",
    "build.gradle",
    "CLAUDE.md",
    "AGENTS.md",
)

#: Directory names never treated as projects themselves (dot-dirs are skipped before
#: this list even applies — see `_iter_project_candidates`).
_SKIP_DIR_NAMES: frozenset[str] = frozenset({"node_modules", "__pycache__", "venv", ".venv"})

#: Substring evidence that a `.claude/settings.json` wires ShipGate hooks. The file is
#: the documented hook surface for both Claude Code and Devin CLI, so its presence
#: WITH this marker means enrolled; without it, the `.claude/` dir is just an
#: agent-configured project (still a marker, still flagged — as `unenrolled`).
_SHIPGATE_SETTINGS_MARKER = "shipgate"


@dataclass(frozen=True)
class CoverageGap:
    """One project-shaped directory under an analyzed root with NO ShipGate ledger.

    `kind` is `"enrolled_no_ledger"` when ShipGate config exists but no ledger does
    (enrolled, never recorded — a shape found live in the field) or `"unenrolled"` when no
    ShipGate footprint exists at all. `markers` names the evidence that made the
    directory count as project-shaped — the honest answer to "why was this flagged."
    """

    path: Path
    project_slug: str
    kind: str  # "enrolled_no_ledger" | "unenrolled"
    markers: tuple[str, ...]


def _iter_project_candidates(root: Path) -> list[Path]:
    """The directory scan that mirrors `discover_ledgers`' scope exactly: the root
    itself plus its immediate non-hidden, non-skip-list subdirectories. Never
    recurses — same deliberate shallowness as `*/.shipgate/ledger.db`, so `analyze`
    can never turn into a whole-tree walk a user didn't ask for."""
    candidates: list[Path] = []
    if not root.is_dir():
        return candidates
    candidates.append(root)
    try:
        children = sorted(root.iterdir())
    except OSError:
        return candidates
    for child in children:
        if not child.is_dir():
            continue
        if child.name.startswith(".") or child.name in _SKIP_DIR_NAMES:
            continue
        candidates.append(child)
    return candidates


def _shipgate_enrollment_markers(project_dir: Path) -> list[str]:
    """Evidence that ShipGate was ever configured in `project_dir` — checked before
    the generic project markers, because it decides the gap's `kind`. Reads one small
    config file's text (`.claude/settings.json`), never writes."""
    found: list[str] = []
    if (project_dir / "shipfile.yaml").is_file():
        found.append("shipfile.yaml")
    if (project_dir / ".shipgate").is_dir():
        found.append(".shipgate/ (dir exists, no ledger.db)")
    settings = project_dir / ".claude" / "settings.json"
    if settings.is_file():
        try:
            if _SHIPGATE_SETTINGS_MARKER in settings.read_text(encoding="utf-8", errors="replace"):
                found.append(".claude/settings.json wires shipgate hooks")
        except OSError:
            pass
    return found


def _project_shape_markers(project_dir: Path) -> list[str]:
    """Why this directory counts as project-shaped at all (see `_PROJECT_MARKERS`).
    `.claude/` and `.devin/` are handled here rather than in the marker list because
    they're directories, and because an agent-configured project is precisely the
    kind of thing that should have been gated."""
    found = [name for name in _PROJECT_MARKERS if (project_dir / name).exists()]
    for agent_dir in (".claude", ".devin"):
        if (project_dir / agent_dir).is_dir():
            found.append(f"{agent_dir}/ (agent config present)")
    return found


def discover_coverage_gaps(roots: list[Path]) -> list[CoverageGap]:
    """Every project-shaped directory under every root that has no
    `.shipgate/ledger.db` — the set `discover_ledgers` provably cannot return.
    Deduplicated across roots (a project found under two overlapping `--roots`
    values reports once) and sorted for deterministic output. Read-only throughout:
    the only I/O is `exists()`/`is_file()` checks plus the one small
    `settings.json` text read in `_shipgate_enrollment_markers`."""
    seen: set[Path] = set()
    gaps: list[CoverageGap] = []
    for raw_root in roots:
        for candidate in _iter_project_candidates(Path(raw_root)):
            resolved = candidate.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if (resolved / ".shipgate" / "ledger.db").is_file():
                continue  # covered — discover_ledgers' job, not this function's
            enrollment = _shipgate_enrollment_markers(resolved)
            markers = _project_shape_markers(resolved)
            if enrollment:
                kind = "enrolled_no_ledger"
                evidence = tuple(enrollment + markers)
            else:
                if not markers:
                    continue  # not project-shaped — nothing to flag
                kind = "unenrolled"
                evidence = tuple(markers)
            gaps.append(
                CoverageGap(
                    path=resolved,
                    project_slug=resolved.name,
                    kind=kind,
                    markers=evidence,
                )
            )
    return sorted(gaps, key=lambda g: (g.kind != "enrolled_no_ledger", str(g.path).lower()))


# ---------------------------------------------------------------------------
# Unrecordable agent paths (D27)
# ---------------------------------------------------------------------------

#: Client-log signatures of work paths ShipGate cannot record. Each entry names the
#: host, the path kind, the `ext_method` prefix that marks it in that client's logs,
#: and which method names are the bridge *openings* (vs. routine heartbeats on an
#: already-open bridge — counted separately, they're supporting evidence that the
#: path stayed live, not new risk events).
_UNRECORDABLE_PATH_SIGNATURES: tuple[dict, ...] = (
    {
        "host": "devin",
        "path_kind": "local-tools bridge",
        "method_prefix": "cognition.ai/local-tools/",
        # A `connect` is a session opening the unrecordable path — the event worth
        # warning about. `status` is a heartbeat on an open bridge.
        "opening_methods": frozenset({"cognition.ai/local-tools/connect"}),
    },
)

_EXT_METHOD_RE = re.compile(r"method=(cognition\.ai/[A-Za-z0-9_/.-]+)")
#: Only the dispatch-start line (`Received extension method`) marks a real
#: invocation — each call also logs handler and span-close lines carrying the same
#: `ext_method{method=...}` token, so matching the token alone would count every
#: real event ~3 times (verified live: one `connect` produces exactly 3 lines).
_INVOCATION_MARKER = "Received extension method"
_TIMESTAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T[\d:.]+Z?)")
#: How far back client logs are scanned. Bounded on purpose — the question this
#: answers is "was unrecordable-path activity possible recently," not an audit of
#: every log ever written. The scan reports how many files the bound excluded.
_SCAN_WINDOW_DAYS = 30
#: Cap on stored connect timestamps — bounded for output sanity; the true total is
#: always carried separately in `connect_count` so nothing is silently dropped.
_MAX_KEPT_TIMESTAMPS = 50


@dataclass(frozen=True)
class BridgeConnectEvent:
    """One observed opening of an unrecordable path, with its evidence."""

    timestamp: str
    log_path: Path
    project_slugs_seen: tuple[str, ...]  # project dirs under the roots, named in the
    # same log file — approximate attribution only (a log names every path the
    # session touched, not specifically what crossed the bridge)


@dataclass(frozen=True)
class UnrecordablePathScan:
    """What the client-log scan found, stated as evidence — including its own bounds,
    so "0 observations" can never be misread as "scan wasn't bounded." """

    host: str
    path_kind: str
    searched_dirs: tuple[Path, ...]  # every location checked, found or not
    found_dirs: tuple[Path, ...]  # locations that existed and were scanned
    log_files_scanned: int
    log_files_skipped_outside_window: int
    log_files_unreadable: int
    connect_count: int
    heartbeat_count: int
    connects: tuple[BridgeConnectEvent, ...]  # capped at _MAX_KEPT_TIMESTAMPS; the
    # cap itself is visible via connect_count > len(connects)
    scan_window_days: int

    @property
    def observed_anything(self) -> bool:
        return self.found_dirs != () or self.connect_count > 0

    @property
    def has_blind_spot_signal(self) -> bool:
        return self.connect_count > 0


def _known_client_log_dirs() -> list[Path]:
    """Every location a supported agent client is known to write its local logs —
    checked for existence, never assumed. Today: Devin CLI's per-process logs.
    New hosts' signatures go in `_UNRECORDABLE_PATH_SIGNATURES`; new log locations
    go here. `APPDATA` unset (non-Windows) simply makes that candidate not exist —
    reported in `searched_dirs` either way."""
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "devin" / "cli" / "logs")
    home = Path.home()
    candidates.append(home / ".config" / "devin" / "cli" / "logs")
    candidates.append(home / "Library" / "Application Support" / "devin" / "cli" / "logs")
    return candidates


def _open_log(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def _real_project_slugs(roots: list[Path]) -> dict[str, list[str]]:
    """`{normalized-root-string: [actual immediate subdirectory names]}` — the
    closed set a "project seen in this log" claim is allowed to draw from.
    Validating against the real directory listing is what makes the attribution
    honest: log text can contain path-shaped garbage (`"$d"`, `{name}` templates,
    truncated words), and only real on-disk dir names can survive this check.
    Slugs are compared verbatim — never space-split — so multi-word project names
    (`"My Project"`) attribute whole."""
    mapping: dict[str, list[str]] = {}
    for root in roots:
        root_str = str(root).replace("\\", "/").rstrip("/")
        try:
            mapping[root_str] = [c.name for c in root.iterdir() if c.is_dir()]
        except OSError:
            mapping[root_str] = []
    return mapping


def _project_slugs_mentioned(line: str, root_slugs: dict[str, list[str]]) -> set[str]:
    """Which real project dirs under the roots this log line names. Normalizes
    separators before comparing so `C:/` and `C:\\` spellings both match; a slug
    counts when the line literally contains `<root>/<slug>`."""
    found: set[str] = set()
    normalized = line.replace("\\", "/")
    for root_str, slugs in root_slugs.items():
        for slug in slugs:
            if f"{root_str}/{slug}" in normalized:
                found.add(slug)
    return found


def detect_unrecordable_agent_paths(
    roots: list[Path],
    *,
    log_dirs: list[Path] | None = None,
    since_days: int = _SCAN_WINDOW_DAYS,
) -> UnrecordablePathScan:
    """Scans supported clients' local logs for openings of paths ShipGate cannot
    record (today: Devin's local-tools bridge `connect` events) and for the
    heartbeats that show such a path stayed open (`status`).

    Deliberately conservative about what it claims: a connect proves the
    unrecordable path was *opened* in that client process — it can never prove what
    work crossed it, because that is the property that makes the path a blind spot.
    `log_dirs` is injectable for tests; production callers pass `None` and the known
    locations are checked. Read-only: the only I/O is reading client log files the
    client itself wrote."""
    import time

    searched = list(log_dirs) if log_dirs is not None else _known_client_log_dirs()
    found_dirs = [d for d in searched if d.is_dir()]
    root_slugs = _real_project_slugs([Path(r).resolve() for r in roots])

    cutoff = time.time() - since_days * 86400
    scanned = skipped_old = unreadable = 0
    connect_count = heartbeat_count = 0
    connects: list[BridgeConnectEvent] = []

    opening_methods: set[str] = set()
    prefix_map: dict[str, str] = {}
    for sig in _UNRECORDABLE_PATH_SIGNATURES:
        opening_methods |= sig["opening_methods"]
        prefix_map[sig["method_prefix"]] = sig["path_kind"]

    for log_dir in found_dirs:
        try:
            files = sorted(log_dir.iterdir(), key=lambda f: f.stat().st_mtime)
        except OSError:
            unreadable += 1
            continue
        for log_file in files:
            if not log_file.is_file() or log_file.suffix not in (".log", ".gz"):
                continue
            try:
                if log_file.stat().st_mtime < cutoff:
                    skipped_old += 1
                    continue
            except OSError:
                unreadable += 1
                continue
            try:
                with _open_log(log_file) as fh:
                    lines = fh.readlines()
            except (OSError, EOFError):
                unreadable += 1
                continue
            scanned += 1
            file_has_opening = False
            file_methods: list[tuple[str, str]] = []  # (timestamp, method)
            for line in lines:
                match = _EXT_METHOD_RE.search(line)
                if match is None or _INVOCATION_MARKER not in line:
                    continue
                method = match.group(1)
                if not any(method.startswith(p) for p in prefix_map):
                    continue
                if method in opening_methods:
                    file_has_opening = True
                    ts_match = _TIMESTAMP_RE.match(line)
                    file_methods.append((ts_match.group(1) if ts_match else "unknown", method))
                else:
                    heartbeat_count += 1
            connect_count += len(file_methods)
            if file_has_opening and len(connects) < _MAX_KEPT_TIMESTAMPS:
                slugs: set[str] = set()
                for line in lines:
                    slugs |= _project_slugs_mentioned(line, root_slugs)
                for ts, _method in file_methods:
                    if len(connects) >= _MAX_KEPT_TIMESTAMPS:
                        break
                    connects.append(
                        BridgeConnectEvent(
                            timestamp=ts,
                            log_path=log_file,
                            project_slugs_seen=tuple(sorted(slugs)),
                        )
                    )

    return UnrecordablePathScan(
        host="devin",
        path_kind="local-tools bridge",
        searched_dirs=tuple(searched),
        found_dirs=tuple(found_dirs),
        log_files_scanned=scanned,
        log_files_skipped_outside_window=skipped_old,
        log_files_unreadable=unreadable,
        connect_count=connect_count,
        heartbeat_count=heartbeat_count,
        connects=tuple(sorted(connects, key=lambda c: c.timestamp)),
        scan_window_days=since_days,
    )


# ---------------------------------------------------------------------------
# Tri-state hook coverage (D28)
# ---------------------------------------------------------------------------

#: The record_types only a real client-fired hook process can write — the three
#: hook entry points (`shipgate/hooks/pretooluse.py`, `posttooluse.py`, `stop.py`)
#: are the sole writers, invoked by the agent client's own hook machinery. `gate_*`
#: types are deliberately NOT in this set: a gate evaluation can also be invoked
#: by a CLI command, so a `gate_evaluation` row alone cannot prove the client's
#: hook channel fired. Presence of any of these three = a hook process really ran.
HOOK_SOURCED_RECORD_TYPES: frozenset[str] = frozenset(
    {"pretooluse_hook", "posttooluse_hook", "stop_hook"}
)

#: How recent a hook-sourced event must be for a project to report "hooked-live".
#: The class answers "is the hook channel demonstrably alive *recently*" — a
#: project whose last hook evidence predates this window is reported silent even
#: though its hooks may simply be idle, because silence is exactly the ambiguity
#: this classification exists to expose. Stated in the rendered detail, never
#: hidden behind the label.
HOOK_LIVE_WINDOW_DAYS = 7

COVERAGE_HOOKED_LIVE = "hooked-live"
COVERAGE_HOOKED_SILENT = "hooked-silent"
COVERAGE_NOT_RECORDABLE = "not-recordable"


@dataclass(frozen=True)
class HookCoverageFacts:
    """The raw inputs `classify_hook_coverage` consumes, bundled so a caller that
    gathered them separately can carry them as one object. Exists for the D28
    forked-ledger coverage-only read (founder-ruled 2026-11-11): a `LedgerFailure`
    of kind `"forked"` can still answer "does a hook-sourced row exist, and when"
    because a fork means every row's hash verifies — lineage is broken, not
    content — while a *tampered* ledger never gets these gathered at all, since
    a fabricated row could fabricate a live label."""

    total_events: int
    hook_event_count: int
    last_hook_activity: str | None
    last_activity: str | None
    # D31 (2026-11-22, founder-ratified): the borrowed-cwd provenance read — same
    # row-level trust class as the four coverage facts (every row's hash verifies
    # on a forked ledger, so where sessions were homed stays answerable at row
    # level). `None` when the read itself failed; never gathered on tampered
    # ledgers, same boundary as the rest of this object.
    provenance: SessionProvenance | None = None


@dataclass(frozen=True)
class HookCoverage:
    """One verified project ledger's hook-channel classification (D28).

    The three labels — the question each answers is "can this project's silence
    be trusted as quiet, or can the gate simply not see it?":

    - `hooked-live` — at least one hook-sourced event inside
      `HOOK_LIVE_WINDOW_DAYS` of `now`: recent proof the client's hook channel
      actually fires for this project.
    - `hooked-silent` — events exist but no hook-sourced event is inside the
      window (either none was ever recorded, or the last one is older). This is
      the ambiguous class on purpose: it covers both a dead hook channel (the
      VS Code extension-host clients that never invoke `.claude` hooks) and an
      idle-but-healthy project. `detail` always carries the last-hook timestamp
      and whether newer non-hook activity exists, so the distinction stays
      inspectable rather than guessed.
    - `not-recordable` — the ledger exists but holds zero events: enrolled on
      paper and never observed, or a workload with no session surface at all.
    """

    label: str
    detail: str


def _parse_event_timestamp(ts: str | None) -> datetime | None:
    """Ledger `events.timestamp` values are ISO-8601 UTC (Python 3.12's
    `fromisoformat` accepts a trailing `Z`). A naive parse is assumed UTC — the
    ledger's own convention. `None` on absent or unparseable input: an
    unprovable timestamp is treated as unproven, never as recent."""
    if not ts:
        return None
    try:
        parsed = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def classify_hook_coverage(
    *,
    total_events: int,
    hook_event_count: int,
    last_hook_activity: str | None,
    last_activity: str | None,
    now: datetime,
) -> HookCoverage:
    """Classifies one ledger's hook channel — pure, `now`-injected.

    Only the facts `data.py` already gathered are needed, so nothing here touches
    a ledger, a clock, or the filesystem itself — and nothing here knows or cares
    whether the ledger was verified or forked; that distinction is carried by the
    caller's render qualifier, never inside the label. A timestamp that cannot be
    parsed can never put a project in the live window — unverifiable recency
    reads as stale, which is the conservative direction for every consumer of
    this label."""
    if total_events == 0:
        return HookCoverage(
            COVERAGE_NOT_RECORDABLE,
            "ledger present, zero events recorded — enrolled but never observed, "
            "or a workload with no session surface",
        )
    if hook_event_count == 0:
        return HookCoverage(
            COVERAGE_HOOKED_SILENT,
            f"no hook-sourced event ever recorded ({total_events} event(s), all non-hook)",
        )
    last_hook_dt = _parse_event_timestamp(last_hook_activity)
    if last_hook_dt is not None and now - last_hook_dt <= timedelta(days=HOOK_LIVE_WINDOW_DAYS):
        return HookCoverage(
            COVERAGE_HOOKED_LIVE,
            f"last hook-sourced event {last_hook_activity} — inside the "
            f"{HOOK_LIVE_WINDOW_DAYS}d live window",
        )
    if last_hook_dt is None:
        detail = (
            f"last hook-sourced event {last_hook_activity} — timestamp unparseable, "
            "treated as stale (unverifiable recency never reads as live)"
        )
    else:
        detail = (
            f"last hook-sourced event {last_hook_activity} — "
            f"{(now - last_hook_dt).days}d ago, outside the {HOOK_LIVE_WINDOW_DAYS}d live window"
        )
        last_dt = _parse_event_timestamp(last_activity)
        if last_dt is not None and last_dt > last_hook_dt:
            detail += (
                f"; newer non-hook activity {last_activity} exists — sessions may be "
                "running through the CLI while hooks stay silent"
            )
    return HookCoverage(COVERAGE_HOOKED_SILENT, detail)


# ---------------------------------------------------------------------------
# Session provenance (D31 — the borrowed-cwd lens, founder-ratified 2026-11-22)
# ---------------------------------------------------------------------------
#
# Field finding (fleet relay 2026-11-22): a hook attributes every row to the
# ledger at the payload's `cwd` — the project where the work happened — but the
# *session* may be homed elsewhere (its transcript lives under another project's
# `~/.claude/projects/` dir). That is the intended storage truth (the gate
# evaluates the tree; the Stop hook reads retry counts and gate history at that
# cwd), but it means a project's session/event counts can be entirely
# foreign-session evidence: one fleet ledger held 38 hook rows, every one from
# sessions homed at two other projects, and zero from a session homed there.
# The coverage label stays honest — borrowed rows still prove the hook channel
# fires in that tree — but without a provenance read "4 sessions, 39 events"
# inflates into coverage the project never actually received. This section
# measures that, at row level, and renders it next to the label.

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def provenance_key(text: str) -> str:
    """The comparison key for "is this transcript home this project dir."

    A transcript home arrives as a flattened directory name like
    `c--Projects-Example` (the client's own encoding of `C:\\Projects\\Example`);
    the exact separator characters are client-specific and have
    drifted in the real corpus (`C--Projects-Other-ops` vs `c--...`,
    `_` handling unverifiable). Stripping every non-alphanumeric and lowercasing
    both sides makes the comparison immune to the encoding — a path and any
    reasonable flattening of it produce the same key, while a different drive or
    a different tail segment still produces a different one."""
    return _NON_ALNUM_RE.sub("", text.lower())


_TRANSCRIPT_SPLIT_RE = re.compile(r"[\\/]")


def transcript_home_dirname(transcript_path: object) -> str | None:
    """The session-home marker inside a payload `transcript_path`: the name of
    the directory the transcript file sits in (`c--Projects-Example` for
    `...\\.claude\\projects\\c--Projects-Example\\<file>.jsonl`).

    `None` on anything that isn't a usable path — the key absent, the value not
    a string, or a bare filename with no parent. Both separators are accepted:
    real payloads carry `\\`, but a client on another platform may not."""
    if not isinstance(transcript_path, str):
        return None
    parts = [p for p in _TRANSCRIPT_SPLIT_RE.split(transcript_path.strip()) if p]
    if len(parts) < 2:
        return None
    return parts[-2]


@dataclass(frozen=True)
class SessionProvenance:
    """Where the sessions recorded in one ledger were actually homed — the
    borrowed-cwd lens (D31).

    Classification is per session, over the distinct transcript-home dir names
    its events' payloads carried:

    - `home` — every observed home normalizes to this ledger's own project dir;
      the session was homed where the work was attributed.
    - `borrowed` — no observed home matches this project dir; the session's
      transcript lives under another project's corpus dir, so its events are
      foreign-session evidence recorded here (the field-observed shape above).
    - `mixed` — observed homes include this project dir AND at least one other;
      rare by construction (a session has one transcript home), surfaced as its
      own count rather than forced into either bucket.
    - `unobserved` — no event carried a usable `transcript_path` at all (Devin
      CLI hook payloads omit the field). "Unknowable" is the honest label —
      never silently counted as home, which would launder the ambiguity into
      the flattering direction.

    `observed_events`/`borrowed_events` are the event-level pair the field
    report flagged: how much of the evidence base foreign sessions wrote.
    `cwd_mismatch_sessions` counts a second anomaly of the same class — a
    session row whose recorded `cwd` doesn't normalize to the ledger it sits in.
    `borrowed_homes` holds display labels: resolved to a project name when the
    home normalizes to a project dir known under the analyzed roots, the raw
    transcript dir name otherwise (e.g. a `d--...` home whose project is gone —
    rendering the unresolved artifact verbatim is the honest output)."""

    sessions_total: int
    sessions_home: int
    sessions_borrowed: int
    sessions_mixed: int
    sessions_unobserved: int
    observed_events: int
    borrowed_events: int
    cwd_mismatch_sessions: int
    borrowed_homes: tuple[str, ...]


def provenance_detail(prov: SessionProvenance) -> str:
    """The one-line render string for a `SessionProvenance` — pure, like
    `classify_hook_coverage`: counts and labels in, honest text out."""
    parts = [f"{prov.sessions_home} home"]
    if prov.sessions_borrowed:
        parts.append(f"{prov.sessions_borrowed} borrowed")
    if prov.sessions_mixed:
        parts.append(f"{prov.sessions_mixed} mixed-home")
    if prov.sessions_unobserved:
        parts.append(f"{prov.sessions_unobserved} unobserved")
    text = f"{prov.sessions_total} session(s): " + ", ".join(parts)
    if prov.sessions_borrowed or prov.sessions_mixed:
        text += (
            f" — session home(s): {', '.join(prov.borrowed_homes)}; "
            f"{prov.borrowed_events} of {prov.observed_events} transcript-observed "
            "event(s) are foreign-session work recorded in this project"
        )
    if prov.sessions_unobserved:
        text += (
            " (unobserved: payloads carried no transcript_path — "
            "session home unknowable, never assumed home)"
        )
    if prov.cwd_mismatch_sessions:
        text += (
            f"; {prov.cwd_mismatch_sessions} session(s) record a cwd outside "
            "this project dir"
        )
    return text


__all__ = [
    "HOOK_LIVE_WINDOW_DAYS",
    "HOOK_SOURCED_RECORD_TYPES",
    "BridgeConnectEvent",
    "CoverageGap",
    "HookCoverage",
    "HookCoverageFacts",
    "SessionProvenance",
    "UnrecordablePathScan",
    "classify_hook_coverage",
    "detect_unrecordable_agent_paths",
    "discover_coverage_gaps",
    "provenance_detail",
    "provenance_key",
    "transcript_home_dirname",
]
