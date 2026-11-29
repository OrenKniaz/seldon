# Seldon

**Describe the app you want in plain words. Seldon has AI coding agents plan and build it, then checks that it works before calling it done.**\
It’s for people with an idea and no engineering team, and for developers who want to verify what their agents build.\
Code owns the structure (the plan, decisions and evidence). The language model owns the meaning (what you want, how to build it and whether it meets your goals).

You describe what you want in plain words. Seldon grows the idea with you, crystallizes it into
software specs written for agentic development, hands each milestone to a coding agent (Codex or
Claude Code), and then checks the result itself, by walking your path through the real product,
before it calls anything done. It remembers every promise across sessions, so later milestones
can't silently break earlier ones.

## What it looks like

Real run, DoorCount, Nov 29 2026, Terra 6.1. The app helps venue door staff share a live headcount.
The 42-second replay goes from the original idea through the spec, approved design preview, build,
and independent walkthrough to Seldon asking the user to try the build and decide whether to accept it (gate C).

![DoorCount run from idea to the offer for user acceptance](docs/media/doorcount-run.gif)

<details>
<summary>See the plan, the built app and the walkthrough</summary>

![DoorCount plan showing five features linked to the original idea](docs/media/doorcount-plan.png)

*Real run, DoorCount, Nov 29 2026, Terra 6.1. The plan at the point Seldon offered the build for acceptance.*

![DoorCount’s built door-staff screen showing 14 people inside and the entry and exit buttons](docs/media/doorcount-door.png)

*Real run, DoorCount, Nov 29 2026, Terra 6.1. The built app during the final walkthrough.*

![DoorCount walkthrough reporting what worked and what still needed testing](docs/media/doorcount-walk.png)

*Real run, DoorCount, Nov 29 2026, Terra 6.1. The final independent walkthrough.*

</details>

**From the release notes offered at gate C**

> **What works**
>
> A manager can close a night and see its peak and first-full time; canceling leaves it open, and a door tap that lost the race with closing was rejected.
>
> **What’s weaker**
>
> Door staff can use the main screen, but it omits the approved Friday night label next to Connected, making the night context less clear.
>
> Staff can resolve a simulated lost response and share the last place across two browser sessions, but real restarts, Wi-Fi loss and reconnection, account switching with a pending action, and internet-disconnected operation still need venue testing.

## Why

A single agent chat is good at writing code and bad at keeping promises over a long project: it
forgets constraints, drifts from what was agreed, and reports "done" without having seen the thing
work. Seldon is the layer around the agent that handles the parts a good tech lead would:

- **Grow and align.** It asks the questions that matter (with options plus "Other"), then locks the
  agreed vision.
- **Spec before code.** Each milestone is a plain-words spec: what the person can do, how we'll see
  it, and what would mean it isn't met. Coding starts only after the person approves it.
- **One strong builder.** The builder owns execution, including any parallel sub-agents.
- **Independent proof.** Seldon runs the product, walks the user path, and judges what the person
  would experience, including human-style UI/UX feedback. Earlier promises are re-proved at every
  milestone.
- **Memory.** Decisions, promises and evidence live in a local SQLite store, not in a chat window.

Design principle: **code owns structure, the LLM owns meaning.** Every decision Seldon makes is one
schema-bound LLM call. Code handles state, identity and execution, and never pretends to understand
semantics.

## Two shapes

| Shape | What it is | Status |
|---|---|---|
| **Lead** (planner only) | One builder per milestone. Seldon plans, remembers and proves. | Current focus |
| **Orchestrator** (planner + workers) | Splits a dream along real seams and runs builders in parallel waves under just-in-time contracts. | Paused until Lead is solid |

## Status

Research-grade and moving fast. Seldon is measured against plain Codex on a ladder of real
"dreams" (from a hello-world CLI to small full-stack apps), with blind oracle scoring and real
provider runs as the primary signal. The current work is making Lead's cost and wall time come
close to a plain agent while keeping its proof and memory advantages.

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
usage: seldon [-h] {mcp,status} ...

Seldon chat front door

positional arguments:
  {mcp,status}
    mcp         serve chat tools over stdio
    status      show run state

options:
  -h, --help    show this help message and exit
```

### Connect your coding agent

```sh
codex mcp add seldon -- seldon mcp     # or: claude mcp add seldon -- seldon mcp
```

Then tell the agent your dream.

## Tests

Tests are behaviour-only journeys over the golden path (no unit tests, no timing asserts):

```sh
python -m pip install pytest==8.4.2 pytest-xdist
bash scripts/gate.sh local
```

On Windows, run the gate in Git Bash. Test output goes to `seldon-tests/local-1` under the system
temp directory. Set `SELDON_TEST_ROOT` to change the parent directory or `GATE_ROOT` to set the exact
output directory.

## Design documents

- [CHARTER.md](CHARTER.md): the binding goal and core pieces
- [CHARTER-LEAD.md](CHARTER-LEAD.md) and [BLUEPRINT-LEAD.md](BLUEPRINT-LEAD.md): the Lead shape
- [BLUEPRINT.md](BLUEPRINT.md): the Orchestrator shape for large dreams

## License

[MIT](LICENSE) © 2026 Oren Kniaz
