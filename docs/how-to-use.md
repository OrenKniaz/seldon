# How to use Seldon

Install Seldon and connect your chat first: see [Install](../README.md#install). This guide follows one run from the first
sentence to the finished app. The pictures come from a real run, an app for a town repair café.

## 1. Start

Talk with your chat about the idea for as long as you like. Say who will use it, what a real day with it looks like, and
what you do not want. Mention files, folders or links that matter.

When you are ready, ask it to start and name a new folder:

> Start this with Seldon in a new folder called repair-cafe.

The chat sends Seldon the idea, your own decisive sentences and the sources you named. Starting approves nothing. Do not
put passwords or keys in the idea or the files you share.

**To change a project you already have**, name its folder and say it is an existing project. It must be the top folder of a Git
project with at least one commit. Commit your own work first: Seldon works in that folder, on the branch that is
checked out, and its build commits also pick up your uncommitted changes.

You do not need a chat window. In a terminal the same start is:

```sh
seldon start --folder repair-cafe "An app for the day of our repair café"
```

## 2. Agree on the idea: decision A

Seldon says back what it understood, asks a few questions and suggests ideas you did not mention. Pick an option or answer in
your own words. Nobody expects you to know the technical answer.

It also gives you a link to its page. This is **Ring**, with the parts of the app and their features:

![Ring view with the parts of the app around a circle](media/ring.png)

When the picture is right, say yes. That is decision A. For larger ideas Seldon then asks you to approve the main tools
it wants to use.

## 3. Approve the plan: decision B

Seldon writes the plan, has it reviewed, and shows it to you. Before you answer, look at the views on the **Map** page:

| View | Use it to |
| --- | --- |
| **Ring** | See the whole app at a glance |
| **Skeleton** | Go from parts to features to single steps, and find things by word or person |
| **Play a story** | Watch a day with the app, step by step: who does what, and what the app keeps |
| **What it holds** | See what the app remembers and how it connects |
| **Watch it grow** | Replay how the plan came together |

![Play a story, showing two people, the app and what it keeps](media/story.png)

Play the story as if you were there. If something is missing or feels wrong, say so in the chat and Seldon changes the
plan. Building the app starts only after you approve. That is decision B.

## 4. Let it build

An AI worker builds the app in the background. The map shows what it is working on. You can close the page, and come back later.

- **Think of something?** Tell the chat. It saves a note, and Seldon uses it when it next plans. Say that it is urgent if you want it to replan as soon as it safely can.
- **How is it going?** Ask the chat for the state.
- **Pause, resume or stop?** Tell the chat. Stop ends the run, pause does not.

Your chat can wake you when Seldon needs you if it is able to run a command in the background. It then uses
`seldon wait` (see below). Otherwise ask for the state from time to time.

## 5. Try it: the demo

A fresh AI session that did not build the app uses it like a person would. Then the **Try it** page shows what it saw, what
to try first and what only you can judge:

![Try it view with the tester's findings](media/try-it.png)

- **Open** starts the app with temporary data, so you can play without breaking anything. It can fail for Python apps that need extra packages.
- **Download a clean copy** gives you the app as a zip file.
- **Proof** shows each promise and the evidence behind it.

Say what you would change in your own words. In the café run the owner wrote that the numbers on the TV were too small, and
a later build made them fill the screen. Seldon builds larger apps in several parts, and you get a demo after the parts chosen in the plan.

## 6. Decide that it is done: decision C

Seldon shows what it saw working, what is still untested and what only you can check. You can accept, ask for
changes, or stop. Accepting does not end anything for good: ask for a change later and the same run continues from
there.

## Where your app is

Seldon keeps the app in the folder you named, as a normal Git project. In a new project each build step lands on its own branch.
The branch that is checked out at first holds only a starting point, so the folder can look almost empty.

```sh
cd repair-cafe
git branch                      # seldon/wave-1, seldon/wave-2, ...
git switch seldon/wave-2        # take the highest number you see
```

Switch branches only while Seldon is not building. Seldon's own memory, with the decisions, evidence and logs, is in a folder next to your project
with the same name and `.seldon` at the end. Keep it if you want to continue the run later. It contains what you wrote, so do not
publish it.

## Choose the AI

Seldon uses Codex when it is signed in, and otherwise another provider that is. Say "change models" in the chat to see
the setup and choose a provider, model and effort for planning, building and testing. In a terminal, `seldon models <folder>` shows the same.

## Commands

The chat does all of this for you. `<folder>` is the folder of your project.

| Command | What it does |
| --- | --- |
| `seldon start --folder <folder> "<idea>"` | Starts a new project. Add `--existing` for a Git project you have |
| `seldon state <folder>` | Shows where the run is, the open question and the page links |
| `seldon answer <folder> "<words>"` | Answers the open question |
| `seldon note <folder> "<words>"` | Saves a note. Add `--now` to replan soon |
| `seldon resume <folder>` | Continues a run that was paused or interrupted |
| `seldon models <folder>` | Shows the models in use |
| `seldon wait <folder>` | Waits until Seldon needs you, without using any AI |

`seldon wait` prints one line and ends with a number that tells a script why:

| Number | Meaning |
| --- | --- |
| 0 | Seldon needs you, or your reply was processed |
| 1 | The run is finished or stopped |
| 2 | An error |
| 3 | The time given with `--timeout` ran out. `--timeout 0` checks once |

Ending the wait does not touch the run.

## When something stops

- **The computer restarted, or the run says it is paused.** Ask the chat to resume it, or run `seldon resume <folder>`. Your answers are kept.
- **Seldon asks you to sign in.** Run the command it shows, such as `codex login`, and choose "Check again".
- **The link does not open.** Ask for the state again. It starts the page if needed and gives you the current link.
- **"UI checks need a working Microsoft Edge or Google Chrome."** Install one of them, then resume.
- **Your subscription limit is reached.** Wait or change models, then resume.

## Privacy and safety

- The AI agents run without asking for each command, with full access to your computer under your user account. Use a computer or account where that is acceptable.
- Your idea, answers and project go to the AI provider you use, as in any chat with it.
- The page runs on your own computer. It can open a trial copy of the app, but it cannot change your plan or answer a decision. Its link contains a secret key, so treat the link like a password.
- To read the page on your phone, set `SELDON_LAN=1` before you open the chat. Seldon then also gives a phone link that works on your home network. Leave it off on networks you do not trust.

## Not finished yet

`SELDON_ON=cards` turns on experimental cards inside the chat. They are off by default and may change.
