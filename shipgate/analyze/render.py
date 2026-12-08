"""`shipgate analyze` rendering — `rich`-based terminal output. Deliberately separate
from `data.py`, same reasoning as `shipgate.report.render`: a wording change here must
never be able to change what's actually true there.

**Rendering order, and why:**

1. **Failures first, always visible, never a footnote** (hard constraint 2). A tampered
   or unreadable ledger is the single most important thing this command could report —
   burying it under a wall of healthy-looking numbers would be exactly the kind of
   quiet omission this product exists to catch elsewhere.
2. **The vacuous case renders loud and alone** (hard constraint 3) — zero ledgers found
   under any given root prints one unmistakable message and nothing that could be
   mistaken for an empty-but-clean table.
3. **Per-project sections**, each naming its own zero honestly (a project with zero
   sessions recorded says so in words, not as a blank row in a table that reads like
   "nothing wrong here").
4. **Cross-project summary last** — totals, the full 7-class verdict distribution, how
   often the gate was not green, and the most common grouped failure reasons.

Never renders `raw_payload_redacted` or any other raw payload text (hard constraint 4) —
every number here comes from `data.py`'s already-aggregated dataclasses.

Zero Claude-Code-specific imports.
"""

from __future__ import annotations

from datetime import UTC, datetime

from rich.console import Console
from rich.table import Table
from rich.text import Text

from shipgate.verdicts import ALL_VERDICTS, Verdict

from .coverage import (
    COVERAGE_HOOKED_LIVE,
    COVERAGE_HOOKED_SILENT,
    COVERAGE_NOT_RECORDABLE,
    CoverageGap,
    HookCoverageFacts,
    SessionProvenance,
    UnrecordablePathScan,
    classify_hook_coverage,
    provenance_detail,
)
from .data import (
    STRAY_WALK_PRUNE_DIRS,
    AggregatedTokenMetric,
    AnalyzeResult,
    ProjectStats,
    TokenMetric,
    VerdictReasonCount,
    aggregate_failure_reasons,
    aggregate_token_metric,
    aggregate_verdicts_by_class,
)

#: Same verdict->style mapping as `shipgate.report.render`, duplicated rather than
#: imported — that mapping is private (`_VERDICT_STYLE`) to a different package, the
#: same private-boundary convention `shipgate.report.data` itself follows elsewhere.
_VERDICT_STYLE = {
    Verdict.VERIFIED.value: "bold green",
    Verdict.CONTRADICTED.value: "bold red",
    Verdict.UNVERIFIED_VACUOUS.value: "bold yellow",
    Verdict.UNVERIFIED.value: "dim white",
    Verdict.PENDING_RECHECK.value: "cyan",
    Verdict.QUARANTINED_FLAKY.value: "magenta",
    Verdict.TARGET_UNREACHABLE.value: "bold yellow",
}


#: Finding 2 (founder review): production writes never populate `events.tokens_*` —
#: see `TokenMetric`'s own docstring in `data.py`. `_format_token_metric` and
#: `_format_aggregated_token_metric` are the one place that decides how "not recorded"
#: reads, so every call site says it the same way rather than each inventing its own
#: wording for the same fact.
def _format_token_metric(metric: TokenMetric) -> str:
    return f"{metric.total:,}" if metric.recorded else "not recorded"


def _format_aggregated_token_metric(metric: AggregatedTokenMetric) -> str:
    if metric.recorded_project_count == 0:
        return "not recorded"
    if metric.recorded_project_count < metric.total_project_count:
        missing = metric.total_project_count - metric.recorded_project_count
        return f"{metric.total:,} (partial — not recorded for {missing} of {metric.total_project_count} project(s))"
    return f"{metric.total:,}"


