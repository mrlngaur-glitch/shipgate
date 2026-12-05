"""`shipgate analyze` — read-only cross-project ledger aggregation and statistics.

Founder-authorized scope addition, outside the original Launch Month plan -- a read-only
cross-project reporting tool over ledgers this project already writes, not a new data
source. Reads other projects' own `.shipgate/ledger.db` files, never writes to any of
them, creates no central database. See `data.py`'s module docstring for the full design
and the five hard constraints this package is built against.

Zero Claude-Code-specific imports.
"""

from .coverage import (
    BridgeConnectEvent,
    CoverageGap,
    HookCoverageFacts,
    UnrecordablePathScan,
    detect_unrecordable_agent_paths,
    discover_coverage_gaps,
)
from .data import (
    FAILURE_VERDICT_CLASSES,
    STRAY_WALK_PRUNE_DIRS,
    AggregatedTokenMetric,
    AnalyzeResult,
    LedgerFailure,
    ProjectStats,
    StrayLedger,
    TokenMetric,
    VerdictReasonCount,
    aggregate_failure_reasons,
    aggregate_token_metric,
    aggregate_verdicts_by_class,
    analyze,
    discover_ledgers,
    discover_stray_ledgers,
    gather_one_ledger,
    gather_stray_ledgers,
    open_ledger_readonly,
)
from .render import render_analyze

__all__ = [
    "FAILURE_VERDICT_CLASSES",
    "STRAY_WALK_PRUNE_DIRS",
    "AggregatedTokenMetric",
    "AnalyzeResult",
    "BridgeConnectEvent",
    "CoverageGap",
    "HookCoverageFacts",
    "LedgerFailure",
    "ProjectStats",
    "StrayLedger",
    "TokenMetric",
    "UnrecordablePathScan",
    "VerdictReasonCount",
    "aggregate_failure_reasons",
    "aggregate_token_metric",
    "aggregate_verdicts_by_class",
    "analyze",
    "detect_unrecordable_agent_paths",
    "discover_coverage_gaps",
    "discover_ledgers",
    "discover_stray_ledgers",
    "gather_one_ledger",
    "gather_stray_ledgers",
    "open_ledger_readonly",
    "render_analyze",
]
