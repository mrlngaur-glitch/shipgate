# Agent host support

ShipGate's gate, ledger, verdict taxonomy, checkers, and CLI are host-agnostic. The
supported-host question is narrower: which agent harnesses can deliver the hook events
ShipGate needs, in a shape `shipgate/hooks/` can normalize.

## Verified today

| Host | Evidence class | Status |
|---|---|---|
| Claude Code | `runtime-verified` | Supported core host. `shipgate init` writes project-level `.claude/settings.json`; `PreToolUse`/`PostToolUse`/`Stop` hooks write ledger rows, and the `Stop` hook can block a non-green gate. |
| Devin CLI | `runtime-verified`, with one named blind spot | Supported. Devin consumes the same project-level `.claude/settings.json` hook wiring. `shipgate/hooks/_common.py` resolves Devin payloads that omit `cwd` through `DEVIN_PROJECT_DIR`/`CLAUDE_PROJECT_DIR`, and `shipgate/discipline/templates.py` emits the match-all `""` matcher accepted by both clients. Blind spot: `cognition.ai/local-tools/*` ext_methods bypass the hook pipeline entirely; a session wholly on that bridge is unrecordable. |

## Model note

ShipGate does not gate model identity: the hook payload contract carries no required
`model` field, and verdicts are computed from observed evidence rather than model name.
For Claude Code, any backend Claude Code is pointed at through existing router/LiteLLM
setups is covered by the same hook path. For Devin CLI, the supported path is Devin's
own agent sessions; ShipGate does not claim a separate model-routing integration.

## Adapter roadmap — not built

These hosts have plausible hook surfaces or research notes, but **no supported ShipGate
adapter or config writer ships today**:

- Cursor
- GitHub Copilot / Copilot CLI
- Gemini CLI
- Codex CLI
- Windsurf Cascade

Do not assume `shipgate init` wires them. Each adapter would need its own config writer
and payload normalization before it can be claimed.

## No hook surface today

These tools have no lifecycle-hook surface ShipGate can gate today:

- Aider
- Continue
- Plain IDE assistants

They may be measurable post-hoc where a transcript exists, but ShipGate cannot block or
record them through hooks today.

## Evidence labels

- `runtime-verified` — exercised end-to-end in this project's own testing or operations.
- `doc-verified` — vendor documentation says the surface exists; ShipGate has not completed
  an adapter.
- `unverified` — reported behavior not yet reproduced.

If hooks do not fire, start with `shipgate doctor --project-dir .` and see
`docs/troubleshooting.md`.