def _token_line(prefix: str, tokens_input: TokenMetric, tokens_output: TokenMetric, tokens_cache_read: TokenMetric) -> Text:
    if not (tokens_input.recorded or tokens_output.recorded or tokens_cache_read.recorded):
        return Text(
            f"{prefix}: not recorded — hooks do not record token counts yet "
            "(a future transcript-ingest feature; this is a real gap, not a measured zero)."
        )
    return Text(
        f"{prefix}: {_format_token_metric(tokens_input)} in / {_format_token_metric(tokens_output)} out / "
        f"{_format_token_metric(tokens_cache_read)} cache-read"
    )


def _cross_project_token_line(
    tokens_input: AggregatedTokenMetric, tokens_output: AggregatedTokenMetric, tokens_cache_read: AggregatedTokenMetric
) -> Text:
    if not (tokens_input.recorded_project_count or tokens_output.recorded_project_count or tokens_cache_read.recorded_project_count):
        return Text(
            "Tokens across all projects: not recorded anywhere — hooks do not record token "
            "counts yet (a future transcript-ingest feature; this is a real gap, not a "
            "measured zero)."
        )
    return Text(
        f"Tokens across all projects: {_format_aggregated_token_metric(tokens_input)} in / "
        f"{_format_aggregated_token_metric(tokens_output)} out / "
        f"{_format_aggregated_token_metric(tokens_cache_read)} cache-read"
    )


def _vacuous_message(result: AnalyzeResult) -> Text:
    roots_str = ", ".join(str(r) for r in result.roots) if result.roots else "(no roots given)"
    return Text(
        "OBSERVED NOTHING — no *.shipgate/ledger.db found under any given root.\n"
        f"Roots searched: {roots_str}\n"
        "This is not a clean result: it means analyze had nothing at all to examine, "
        "not that every project is healthy. Check the --roots value(s) above.\n"
        "(Any coverage gaps, blind-spot findings, or stray ledgers below are real "
        "observations — the vacuous verdict is about ledgers only.)",
        style="bold yellow",
    )


def _coverage_gaps_section(gaps: list[CoverageGap]) -> Table | None:
    """D23: the directories `discover_ledgers` provably cannot return. Rendered with
    the failures-tables' own visibility rule — first-class, named, never a footnote
    — because "a project the gate knows nothing about" is exactly the failure shape
    this command exists to surface."""
    if not gaps:
        return None
    table = Table(
        title=(
            f"⚠ {len(gaps)} coverage gap(s) — project-shaped directories with no "
            "ShipGate ledger (silence here is NOT coverage)"
        ),
        expand=True,
    )
    table.add_column("Project")
    table.add_column("Class")
    table.add_column("Directory")
    table.add_column("Why flagged", overflow="fold")
    for gap in gaps:
        if gap.kind == "enrolled_no_ledger":
            klass = Text("ENROLLED, no ledger", style="bold yellow")
        else:
            klass = Text("UNENROLLED", style="bold yellow")
        table.add_row(gap.project_slug, klass, str(gap.path), ", ".join(gap.markers))
    return table


def _blind_spot_section(scan: UnrecordablePathScan | None, console: Console) -> None:
    """D27: client-log evidence of work paths hooks cannot record. Prints only when
    something real was observed — a machine with no supported client logs at all
    gets silence here, not a vacuous 'no blind spots found' claim."""
    if scan is None or not scan.observed_anything:
        return
    if not scan.has_blind_spot_signal:
        searched = ", ".join(str(d) for d in scan.found_dirs) or "none"
        console.print(
            Text(
                f"Agent blind-spot scan: {scan.host} client logs found ({searched}); "
                f"{scan.log_files_scanned} file(s) scanned (last {scan.scan_window_days}d, "
                f"{scan.log_files_skipped_outside_window} older skipped) — no "
                f"{scan.path_kind} activity observed.",
                style="dim white",
            )
        )
        return
    console.print(
        Text(
            f"⚠ UNRECORDABLE PATH OBSERVED — {scan.host} {scan.path_kind}: "
            f"{scan.connect_count} connect event(s) in client logs "
            f"({scan.log_files_scanned} file(s) scanned, last {scan.scan_window_days}d; "
            f"{scan.heartbeat_count} heartbeat(s)). Work over this path fires no hooks "
            "and writes no ledger rows — fleet silence overlapping these timestamps is "
            "COVERAGE UNKNOWN, not 'covered and quiet':",
            style="bold yellow",
        )
    )
    shown = scan.connects[:10]
    for connect in shown:
        slugs = ", ".join(connect.project_slugs_seen) or "no project path under the roots seen in this log"
        console.print(
            Text(f"    {connect.timestamp}  {connect.log_path.name}  → {slugs}", style="yellow")
        )
    if len(scan.connects) > len(shown):
        console.print(
            Text(
                f"    … and {len(scan.connects) - len(shown)} more recorded connect(s) "
                "(full set is in the result object; capped at 10 for display)",
                style="yellow",
            )
        )
    if scan.connect_count > len(scan.connects):
        console.print(
            Text(
                f"    (plus {scan.connect_count - len(scan.connects)} connect(s) beyond "
                "the detail cap — the count above is the true total)",
                style="yellow",
            )
        )


