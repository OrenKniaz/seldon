# How we test Seldon

Agreed by Oren and the Claude lead on 2 December 2026, after early benchmarks proved misleading.

The [verification research](../research/README.md) covers the experiment results, the benchmark corrections and the remaining questions.

## What went wrong before

1. **Expansion was compared with a bare prompt.** Seldon expanded the dream with the owner and built the bigger app. Plain Codex got only the original dream text. The hands-on checks were written from Seldon's expanded app, so Seldon looked better on quality (it was graded on its own scope) and worse on time and tokens (it built more). Some core correctness checks were fair, but we could not tell how much of the gap came from scope.
2. **The frozen-plan test gave plain almost all of Seldon.** Plain received the full approved brief: stories, requirements, technical decisions, build order and acceptance scenarios. That measured only Seldon's build-and-check workflow (how it feeds the builder, partial deliveries, the independent walk and repairs), not its planning. With the same plan, plain matched or beat Seldon's quality and was 20-50% faster on micro dreams.

## The ablation ladder

Each step adds one Seldon capability, so every difference has a single cause. All arms use the same model and effort.

| Arm | Builder | Input | Checking |
|---|---|---|---|
| 1 | Plain | The owner's raw prompt | None |
| 2 | Plain | The expanded dream, as prose only (no stories, requirements or links) | None |
| 3 | Plain | The full brief, exactly as Seldon's builder gets it | None |
| 3b | Plain | The full brief | One final turn: "check every story yourself and fix what fails" |
| 4 | Seldon | The same frozen full brief (from the same B checkpoint) | Seldon's independent walker and repairs |

| Comparison | Measures |
|---|---|
| 2 vs 1 | The value of expansion for the owner |
| 3 vs 2 | The value of the breakdown into stories, requirements and checks, and of tracing between them |
| 3b vs 3 | The value of any checking |
| 4 vs 3b | The value of Seldon's *independent* checker |

## Rules

- **One blind judge and one scorecard for every arm.** The owner's intent is written from the raw prompt and sealed before any run. The judge walks each delivered app without knowing which arm built it, and scores how well it serves that owner, including usability. Expansion features count only when the judge rates them valuable to this owner, not because there is more.
- **Brief compliance** is scored separately for arms 3, 3b and 4, which share the same brief. Every scored check maps to a stated requirement.
- **Planning is a cost the owner pays.** Arms 2-4 receive the expansion and the brief for free. Planning time and tokens are reported separately, and the total cost per arm is planning plus build.
- **Clocks and tokens.** Count active time only (outages and queue waits excluded), and only the tokens used during the run (session deltas, not cumulative session totals). Score the exact delivered candidate.
- **Repetition.** Quality can be judged from one run. Speed claims need a median of at least three runs per arm.
- **Load.** Up to three runs at once, with all arms under the same load.
- **Size matters.** Run the ladder on micro dreams *and* on at least one larger dream. Structure and checking are expected to pay off as dreams grow, so never conclude from micro dreams alone.
- **Owner experience** (questions asked, owner time, clarity) is measured separately, in user tests.

## Where things live

The benchmark bank (seeds, frozen B checkpoints, briefs, mocks, sealed intents, scorecards) and the runner scripts live outside the repo, in a local benchmark bank. Results go into the scorecard and the efficiency log. Storage rules for test data are in [TEST-DATA.md](TEST-DATA.md).
