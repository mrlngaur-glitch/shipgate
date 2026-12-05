"""Task 3.1 — `shipgate.discipline.init.run_init`, the merge-never-overwrite writer.
Every test writes real files to a real `tmp_path` and reads them back — the "does the
file on disk actually say what we claim" standard this project applies everywhere else.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from shipgate.discipline.init import DEFAULT_SETTINGS_JSON_RELPATH, run_init
from shipgate.discipline.templates import (
    CLAUDE_MD_BEGIN_MARKER,
    CLAUDE_MD_END_MARKER,
    build_hooks_fragment,
)
from shipgate.shipfile import load_shipfile

_INTENT = "Ship the thing"
_TEST_CMD = "python -m pytest"

#: The commands `init` actually emits — Session 010's fix: the absolute interpreter path
#: this test process itself runs under, never the bare string "python" (a Gate C blocker
#: the founder caught: wrong "python" resolution + hooks' own fail-open design meant a
#: dead hook and a working one were indistinguishable to the user). Quoted since
#: Session 048 (pilot project, 2026-09-21, P0): Claude Code runs hook commands through Git
#: Bash on Windows, and an unquoted path with a space (every real path in this fleet)
#: fails at the shell before Python is ever reached — see `templates.py`.
_EXPECTED_PRETOOLUSE_COMMAND = f'"{sys.executable}" -m shipgate.hooks.pretooluse'
_EXPECTED_POSTTOOLUSE_COMMAND = f'"{sys.executable}" -m shipgate.hooks.posttooluse'
_EXPECTED_STOP_COMMAND = f'"{sys.executable}" -m shipgate.hooks.stop'


# --- fresh directory: everything written ------------------------------------------------


def test_fresh_directory_writes_all_three_files(tmp_path: Path):
    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.shipfile.action == "written"
    assert result.claude_md.action == "written"
    assert result.settings_json.action == "written"
    assert not result.any_refused

    assert (tmp_path / "shipfile.yaml").exists()
    assert (tmp_path / "CLAUDE.md").exists()
    assert (tmp_path / DEFAULT_SETTINGS_JSON_RELPATH).exists()


def test_generated_shipfile_actually_parses_and_validates(tmp_path: Path):
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    shipfile = load_shipfile(tmp_path / "shipfile.yaml")
    assert shipfile["intent"]["summary"] == _INTENT
    assert shipfile["done_conditions"][0]["command"] == _TEST_CMD
    assert shipfile["task_classes"]["high_risk_change"]["risk_tier"] == "high"


def test_generated_settings_json_has_all_three_hook_events(tmp_path: Path):
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    data = json.loads((tmp_path / DEFAULT_SETTINGS_JSON_RELPATH).read_text(encoding="utf-8"))
    for event, expected_command in [
        ("PreToolUse", _EXPECTED_PRETOOLUSE_COMMAND),
        ("PostToolUse", _EXPECTED_POSTTOOLUSE_COMMAND),
        ("Stop", _EXPECTED_STOP_COMMAND),
    ]:
        commands = [h["command"] for group in data["hooks"][event] for h in group["hooks"]]
        assert expected_command in commands


def test_generated_settings_json_never_emits_a_bare_python_command(tmp_path: Path):
    """The Gate C blocker, Session 010: a bare "python" resolves against whatever's on
    PATH when Claude Code spawns the hook, which may not be the interpreter ShipGate was
    installed into — and every hook fails open silently, so a dead hook and a working
    one look identical to the user. `init` must emit an absolute interpreter path."""
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    data = json.loads((tmp_path / DEFAULT_SETTINGS_JSON_RELPATH).read_text(encoding="utf-8"))
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        for group in data["hooks"][event]:
            for handler in group["hooks"]:
                assert handler["command"] != f"python -m shipgate.hooks.{event.lower()}"
                interpreter = handler["command"].rsplit(" -m ", 1)[0].strip('"')
                assert Path(interpreter).is_absolute()


def test_generated_claude_md_carries_the_task_class_declaration_instruction(tmp_path: Path):
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    text = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert "declare-task-class" in text
    assert CLAUDE_MD_BEGIN_MARKER in text
    assert CLAUDE_MD_END_MARKER in text


def test_generated_claude_md_gives_an_absolute_quoted_cli_path_not_a_bare_shipgate(tmp_path: Path):
    """Root-cause fix, Session 048 (pilot project, 2026-09-21, P0): a bare `shipgate`
    depends on PATH, which the fleet's own PATH proved unreliable (a dead pre-migration
    `D:\\...` entry). The doctrine block must give an absolute, quoted interpreter path
    instead, the same trust-chain fix already applied to the hook commands."""
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    text = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert f'"{sys.executable}" -m shipgate.cli declare-task-class' in text
    assert "\n    shipgate declare-task-class" not in text
    assert "__SHIPGATE_CLI__" not in text  # the placeholder must never leak unsubstituted


# --- shipfile.yaml: always refuse if one already exists, the founder's exact ask --------


def test_shipfile_already_present_is_always_refused_never_overwritten(tmp_path: Path):
    (tmp_path / "shipfile.yaml").write_text("this is not even valid yaml: [", encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.shipfile.action == "refused"
    assert "already exists" in result.shipfile.reason
    # untouched -- proves this isn't a "refused but wrote anyway" bug
    assert (tmp_path / "shipfile.yaml").read_text(encoding="utf-8") == "this is not even valid yaml: ["


def test_shipfile_refusal_does_not_block_the_other_two_files(tmp_path: Path):
    (tmp_path / "shipfile.yaml").write_text("existing: true\n", encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.shipfile.action == "refused"
    assert result.claude_md.action == "written"
    assert result.settings_json.action == "written"
    assert result.any_refused
    # Session 011: a shipfile-only refusal is by design, not a problem -- distinct from
    # any_refused (the raw fact) and asserted separately so the two never drift apart.
    assert not result.needs_user_attention


def test_needs_user_attention_true_when_claude_md_merge_genuinely_fails(tmp_path: Path):
    (tmp_path / "CLAUDE.md").write_text(
        f"{CLAUDE_MD_BEGIN_MARKER}\nno end marker\n", encoding="utf-8"
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.claude_md.action == "refused"
    assert result.needs_user_attention


def test_needs_user_attention_true_when_settings_json_merge_genuinely_fails(tmp_path: Path):
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{ not valid json", encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "refused"
    assert result.needs_user_attention


# --- CLAUDE.md: append-only merge, idempotent, never touches existing content -----------


def test_claude_md_absent_writes_a_fresh_file(tmp_path: Path):
    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    assert result.claude_md.action == "written"


def test_claude_md_present_without_markers_appends_never_replaces(tmp_path: Path):
    original = "# My Project\n\nSome instructions the user wrote themselves.\n"
    (tmp_path / "CLAUDE.md").write_text(original, encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.claude_md.action == "merged"
    text = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert text.startswith(original.rstrip("\n"))
    assert CLAUDE_MD_BEGIN_MARKER in text
    assert "Some instructions the user wrote themselves." in text


def test_claude_md_rerun_is_idempotent(tmp_path: Path):
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    first_text = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")

    # Re-run against the SAME project (shipfile.yaml now exists, so it refuses -- but
    # CLAUDE.md's own merge logic runs independently and should report "unchanged").
    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.claude_md.action == "unchanged"
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == first_text


def test_claude_md_broken_marker_pair_is_refused_not_guessed(tmp_path: Path):
    (tmp_path / "CLAUDE.md").write_text(
        f"# Project\n\n{CLAUDE_MD_BEGIN_MARKER}\nhand-edited, no end marker\n",
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.claude_md.action == "refused"
    assert "marker" in result.claude_md.reason
    # untouched
    assert "hand-edited, no end marker" in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")


def test_claude_md_markers_in_wrong_order_is_refused(tmp_path: Path):
    (tmp_path / "CLAUDE.md").write_text(
        f"{CLAUDE_MD_END_MARKER}\nsomething\n{CLAUDE_MD_BEGIN_MARKER}\n",
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.claude_md.action == "refused"


# --- .claude/settings.json: additive JSON merge, refuses only when unsafe ---------------


def test_settings_json_absent_writes_a_fresh_file(tmp_path: Path):
    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    assert result.settings_json.action == "written"


def test_settings_json_preserves_unrelated_keys_and_unrelated_hooks(tmp_path: Path):
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "model": "opus",
                "hooks": {
                    "PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "merged"
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    assert data["model"] == "opus"
    pretool_commands = [h["command"] for group in data["hooks"]["PreToolUse"] for h in group["hooks"]]
    assert "echo mine" in pretool_commands
    assert _EXPECTED_PRETOOLUSE_COMMAND in pretool_commands


def test_settings_json_rerun_is_idempotent_no_duplicate_entries(tmp_path: Path):
    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    first_data = json.loads(settings_path.read_text(encoding="utf-8"))

    (tmp_path / "shipfile.yaml").unlink()  # let shipfile write again too, irrelevant here
    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "unchanged"
    second_data = json.loads(settings_path.read_text(encoding="utf-8"))
    assert second_data == first_data
    stop_commands = [h["command"] for group in second_data["hooks"]["Stop"] for h in group["hooks"]]
    assert stop_commands.count(_EXPECTED_STOP_COMMAND) == 1


def test_settings_json_malformed_existing_json_is_refused_not_guessed(tmp_path: Path):
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{ not valid json", encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "refused"
    assert "not valid JSON" in result.settings_json.reason
    assert settings_path.read_text(encoding="utf-8") == "{ not valid json"


def test_settings_json_non_object_top_level_is_refused(tmp_path: Path):
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("[1, 2, 3]", encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "refused"


def test_settings_json_non_array_hook_event_is_refused(tmp_path: Path):
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"hooks": {"Stop": "not-an-array"}}), encoding="utf-8")

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "refused"
    assert "hooks.Stop" in result.settings_json.reason


# --- Finding 1 (Session 010): stale/pre-fix interpreter commands are updated in place --


def test_settings_json_upgrades_a_pre_fix_bare_python_command_in_place(tmp_path: Path):
    """A settings.json written by a pre-Session-010 build of `init` (bare "python",
    the Gate C blocker) is recognized as ShipGate's own entry by command *suffix* and
    corrected in place on the next `init` run — not silently duplicated, not silently
    left broken."""
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {"matcher": "*", "hooks": [{"type": "command", "command": "python -m shipgate.hooks.stop"}]}
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "merged"
    assert "updated" in result.settings_json.reason
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    stop_handlers = [h for group in data["hooks"]["Stop"] for h in group["hooks"]]
    assert len(stop_handlers) == 1  # corrected in place, not duplicated
    assert stop_handlers[0]["command"] == _EXPECTED_STOP_COMMAND


def test_settings_json_upgrades_a_stale_absolute_interpreter_path_in_place(tmp_path: Path):
    """A moved/deleted venv scenario: an absolute path from a *different* interpreter
    than the one running `init` now. Still recognized as ShipGate's own entry (by
    suffix) and corrected in place — simply re-running `shipgate init` self-heals this,
    per the module docstring's stated residual-gap note."""
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    stale_command = r"C:\old\deleted\venv\Scripts\python.exe -m shipgate.hooks.pretooluse"
    settings_path.write_text(
        json.dumps(
            {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": stale_command}]}]}}
        ),
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "merged"
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    pretool_handlers = [h for group in data["hooks"]["PreToolUse"] for h in group["hooks"]]
    assert len(pretool_handlers) == 1
    assert pretool_handlers[0]["command"] == _EXPECTED_PRETOOLUSE_COMMAND


def test_settings_json_does_not_touch_an_unrelated_hook_with_a_similar_looking_command(tmp_path: Path):
    """A user's own, unrelated command that happens to also invoke "-m shipgate.hooks.
    stop" (contrived, but the suffix-match logic must not be fooled by substring
    presence outside the actual command) is not what this guards against directly --
    what it guards is that ShipGate never touches a command that doesn't end with its
    own suffix. This test pins that boundary."""
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    unrelated_command = "python -m shipgate.hooks.stop --extra-flag-that-changes-the-suffix"
    settings_path.write_text(
        json.dumps(
            {"hooks": {"Stop": [{"matcher": "*", "hooks": [{"type": "command", "command": unrelated_command}]}]}}
        ),
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "merged"
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    stop_handlers = [h["command"] for group in data["hooks"]["Stop"] for h in group["hooks"]]
    assert unrelated_command in stop_handlers  # untouched
    assert _EXPECTED_STOP_COMMAND in stop_handlers  # ShipGate's own added alongside it
    assert len(stop_handlers) == 2


# --- fleet-rollout finding 2026-09-11: the timeout fix had to reach EXISTING installs ---


def test_rerunning_init_adds_a_missing_timeout_to_an_existing_hook_entry(tmp_path):
    """**Self-caught while preparing the fleet rollout.** `build_hooks_fragment` started
    emitting an explicit `timeout` (pilot report §1c), but the settings.json merge only
    reconciled `command` — so every already-installed project would have kept inheriting
    the host default forever, and a re-run would have said "nothing to change". The fix
    would have reached only brand-new installs: nobody in the existing fleet."""
    import json
    import sys

    from shipgate.discipline.init import run_init

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    # Exactly the shape a pre-fix `shipgate init` left behind: correct command, no timeout.
    settings.write_text(
        json.dumps({
            "hooks": {
                event: [{"matcher": "*", "hooks": [{
                    "type": "command",
                    "command": f"{sys.executable} -m shipgate.hooks.{module}",
                }]}]
                for event, module in (
                    ("PreToolUse", "pretooluse"), ("PostToolUse", "posttooluse"), ("Stop", "stop")
                )
            }
        }, indent=2),
        encoding="utf-8",
    )

    run_init(tmp_path, intent_summary="x", test_command="pytest -q")

    merged = json.loads(settings.read_text(encoding="utf-8"))
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        handler = merged["hooks"][event][0]["hooks"][0]
        assert "timeout" in handler, f"{event} still has no timeout after re-running init"
        assert isinstance(handler["timeout"], int)
    assert merged["hooks"]["Stop"][0]["hooks"][0]["timeout"] == 300


def test_init_never_overrides_a_timeout_the_user_set_deliberately(tmp_path):
    """Additive merge, not replacement. A `timeout` a user chose is their declared config,
    and silently narrowing a user's declared config is the exact behaviour this product
    blocks agents for."""
    import json
    import sys

    from shipgate.discipline.init import run_init

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps({
            "hooks": {
                "Stop": [{"matcher": "*", "hooks": [{
                    "type": "command",
                    "command": f"{sys.executable} -m shipgate.hooks.stop",
                    "timeout": 900,  # the user's own deliberate, larger budget
                }]}]
            }
        }, indent=2),
        encoding="utf-8",
    )

    run_init(tmp_path, intent_summary="x", test_command="pytest -q")

    merged = json.loads(settings.read_text(encoding="utf-8"))
    assert merged["hooks"]["Stop"][0]["hooks"][0]["timeout"] == 900, (
        "init overwrote a timeout the user set deliberately"
    )


# --- Session 053 (fleet finding, Phase A): `matcher: "*"`, which every pre-fix `init`
# emitted, is Claude-Code-only syntax — an invalid regex under Devin's matcher
# semantics, which is why the fleet's Pre/Post hooks never dispatched there. The
# template now emits "" (documented match-all under BOTH clients), and the merge
# reconciles our own stale "*" on re-run — without that, re-running `init` reported
# "unchanged" and the fleet stayed broken forever. -------------------------------------


def test_hooks_fragment_emits_empty_string_matcher_match_all_under_both_clients():
    """Work-order (f): "" is the documented match-all under Devin's regex semantics
    AND Claude Code's matcher (which also accepts "*" or omitted). "*" only ever
    worked under Claude — the emitted value must be the one that's correct in both."""
    fragment = build_hooks_fragment()
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        assert fragment["hooks"][event][0]["matcher"] == ""


def test_rerun_repairs_shipgate_emitted_star_matcher_in_place(tmp_path: Path):
    """Work-order (e), first half: the exact shape every enrolled fleet project has
    today — quoted correct command, `matcher: "*"` our own code wrote. Re-running
    init must repair it, not report "unchanged"."""
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "hooks": {
                    event: [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": command,
                                    "timeout": 30,
                                }
                            ],
                        }
                    ]
                    for event, command in [
                        ("PreToolUse", _EXPECTED_PRETOOLUSE_COMMAND),
                        ("PostToolUse", _EXPECTED_POSTTOOLUSE_COMMAND),
                        ("Stop", _EXPECTED_STOP_COMMAND),
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    assert result.settings_json.action == "merged"
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        assert data["hooks"][event][0]["matcher"] == "", (
            f"{event} still carries the Devin-invalid '*' matcher after re-running init"
        )


def test_merge_never_overrides_a_user_declared_matcher_on_our_group(tmp_path: Path):
    """Work-order (e), second half: a matcher that is NOT the "*" ShipGate itself
    emitted — e.g. a user narrowed our group to "Bash" — is declared config. Same
    doctrine as the timeout block above: left untouched, and named in the reason."""
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {"type": "command", "command": _EXPECTED_STOP_COMMAND, "timeout": 300}
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    result = run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    data = json.loads(settings_path.read_text(encoding="utf-8"))
    assert data["hooks"]["Stop"][0]["matcher"] == "Bash"
    assert "Bash" in result.settings_json.reason  # surfaced, never silent


def test_merge_never_touches_a_star_matcher_on_a_non_shipgate_group(tmp_path: Path):
    """Work-order (e), boundary: `matcher: "*"` on a group holding NO ShipGate
    command is the user's own config — the reconcile is scoped to the group our
    handler actually sits in."""
    settings_path = tmp_path / DEFAULT_SETTINGS_JSON_RELPATH
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "*",
                            "hooks": [{"type": "command", "command": "echo user-hook"}],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    run_init(tmp_path, intent_summary=_INTENT, test_command=_TEST_CMD)

    data = json.loads(settings_path.read_text(encoding="utf-8"))
    user_group = data["hooks"]["PreToolUse"][0]
    assert user_group["matcher"] == "*"
    assert user_group["hooks"][0]["command"] == "echo user-hook"