def _forked_coverage_cell(kind: str, facts: HookCoverageFacts | None, now: datetime) -> Text:
    """D28 (2026-11-11, founder-ruled): a FORKED ledger's coverage-only label —
    shared by the failures table (`LedgerFailure.kind`) and the strays table
    (`StrayLedger.status`), so the same trust boundary renders identically in
    both places.

    The same pure `classify_hook_coverage` the verified-project section uses —
    no special-casing inside the classifier — with the qualifier carried here at
    render, where the claim's strength is decided: "row-level read, not
    aggregate-verified." A fork can lose rows but not fabricate verified ones,
    so this label can only ever under-report liveness — the safe direction.
    Tampered and unreadable ledgers get `—`: fabricated rows could fabricate a
    live label, so their content is never read."""
    if kind != "forked" or facts is None:
        return Text("—", style="dim white")
    coverage = classify_hook_coverage(
        total_events=facts.total_events,
        hook_event_count=facts.hook_event_count,
        last_hook_activity=facts.last_hook_activity,
        last_activity=facts.last_activity,
        now=now,
    )
    cell = Text(
        f"{coverage.label} — {coverage.detail} "
        "(forked ledger — row-level read, not aggregate-verified)",
        style=_COVERAGE_STYLES[coverage.label],
    )
    prov = facts.provenance
    if prov is not None and prov.sessions_total:
        cell.append(
            f"\nprovenance: {provenance_detail(prov)}",
            style=_provenance_style(prov),
        )
    return cell


def _failures_section(result: AnalyzeResult) -> Table | None:
    if not result.failures:
        return None
    now = datetime.now(UTC)
    table = Table(title=f"⚠ {len(result.failures)} ledger(s) could not be trusted or read", expand=True)
    table.add_column("Project")
    table.add_column("Status")
    table.add_column("Ledger")
    table.add_column("Detail", overflow="fold")
    table.add_column("Coverage", overflow="fold")
    for failure in result.failures:
        # tampered = red (forgery-class, worst news); forked/unreadable = yellow —
        # a forked ledger verifies every row but isn't a single line, an anomaly to
        # surface loudly, styled distinctly from an outright tamper verdict.
        status_style = "bold red" if failure.kind == "tampered" else "bold yellow"
        table.add_row(
            failure.project_slug,
            Text(failure.kind.upper(), style=status_style),
            str(failure.ledger_path),
            failure.detail,
            _forked_coverage_cell(failure.kind, failure.coverage_facts, now),
        )
    return table


def _verdicts_table(title: str, counts: dict[str, int]) -> Table:
    table = Table(title=title, expand=True)
    table.add_column("Verdict")
    table.add_column("Count", justify="right")
    for verdict in ALL_VERDICTS:
        count = counts.get(verdict.value, 0)
        style = _VERDICT_STYLE.get(verdict.value, "")
        table.add_row(Text(verdict.value, style=style), str(count))
    return table


