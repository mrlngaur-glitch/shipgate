"""tests/unit/test_archive_boundary.py

Guards the repo's never-publish boundary. `.gitattributes`' export-ignore list is
the actual mechanism (P31); this test does NOT trust that file blindly -- it holds
its own, independent record of what was ruled never-publish and checks the real
`git archive HEAD` output against it. That distinction matters: this session found
that an unescaped space in a pattern ("Revenue forecast.txt") silently split into
pattern "Revenue" + bogus attributes, so the line was present in `.gitattributes`
and did nothing -- caught only by re-running the real archive, not by the file
existing. A test that re-implemented the same trust ("does .gitattributes say
export-ignore?") would not have caught that. This one re-derives the answer from
`git archive`'s actual bytes.

Two layers:

1. Closed-world enumeration. Every top-level tracked path, and every path directly
   under `docs/` (the one mixed directory holding both published and never-published
   material), must appear in a PUBLISHED or NEVER_PUBLISH set below. An unrecognized
   new entry fails LOUD rather than defaulting to "shipped" -- this is what makes a
   future eleventh never-publish document surface as a red test, not a leak.
2. The real archive. `git archive HEAD` is actually invoked as a subprocess and
   parsed with `tarfile` -- first asserted non-empty and containing known-published
   files (the vacuous-pass guard: an archive command that silently failed or
   returned nothing must not make every absence assertion below pass for free),
   then asserted to contain zero members under any NEVER_PUBLISH path.
"""

from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# Every path ruled never-publish this session (P31) -- a plain literal list,
# independent of .gitattributes, because this is the canonical ruling the
# mechanism is supposed to implement, not a re-check of the mechanism's own say-so.
NEVER_PUBLISH_TOP_LEVEL = {
    "Revenue forecast.txt",
    "final_ShipGate_Master_Report_v4_FINAL.md",
    "CLAUDE.md",
    "PHASE_PLAN.md",
    "SESSION_LOG.md",
    "PARKING_LOT.md",
    "BACKLOG.md",  # the analyst's current open-items list (2026-09-22) -- names launch
                   # dates, founder-only decisions and other projects' pending issues;
                   # same class as PHASE_PLAN.md/PARKING_LOT.md, ruled never-publish the
                   # same session it was written, before it was ever committed
    "BACKTEST_CRITERIA.md",  # founder-signed launch criteria (P45, 2026-09-22) -- internal
                             # launch-decision material naming the founder's own projects;
                             # same class as PHASE_PLAN.md, ruled never-publish at creation
    "ANALYST_DISCIPLINE_CHARTER.md",
    "plugins",  # directory -- source of the separately published Claude-directory
                # plugin; it goes to its own repository, never into this archive
    "Archive",  # directory -- prefix-matched in the archive check below
    "analyst_inbox",  # directory -- pilot/fleet correspondence from OTHER projects, sent
                      # to this analyst in confidence: their deadlines, live-money dates,
                      # strategy detail and internal defect registers. Not ShipGate
                      # documentation and not ours to publish. Ruled never-publish 2026-09-11,
                      # the same session the directory was first tracked; this closed-world
                      # check is what caught it unruled, exactly as designed
    "fleet_tools",  # directory -- private fleet-health script and its notes; names
                    # other projects and their defects
    "analyst_outbox",  # directory -- this analyst's own replies to other fleet/pilot
                       # projects, referencing the same private operational detail
                       # (their paths, their ledger contents) as analyst_inbox above.
                       # Ruled never-publish 2026-09-21 (Session 049), the same session
                       # the directory was first written, before it was ever committed
    ".windsurfrules",  # Windsurf/Devin analyst operating rules -- carries the same
                        # class of internal strategy/process content as CLAUDE.md,
                        # for the same tool-config purpose; same ruling as CLAUDE.md
    "README_STRUCTURE.md",  # internal analyst-to-founder task handoff for the README
                             # rewrite -- references internal narrative material not
                             # meant for a public audience; a draft outline of a doc
                             # that doesn't exist yet, no value to a stranger either way
    "v3 research on controlling ai for best output.txt",  # founder's private research
                             # notes on controlling AI output -- internal working material,
                             # same class as the other internal-process docs above, added
                             # to the repo 2026-09-01, ruled never-publish this session
                             # (Session 036) when the closed-world check caught it unruled
    "Devin_improvement suggestions_shipgate.md",  # analyst cross-review of the v3 research
                             # against ShipGate capabilities -- internal working material,
                             # references the never-publish v3 research file and the private
                             # source tree; not meant for a public audience
    "Claude_improvement suggestions_shipgate.md",  # this analyst's independent cross-review
                             # of the same v3 research -- same class as Devin's review above:
                             # references the never-publish v3 research file and internal
                             # repo state; committed Session 041, missed by that session's
                             # own closed-world check (caught and fixed the same session it
                             # was committed, not a later one)
    ".claude",  # SUPERSEDED ruling (P38 -> founder ruling 2026-11-11, Session 079):
                # settings.json was PUBLISHED as dogfooded wiring worth showing; the
                # founder ruled it machine-local instead -- absolute per-machine
                # paths, regenerated per workstation by `shipgate init`, never a
                # secret but never portable either. Untracked entirely; kept in
                # this set so a future force-added .claude file fails loud here.
    ".devin",  # D17 diagnostic probes (hooks.v1.json, probe_hook.py, probe_env.py) --
               # committed to the audit trail (D14 ruling) but never-publish:
               # internal working material carrying the same founder-local
               # absolute paths; not product code, no value in a stranger's clone
}

