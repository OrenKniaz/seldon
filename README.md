# Seldon

[![gate](https://github.com/OrenKniaz/seldon/actions/workflows/gate.yml/badge.svg)](https://github.com/OrenKniaz/seldon/actions/workflows/gate.yml)

**Say what you want in plain words. Seldon grows the idea with you, plans it, has AI coding agents build it, and sends a fresh AI tester through the result before it offers it to you.**

You talk to it in the chat you already use: Codex, Claude Code or GitHub Copilot. It is for people
with an idea and no engineering team, and for developers who want to see proof of what their agents build.

![A real Seldon run in fifteen pictures, from the first sentence to an accepted app](docs/media/seldon-demo.gif)

**[Get the 90-second video](https://github.com/OrenKniaz/seldon/raw/main/docs/media/seldon-demo.mp4)** (9 MB, captions, no sound). GitHub downloads it, then any player opens it.

This is a real run from 30 to 31 December 2026: an app for the day of a town repair café. It took about three hours
and five builds. An AI agent played the owner, so it shows how Seldon works, not that real café
volunteers like the app.

**[How to use Seldon, step by step](docs/how-to-use.md)**

## Why not just a chat?

A single agent chat is good at writing code and weak at keeping promises over a long project. It forgets what was
agreed, drifts, and says "done" without having used the thing. Seldon adds what a good tech lead would:

- **It asks before it builds.** A few questions at a time, with options. Your own words always count.
- **You see the plan first.** Play a day with the app before any of its code is written.
- **Someone else tests it.** The tester is a fresh AI session that did not build the app. It uses the running app and reports what works, what does not, and what only you can judge.
- **It remembers.** Decisions, promises and evidence stay in a local database, not in a chat window.

## What you decide

Everything happens in your chat. You have a few real decisions, and Seldon does not take them for you.

| | The question | After your yes |
| --- | --- | --- |
| **A** | Did Seldon understand the idea? | It writes the plan |
| **B** | Is this the plan you want? | It starts building the app |
| **Demo** | You try a working part. Keep going, or change something? | It continues or repairs |
| **C** | Is it done? You see what worked and what was not tested. | You accept it, ask for changes or stop |

For larger ideas it also asks you to approve the main tools, between A and B.

## What you see

Seldon gives you a link to a page on your own computer. The page shows, and the chat decides.

| Ring: the parts, and what is being built now | Skeleton: the same plan as a tree |
| --- | --- |
| ![Ring view](docs/media/ring.png) | ![Skeleton view](docs/media/skeleton.png) |
| **Play a story: a day with the app, step by step** | **What it holds: what the app remembers** |
| ![Play a story view](docs/media/story.png) | ![What it holds view](docs/media/holds.png) |
| **Try it: what the tester found, and how to open the app** | **The app itself: a volunteer calls, the hall TV shows it** |
| ![Try it view](docs/media/try-it.png) | ![The repair café app that Seldon built](docs/media/app.png) |

At the end, Seldon tells you what it does not know. From the release notes of this run:

> **Seen working.** The organiser can check in items, prepare individual ticket slips, coordinate volunteers and produce an accurate event summary.
>
> **Still untested.** Actual café equipment and upgrading a database containing older long item references remain unverified.
>
> **Only you can check.** At the café, check actual printer output, volunteer phones, hall Wi-Fi and TV readability from the waiting area.

## Install

You need:

- Python 3.11 or newer, and Git
- At least one of Codex, Claude Code or GitHub Copilot CLI, installed and signed in (`codex login`, `claude auth login` or `copilot login`)
- Microsoft Edge or Google Chrome, which the tester uses out of sight to check apps with a screen

Seldon is developed and tested on Windows. Linux and macOS are not covered by the automatic tests.

> **Before you start.** Seldon lets the AI agents work without asking you for each command, with full access to your
> computer under your user account. Run it only where you accept that, and keep backups. All AI work uses your own
> subscription or credits, and a full run can use a lot of them.

Windows PowerShell

```powershell
git clone https://github.com/OrenKniaz/seldon.git
cd seldon
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install .
seldon --help
```

Linux and macOS

```sh
git clone https://github.com/OrenKniaz/seldon.git
cd seldon
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
seldon --help
```

If the last command prints a list that starts with `usage: seldon`, the install works.

### Connect your chat

Run the line for the chat you use, in the same terminal. It saves the full path, so Seldon also works when the
virtual environment is not active.

Windows PowerShell

```powershell
codex mcp add seldon '--' (Get-Command seldon).Source mcp
claude mcp add --scope user seldon '--' (Get-Command seldon).Source mcp
copilot mcp add seldon '--' (Get-Command seldon).Source mcp
```

Linux and macOS

```sh
codex mcp add seldon -- "$(command -v seldon)" mcp
claude mcp add --scope user seldon -- "$(command -v seldon)" mcp
copilot mcp add seldon -- "$(command -v seldon)" mcp
```

Open a new chat afterwards.

## Your first run

1. **Talk about your idea** for as long as you like. Say who uses it and what a good day with it looks like.
2. **Ask to start**, for example: *"Start this with Seldon in a new folder called repair-cafe."*
3. **Answer the questions.** Pick an option or use your own words.
4. **Look at the map, play the story, then approve the plan.** Or say what should change.
5. **Let it build.** You can close the page. Send a note at any time if you think of something.
6. **Try what it built** and say what you would change. Accept it when it is good enough for you.

The [how-to guide](docs/how-to-use.md) has the details: existing projects, notes, pausing, choosing models,
where your app is saved, and what to do when something stops.

## Where it stands

Seldon is a research-grade project that changes often. Be aware of this before you rely on it:

- Small apps run from idea to release. Large projects that take weeks or months are the goal and are not proven yet.
- It is not quick. The café run took about three hours, mostly AI work without the owner.
- The tester finds real faults and misses others. In our measurements one walk found only about a quarter of the known faults. Always try the app yourself.
- In the page, "features still need checks" can appear on an app that you already accepted. It means that Seldon's own proof is not complete.
- "Open app" on the page can fail for a Python app that needs extra packages. Then use "Download a clean copy" and follow the app's own README.
- There is no packaged release. You install from this repository.

## What we measured

Seldon is also a research project on one question: can an AI agent independently verify an app that AI built?

- In 8 runs with a plain coding agent, every simulated owner stopped "satisfied", yet an independent judge still found gaps (final scores 3/8 to 10/12). "Done" from an agent is not evidence.
- A shorter handoff to the builder cut one app's build time from about 24 to 5 minutes, with some loss of quality.
- An independent walk finds real defects: 2 of 3 repairs that followed from its findings were verified.

It is still open whether independent checking makes the final app better at a fair cost. Methods, results and open questions: [research](docs/research/README.md).

## How I built it

I'm the product owner of Seldon. I wrote and ratified its charter and blueprint, set the acceptance rules agents must meet, designed the experiments and decided what ships. AI coding agents (Codex and Claude Code) wrote most of the code under those rules, which is itself what Seldon is about. [AGENTS.md](AGENTS.md) shows the rules they work under.

The design principle: **code owns structure, the language model owns meaning.** Code keeps the plan, the decisions and the evidence. The model decides what your words mean, how to build it and whether the result meets your goal.

## Read more

- [How to use Seldon](docs/how-to-use.md)
- [Research](docs/research/README.md): what we tested and what we learned
- [CHARTER.md](docs/design/CHARTER.md): what Seldon is for and what it must become, on a few pages
- [DESIGN.md](docs/design/DESIGN.md): how the code works today
- [BLUEPRINT-LEAD.md](docs/design/BLUEPRINT-LEAD.md): the current shape, where one strong coding agent builds each milestone
- [BLUEPRINT.md](docs/design/BLUEPRINT.md): the design for large projects

## Tests

The tests play whole journeys with stand-in AI providers, so they cost nothing to run. You need pip 25.1 or newer.

```sh
python -m pip install --group dev pytest-xdist
bash scripts/gate.sh local
```

On Windows, run this in Git Bash. Output goes to `seldon-tests/local-1` under the system temp folder. Set
`SELDON_TEST_ROOT` to change the parent folder, or `GATE_ROOT` to set the exact one.

## License

[MIT](LICENSE) © 2026 Oren Kniaz