def _reasons_table(title: str, reasons: list[VerdictReasonCount]) -> Table:
    table = Table(title=title, expand=True)
    table.add_column("Verdict")
    table.add_column("Reason", overflow="fold")
    table.add_column("Count", justify="right")
    if not reasons:
        table.add_row("(none recorded)", "", "0")
        return table
    for item in reasons:
        style = _VERDICT_STYLE.get(item.verdict, "")
        table.add_row(Text(item.verdict, style=style), item.reason or "(no reason recorded)", str(item.count))
    return table


_COVERAGE_STYLES = {
    COVERAGE_HOOKED_LIVE: "green",
    COVERAGE_HOOKED_SILENT: "yellow",
    COVERAGE_NOT_RECORDABLE: "bold yellow",
}


def _provenance_style(prov: SessionProvenance) -> str:
    """Borrowed/mixed/cwd-mismatch sessions are the anomaly D31 exists to
    surface — styled loud. An all-home/unobserved ledger renders quiet."""
    if prov.sessions_borrowed or prov.sessions_mixed or prov.cwd_mismatch_sessions:
        return "yellow"
    return "dim white"


def _coverage_line(project: ProjectStats, console: Console) -> None:
    """D28: the tri-state hook-coverage class, printed before anything else in
    the project section because it frames how every number below it should be
    read — a "0 events" ledger means something different when the hook channel
    is proven live than when the client may never have fired one. `now` is taken
    at render time; the classifier itself is pure and separately tested."""
    coverage = classify_hook_coverage(
        total_events=sum(project.events_by_record_type.values()),
        hook_event_count=project.hook_event_count,
        last_hook_activity=project.last_hook_activity,
        last_activity=project.last_activity,
        now=datetime.now(UTC),
    )
    console.print(
        Text(
            f"Coverage: {coverage.label} — {coverage.detail}",
            style=_COVERAGE_STYLES[coverage.label],
        )
    )
    prov = project.provenance
    if prov is not None and prov.sessions_total:
        console.print(
            Text(
                f"Provenance: {provenance_detail(prov)}",
                style=_provenance_style(prov),
            )
        )


def _project_section(project: ProjectStats, console: Console) -> None:
    console.print()
    console.rule(f"[bold]{project.project_slug}[/bold]  ({project.ledger_path})")

    _coverage_line(project, console)

    if project.session_count == 0:
        console.print(
            Text(
                "0 sessions recorded — nothing has been observed in this ledger yet. "
                "This is reported as it is, not folded into the zeroed rows below as if it "
                "were a clean result.",
                style="bold yellow",
            )
        )
        return

    console.print(
        Text(
            f"{project.session_count} session(s) · {project.claim_count} claim(s) · "
            f"first activity {project.first_activity or 'unknown'} · "
            f"last activity {project.last_activity or 'unknown'}"
        )
    )
    if project.looks_synthetic:
        console.print(
            Text(
                "⚠ SYNTHETIC-LOOKING DATA: more than one session, but every one of them "
                "shares the exact same first/last-activity timestamp — real usage across "
                "sessions essentially never lands on one identical instant; this is the "
                "signature of a generated perf/test fixture, not organic use. Shown here "
                "for transparency; excluded from the cross-project totals below so it "
                "cannot skew the single statistic most likely to be quoted.",
                style="bold red",
            )
        )
    if project.superseded_events or project.superseded_sessions:
        console.print(
            Text(
                f"{project.superseded_events} event(s) and {project.superseded_sessions} "
                "session(s) carry append-only supersession marks (test_row / "
                "stale_path_migration) — still present in the raw counts below, "
                "excluded from gate-evaluation inputs only.",
                style="yellow",
            )
        )
    events_table = Table(title="Events by record_type", expand=True)
    events_table.add_column("record_type")
    events_table.add_column("Count", justify="right")
    for record_type, count in sorted(project.events_by_record_type.items()):
        events_table.add_row(record_type, str(count))
    console.print(events_table)

    console.print(_verdicts_table("Verdicts by class", project.verdicts_by_class))

    green = project.gate_evaluations_green
    total = project.gate_evaluations_total
    not_green = total - green
    gate_style = "bold red" if total and not_green else "bold green" if total else "dim white"
    console.print(
        Text(
            f"Gate evaluations: {total} recorded, {green} green, {not_green} not green"
            if total
            else "Gate evaluations: none recorded",
            style=gate_style,
        )
    )
    if project.gate_evaluations_pass_refused:
        console.print(
            Text(
                f"Of those not green, in {project.gate_evaluations_pass_refused} an earlier pass was refused: "
                "the re-check saw nothing (or followed one that did).",
                style="bold red",
            )
        )
    if project.failure_reason_counts:
        console.print(_reasons_table("Most common failure reasons", project.failure_reason_counts))

    console.print(_token_line("Tokens", project.tokens_input, project.tokens_output, project.tokens_cache_read))


