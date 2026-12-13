# Seldon

[![gate](https://github.com/OrenKniaz/seldon/actions/workflows/gate.yml/badge.svg)](https://github.com/OrenKniaz/seldon/actions/workflows/gate.yml)

**Describe the app you want in plain words. Seldon has AI coding agents plan and build it, then checks that it works before calling it done.**\
It’s for people with an idea and no engineering team, and for developers who want to verify what their agents build.\
Code owns the structure (the plan, decisions and evidence). The language model owns the meaning (what you want, how to build it and whether it meets your goals).

You describe what you want in plain words. Seldon grows the idea with you, crystallizes it into
software specs written for agentic development, hands each milestone to a coding agent (Codex or
Claude Code), and then checks the result itself, by walking your path through the real product,
before it calls anything done. It remembers every promise across sessions, so later milestones
can't silently break earlier ones.

## What it looks like

A real run (DoorCount, Nov 30 2026, built with a mid-size Codex model, Terra 6.1), shown on Seldon's own read-only pages. You see the idea in the
owner's words, the plan growing, the approved look, the independent walk through the real app, the release notes
with the owner's choice, and the proof trace. Labels mark what is Seldon and what is the app Seldon built.

![Seldon planning, building and proving a small app](docs/media/seldon-demo.gif)

[Watch the full 53-second video](docs/media/seldon-demo.mp4)

## Results so far

Seldon is also a research project on one question: can an AI agent independently verify an AI-built app?

- In 8 repair loops, every simulated owner stopped "satisfied" with a plain coding agent, yet an independent judge still found gaps (final scores 3/8 to 10/12). "Done" from an agent is not evidence.
- A leaner handoff to the builder cut DoorCount's build time from about 24 to under 5 minutes, with some loss of quality.
- An independent judge-style walk finds real defects, and 2 of 3 of its findings led to verified repairs. Recall on subtle faults is still low: about a quarter of known defects per walk.

Full methods and verdicts: [research](docs/research/README.md).

## Why

A single agent chat is good at writing code and bad at keeping promises over a long project: it
forgets constraints, drifts from what was agreed, and reports "done" without having seen the thing
work. Seldon is the layer around the agent that handles the parts a good tech lead would:

- **Grow and align.** It asks the questions that matter (with options plus "Other"), then locks the
  agreed vision.
- **Spec before code.** Each milestone is a plain-words spec: what the person can do, how we'll see
  it, and what would mean it isn't met. Coding starts only after the person approves it.
- **One strong builder.** The builder owns execution, including any parallel sub-agents.
- **Independent proof.** Seldon verifies the required promises and explores everyday journeys for defects.
  It replays the builder and independent evidence after repairs and brings recurring findings to the owner.
- **Memory.** Decisions, promises and evidence live in a local SQLite store, not in a chat window.

Design principle: **code owns structure, the LLM owns meaning.** Every decision Seldon makes is one
schema-bound LLM call. Code handles state, identity and execution, and never pretends to understand
semantics.

## How I built it

I'm the product owner of Seldon. I wrote and ratified its charter and blueprint, set the acceptance rules agents must meet, designed the experiments and decided what ships. AI coding agents (Codex and Claude Code) wrote most of the code under those rules, which is itself what Seldon is about. [AGENTS.md](AGENTS.md) shows the rules they work under.

## What a real run gives you

Real run, DoorCount, Nov 29 2026, Terra 6.1: an app that lets venue door staff share a live headcount.
Seldon planned it with the owner, had one coding agent build it, walked every story through the real app,
and then offered the build with honest release notes. This excerpt is from that offer:

> **What works**
>
> A manager can close a night and see its peak and first-full time; canceling leaves it open, and a door tap that lost the race with closing was rejected.
>
> **What’s weaker**
>
> Door staff can use the main screen, but it omits the approved Friday night label next to Connected, making the night context less clear.
>
> Staff can resolve a simulated lost response and share the last place across two browser sessions, but real restarts, Wi-Fi loss and reconnection, account switching with a pending action, and internet-disconnected operation still need venue testing.

## Status and what's next

Research-grade and moving fast: small apps run end to end and are measured against a plain coding agent on a series of real ideas (from a hello-world CLI to small full-stack apps), with blind scoring.\
Next milestone: plan a large, months-scale project end to end with the owner, then confirm it on a second, held-out project in a different domain.

## Setup

Requires Python 3.11+ and the Codex CLI or Claude Code. From this checkout, create and activate a
virtual environment for your shell.

Linux and macOS

```sh
python3 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

In Windows Git Bash, activate it with `source .venv/Scripts/activate`.

Install Seldon in the active environment.

```sh
python -m pip install .
```

### Verify your install

```sh
seldon --help
```

Expected output

```text
usage: seldon [-h]
              {mcp,status,resume,state,wait,start,answer,models,drive,check-answer}
              ...

Seldon front door

positional arguments:
  {mcp,status,resume,state,wait,start,answer,models,drive,check-answer}
    mcp                 serve chat tools over stdio
    status              show run state
    state               show run state and its read-only status page
    wait                wait for the owner or completion
    models              view or change the role setup
    check-answer        check a planner draft without changing it

options:
  -h, --help            show this help message and exit
```

### Connect your coding agent

```sh
codex mcp add seldon -- seldon mcp     # or: claude mcp add seldon -- seldon mcp
```

Then tell the agent your dream.

### Get the next card after a long build

Start, answer and state can wait up to eight minutes for the next question. If work continues,
use the command in `next` from start, answer, state or note. Run it once per run in the
background on a host that wakes the chat when a command exits. On exit, call state and show the
owner the current card or status. A host with a notification tool may also alert the owner's phone.
On other hosts, call state again manually.

You can also run `seldon wait "/path/to/run"` in a terminal. On Windows, for example, use
`seldon wait "C:\My project"`. It watches the local store without calling a provider.
It prints one line with the status page and the request ID when there is a request.
Exit 0 means the owner is needed for a decision, access request or interrupted run.
Exit 1 means the run finished or stopped. Exit 2 signals an error.
Use `--timeout N` to exit with code 3 after N seconds, or `--timeout 0` to check once.
By default it waits indefinitely. Ending the wait leaves the run alone.

## Tests

Tests are behaviour-only journeys over the golden path (no unit tests, no timing asserts):

From the repository root, use pip 25.1 or newer to install the dev dependencies from `pyproject.toml`. Upgrade pip in your virtual environment if needed.

```sh
python -m pip install --group dev pytest-xdist
bash scripts/gate.sh local
```

On Windows, run the gate in Git Bash. Test output goes to `seldon-tests/local-1` under the system
temp directory. Set `SELDON_TEST_ROOT` to change the parent directory or `GATE_ROOT` to set the exact
output directory.

## Design documents

- [Verification research](docs/research/README.md)
- [CHARTER.md](docs/design/CHARTER.md): the binding goal and core pieces
- [CHARTER-LEAD.md](docs/design/CHARTER-LEAD.md) and [BLUEPRINT-LEAD.md](docs/design/BLUEPRINT-LEAD.md): Seldon Lead, the current shape, where one strong coding agent builds each milestone
- [BLUEPRINT.md](docs/design/BLUEPRINT.md): the design for large dreams

## License

[MIT](LICENSE) © 2026 Oren Kniaz
