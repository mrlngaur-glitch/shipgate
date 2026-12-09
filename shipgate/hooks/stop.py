"""`Stop` hook entrypoint. **This is where the gate actually gates** (task 2.6,
Phase 2): if the project has a shipfile at `<project>/shipfile.yaml`, every
`Stop` calls `shipgate.gate.evaluate_gate` and blocks the stop when the gate isn't green,
up to the retry cap — Gate B condition #1 ("a false completion is blocked") and
condition #4 ("the retry cap produces an honest red") both live here.

**Which folder is `<project>`** (D49): the hook's `cwd`, or its nearest parent that has
a `shipfile.yaml` (`_common.resolve_project_root`). Below, `cwd` means that folder.

**No shipfile in `cwd` or above it** — nothing to gate on; behaves exactly as before
(writes the observational event, always allows the stop).

**Shipfile present but invalid** (`ShipfileSyntaxError` / `ShipfileValidationError`) —
fail OPEN, not blocked: a broken shipfile is not a `done_conditions` failure, and
hard-blocking a project with no way to know what to fix would be its own bug, not a
completion gate. Logged to stderr and recorded as an event; the stop is allowed.

**Shipfile present but UNREADABLE** (`OSError`, `UnicodeError` — permissions, a
directory where a file was expected, undecodable bytes) — same fail-open decision,
and since D3 (Session 064+), recorded as a `gate_failure` event instead of falling
into the generic catch and vanishing after one stderr line.

**D3: every gate failure is now recorded, and the next session says so.** Before
this change the failure modes had three different outcomes: a killed/timed-out/
crashed gate left a dangling `gate_started` that the next hook reconciled into
`gate_incomplete` (a bare fact — no class, no duration, no condition); an unreadable
shipfile and any in-process crash hit only stderr and vanished; a dead ledger used
the `gate_unavailable.json` marker (kept — the ledger cannot record its own death).
Now: a `gate_progress` row per dispatchable condition names the condition a killed
gate died inside; `gate_incomplete` carries `failure_class`/`duration_seconds`/
`condition_id`; caught failures write a `gate_failure` row (`failure_class` —
`shipfile_unreadable`/`shipfile_invalid`/`hook_error` — plus `stage`,
`duration_seconds`, `error_class`, `error`, and the in-flight `condition_id` where
one exists); and the NEXT Stop hook announces those rows on stderr before doing its
own work. `gate_failure` is a terminal record type — a recorded crash closes its
`gate_started`, never double-reports as abandoned. The recording path itself is
fail-safe: `_record_gate_failure` can never raise (a failure inside it is reported
as "could not be recorded" rather than crashing the hook a second time), and the
progress/surfacing writes are best-effort — observability never takes the gate
down. No new verdict class: all of this is `events.record_type`, outside the frozen
7-class taxonomy entirely.

**Shipfile present and valid** — `evaluate_gate` runs every dispatchable condition for
real (real subprocesses, real filesystem, real ledger reads) and returns one of three
outcomes:

- green (`all_dispatchable_green`) — allowed, exit 0, no `decision` key.
- not green, retries remain (`should_block`) — `{"decision": "block", "reason": ...}`,
  naming every failing condition and why, so the agent has something concrete to act on.
- not green, retry cap hit (`exhausted`) — **allowed anyway** (the loop-breaker: an
  infinite block loop is a worse failure than releasing an honest red — this project's
  own standing rule). `evaluation.release_reason` — the same failing conditions, explicitly labelled
  "honest red, not a pass" — is written to stderr (no verified stdout field exists yet
  for a non-blocking informational message; a Ship Report, later phase, will read this
  from the ledger's own `gate_evaluation` event, which always carries it too).

**Founder review finding, fixed this session: a retry-cap ceiling that silently narrows
what the shipfile declared is exactly the behavior this product blocks agents for.** If
`evaluate_gate` reports `ceiling_binding=True` (the shipfile's own `max_retries` exceeded
`shipgate.gate.orchestrator`'s defensive cap and was actually truncated), this hook writes
a stderr warning **at shipfile-load time**, every attempt, not just once — cheap, and
never silently dropped. `block_reason`/`release_reason` also name the effective number
whenever the ceiling is the reason this attempt's retry budget ran out sooner than the
shipfile requested — see `shipgate.gate.orchestrator`'s module docstring, design decision
3, and its standing rule: **if the code knows something the user would want to know, the
verdict or the visible output carries it, never a comment alone.**

Respects Claude Code's own loop-prevention contract exactly as before: `stop_hook_active`
is read but not specially branched on. The documented idiom (official hooks reference,
same page as the 8-block citation below) is to check this field and exit early the moment
it's `true` — this hook deliberately does not follow that idiom, because it collapses to
"retry at most once, ever," while this module's whole point is a *counted* retry budget.
`shipgate.gate.orchestrator`'s own ledger-derived `prior_blocking_attempts` count is a strictly
more precise signal than that boolean flag for exactly this purpose, and its retry ceiling stays
verified well below Claude Code's own default 8-consecutive-block override regardless
(https://code.claude.com/docs/en/hooks-guide, "Stop hook hits the block cap": "Claude Code
overrides a Stop hook after it blocks eight times in a row without progress.") — see that
module's docstring for the full citation and the `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` caveat.

Wired into `settings.json` as:

    {"hooks": {"Stop": [{"hooks": [{"type": "command",
        "command": "python -m shipgate.hooks.stop"}]}]}}

**Investigated for the same encoding-crash class as `shipgate.cli`'s confirmed Gate C
blocker (Session 011), then precisely scoped rather than assumed identical:** this
module's stderr writes use U+2014 with several sitting outside any try/except — but
`sys.stderr`'s default error handler is CPython's own `'backslashreplace'` (confirmed by
direct interpreter inspection and a negative-control test), so none of them actually
crash on cp437/cp932 the way the CLI's stdout writes did. The block-decision JSON path
(`json.dumps`) was never at risk either — it ASCII-escapes non-ASCII by default.
`_common.ensure_utf8_streams()` (called first thing in `run()`, here and in
`pretooluse.py`/`posttooluse.py`) is kept anyway as defense-in-depth against a future
write that doesn't have this default in mind — see its own docstring for the full
reasoning, including why it is not being reported as a second confirmed blocker.

**Founder review finding, Finding 6, a decision recorded before task 3.4 was built:
the outer fail-open catch below also swallows a broken
ledger, and the thing that failed is also the thing that would have recorded evidence of
the failure.** Reproduced live: a corrupted `ledger.db`, `ledger.db`'s path occupied by a
directory, and an ACL-denied `.shipgate/` all released the stop with empty stdout (no
`decision` key — **allowed**) and a stderr line nothing durable ever captures — silence
indistinguishable from a healthy, green project, forever, because a corrupted ledger does
not self-heal. Third appearance of this exact shape (Finding 1's dead interpreter,
Finding 5's destroyed pipe, now a dead ledger).

**Decision (P12): keep fail-open as the mechanism — the loop-breaker rationale for it is
real — but make it loud and durable, escalating from silent-but-recorded to a loud block
only once a failure proves it isn't self-healing**, mirroring
`shipgate.gate.orchestrator.evaluate_gate`'s own already-proven retry-cap/exhaustion shape
in the opposite direction (escalating INTO a block, not out of one). `sqlite3.Error` gets
its own boundary, narrower than the existing generic `except Exception` below (which stays
exactly as-is for anything else — a bug in `evaluate_gate` unrelated to ledger I/O is a
different, still-genuinely-unanticipated class this decision doesn't touch):

1. Every ledger failure is durably tracked in `<cwd>/.shipgate/gate_unavailable.json` — a
   plain sibling file of `ledger.db`, deliberately NOT part of the hash-chained ledger
   (it has to survive the ledger being broken, so it can't live inside it).
2. The 1st consecutive failure fails open exactly as before (a genuinely transient
   hiccup — a momentary lock, a brief disk issue — gets one free pass), but is now durably
   recorded rather than vanishing into unrecorded stderr noise.
3. The 2nd through `_GATE_UNAVAILABLE_GRACE + _GATE_UNAVAILABLE_MAX_BLOCKS`th consecutive
   failure BLOCKS — the only channel this project has that's actually visible to the
   user/agent in the moment (stderr on a non-blocking hook isn't surfaced to either). The
   reason text is explicit this is a ShipGate infrastructure problem, not a code problem.
4. Past that cap, this mechanism exhausts — stops blocking (an infinite block loop on an
   unrecoverable condition is exactly what this project's own standing rule warns against) and fails open again,
   but says so explicitly rather than silently reverting to Finding 6's original behavior.
5. A successful ledger open clears the marker — a self-healed ledger returns to fully
   invisible, normal operation.
6. **Named, accepted residual gap, not silently glossed over:** if `.shipgate/` itself is
   locked down enough that even the marker file can't be written, there is no way to
   distinguish a 1st from a 5th failure without guessing — "never guess on
   architecture" rules that out. Falls back to the original Finding 6 behavior for this
   one sub-case only: fail open, stderr only.

Rejected alternatives: always hard-blocking on the very
first ledger failure (rejected — a corrupted-file-class error can be transient on a real
machine, and hard-blocking a user's legitimate work on the first occurrence of something
that might resolve itself next turn is report §2.2's "a gate that blocks wrongly once at
launch kills the product," self-inflicted); doing nothing (rejected — this is the status
quo Finding 6 reports, and task 3.4's Ship Report is the only surface that could ever say
"the gate did not run this session," which today it cannot).

**Founder finding, a Gate C blocker, this session: the gate trusted `cwd` absolutely too.**
`open_project_ledger`'s old `mkdir(parents=True, exist_ok=True)` never checked whether
`cwd` already existed — reproduced live: an unresolvable `cwd` made it silently build a
whole new directory tree wherever `cwd` pointed and write a real ledger there, while the
actual project got no `.shipgate/` at all, and every hook exited 0 with empty stdout AND
empty stderr. Same trust-boundary family as the shipfile-integrity gap (also known,
also accepted for now, also not yet fixed): the gate trusting a piece of external,
unverified data absolutely. That one is the shipfile; this one is the hook payload.
**Fixed at the root**
(`shipgate.hooks._common.open_project_ledger`, see `ProjectRootUnresolvableError`'s
docstring), not bolted onto this one call site — every place a payload field resolves a
filesystem path was enumerated (grep, every hit listed with its disposition) rather than
patched from memory. This module's own `except ProjectRootUnresolvableError` clause,
below, is the resulting stderr-loud, still-fail-open handling for *this* hook
specifically — deliberately NOT routed through the P12 marker mechanism above, since that
marker requires a resolvable `cwd` to write to (see that except clause's own comment).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from shipgate.gate import DEFAULT_SHIPFILE_FILENAME, evaluate_gate
from shipgate.shipfile import ShipfileSyntaxError, ShipfileValidationError, load_shipfile

from ._common import (
    DEFAULT_TRANSCRIPT_TIER,
    GATE_FAILURE_RECORD_TYPE,
    GATE_INCOMPLETE_RECORD_TYPE,
    GATE_PROGRESS_RECORD_TYPE,
    GATE_STARTED_RECORD_TYPE,
    HookInputError,
    ProjectRootUnresolvableError,
    ensure_session,
    ensure_utf8_streams,
    open_project_ledger,
    read_hook_input,
    reconcile_abandoned_gates,
    resolve_project_root,
    utc_now_iso,
)

_SOURCE_FILE = "<live-hook:Stop>"

_GATE_UNAVAILABLE_MARKER_RELPATH = Path(".shipgate") / "gate_unavailable.json"

#: 1 free, silent-but-recorded pass before escalating to a block — a momentary lock or
#: disk hiccup plausibly resolves within one retry; recurring identically past that is a
#: real signal, not noise.
_GATE_UNAVAILABLE_GRACE = 1

#: Consecutive failures BLOCKED after the grace period before this mechanism gives up and
#: exhausts (fails open) to avoid an infinite block loop. `1 grace + 5
#: blocks` = 6 total, deliberately reusing `shipgate.gate.orchestrator.
#: _MAX_EFFECTIVE_RETRIES`'s own verified-safe margin under Claude Code's default
#: 8-consecutive-block override, for the identical reason that number is sized that way.
_GATE_UNAVAILABLE_MAX_BLOCKS = 5


def _gate_unavailable_marker_path(cwd: str) -> Path:
    return Path(cwd) / _GATE_UNAVAILABLE_MARKER_RELPATH


def _read_gate_unavailable_marker(cwd: str) -> dict[str, Any]:
    """`{}` for "no marker, or unreadable" — both mean "treat as no prior failures,"
    never an error in their own right; this file is a best-effort aid, not a source of
    truth anything else depends on."""
    try:
        return json.loads(_gate_unavailable_marker_path(cwd).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_gate_unavailable_marker(cwd: str, data: dict[str, Any]) -> bool:
    """Best-effort, never raises. Returns whether the write succeeded — callers use this
    to know whether the escalation counter is trustworthy at all (see the module
    docstring's accepted residual gap when `.shipgate/` itself can't be written)."""
    path = _gate_unavailable_marker_path(cwd)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        return False
    return True


def _clear_gate_unavailable_marker(cwd: str) -> None:
    """Best-effort, never raises — called the moment the ledger opens successfully, so a
    self-healed ledger returns to fully invisible, normal operation with no stale count
    carried forward."""
    try:
        _gate_unavailable_marker_path(cwd).unlink(missing_ok=True)
    except OSError:
        pass


def _handle_ledger_unavailable(cwd: str, session_id: str, exc: Exception, now: str) -> None:
    """Called when opening or using the ledger raised a `sqlite3.Error` — see the module
    docstring's P12 decision for the full reasoning behind this escalation."""
    prior = _read_gate_unavailable_marker(cwd)
    consecutive = prior.get("consecutive_failures", 0) + 1
    marker = {
        "consecutive_failures": consecutive,
        "last_error": str(exc),
        "last_seen": now,
        "first_seen": prior.get("first_seen", now),
        "session_id": session_id,
    }
    tracked = _write_gate_unavailable_marker(cwd, marker)

    if not tracked:
        sys.stderr.write(
            f"shipgate Stop hook: internal error (non-blocking): {exc} — could not even "
            "record this failure (.shipgate/ itself may be unwritable); not blocking\n"
        )
        return

    if consecutive <= _GATE_UNAVAILABLE_GRACE:
        sys.stderr.write(f"shipgate Stop hook: internal error (non-blocking): {exc}\n")
        return

    if consecutive <= _GATE_UNAVAILABLE_GRACE + _GATE_UNAVAILABLE_MAX_BLOCKS:
        sys.stdout.write(
            json.dumps(
                {
                    "decision": "block",
                    "reason": (
                        f"ShipGate could not run its gate check for {consecutive} consecutive "
                        "attempts — this is a ShipGate infrastructure problem, not your code "
                        f"(run `shipgate doctor` or check .shipgate/ledger.db). Error: {exc}"
                    ),
                }
            )
        )
        return

    marker["exhausted"] = True
    _write_gate_unavailable_marker(cwd, marker)
    sys.stderr.write(
        f"shipgate Stop hook: gate unavailable for {consecutive} consecutive attempts — "
        "giving up blocking to avoid an infinite loop (not a pass; needs manual "
        f"investigation, see .shipgate/gate_unavailable.json). Error: {exc}\n"
    )