def _cross_project_section(result: AnalyzeResult, console: Console) -> None:
    console.print()
    console.rule("[bold]Cross-project[/bold]")

    if not result.projects:
        if result.failures:
            pointer = "see the failures section above."
        elif result.strays:
            pointer = (
                "the only ledgers found were strays — see the 'outside project "
                "roots' section above; they are never aggregated here by design."
            )
        else:
            pointer = "no ledgers were found at all."
        console.print(
            Text(
                f"No project ledger was readable well enough to aggregate — {pointer}",
                style="bold yellow",
            )
        )
        return

    synthetic_projects = [p for p in result.projects if p.looks_synthetic]
    real_projects = [p for p in result.projects if not p.looks_synthetic]
    if synthetic_projects:
        names = ", ".join(p.project_slug for p in synthetic_projects)
        console.print(
            Text(
                f"{len(synthetic_projects)} project(s) excluded from the totals below as "
                f"synthetic-looking data — not silently dropped, named here: {names} (see "
                "the ⚠ banner in each one's own section above for why).",
                style="bold yellow",
            )
        )
    if not real_projects:
        console.print(
            Text(
                "No non-synthetic-looking project ledger to aggregate — see the exclusion "
                "line above.",
                style="bold yellow",
            )
        )
        return

    healthy = [p for p in real_projects if p.session_count > 0]
    if not healthy:
        console.print(
            Text(
                f"{len(real_projects)} ledger(s) read and verified, all with 0 sessions "
                "recorded — nothing has happened in any of them yet. This is reported as "
                "it is, not shown as an empty summary that could be mistaken for a clean "
                "result.",
                style="bold yellow",
            )
        )
        return

    total_sessions = sum(p.session_count for p in real_projects)
    total_claims = sum(p.claim_count for p in real_projects)
    total_gate = sum(p.gate_evaluations_total for p in real_projects)
    total_gate_green = sum(p.gate_evaluations_green for p in real_projects)
    total_gate_not_green = total_gate - total_gate_green

    console.print(
        Text(
            f"{len(real_projects)} project(s) read and verified · {total_sessions} session(s) · "
            f"{total_claims} claim(s)"
        )
    )
    console.print(
        _cross_project_token_line(
            aggregate_token_metric(real_projects, "tokens_input"),
            aggregate_token_metric(real_projects, "tokens_output"),
            aggregate_token_metric(real_projects, "tokens_cache_read"),
        )
    )
    if total_gate:
        pct_green = 100.0 * total_gate_green / total_gate
        console.print(
            Text(
                f"Gate evaluations across all projects: {total_gate} recorded, "
                f"{total_gate_green} green ({pct_green:.0f}%), {total_gate_not_green} not green",
                style="bold red" if total_gate_not_green else "bold green",
            )
        )
    else:
        console.print(Text("Gate evaluations across all projects: none recorded", style="dim white"))

    console.print(_verdicts_table("Verdicts by class, across all projects", aggregate_verdicts_by_class(real_projects)))
    console.print(
        _reasons_table(
            "Most common failure reasons, across all projects", aggregate_failure_reasons(real_projects)
        )
    )


