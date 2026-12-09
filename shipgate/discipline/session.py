"""Finds the ledger and resolves session identity for `shipgate declare-task-class`
(task 3.1 / Gate B condition 5's wiring).

**D2 (2026-11-10): "newest sessions row wins" was the bug, three fleet reports deep.**
`declare-task-class` runs as an ordinary tool call (a Bash/exec invocation), not a
hook — no stdin JSON hands it a `session_id`. The old `current_session_id` picked
`SELECT session_id FROM sessions ORDER BY rowid DESC LIMIT 1`: whichever session
happened to have inserted its `sessions` row most recently. With two live sessions in
one project — or a caller whose hooks never fire — a real declaration silently
landed on an unrelated session's blast-radius budget (found live in the fleet:
one declaration charged to a concurrent session's budget, a second misattributed
event, and a third where an exit-3 hid dead hooks). The field report spelled out
the acceptable fixes: name the session explicitly, or resolve the
*invoking* session, and fail loudly rather than misattribute.

**The real source of identity that actually exists:** the caller's own `PreToolUse`
hook row. PreToolUse fires and completes *before* the tool call executes, and both
clients' payloads carry `tool_input.command` — so by the time this CLI runs, the ledger
already contains the hook row *for this very invocation*, written by the session the
caller is actually in. `resolve_declaring_session` binds to that row (freshness +
command match), or to an explicit `--session`/`SHIPGATE_SESSION_ID`, and refuses
loudly when neither is usable. An env var set *by a hook* cannot carry identity —
hook and tool-call are sibling processes, not parent/child — so the env path is a
manual carrier for wrappers that genuinely know their id, never auto-populated.

Deliberately does not import `shipgate.hooks._common` (that module is private to the
hooks package by its own leading underscore) — the few lines needed here
(`.shipgate/ledger.db`, create parents, open a `LedgerWriter`, idempotent session-row
insert) are duplicated rather than reaching into another package's private helper.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from shipgate.ledger.state_dir import keep_state_dir_out_of_git
from shipgate.ledger.writer import LedgerWriter

DEFAULT_LEDGER_RELPATH = Path(".shipgate") / "ledger.db"

#: How old a `pretooluse_hook` row may be and still count as the pointer for *this*
#: call. The hook→tool-exec gap is normally sub-second; 120 s is generous for slow
#: clients while still refusing pointers written minutes/hours ago by other sessions —
#: the exact shape of the misattribution above (a quiet caller's hooks never
#: fired, so nothing fresh exists for it at all).
SESSION_POINTER_MAX_AGE_SECONDS = 120

#: The substring that identifies a PreToolUse payload as belonging to a
#: `declare-task-class` invocation — the documented fleet command always contains it
#: (`python -m shipgate.cli declare-task-class ...`, `shipgate.exe declare-task-class
#: ...`). A wrapper that renames the command must pass `--session`/`SHIPGATE_SESSION_ID`.
DECLARE_COMMAND_MARKER = "declare-task-class"

#: Manual session-identity carrier. NOT auto-populated — a hook process cannot export
#: env into a later tool-call process; this exists for callers (scripts, humans) that
#: know their session id and set it themselves. Precedence: `--session` flag > this >
#: hook-pointer row.
SHIPGATE_SESSION_ID_ENV = "SHIPGATE_SESSION_ID"

#: How many recent `pretooluse_hook` rows to scan for the pointer. Bounded — a scan is
#: not a correctness mechanism (the first freshness+command match wins), it just stops
#: pathological ledgers from being read row-by-row forever.
_POINTER_SCAN_LIMIT = 50


class ResolvedSession(NamedTuple):
    """The outcome of binding a `declare-task-class` call to a session.

    `source` records *how* the identity was established — `"explicit_flag"`
    (`--session`), `"env_var"` (`SHIPGATE_SESSION_ID`), or `"hook_pretooluse"` (the
    caller's own PreToolUse row for this invocation). It lands in the ledger event's
    payload so an auditor can distinguish hook-bound attribution from caller-asserted
    attribution without trusting either blindly. `evidence_event_id` is the
    `pretooluse_hook` row that carried the identity (hook path only); an auditor can
    re-check the binding against that exact row. `session_row_existed` is False when
    the CLI created the `sessions` row itself because hooks had never observed that
    session — the dead-hooks case where `--session` is the only path in."""

    session_id: str
    source: str
    evidence_event_id: int | None
    session_row_existed: bool


def utc_now_iso() -> str:
    """`YYYY-MM-DDTHH:MM:SSZ` — the exact format `shipgate.hooks._common.utc_now_iso`
    uses, kept consistent rather than inventing a second convention. Duplicated (not
    imported from `shipgate.hooks._common`, which is private to that package by its own
    leading underscore) for the same reason `open_project_ledger` below is duplicated
    rather than reached-into."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class NoSessionRecordedError(RuntimeError):
    """`.shipgate/ledger.db` has no `sessions` row yet. A declaration cannot be
    attributed to a session that doesn't exist.

    **Requirement (c), founder finding this session: this message used to assert more
    than this code actually knows.** It read as "no hook has fired yet" — true for a
    genuinely fresh project, but also the exact same rendering a project would get if
    hooks HAD been firing repeatedly and refusing every time because Claude Code handed
    them a `cwd` that didn't resolve to this directory
    (`shipgate.hooks._common.ProjectRootUnresolvableError`). That failure is loud on
    stderr at the moment it happens (see that error's docstring), but by construction —
    see requirement (a) — leaves no durable trace anywhere near `project_root`, because
    if `cwd` didn't resolve, ShipGate structurally never learned where `project_root`
    even was. There is no ledger row, no marker file, nothing this function can read
    later to tell the two cases apart. Rather than let the message quietly claim
    certainty it doesn't have, it now names both possibilities and says what to check
    for the second one — an honest "I don't know which" beats a confident guess."""


def open_project_ledger(project_root: Path) -> LedgerWriter:
    """Opens (creating if needed) `<project_root>/.shipgate/ledger.db` — the same path
    `shipgate.hooks._common.open_project_ledger` uses, so a CLI-issued declaration and a
    hook-issued `gate_evaluation` event land in the same database."""
    db_path = project_root / DEFAULT_LEDGER_RELPATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    keep_state_dir_out_of_git(db_path.parent)
    return LedgerWriter(db_path, corpus_root=project_root)


def current_session_id(writer: LedgerWriter, project_root: Path) -> str:
    """Raises `NoSessionRecordedError` if no session has ever been recorded — never
    guesses or fabricates a session id.

    **Display-default only since D2.** "Newest sessions row" is still a reasonable
    default for *read* paths (`shipgate status`/`report` show you the latest session)
    — but it is not an identity binding, and `declare-task-class` no longer uses it:
    attributing a write to whoever happened to insert last is exactly the
    misattribution bug the fleet reported. Writes go through
    `resolve_declaring_session`, which requires hook evidence or an explicit id."""
    row = writer.connection.execute(
        "SELECT session_id FROM sessions ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise NoSessionRecordedError(
            f"no ShipGate session has been recorded yet for {project_root}. Two possible "
            "reasons, and this code cannot tell you which: (1) no Claude Code hook has fired "
            "here yet (shipgate init wires up PreToolUse/PostToolUse/Stop; the first tool call "
            "after that should create one), or (2) hooks HAVE been firing but were refused "
            "because the cwd Claude Code handed them didn't resolve to this directory — check "
            "recent Claude Code hook stderr output for 'the gate did not run for this event', "
            "and confirm this is the same directory your Claude Code session is actually "
            "running in."
        )
    return row[0]


class SessionAttributionUnavailableError(RuntimeError):
    """Sessions exist in the ledger, but none can be *proven* to be the caller's:
    no `--session`, no `SHIPGATE_SESSION_ID`, and no fresh `pretooluse_hook` row
    carrying this `declare-task-class` invocation. Refusing loudly is the required
    behavior here (fleet field report, 2026-09-28) — a declaration silently landing on the
    wrong session is worse than no declaration."""


def _ensure_session_row(writer: LedgerWriter, session_id: str) -> bool:
    """Idempotent `sessions`-row insert, mirroring `shipgate.hooks._common
    .ensure_session` (duplicated per this module's stated no-private-imports rule).
    Returns True if the row already existed — callers record the difference in the
    event payload so "the CLI invented this session row" is distinguishable from
    "hooks had already observed this session." """
    exists = writer.connection.execute(
        "SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    if exists is not None:
        return True
    writer.insert_session(
        session_id=session_id,
        project_slug=Path(writer.corpus_root).name or "project",
        source_dir=".",
        cwd=str(writer.corpus_root),
        started_at=utc_now_iso(),
    )
    return False


def _event_timestamp_seconds_ago(timestamp: str, now: datetime) -> float:
    """Age of an events.timestamp ('YYYY-MM-DDTHH:MM:SSZ') in seconds relative to
    `now`. A negative value means a future-dated row (clock skew) — tolerated, since
    same-machine skew is small and the window below is the real bound."""
    ts = datetime.fromisoformat(timestamp)
    return (now - ts).total_seconds()


def resolve_declaring_session(
    writer: LedgerWriter,
    project_root: Path,
    *,
    explicit_session_id: str | None = None,
    environ: dict[str, str] | None = None,
    now: datetime | None = None,
) -> ResolvedSession:
    """Bind this `declare-task-class` call to a session, or refuse.

    Precedence: `--session` flag > `SHIPGATE_SESSION_ID` env > the caller's own
    `pretooluse_hook` row for this invocation (fresh and carrying a
    `declare-task-class` command). Never "newest sessions row wins" — that heuristic
    is what misattributed real declarations to unrelated live sessions. Raises
    `NoSessionRecordedError` when the ledger has no sessions at all (unchanged
    contract), `SessionAttributionUnavailableError` when sessions exist but none is
    provably the caller's.

    `environ`/`now` are injectable for tests; production callers leave both None."""
    env = os.environ if environ is None else environ
    now_dt = now if now is not None else datetime.now(UTC)

    explicit = explicit_session_id or env.get(SHIPGATE_SESSION_ID_ENV)
    if explicit:
        source = "explicit_flag" if explicit_session_id else "env_var"
        existed = _ensure_session_row(writer, explicit)
        return ResolvedSession(
            session_id=explicit,
            source=source,
            evidence_event_id=None,
            session_row_existed=existed,
        )

    if writer.connection.execute("SELECT 1 FROM sessions LIMIT 1").fetchone() is None:
        raise NoSessionRecordedError(
            f"no ShipGate session has been recorded yet for {project_root}. Two possible "
            "reasons, and this code cannot tell you which: (1) no Claude Code hook has fired "
            "here yet (shipgate init wires up PreToolUse/PostToolUse/Stop; the first tool call "
            "after that should create one), or (2) hooks HAVE been firing but were refused "
            "because the cwd Claude Code handed them didn't resolve to this directory — check "
            "recent Claude Code hook stderr output for 'the gate did not run for this event', "
            "and confirm this is the same directory your Claude Code session is actually "
            "running in."
        )

    rows = writer.connection.execute(
        "SELECT event_id, session_id, timestamp, raw_payload_redacted FROM events "
        "WHERE record_type = 'pretooluse_hook' ORDER BY event_id DESC LIMIT ?",
        (_POINTER_SCAN_LIMIT,),
    ).fetchall()
    freshest_age: float | None = None
    for event_id, session_id, timestamp, payload_text in rows:
        try:
            age = _event_timestamp_seconds_ago(timestamp, now_dt)
        except (TypeError, ValueError):
            continue  # unparseable timestamp — skip, never trust
        freshest_age = age if freshest_age is None else min(freshest_age, age)
        if age > SESSION_POINTER_MAX_AGE_SECONDS:
            continue
        try:
            payload = json.loads(payload_text or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        command = (payload.get("tool_input") or {}).get("command")
        if isinstance(command, str) and DECLARE_COMMAND_MARKER in command:
            return ResolvedSession(
                session_id=session_id,
                source="hook_pretooluse",
                evidence_event_id=event_id,
                session_row_existed=True,  # the hook's own ensure_session wrote it
            )

    if freshest_age is None:
        hint = (
            "no hook has ever fired in this project — the calling session's "
            "hooks may not be running"
        )
    elif freshest_age <= SESSION_POINTER_MAX_AGE_SECONDS:
        hint = (
            f"hook activity is fresh ({int(freshest_age)}s ago) but none of it carries "
            "this declare-task-class call — another session's hooks are firing while "
            "the calling session's are not"
        )
    else:
        hint = (
            f"the most recent hook activity is {int(freshest_age)}s old, beyond the "
            f"{SESSION_POINTER_MAX_AGE_SECONDS}s freshness window — the calling "
            "session's hooks may not be running"
        )
    raise SessionAttributionUnavailableError(
        f"cannot determine which session this declaration belongs to: {hint}. "
        "ShipGate will not guess — recording this declaration against the wrong "
        "session's blast-radius budget is worse than recording nothing. If hooks are "
        "genuinely dead for this session, name it explicitly: pass --session <id> "
        "or set SHIPGATE_SESSION_ID — a self-chosen id is supported; the sessions "
        "row is created on first use and the declaration marked "
        "session_id_source=explicit_flag (or env_var). To reuse an existing session "
        "id, find it in `shipgate status` output or the `sessions` table of "
        ".shipgate/ledger.db."
    )


__all__ = [
    "DECLARE_COMMAND_MARKER",
    "DEFAULT_LEDGER_RELPATH",
    "SESSION_POINTER_MAX_AGE_SECONDS",
    "SHIPGATE_SESSION_ID_ENV",
    "NoSessionRecordedError",
    "ResolvedSession",
    "SessionAttributionUnavailableError",
    "current_session_id",
    "open_project_ledger",
    "resolve_declaring_session",
    "utc_now_iso",
]