def _record_gate_failure(
    cwd: str,
    session_id: str,
    *,
    now: str,
    duration_seconds: float,
    failure_class: str,
    stage: str,
    exc: BaseException,
    gate_started_event_id: int | None,
) -> bool:
    """D3 (Session 064+): write one `gate_failure` ledger row for a failure the hook
    itself observed — so a crashed gate is distinguishable from a green one in the
    ledger, not just for the three seconds stderr was visible.

    **Fail-safe by construction:** the whole body is one `try` — a failure inside
    the failure-recorder returns `False`, it can never raise. One fresh ledger open
    plus one insert, bounded internally by the writer's `busy_timeout` and retried
    never: a hook must not hang, and a recording path that itself hangs would be the
    loop this product forbids. A `False` return means "the failure was NOT durably
    recorded" — callers report that on stderr alongside the original error."""
    try:
        condition_id = None
        with open_project_ledger(cwd) as writer:
            if gate_started_event_id is not None:
                # The last gate_progress row after this gate's sentinel names the
                # condition in flight when it died. Progress rows carry the session
                # that owns them, so the lookup is session-scoped: under concurrent
                # sessions another session's progress can interleave after this
                # sentinel and must not be mistaken for this gate's.
                row = writer.connection.execute(
                    "SELECT raw_payload_redacted FROM events WHERE record_type = ? AND session_id = ? "
                    "AND event_id > ? ORDER BY event_id DESC LIMIT 1",
                    (GATE_PROGRESS_RECORD_TYPE, session_id, gate_started_event_id),
                ).fetchone()
                if row and row[0]:
                    try:
                        condition_id = json.loads(row[0]).get("condition_id")
                    except ValueError:
                        condition_id = None
            writer.insert_event(
                session_id=session_id,
                source_file=_SOURCE_FILE,
                source_offset=0,
                transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                record_type=GATE_FAILURE_RECORD_TYPE,
                timestamp=now,
                raw_payload={
                    "failure_class": failure_class,
                    "stage": stage,
                    "condition_id": condition_id,
                    "gate_started_event_id": gate_started_event_id,
                    "duration_seconds": round(duration_seconds, 3),
                    "error_class": type(exc).__name__,
                    "error": str(exc),
                },
            )
        return True
    except Exception:  # noqa: BLE001 — the failure-recorder must never crash the hook
        return False