# Every other top-level path this repo tracks, ruled publish this session (P31).
PUBLISHED_TOP_LEVEL = {
    ".gitattributes",
    ".github",
    ".gitignore",
    "CONTRIBUTING.md",  # public-facing contribution guide -- explains the repo is a
                        # release artifact synced from private development; stranger-facing
                        # by design, no private paths/fleet detail
    "LICENSE",
    "README.md",
    "SECURITY.md",
    "benchmarks",
    "dashboard",
    "demo_scenario.ps1",  # scripted, reproducible init -> hook -> status/report demo
                          # (PowerShell) -- generic, no founder-specific content;
                          # also carries the literal hook-invocation JSON README.md
                          # itself never pastes
    "demo_scenario.sh",  # same, bash/macOS-Linux equivalent
    "docs",
    "integrations",
    "pyproject.toml",
    "reporters",
    "requirements-audit.lock",
    "requirements.lock",
    "shipfile.yaml",
    "shipgate",
    "tests",
}

# docs/ is the one mixed directory -- its direct children get the same closed-world
# treatment, since a new docs/<internal-doc>.md is exactly where the last two
# never-publish documents (REPORT_REVIEW, analyst_briefs) actually lived.
NEVER_PUBLISH_DOCS_CHILDREN = {
    "REPORT_REVIEW_2026-08-15.md",
    "launch_essay_scaffold.md",  # founder's essay structure and launch-post skeletons
    "analyst_briefs",  # directory -- prefix-matched in the archive check below
    "launch_assets.md",  # internal founder-voice/launch-asset planning doc -- references
                          # README_STRUCTURE.md (itself never-publish) and internal process
                          # detail, not meant for a public audience
    "README_draft_proposed.md",  # proposed README draft with founder-voice content --
                                  # kept separate from the real, already-public README.md;
                                  # internal review material until the founder approves
                                  # publishing it explicitly
    "local_fleet_rollout.md",  # founder-specific operational runbook (Session 041) --
                                # references the founder's own local folder paths
                                # (D:\<projects-root>\<sub-project>) and personal multi-project
                                # setup; not generic product documentation
    "done_condition_proposals_2026-11-10.md",  # internal DRAFT pending founder +
                                                # fleet approval -- names the
                                                # founder's private fleet projects and
                                                # local paths; may move to PUBLISHED
                                                # only by explicit founder ruling
    "backtest_sampling_method_2026-11-11.md",  # internal DRAFT pending founder sign-off
                                                # -- names private fleet projects and the
                                                # hand-check method internals; same class
                                                # as BACKTEST_CRITERIA.md, ruled never-publish
                                                # at creation
    "backtest_sample_draw_2026-11-22.md",  # internal backtest draw log (Session 085) --
                                          # names private fleet projects + session ids;
                                          # same class as the sampling method above
    "backtest_judgements_2026-11-22.md",  # internal backtest judgements log (Session 085)
                                         # -- same class: private fleet project names,
                                         # session ids, per-session analyst judgements
    "backtest_sample_draw_2026-11-30.md",  # days-12-14 draw (Session 091) -- same class
                                          # as the 11-22 draw: fleet project names,
                                          # session ids, disqualification internals
    "backtest_judgements_2026-11-30.md",  # days-12-14 judgements (Session 091) -- same
                                         # class: per-session verdict judgements naming
                                         # private fleet projects
    "backtest_g3_report_2026-11-30.md",  # the GO/NO-GO evidence pack itself (Session 091)
                                        # -- launch-decision material naming fleet
                                        # projects, session ids, per-criterion internals;
                                        # same class as BACKTEST_CRITERIA.md
    "ruling_c_gated_fast_subset_recipe.md",  # canonical fleet recipe (Session 089) --
                                            # names private fleet projects and the
                                            # work-order letter it answers; fleet-facing,
                                            # not stranger-facing
    "post_go_release_checklist.md",  # internal launch runbook (Session 091) -- names the
                                    # cut-line, the launch sequence and fleet material;
                                    # same class as launch_assets.md/PHASE_PLAN.md
    "g3_go_nogo_founder_handoff_2026-11-30.md",  # the founder decision memo itself
                                               # (Session 091) -- launch-decision
                                               # material naming fleet projects
    "publication_set_enumeration_2026-11-30.md",  # the export-set disposition record
                                                # (Session 091) -- lists every
                                                # never-publish file BY NAME plus the
                                                # content-leak inventory; itself the
                                                # map of what to keep out
    "publication_set_enumeration_2026-12-01_v2.md",  # the refreshed export-set
                                                # disposition record (Phase 1.1) --
                                                # same class: lists every
                                                # never-publish file BY NAME; itself
                                                # the map of what to keep out
    "agent_host_universality_2026-11-10.md",  # internal research record -- names
                                                # founder-local paths, fleet blind spots
                                                # (D27), and per-host adapter internals;
                                                # a sanitized public version can be
                                                # derived at launch
    "launch_facts_sheet.md",  # launch-copy facts sheet (Session 092) -- the NUMBERS
                              # are public-safe but every evidence pointer names
                              # never-publish backtest docs, private commits and the
                              # B2 savings-figure ruling; internal launch-planning
                              # material, ruled never-publish at creation
    "release_notes_v0.1.0_draft.md",  # v0.1.0 release-notes DRAFT (Session 092) --
                                      # names the private commit range + drafting
                                      # process in its framing; the scrubbed notes
                                      # themselves get copied into the GitHub release
                                      # at launch, this file stays private
    "marketplace_submission_draft.md",  # A6 submission scaffolding (Session 092) --
                                        # internal launch-planning material: founder
                                        # questions, target recommendations, gaps in
                                        # unlaunched assets; same class as launch_assets.md
    "plugin_repo_plan.md",  # thin-plugin-repo design plan (Session 093) -- internal
                            # launch/submission planning naming founder account steps,
                            # target decision Q3, and release procedure; same class as
                            # marketplace_submission_draft.md, ruled never-publish at creation
    "p15_rehearsal_runbook.md",  # local-only P15 rehearsal record (Session 093) --
                                  # contains temp-machine paths, failure diagnostics,
                                  # and release-procedure internals; never-publish even
                                  # though the rehearsed public artifact itself is clean
    "private_public_map.md",  # the private<->public routing table -- names the private
                              # remote, never-publish classes by name, and internal
                              # procedure pointers; a map of what to keep out, same class
                              # as publication_set_enumeration_*.md
}
PUBLISHED_DOCS_CHILDREN = {
    "demo_recording.md",  # launch-demo GIF/screenshot toolchain notes (Session 041) --
                           # generic tooling instructions (VHS install + tape script),
                           # no founder-specific or internal-strategy content
    "jsonl_format_notes.md",
    "ledger_schema_design.md",
    "QUICKSTART.md",  # expanded install -> init -> first session -> status/report
                       # walkthrough -- matches README.md's own content exactly,
                       # no internal references
    "shipfile_worked_example.md",
    "shipfile_worked_example.yaml",
    "spikes",
    "verdicts_explainer.md",
    "why-shipgate.md",  # launch essay (A5), founder-approved for publication 2026-12-10
    "external_tester_instructions.md",  # A7 cold-install tester sheet (Session 092) --
                                        # ruled PUBLISHABLE: contents are the public clone URL,
                                        # stranger-facing install/demo steps, and a high-level
                                        # maintainer verification note; no private project names,
                                        # no local paths, no fleet/operator detail. The public
                                        # repo URL alone is public by definition. Grep scan clean.
    "agent_support.md",  # public supported-agent-host matrix -- sanitized from the
                         # never-publish research record; names only shipped code paths and
                         # public host names, no private paths/fleet detail
    "troubleshooting.md",  # public hook-wiring troubleshooting -- doctor/init guidance,
                           # Devin local-tools blind spot, latency floor decomposition, and
                           # platform-evidence limits; no private paths/fleet detail
}

