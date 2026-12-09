"""`PreToolUse` hook entrypoint. Observational only this session (see package
docstring) — writes one `events` row per tool call about to happen, never blocks.

Wired into `settings.json` as:

    {"hooks": {"PreToolUse": [{"hooks": [{"type": "command",
        "command": "python -m shipgate.hooks.pretooluse"}]}]}}

Reads the hook's JSON from stdin, same as Claude Code invokes it.
"""

from __future__ import annotations

import sys

from ._common import (
    DEFAULT_TRANSCRIPT_TIER,
    HookInputError,
    ProjectRootUnresolvableError,
    ensure_session,
    ensure_utf8_streams,
    open_project_ledger,
    read_hook_input,
    resolve_project_root,
    utc_now_iso,
)

_SOURCE_FILE = "<live-hook:PreToolUse>"


def run(stdin_text: str | None = None) -> int:
    """Returns the process exit code. Never raises — a hook that crashes is a hook that
    breaks the user's session; every failure path here degrades to "wrote nothing this
    time" plus a stderr note, not an uncaught traceback."""
    ensure_utf8_streams()
    try:
        payload = read_hook_input(stdin_text)
    except HookInputError as exc:
        sys.stderr.write(f"shipgate PreToolUse hook: {exc} — skipping, not blocking\n")
        return 0

    session_id = payload["session_id"]
    cwd = resolve_project_root(payload["cwd"])  # D49: the project, not the subfolder

    try:
        with open_project_ledger(cwd) as writer:
            ensure_session(writer, session_id=session_id, cwd=cwd)
            writer.insert_event(
                session_id=session_id,
                source_file=_SOURCE_FILE,
                source_offset=0,  # live write, not an ingest offset into a file
                transcript_tier=DEFAULT_TRANSCRIPT_TIER,
                record_type="pretooluse_hook",
                uuid=payload.get("tool_use_id"),
                permission_mode=payload.get("permission_mode"),
                timestamp=utc_now_iso(),
                raw_payload=payload,
            )
    except ProjectRootUnresolvableError as exc:
        # See _common.ProjectRootUnresolvableError's docstring — a hook must never
        # create a project root it didn't find. Fails open on the decision (this is an
        # observational hook, it never blocked anyway), but loudly: silence here is
        # exactly the bug this branch exists to stop being possible.
        sys.stderr.write(f"shipgate PreToolUse hook: {exc} — the gate did not run for this event, not blocking\n")
        return 0
    except Exception as exc:  # noqa: BLE001 — deliberate fail-open boundary, see package docstring
        sys.stderr.write(f"shipgate PreToolUse hook: internal error (non-blocking): {exc}\n")
        return 0

    return 0


def main() -> int:
    return run()


if __name__ == "__main__":
    sys.exit(main())