#: Record types the next Stop hook surfaces on stderr — failure evidence written by a
#: previous run that nothing else will ever say out loud. `gate_incomplete` is absent
#: deliberately: `reconcile_abandoned_gates` already announces each abandoned gate the
#: moment it writes the row.
_SURFACED_FAILURE_RECORD_TYPES = (GATE_FAILURE_RECORD_TYPE, "gate_shipfile_invalid")

#: Cap on per-Stop stderr lines for surfaced failures — a project that kept failing
#: must not turn the first healthy Stop into an unbounded wall of history.
_SURFACE_FAILURES_LIMIT = 5


def _surface_gate_failures(writer, *, current_stop_event_id: int) -> None:
    """D3 (Session 064+): announce — on stderr, at the NEXT session's first hook —
    every `gate_failure`/`gate_shipfile_invalid` row recorded since the previous
    `stop_hook` event. The window (previous stop_hook, this stop_hook) is what makes
    each failure surface exactly once: this run's own `stop_hook` row is already
    written (the caller passes its id), so a failure THIS run later records lands in
    the next run's window instead. Never raises — surfacing is observability, not a
    thing the gate may die on."""
    try:
        prev = writer.connection.execute(
            "SELECT event_id FROM events WHERE record_type = 'stop_hook' AND event_id < ? "
            "ORDER BY event_id DESC LIMIT 1",
            (current_stop_event_id,),
        ).fetchone()
        since = prev[0] if prev else -1
        rows = writer.connection.execute(
            "SELECT event_id, session_id, record_type, raw_payload_redacted FROM events "
            "WHERE event_id > ? AND record_type IN (?, ?) ORDER BY event_id",
            (since, *_SURFACED_FAILURE_RECORD_TYPES),
        ).fetchall()
        for event_id, failed_session, record_type, payload_text in rows[:_SURFACE_FAILURES_LIMIT]:
            try:
                payload = json.loads(payload_text) if payload_text else {}
            except ValueError:
                payload = {}
            failure_class = payload.get("failure_class") or record_type
            detail = payload.get("error") or payload.get("reason") or ""
            condition = payload.get("condition_id")
            sys.stderr.write(
                f"shipgate Stop hook: a previous gate run failed and was recorded "
                f"({record_type}, session {failed_session!r}): {failure_class}"
                + (f" at {payload.get('stage')}" if payload.get("stage") else "")
                + (f" inside condition {condition!r}" if condition else "")
                + (f" — {detail}" if detail else "")
                + ". The session it belonged to ended ungated; this is NOT a pass.\n"
            )
        if len(rows) > _SURFACE_FAILURES_LIMIT:
            sys.stderr.write(
                f"shipgate Stop hook: ...and {len(rows) - _SURFACE_FAILURES_LIMIT} more recorded "
                "gate failure(s) in the ledger — run `shipgate doctor` for the full list.\n"
            )
    except Exception:  # noqa: BLE001, S110 — surfacing is observability; never a hook failure
        pass


