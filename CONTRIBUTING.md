# Contributing to ShipGate

Thanks for your interest. This repository is the public release of ShipGate,
a completion gate for AI coding agents.

## How this repo is produced

This repo is a **release artifact**, synced from the project's private
development repository. Every file you see here is published on purpose;
internal planning, analytics, and unreleased work are not part of this repo
and never will be.

Practical consequences:

- **Report bugs and request features via GitHub Issues** — that is the
  fastest path to a fix.
- **Pull requests are welcome** for bug fixes, docs improvements, and small
  well-scoped changes. Large architectural proposals should start as an issue
  so the design can be discussed first.
- Direct pushes to `main` are not accepted; changes land through review.

## Development setup

See [docs/QUICKSTART.md](docs/QUICKSTART.md) for install and usage, and
[pyproject.toml](pyproject.toml) for dependencies. The test suite runs with
`pytest`; lint with `ruff`; the free core's import boundary is enforced by
`lint-imports`.

## Ground rules

- ShipGate's core promise is **independent verification**: the agent does not
  grade its own homework. Changes that weaken evidence collection, verdict
  determinism, or the audit trail will not be accepted.
- Keep the free core free: no feature may require a paid service, account, or
  network call to produce a verdict.
- Please do not open PRs that edit generated or vendored files without
  explaining why.
