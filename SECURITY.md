# Security Policy

ShipGate is a completion gate for AI coding agents: it runs inside a developer's own
project, reads their code, and writes a local ledger. This project's own standing rule
is the one this file exists to make enforceable: **one supply-chain incident kills
this product permanently.** Everything below is either already built and tested in this
repository, or explicitly marked as not yet built — nothing here is aspirational.

## Reporting a vulnerability

Please report security issues privately rather than opening a public GitHub issue. Open
a [GitHub Security Advisory](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
on this repository — that is the primary channel. **If private vulnerability reporting is
not yet enabled on this repository**, open a public issue asking for a private channel to
be opened — with no vulnerability details in it — and we will follow up privately from
there; this is the stated fallback, not something to guess at. Once a private channel is
open, include a minimal reproduction if possible. We aim to acknowledge a report within 5
business days of a private channel being established.

There is no maintainer email address for this project. Reports sent any other way than
the two channels above will not be monitored.

Do not include real secrets, credentials, or production data in a report — a synthetic,
minimal reproduction is preferred and is usually sufficient to demonstrate the issue.

## Supported versions

ShipGate is pre-1.0. Releases are listed on the repository's
[Releases page](https://github.com/mrlngaur-glitch/shipgate/releases). Until a 1.0 release, only
the latest commit on `main` is supported — there is no backport policy yet.

## Known issues (2026-12-09)

Issues 1 and 2 are fixed in `v0.1.1`. Issues 3 and 5 are fixed in `v0.1.2`. Issue 4 is by design.
Issues 6 to 10 are limits that still apply to `v0.1.3`. Issues 11 and 12 are partly fixed in `v0.1.3`
(new records only). Issues 13 and 14, added on 2026-12-25, apply to every version so far.
The [README](README.md#known-issues-2026-12-09) describes each one in full.

1. Fixed in `v0.1.1` (2026-12-08): after a pass, a later re-check that observed nothing (for
   example, all tests deleted) still counted as a pass.
2. Fixed in `v0.1.1` (2026-12-08): a secret in a check's error output or command line was stored
   unmasked. Ledgers written by `v0.1.0` may still hold such rows.
3. Fixed in `v0.1.2`: ShipGate now keeps `.shipgate/` out of git itself. An already-committed ledger stays tracked, and stray `.shipgate/` folders from before `v0.1.2` get no ignore note.
4. By design, after a pass, a re-check that runs out of time keeps the earlier pass.
5. Fixed in `v0.1.2`: a check whose program cannot start is reported `unverified`, not `contradicted`.
   Older records are not rewritten.
6. A turn that ends in a folder outside the project, with no `shipfile.yaml` above it, is not checked.
7. On Windows, `echo x && missing_program` can still read as failed.
8. Windows error messages in other languages are not recognised.
9. Stray `.shipgate/` folders from before `v0.1.2` get no ignore note.
10. An already-committed ledger stays tracked.
11. Partly fixed in `v0.1.3` (new records only): ledgers written by `v0.1.0` to `v0.1.2` hold every check's
    name in plain text. A check whose name holds a recognisable secret is now refused.
12. Partly fixed in `v0.1.3` (new records only): ledgers written before `v0.1.3` may hold short passwords
    from recorded commands. Replace any such secret.
13. Open: `tests_pass` can show `verified` when your tests did not pass (all skipped, pytest exiting
    with an error but no failed test, or an all-skipped `junit_report`).
14. By design for now: an agent that edits `shipfile.yaml` changes what "done" means.

## What's already enforced, and how to verify it yourself

**This note is retired, as it said it would be, the first time CI actually ran.** CI's
first real run ([32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079))
executed every step in `.github/workflows/ci.yml` on a real Ubuntu runner and passed;
its second real run ([32221241397](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32221241397))
passed against a raised `MIN_TESTS` floor (397) and confirmed the suite still collects
and passes at that count; its third real run ([32288583970](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32288583970))
passed against a further-raised `MIN_TESTS` floor (425), closing the local-vs-CI
divergence the earlier two runs still had; its fourth real run
([32295996939](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32295996939))
passed against a further-raised `MIN_TESTS` floor (429, the never-publish export-ignore
boundary work folded in) — 429 collected, 428 passed, 1 skipped, contracts 1 kept / 0
broken; its fifth real run
([32631982636](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32631982636))
passed against the final `MIN_TESTS` floor (466, the analyze/`declare-task-class`/archive-
boundary work folded in) — 466 collected, 465 passed, 1 skipped, contracts 1 kept / 0
broken; its sixth real run
([34024918565](https://github.com/mrlngaur-glitch/shipgate/actions/runs/34024918565))
passed against the same `MIN_TESTS` floor (466) after the public repo was re-synced from
the private source-of-truth repo — 466 collected, 465
passed, 1 skipped, contracts 1 kept / 0 broken; its seventh real run
([34025172117](https://github.com/mrlngaur-glitch/shipgate/actions/runs/34025172117))
passed after the doc-sync update folded the previous run's ID into `README.md`,
`SECURITY.md`, and `ci.yml` — 466 collected, 465 passed, 1 skipped, contracts 1 kept / 0
broken. Three earlier pushes had failed to start at all (zero jobs, no logs) — the cause
was an account-level billing lock on the GitHub account this repository is hosted under,
unrelated to this file, `ci.yml`, or any code in this repository; it has since been resolved,
and is why this note existed in the first place. Every "CI-enforced" / "on every build"
claim below is now re-confirmed against those seven real runs, not left as the
disk-verified-only status this note used to require. (This project's own commits since run
34025172117 may carry doc-accuracy updates that are one run behind live CI, as the
doc-sync mechanism requires a commit to exist before CI can run against it;
`LATEST_CI_RUN_ID` in `ci.yml` names the run this section describes, and is updated by hand
the next time one happens.)

- **No network calls from hooks** — both tests named just below ran in CI and passed on
  all seven runs.
- **Recognised secrets are masked before they reach the ledger** (it does not recognise every
  secret, and ledgers from earlier versions may hold some: check-result reasons, check names and
  mid-line passwords; see [Known issues](#known-issues-2026-12-09)) — the full `tests/unit/test_redaction.py` and
  `tests/unit/test_hooks.py` suites (including the dict-key regression) ran in CI and
  passed on all seven runs; they are ordinary members of the 429 collected at run
  32295996939, not a separate CI step.
- **The ledger is append-only, structurally** — `tests/unit/test_ledger.py`'s
  trigger-refusal tests (`test_update_is_refused_by_trigger_on_every_table`,
  `test_delete_is_refused_by_trigger_on_every_table`) and its hash-chain tests
  (`test_fresh_ledger_chains_verify_clean` and the four `test_tamper_*` cases, one per
  table plus an earlier-row-tampered case) ran in CI and passed on all seven runs, same
  basis as above.
- **Dependencies are pinned, hashed, and audited** — the dev/CI set
  (`requirements.lock`) installed with `--require-hashes` on a real Ubuntu runner and
  succeeded on all seven runs (closing the "manylinux x86_64... will be tested the first
  time CI actually runs" gap named lower in this section); `pip-audit` ran in CI's own
  "Audit dependencies" step, against a separately hash-pinned audit environment
  (`requirements-audit.lock`), and reported no known vulnerabilities on all seven runs —
  this is now a continuous, CI-run check, not only the 2026-08-17 manual pass named below.
  The two GitHub Actions supply-chain pins (`actions/checkout`, `actions/setup-python`)
  are exercised by definition on every CI run, including these seven.
- **Core purity is enforced by a real check** — `import-linter`'s "Core purity contract"
  step ran in CI and passed (1 kept, 0 broken) on all seven runs, not only locally.

The remaining gap this note used to cover — **macOS and the other hash-covered-but-
untested platforms are still not run anywhere, CI included** (`ubuntu-latest` is CI's
only runner) — is real and unchanged by CI going green; it is stated in
`requirements.lock`'s own header and in `README.md`'s own evidence table, not implied
away here.

**No network calls from hooks, structurally, not by convention.** `PreToolUse`,
`PostToolUse`, and `Stop` — the three agent hooks supported hosts invoke inside a live
coding session — import nothing network-capable. This is a real test in this repository's own
suite, not a promise (see the evidence note above for its current CI status):
`tests/integration/test_hooks_e2e.py::test_no_hook_module_imports_anything_network_capable`
walks every module under `shipgate/hooks/` and fails the build if any of them import
`socket`, `http`, `urllib`, `requests`, `ssl`, or similar. A second test
(`test_hooks_cannot_open_a_socket_at_runtime`) proves the same thing behaviorally, not
just by import.

**Secrets the redactor recognises are masked before they reach the ledger, in a value or in a
key.** Check-result reasons were an exception in `v0.1.0`, and three points apply:

- Fixed in `v0.1.1` (2026-12-08): check-result reasons, claim text and the gate's messages are
  redacted before they are written or shown.
- Ledgers written by `v0.1.0` may still hold unredacted check reasons (the ledger is append-only,
  so they are not rewritten), and `shipgate report` and `shipgate analyze` print those rows as
  stored.
- Do not share or commit such a ledger.

Two more exceptions are partly fixed in `v0.1.3` (new records only); older ledgers are not rewritten
(known issues 11 and 12):

- Ledgers written by `v0.1.0` to `v0.1.2` hold every check's full name in plain text in the `claims`
  and `verdicts` tables. From `v0.1.3` a check whose name holds a recognisable secret is refused and
  recorded by its position only. A secret in no recognisable form is still stored as typed, and
  since `v0.1.1` the ledger stores a 16-character unsalted hash of every check name.
- Ledgers written before `v0.1.3` may hold short passwords from recorded commands, because a
  secret-named `NAME=value` was masked only at the start of a line. Replace any such secret.

Redaction recognises known secret shapes, secret-named fields and secret-named assignments; it
cannot recognise every secret. It does not catch, for example, `--password VALUE`, `-pVALUE`,
`-u user:VALUE`, `"password": "VALUE"` written inside a string, `PWD=VALUE` or
`Authorization: Basic ...`. It can also hide ordinary text that looks like a secret, such as a long folder path or
check name with a number in it; on Linux the Python path in a message can show partly as
`[REDACTED]`. Every tool-call record a hook writes does
pass through `shipgate/ledger/redaction.py` before it is hashed or stored — vendor
API-key shapes, PEM private keys, basic-auth URLs, secret-*named* fields regardless of
their value's shape, and — since a Phase 0 spike leaked transcript content this exact
way — a secret used as a dict **key**, not only a value. This has been adversarially
re-opened once already, after founder review found three
confirmed leaks the first version's done-condition never asked it to look for; all three
were fixed at the root, not patched with more shapes, and the widened requirement
("secrets must never reach disk by shape or by field name, verified adversarially") is
a binding decision. The redaction module's own docstring
carries the full incident history. Both the pure redaction function
(`tests/unit/test_redaction.py`) and the real hook → ledger write pipeline
(`tests/unit/test_hooks.py::test_a_secret_in_tool_input_never_reaches_disk` and
`test_a_secret_used_as_a_dict_key_never_reaches_disk`) are tested — the second class of
test exists specifically because a redaction function proven correct in isolation and a
redaction function actually wired into every write path are different claims.

**The ledger is append-only, structurally.** Every one of the five ledger tables has a
`BEFORE UPDATE` and `BEFORE DELETE` trigger that refuses the statement outright — a
correction can only be a new, superseding row, never an edit to history. This is a SQLite
enforcement layer, not just a rule the writer code follows (`shipgate/ledger/schema.py`).
On top of that, every chained table (`events`, `claims`, `verdicts`) is hash-chained;
`shipgate.ledger.integrity.verify_chain` recomputes and checks every row's hash and can
name the exact row if the chain is broken by an out-of-band edit (a raw file write, or a
connection with the triggers disabled). `shipgate report --verify` exposes this to a
user directly — see `shipgate/report/data.py`'s `verify_receipt`.

**Dependencies are pinned, hashed, and audited — but three different sets, and only one is
audited today.** This project resolves dependencies three different ways, and they are not
the same set:

- **The dev/CI environment** — what this project's own tests, lint, and `pip-audit` run
  against — is `requirements.lock`: every runtime and dev dependency pinned to an exact
  version *and* a sha256 hash. Installed with
  `pip install --require-hashes -r requirements.lock`, which refuses to install anything
  whose hash doesn't match — not just a version check, an artifact-substitution check: if
  a pinned version's file on PyPI were ever silently replaced, this install fails loudly
  instead of installing it. This is what `pip-audit` actually audits.
  **Hash-covered and tested-on are two different claims, kept separate** — an earlier
  version of this file's own reasoning conflated them, the same conflation of "pinned"
  and "audited" this whole section exists to avoid: every entry in `requirements.lock` carries
  a hash for Windows amd64, manylinux x86_64, manylinux aarch64, macOS arm64, macOS x86_64,
  and the sdist as a universal fallback — a hash is a fingerprint permitted to install, not
  a claim that platform works. What this project has actually *run* the suite on:
  Windows amd64, in this project's own dev venv, and now manylinux x86_64 too — CI's
  first five real runs ([32182623079](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32182623079),
  [32221241397](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32221241397),
  [32288583970](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32288583970),
  [32295996939](https://github.com/mrlngaur-glitch/shipgate/actions/runs/32295996939))
  installed and ran the suite on a real Ubuntu (`manylinux`) runner. manylinux aarch64,
  macOS arm64, and macOS x86_64 are still installable but unverified here — see
  `requirements.lock`'s own header for the exact commands used to generate each hash and
  the same claim stated in full.
- **A user installing a built ShipGate wheel** (attached to GitHub releases from `v0.1.3`)
  does not go through `requirements.lock` at all. This project publishes nothing to PyPI, and
  `pip install shipgate` installs a different, unrelated project. Installing the wheel resolves
  against the version *ranges* declared in `pyproject.toml`'s `dependencies` (e.g. `rich>=13.9,<16`), and gets
  whatever version satisfies that range at install time. **This set is not what
  `pip-audit` checks**, and previously (until 2026-08-17) this file said the opposite —
  corrected once that was found. The ranges carry upper bounds
  (added the same pass) so a user's resolver can't drift onto an untested major version
  (or, for the two still-pre-1.0 dependencies, an untested minor) — see the comment above
  `dependencies = [...]` in `pyproject.toml` for the per-package reasoning — but an
  in-range version a user actually resolves to has not been individually audited the way
  the pinned dev/CI set has.
- **The GitHub Actions that execute CI itself** — `actions/checkout` and
  `actions/setup-python`, in `.github/workflows/ci.yml` — are a third supply-chain surface,
  distinct from either dependency set above: they run with the repository's own
  `GITHUB_TOKEN` before any Python dependency is ever installed. **Until 2026-08-18 these
  were unpinned, referenced only by mutable tag (`@v4`, `@v5`)** — a tag that can be
  re-pointed by the action's maintainer (or anyone who compromises that maintainer's
  account) to a different commit at any time, which would make every future CI run on this
  repository execute unreviewed code holding write-scoped repo credentials. This was found
  by founder review, not by CI and not by `pip-audit` — neither tool inspects workflow
  files. Fixed by pinning both to full 40-character commit SHAs, resolved against GitHub's
  own tag API (not guessed or copied from another repository), with the human-readable
  version kept as a trailing comment. Bumped once already, 2026-08-19, when GitHub began
  emitting Node 20 deprecation warnings for the original pins (`v4.4.0`, `v5.6.0`) — each
  new SHA re-verified the same way (resolved against the tag API, the commit confirmed to
  exist on the official repo, `action.yml` at that SHA confirmed to declare `node24`), one
  action at a time. Current pins: `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1`
  and `actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97  # v7.0.0`. A pinned SHA
  cannot be silently re-pointed the way a tag can; bumping to a newer version is now a
  visible diff, not an invisible drift. This set has no hash-verification analog (GitHub
  Actions has no equivalent of `--require-hashes`) — a SHA pin is the strongest guarantee
  available for it.

`pip-audit` is wired into `.github/workflows/ci.yml` ("Audit dependencies") to run against
`requirements.lock` — the pinned, hashed, dev/CI set — on every build, and now has: CI's
first five real runs all executed this step and all reported **no known
vulnerabilities** (see the run-by-run list above). A manual `pip-audit -r requirements.lock` pass on **2026-08-17**,
before CI ever ran, reported the same result against that same pinned set. Either way,
this is a point-in-time result, not a permanent guarantee — it goes stale the moment a
new CVE is published against a pinned version; it is now a check CI actually re-runs on
every build, not only a manual snapshot. Runtime dependencies are kept deliberately
minimal and each addition is a stated decision, not a convenience — see `pyproject.toml`'s
own comment above `dependencies = [...]`.

**Core purity is enforced by a real check, not just documented.** `shipgate/ledger/`,
`shipgate/gate/`, `shipgate/verdicts/`, and `shipgate/shipfile/` are contractually
forbidden from importing anything Claude-Code-specific — checked by `import-linter`,
wired to run on every build (`.github/workflows/ci.yml`, "Core purity contract"; see the
evidence note above for its current CI status). This matters for security as much as
for portability: the core that reads your code and writes your ledger has no dependency
on, and therefore no attack surface shared with, any specific coding-agent harness.

### Authority invariants

These three lines are the security posture underneath everything above, stated as
invariants a reviewer can check directly rather than left implicit in the mechanisms
that already enforce them:

```text
UNTRUSTED_MODEL_OUTPUT ≠ AUTHORIZATION
MODEL_REQUEST ≠ CAPABILITY_GRANT
TOOL_RESULT ≠ POLICY_UPDATE
```

- **`UNTRUSTED_MODEL_OUTPUT ≠ AUTHORIZATION`** — an agent's self-reported claim of
  "done" is never trusted; a checker independently decides the verdict against real
  evidence (`shipgate/gate/checkers.py`).
- **`MODEL_REQUEST ≠ CAPABILITY_GRANT`** — an agent requesting high-risk work does not
  grant itself permission; `shipgate declare-task-class` is a self-declaration recorded
  against the session's blast-radius budget, and the 4th high-risk change in a session
  is refused without a logged human-typed override reason
  (`shipgate/gate/blast_radius.py::record_high_risk_change`).
- **`TOOL_RESULT ≠ POLICY_UPDATE`** — nothing a tool returns can edit `shipfile.yaml`'s
  policy blocks on ShipGate's behalf; the gate has no code path that writes back to the
  shipfile from a tool result, ever.

## Known limitations, stated rather than hidden

- **The gate trusts the shipfile absolutely.** An agent that edits `shipfile.yaml`
  mid-session to relax a `done_conditions` entry gets a real, honestly-computed green
  verdict against the relaxed condition — the gate has no integrity check on the
  shipfile itself yet. Founder-reviewed and consciously parked to **F1**, alongside
  ShipGate's own `.shipgate/` state files (a dated decision extends this to cover
  `.shipgate/gate_unavailable.json` and any future sibling state file for the identical
  reason). This is a known, recorded gap, not an oversight — raised here so a security
  reviewer finds it stated, not discovered.
- **`shipgate init`'s hook wiring trusts `sys.executable` at generation time.** If a
  project's virtualenv is later moved or recreated at a different path, the recorded
  interpreter path can stop resolving; `shipgate doctor` does not yet check
  `.claude/settings.json` for this (targeted at F1 alongside the merge
  gate). `shipgate init` self-heals this on any re-run in the meantime.
- **A dollar cost figure is not yet computable.** `shipgate report` shows real token
  counts but not a price, because `shipgate analyze`'s price tables (task 1.6) are not
  yet built — stated inline in the report itself, not silently omitted or invented.
- **`sessions` and `supersessions` are append-only (trigger-enforced) but not
  hash-chained** — a deliberate, reasoned scope decision (`shipgate/ledger/hashing.py`'s
  own module docstring), not an oversight: `sessions` rows are ingest bookkeeping, and
  `supersessions` is itself the correction mechanism for the other tables, neither one
  is what a Ship Report's self-verifying receipt depends on. `shipgate report --verify`
  re-derives exactly the three tables that are hash-chained (`events`, `claims`,
  `verdicts`) and says so precisely — named here explicitly so a reader doesn't have to
  infer the boundary from what isn't mentioned.

## Reporting scope

In scope: anything that would let a secret reach the ledger unredacted, let a hook make
a network call, let the ledger's append-only or hash-chain guarantees be defeated
through ShipGate's own code (not an admin with raw filesystem access — that threat model
is out of scope, same as for any local-first tool), or let a malicious shipfile/project
achieve remote code execution beyond what the project owner's own `done_conditions`
commands already do (a shipfile is trusted project-owner input, the same trust class as
a Makefile — see `shipgate/gate/checkers.py`'s own module docstring).

Out of scope: the known limitations listed above (already tracked, not silently
accepted); social-engineering reports; denial-of-service reports against a purely
local-first tool with no server component.