def _stray_ledgers_section(result: AnalyzeResult, console: Console) -> None:
    """D25: ledgers found under the roots but outside every declared project
    location — each verified read-only with the same machinery project ledgers
    get, rendered in their own section, never aggregated into the totals (each
    one is a valid ledger for a session root the model doesn't list; merging
    them would conflate distinct session roots — the exact failure this product
    exists to catch)."""
    if not result.strays:
        return
    verified = [s for s in result.strays if s.status == "verified"]
    shells = [s for s in verified if s.is_shell]
    now = datetime.now(UTC)
    console.print()
    console.print(
        Text(
            f"⚠ {len(result.strays)} ledger(s) outside project roots — verified "
            "read-only, reported separately, NEVER aggregated into the totals "
            "above or below. Each is a real hash-chained ledger for a session "
            "root the model doesn't list.",
            style="bold yellow",
        )
    )
    table = Table(expand=True)
    table.add_column("Ledger (relative to root)")
    table.add_column("Status")
    table.add_column("Events", justify="right")
    table.add_column("Sessions", justify="right")
    table.add_column("Kind")
    table.add_column("Note", overflow="fold")
    table.add_column("Coverage", overflow="fold")
    for stray in result.strays:
        if stray.status == "verified":
            status = Text("VERIFIED", style="green")
        else:
            status = Text(
                stray.status.upper(),
                style="bold red" if stray.status == "tampered" else "bold yellow",
            )
        if stray.status != "verified":
            kind = Text("—", style="dim white")  # unreadable: no counts to classify
        elif stray.is_shell:
            kind = Text("shell", style="dim white")
        else:
            kind = Text("session root")
        note = ""
        if stray.linked_checkout:
            note = f"inside {stray.linked_checkout}"
        if stray.detail:
            note = f"{note}; {stray.detail}" if note else stray.detail
        table.add_row(
            stray.relative_path,
            status,
            str(stray.event_count),
            str(stray.session_count),
            kind,
            note,
            _forked_coverage_cell(stray.status, stray.coverage_facts, now),
        )
    console.print(table)
    console.print(
        Text(
            f"{len(verified)} verified · {len(shells)} shell(s) "
            "(≤2 events and ≤1 session — a tool's cwd briefly landing in a "
            "subdir), rest are real session-root ledgers. Walk pruned "
            f"{', '.join(sorted(STRAY_WALK_PRUNE_DIRS))} — a ledger inside one "
            "of those is not looked for.",
            style="dim white",
        )
    )


def _render_coverage(result: AnalyzeResult, console: Console) -> None:
    gaps_table = _coverage_gaps_section(result.coverage_gaps)
    if gaps_table is not None:
        console.print()
        console.print(gaps_table)
    _blind_spot_section(result.unrecordable_path_scan, console)
    _stray_ledgers_section(result, console)
    # D21 (founder-ruled 2026-11-11): the session-scoped model's standing blind
    # spot, stated in the report rather than left for a reader to rediscover —
    # "the gap is stated in reports, not hidden."
    console.print(
        Text(
            "Scope note: daemons and other non-session workloads (deterministic "
            "executors, scheduled jobs) are outside this report's session-scoped "
            "model — their absence here is a stated gap, not hidden silence.",
            style="dim white",
        )
    )


def render_analyze(result: AnalyzeResult, console: Console) -> None:
    """Renders the full `shipgate analyze` output to `console`. Callers pass a real
    `rich.console.Console()` for terminal output, or `Console(record=True, ...)` in
    tests to capture the exact text without a real terminal."""
    if result.is_vacuous:
        console.print(_vacuous_message(result))
        _render_coverage(result, console)
        return

    failures_table = _failures_section(result)
    if failures_table is not None:
        console.print(failures_table)

    _render_coverage(result, console)

    for project in result.projects:
        _project_section(project, console)

    _cross_project_section(result, console)


__all__ = ["render_analyze"]