def run(stdin_text: str | None = None) -> int:
    """Same fail-open contract as `pretooluse.run` — see that module and the package
    docstring. A block decision is written to stdout as JSON (Claude Code reads it on
    exit 0); every other path (no shipfile, invalid shipfile, green, exhausted, or any
    internal error) allows the stop, exit 0 — stdout stays empty in every non-blocking
    case (the only channel Claude Code actually reads as a decision), though exhausted
    and ceiling-binding cases still write an explanatory line to stderr (see module
    docstring)."""
    ensure_utf8_streams()
    try:
        payload = read_hook_input(stdin_text)
    except HookInputError as exc:
        sys.stderr.write(f"shipgate Stop hook: {exc} — skipping, not blocking\n")
        return 0

    session_id = payload["session_id"]
    cwd = resolve_project_root(payload["cwd"])  # D49: the project, not the subfolder
    # D3: state carried to the outer catch so a crash can be RECORDED, not just
    # stderr'd — the stage the run reached, this run's sentinel id (if it got that
    # far), and a monotonic clock for duration (wall-clock `now` strings are
    # second-resolution and unsuitable for sub-second failure timing).
    started_monotonic = time.monotonic()
    stage = "opening_ledger"
    gate_started_event_id: int | None = None

    try:
        try:
            with open_project_ledger(cwd) as writer:
                # The ledger opened -- if it was previously failing, it has healed. See
                # the module docstring's P12 decision: cleared here, immediately, rather
                # than deferred, so a later failure in this same block (a disk filling up
                # mid-write, say) is correctly treated as a fresh 1st occurrence, not
                # conflated with old, already-resolved failures.
                _clear_gate_unavailable_marker(cwd)
                ensure_session(writer, session_id=session_id, cwd=cwd)
                now = utc_now_iso()
                stage = "recording_stop_event"
                stop_event_id = writer.insert_event(
                    session_id=session_id,
                    source_file=_SOURCE_FILE,
                    source_offset=0,
                    transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                    record_type="stop_hook",
                    permission_mode=payload.get("permission_mode"),
                    timestamp=now,
                    raw_payload=payload,
                )

                # D3: surface failures a previous run recorded before this run does
                # anything else -- the ledger said "the gate failed"; nobody else ever
                # repeats that out loud. See _surface_gate_failures for the windowing.
                stage = "surfacing_prior_failures"
                _surface_gate_failures(writer, current_stop_event_id=stop_event_id)

                # Before anything else that could itself die: close out any gate
                # evaluation that began and never finished. Deliberately placed ahead of
                # this invocation's own `gate_started` row so it can never reconcile
                # itself. See `reconcile_abandoned_gates`.
                stage = "reconciling_abandoned_gates"
                for abandoned_session in reconcile_abandoned_gates(
                    writer, source_file=_SOURCE_FILE, now=now
                ):
                    sys.stderr.write(
                        f"shipgate Stop hook: a previous gate evaluation (session "
                        f"{abandoned_session!r}) began and never completed — recorded as "
                        f"{GATE_INCOMPLETE_RECORD_TYPE!r}. That session ended WITHOUT being "
                        "gated; nothing was verified. Run `shipgate doctor` for detail.\n"
                    )

                shipfile_path = Path(cwd) / DEFAULT_SHIPFILE_FILENAME
                if not shipfile_path.exists():
                    return 0

                stage = "loading_shipfile"
                try:
                    shipfile = load_shipfile(shipfile_path)
                except (ShipfileSyntaxError, ShipfileValidationError) as exc:
                    sys.stderr.write(f"shipgate Stop hook: invalid shipfile, not gating: {exc} — not blocking\n")
                    writer.insert_event(
                        session_id=session_id,
                        source_file=_SOURCE_FILE,
                        source_offset=0,
                        transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                        record_type="gate_shipfile_invalid",
                        timestamp=now,
                        raw_payload={
                            "failure_class": "shipfile_invalid",
                            "stage": stage,
                            "duration_seconds": round(time.monotonic() - started_monotonic, 3),
                            "error_class": type(exc).__name__,
                            "error": str(exc),
                        },
                    )
                    return 0
                except (OSError, UnicodeError) as exc:
                    # D3: an unreadable shipfile (permissions, a directory where a file
                    # was expected, undecodable bytes) is a gate FAILURE, not an invalid
                    # document — and before this change it fell into the generic catch
                    # below and vanished after one stderr line. Recorded durably, still
                    # fail-open: an unreadable shipfile is not a done_conditions failure
                    # either (same precedent as the invalid-shipfile path above).
                    sys.stderr.write(f"shipgate Stop hook: shipfile unreadable, not gating: {exc} — not blocking\n")
                    writer.insert_event(
                        session_id=session_id,
                        source_file=_SOURCE_FILE,
                        source_offset=0,
                        transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                        record_type=GATE_FAILURE_RECORD_TYPE,
                        timestamp=now,
                        raw_payload={
                            "failure_class": "shipfile_unreadable",
                            "stage": stage,
                            "condition_id": None,
                            "gate_started_event_id": None,
                            "duration_seconds": round(time.monotonic() - started_monotonic, 3),
                            "error_class": type(exc).__name__,
                            "error": str(exc),
                        },
                    )
                    return 0

                # The sentinel. Written before evaluation starts so that a hook killed
                # part-way through leaves proof it was killed, rather than leaving a
                # ledger indistinguishable from one where the gate passed cleanly.
                stage = "recording_gate_started"
                gate_started_event_id = writer.insert_event(
                    session_id=session_id,
                    source_file=_SOURCE_FILE,
                    source_offset=0,
                    transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                    record_type=GATE_STARTED_RECORD_TYPE,
                    timestamp=now,
                    raw_payload={
                        "condition_count": len(shipfile["done_conditions"]),
                        "started_at": now,
                    },
                )

                # D3: one gate_progress row per dispatchable condition, written the
                # moment its checker starts -- so a killed gate names the condition it
                # died inside. Best-effort by wrapping: observability must never be
                # what takes the gate down (the sqlite catch below would otherwise
                # treat a transient busy on a progress row as ledger death).
                def _on_condition_start(condition_id: str, index: int, total: int) -> None:
                    try:
                        writer.insert_event(
                            session_id=session_id,
                            source_file=_SOURCE_FILE,
                            source_offset=0,
                            transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                            record_type=GATE_PROGRESS_RECORD_TYPE,
                            timestamp=utc_now_iso(),
                            raw_payload={
                                "gate_started_event_id": gate_started_event_id,
                                "condition_id": condition_id,
                                "condition_index": index,
                                "condition_count": total,
                            },
                        )
                    except Exception:  # noqa: BLE001, S110 — progress is best-effort observability
                        pass

                stage = "evaluating_gate"
                evaluation = evaluate_gate(
                    shipfile, Path(cwd), session_id, writer, now=now,
                    on_condition_start=_on_condition_start,
                )
                stage = "writing_decision"
                if evaluation.ceiling_binding:
                    sys.stderr.write(
                        f"shipgate Stop hook: shipfile gate_policy.max_retries="
                        f"{shipfile['gate_policy']['max_retries']} exceeds ShipGate's own safety "
                        f"ceiling and was capped at {evaluation.effective_max_retries} for this "
                        "session — the requested retry budget will not be fully honored "
                        "(shipgate/gate/orchestrator.py, design decision 3)\n"
                    )
                if evaluation.should_block:
                    sys.stdout.write(json.dumps({"decision": "block", "reason": evaluation.block_reason}))
                elif evaluation.exhausted:
                    sys.stderr.write(f"shipgate Stop hook: {evaluation.release_reason}\n")
                else:
                    # **Pilot finding, 2026-09-11 (pilot project): the hook was completely
                    # silent on success — exit 0, not a byte of output.** So a gate that
                    # evaluated everything and a gate that was killed at the host's
                    # budget produced the identical observable result: nothing. That is
                    # precisely why nobody noticed for 23 days. A pass now says it
                    # passed, and says what it looked at, so that silence means one
                    # thing only: the gate did not run.
                    #
                    # stderr, never stdout: stdout is the channel Claude Code parses as
                    # a decision, and it must stay empty in every non-blocking case.
                    dispatched = [outcome for outcome in evaluation.conditions if outcome.dispatchable]
                    skipped = len(evaluation.conditions) - len(dispatched)
                    summary = ", ".join(
                        f"{outcome.condition_id}: {outcome.check_result.verdict.value}" for outcome in dispatched
                    )
                    sys.stderr.write(
                        f"shipgate Stop hook: gate green — {len(dispatched)} condition(s) evaluated"
                        + (f", {skipped} not dispatchable (no checker; NOT counted as passing)" if skipped else "")
                        + (f" [{summary}]" if summary else "")
                        + "\n"
                    )
        except ProjectRootUnresolvableError as exc:
            # See _common.ProjectRootUnresolvableError's docstring. Deliberately NOT
            # routed through _handle_ledger_unavailable/P12's marker escalation: that
            # marker lives at <cwd>/.shipgate/gate_unavailable.json, and if cwd itself
            # doesn't resolve to a real directory there is nowhere legitimate to write
            # it -- doing so would repeat the exact bug this branch exists to stop.
            # Fails open on the decision every time (the loop-breaker rule stands), but
            # never silently: this is the one channel that's actually visible.
            sys.stderr.write(f"shipgate Stop hook: {exc} — the gate did not run for this event, not blocking\n")
            return 0
        except sqlite3.Error as exc:
            # Narrower than the generic catch below -- see the module docstring's P12
            # decision. The ledger itself is the thing that failed, so it cannot be used
            # to record that it failed; _handle_ledger_unavailable uses a plain sibling
            # file instead.
            _handle_ledger_unavailable(cwd, session_id, exc, utc_now_iso())
            return 0
    except Exception as exc:  # noqa: BLE001 — deliberate fail-open boundary, see package docstring
        # D3: the crash is recorded before it is reported. A recorded failure closes
        # its gate_started sentinel (gate_failure is a terminal record type), so the
        # next session sees the diagnosis instead of only an unexplained
        # gate_incomplete; if the record itself fails, stderr says THAT too --
        # "recorded nowhere" is itself reported, never assumed.
        recorded = _record_gate_failure(
            cwd,
            session_id,
            now=utc_now_iso(),
            duration_seconds=time.monotonic() - started_monotonic,
            failure_class="hook_error",
            stage=stage,
            exc=exc,
            gate_started_event_id=gate_started_event_id,
        )
        sys.stderr.write(
            f"shipgate Stop hook: internal error (non-blocking) at stage {stage}: {exc}"
            + ("" if recorded else " — the failure could NOT be recorded to the ledger either")
            + "\n"
        )
        return 0

    return 0


def main() -> int:
    return run()


if __name__ == "__main__":
    sys.exit(main())