NEVER_PUBLISH = {f"docs/{p}" for p in NEVER_PUBLISH_DOCS_CHILDREN} | NEVER_PUBLISH_TOP_LEVEL


def _tracked_names(pathspec: str | None = None) -> set[str]:
    cmd = ["git", "ls-tree", "--name-only", "HEAD"]
    if pathspec:
        cmd.append(pathspec)
    out = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    names = {line for line in out.stdout.splitlines() if line}
    assert names, f"git ls-tree {pathspec or ''} returned nothing -- vacuous, not a real check"
    return names


def test_every_top_level_tracked_path_is_ruled():
    """Closed-world check: an unrecognized new top-level path fails loud, not silently."""
    tracked = _tracked_names()
    known = PUBLISHED_TOP_LEVEL | NEVER_PUBLISH_TOP_LEVEL
    unrecognized = tracked - known
    assert not unrecognized, (
        f"New top-level tracked path(s) with no publish/never-publish ruling: "
        f"{sorted(unrecognized)} -- rule on each explicitly (README/.gitattributes/"
        f"this test) before it ships by default in a bare `git archive HEAD`."
    )


def test_every_docs_child_is_ruled():
    """docs/ is the one mixed directory -- guard its direct children the same way."""
    # `git ls-tree ... docs/` returns paths prefixed with "docs/" (unlike the
    # no-pathspec top-level call, which returns bare names) -- strip it so this
    # compares like-for-like against the bare child names below.
    tracked = {name.removeprefix("docs/") for name in _tracked_names("docs/")}
    known = PUBLISHED_DOCS_CHILDREN | NEVER_PUBLISH_DOCS_CHILDREN
    unrecognized = tracked - known
    assert not unrecognized, (
        f"New docs/ path(s) with no publish/never-publish ruling: {sorted(unrecognized)} "
        f"-- this is exactly where the last two never-publish documents lived; "
        f"rule on each explicitly before it ships."
    )


