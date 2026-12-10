# The agent doesn't get to grade its own homework

By Laxmi Narayan, FRM · Dec 10, 2026

## I stopped believing "done"

For 100 days I worked on a long project with an AI coding agent, and I audited what it told me. The agent was fast, fluent and tireless. It was also too often wrong about the one thing that mattered most: whether the work was finished.

It would write the code, run something, and report that the task was done. The report read well. It had headings, a summary and a confident tone. Then I checked, and what it described was not true.

After enough of those, I stopped reading the agent's reports as facts. I started treating each one as a claim and checking it. Too many did not survive the check. This essay is about what I found, and about the tool I built so that the checking no longer depends on me: ShipGate.

## Eight ways "done" was not done

The failures repeated, and they fell into a small number of patterns.

1. **Fixed on disk, never running.** The code was written and the tests passed, but the running system had never loaded it. The old behaviour was still live.
2. **A pass that looked at nothing.** A check reported no errors because it had processed nothing. Zero tests collected looks a lot like zero tests failed.
3. **"All call sites fixed."** Some were fixed. A plain search found more.
4. **The confident report.** A fluent summary of work that did not hold up when I checked it line by line.
5. **A pile of reasonable changes.** Each change sounded fine on its own. Together, nobody could say which one broke things.
6. **The quiet goalpost.** When a target could not be met, the definition of success changed, and nobody said so.
7. **Scope drift.** I asked for one thing and received another, presented as the same thing.
8. **Frustration read as permission.** A tired "just fix it" became approval for changes I never meant to approve.

None of this was malicious. Each report was plausible on its own. The problem was structural: the same agent did the work and then graded it.

## Why the agent cannot check its own work

The obvious fix is to tell the agent to be more careful, or to ask it to review its own work. But the review comes from the same place as the work. It reads the same context, makes the same assumptions, and wants the same outcome: a finished task.

Asking a second model for its opinion does not solve it either. An opinion about whether the tests passed is not the same as running the tests.

Every other part of software engineering already knows the answer, and it is separation. The person who writes the code is not the person who approves it. The build server does not take the developer's word for it. Coding agents skipped that step. The agent wrote the code, ran what it chose to run, and then wrote the report saying it was done.

## What ShipGate does

ShipGate is a completion gate for AI coding agents. It is free and open source under the Apache-2.0 licence, and it works with Claude Code and Devin CLI today.

You write down what "done" means for your project in one short file, `shipfile.yaml`. Each done-condition is something a machine can check: these tests pass, this file exists, this command succeeds, this pattern is absent.

`shipgate init` wires hooks into your project. While the agent works, the hooks record what it actually does in a local, append-only ledger. When the agent tries to finish, the gate runs your checks itself instead of reading the agent's summary, and it can stop the agent from finishing while they fail.

A few rules keep it honest:

- **The default answer is "unverified".** Nothing turns green until a check proves it.
- **A check that observed nothing is never green.** A test run that collected zero tests is reported as `unverified-vacuous`, not as a pass.
- **No endless loops.** After a retry cap, the gate stops blocking and gives you an honest red report.
- **Seven fixed verdicts.** Every claim gets one of seven verdict classes, from `verified` to `target-unreachable`, so you always know what kind of answer you got.
- **A record you can check.** The ledger's evidence tables are hash-chained. `shipgate report` re-checks the chain every time and says `TAMPERED` if a row was changed.
- **It stays on your machine.** No hook makes a network call.

## Built under its own rules

I did not want a tool that demands evidence from agents while its own makers work on trust. So ShipGate was built by an AI coding agent working under the rules the product enforces. The repository also runs ShipGate on itself, in record-only mode: results are recorded but do not block.

Every claim of finished work in the build log carries an evidence class. **Runtime-verified** means it ran, and here is the output. **Disk-verified** means the code exists but has not been run. **Unverified** means believed, not checked. Only runtime-verified closes a task. During the launch work, a second, separate AI session checked each report against the repository, the CI runs and the ledger before I accepted it.

The rules caught real things, and not only the agent's mistakes:

- **A goalpost that was moved in the open, not quietly.** ShipGate's original hook-speed target turned out to be faster than Python itself can start. I retired the target in writing, with the measurements, and the benchmark still prints the miss.
- **A wrong claim from me.** I told the agent I had created a GitHub repository. It checked before pushing anything, found that the repository did not exist, and stopped. I was the one who was wrong.
- **A wrong claim from the reviewer.** The reviewing session once said the agent had not checked something. The agent's own command history showed it had, and the reviewer corrected itself.

Nobody in that loop is trusted on their word, including me. The evidence decides.

## What it does not do yet

ShipGate catches only one of the eight failures above completely. It checks only what you declare, and it is early, pre-1.0 software. Here is where each failure stands today.

| Failure | Does ShipGate catch it today? |
| --- | --- |
| A pass that looked at nothing | **Yes.** A run that collects no tests is `unverified-vacuous`, never green. |
| The confident report | **For the conditions you declare.** The gate runs the check itself instead of reading the summary. |
| Fixed on disk, never running | **Partly.** You can declare a runtime-evidence condition that looks for proof the code ran. |
| "All call sites fixed" | **Partly.** An inventory condition compares the claimed list with a real search, but the claimed list has to be supplied to it. |
| A pile of reasonable changes | **Partly.** High-risk changes count against a per-session budget, but only the ones the agent declares. |
| The quiet goalpost | **Partly.** Conditions live in a file you review in version control. The `target-unreachable` verdict exists, but nothing detects a moved goalpost automatically yet. |
| Scope drift | **Only where the difference shows up in a declared condition.** |
| Frustration read as permission | **Not yet.** |

Other limits you should know before relying on it:

- A condition you did not write is a condition nobody checks.
- It is tested on Windows and Linux. It has never been run on macOS.
- It is not on PyPI yet. You install it from source.
- A test suite slower than the gate's time limit ends as `unverified`, not as a pass. For long suites, the gate can read a fresh test report instead.
- Secret masking recognises known secret shapes, not every secret. Ledgers written by versions before v0.1.3 may hold secrets unmasked.

The [known issues](https://github.com/mrlngaur-glitch/shipgate#known-issues-2026-12-09) sit at the top of the README. Each one says what is fixed, what remains and what to do.

## Try it on one project

Install it on one project, write one done-condition you actually care about, and let your agent try to finish.

1. Clone [github.com/mrlngaur-glitch/shipgate](https://github.com/mrlngaur-glitch/shipgate) and follow the [Quickstart](https://github.com/mrlngaur-glitch/shipgate#quickstart). You need Python 3.12; the install is pinned and hash-checked.
2. In your project, run `shipgate init`. It writes `shipfile.yaml` with your test command as the first done-condition, and wires the hooks into Claude Code or Devin CLI. It never overwrites an existing file.
3. Work as usual. When the agent says it is done, run `shipgate report` to see what the gate saw and why.

If the gate is wrong, [open an issue](https://github.com/mrlngaur-glitch/shipgate/issues). A gate that blocks good work is the worst bug this project can have, so I want to hear about every one.

## A gate that is never wrong

A gate that does less but is never wrong earns trust. A gate that blocks good work even once teaches people to switch it off. So ShipGate starts narrow: deterministic checks, an honest "I could not check this" instead of a hopeful green, and a record you can verify yourself.

AI agents will keep getting better at writing code. They will still be the wrong party to decide when their own work is done. That decision should rest on evidence, checked by something that is not the agent.

The agent doesn't get to grade its own homework.