@pytest.fixture(scope="module")
def archive_members() -> list[str]:
    result = subprocess.run(
        ["git", "archive", "HEAD"], cwd=REPO_ROOT, capture_output=True, check=True,
    )
    with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:") as tar:
        return [m.name for m in tar.getmembers()]


def test_archive_is_real_not_vacuous(archive_members):
    """The vacuous-pass guard, checked first: an archive command that silently
    failed or returned nothing must not make every absence assertion below pass
    for free. A check that observed nothing never renders green."""
    assert archive_members, (
        "git archive HEAD produced zero members -- cannot prove absence of "
        "anything from an empty result"
    )
    assert "README.md" in archive_members, (
        "known-published file missing from the archive -- archive command is not "
        "behaving as expected, absence assertions below would be meaningless"
    )
    assert "shipgate/cli.py" in archive_members, (
        "known-published file missing from the archive -- archive command is not "
        "behaving as expected, absence assertions below would be meaningless"
    )


def test_archive_ships_no_never_publish_path(archive_members):
    assert archive_members and "README.md" in archive_members, (
        "archive appears empty/broken -- see test_archive_is_real_not_vacuous; "
        "refusing to assert absence against a vacuous result"
    )
    leaked = [
        member
        for never_publish_path in NEVER_PUBLISH
        for member in archive_members
        if member == never_publish_path or member.startswith(never_publish_path + "/")
    ]
    # A plugin manifest folder anywhere in the archive is a plugin file that moved
    # outside `plugins/`. Holds where the tree is absent (an exported copy) too.
    leaked += [m for m in archive_members if ".claude-plugin" in m.split("/")]
    assert not leaked, (
        f"never-publish path(s) present in `git archive HEAD` output: {sorted(leaked)} "
        f"-- .gitattributes' export-ignore is not actually excluding these; this is "
        f"the exact shape of bug this session found once already (an unescaped space "
        f"silently defeating a pattern) -- do not assume the fix from the file's "
        f"presence, re-run this test."
    )
