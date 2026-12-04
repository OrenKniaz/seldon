# Methodology

## Compare the same job

The first benchmarks gave Seldon an expanded plan and a plain agent the owner's initial request. The checks then favored the expanded app. The opposite comparison gave plain the entire approved plan for free. On micro projects, plain matched or beat Seldon's quality and was 20–50% faster in those frozen-plan trials. That comparison measured build and checking with a shared plan. Planning needed its own comparison. [How we test Seldon](../design/TESTING-SELDON.md).

| Arm | What the builder receives | What happens after the build |
| --- | --- | --- |
| 1 | Raw owner request | Delivery |
| 2 | Expanded description in prose | Delivery |
| 3 | Full frozen brief from the approved plan | Delivery |
| 3b | Same full brief | One builder self-check and repair turn |
| 4 | Same full brief | Seldon's independent walk and repairs |

Compare 2 with 1 for expansion, 3 with 2 for the full handoff, 3b with 3 for a dedicated self-check, and 4 with 3b for the independent workflow. In DoorCount the full handoff bundled new behavior, a design, a test kit and a self-test assignment. The brief arms already tested during build. (*DoorCount Ladder Audit*.)

Freeze owner intent from the raw request before delivery. Give an arm-blind judge the same scorecard and equivalent starting history on each exact delivered candidate. A new feature earns owner-value credit if it helps that owner. Score compliance separately for arms sharing the brief. Record owner effort separately from build, planning, checking and external scoring. Use matching models, effort and load. Report active time, session token deltas and gaps in measurement. Charge shared planning to the arms that use it. Use at least three runs per arm for speed claims and include larger apps before drawing size conclusions. [How we test Seldon](../design/TESTING-SELDON.md).

## Decide what would change your mind

Write a hypothesis, a numeric prediction and a disproof condition before judging the result. Round 5 predicted at least a 25-point gain from varying state with no increase in false claims on healthy journeys. The observed gain was 21.3 points and healthy false claims rose from one to two. Both observations belong in the verdict, even when the gain warrants further work. (*R5: State Variation*, *Checker Optimization Rounds*.)

Lock prompts, tools, starting data, scoring rules and order after tuning. Once results inform a new design, reserve fresh cases for confirmation. Record exclusions, partial runs and paths a timeout or missing driver left unobserved.

## Check the ruler

Recall depends on which failures get into the reference. Start by asking who chose the owner paths, who observed the faults and whether a scored instrument contributed findings. Fair Yardstick masked the instrument behind each claim and pooled evidence from both sides. That reduced source bias. It still included reports from the instruments being scored. A separate source-and-runtime audit found additional failures and missed many earlier ones. Compare both views. (*Fair Yardstick*, *Independent Parity Bug Ledger*.)

For a planted bank, an independent custodian creates defects from the public requirements. A separate reviewer verifies the trigger and owner-visible consequence on clean, individually faulty and combined builds, and assigns severity before scoring. The custodian keeps the fault identities, witness captures and control answers outside the builder's and checker's inputs. For planned stress questions, a custodian checks that a planner named a relevant operating condition without revealing the planted defect or its implementation. Record new supported findings separately and retain healthy journeys to check false alarms. (*Planted-Defect Ruler*, *R5: State Variation*, *Feature Stress in the Plan*.)

| Severity | Weight | Owner impact |
| --- | ---: | --- |
| Critical | 10 | An accepted promise or feature is missing or unusable |
| Major | 5 | A main story fails in normal use, for example through lost or duplicate data |
| Standard | 2 | The workflow works with meaningful friction, such as confusing feedback |
| Minor | 1 | A cosmetic or low-impact edge case |

Report weighted recall as the points of supported hits divided by all eligible reference points. Report plain recall and recall by severity beside it, with confirmed false claims, supported extras and unverified paths. Keep findings the checker saw but omitted separate from triggers it never reached. (*Bug Severity Scale and Score Weights*.)

## Pair runs and measure noise

Pair conditions on the same apps, starting state and probe opportunities, with fresh sessions and balanced order. Compute differences per three-app sweep. Counting each fault as an independent repeat would overstate precision. Run the same checker on both sides to measure ordinary variation and size the next experiment. To compare reviewers alone, give them identical saved observations. That holds reach fixed and costs zero new walks. (*Checker Walk Noise Floor*, *Planted-Defect Ruler*, *R6: Saved-Trace Review*.)

## Give code and models different jobs

Code owns exact operations: reset the fixture, replay interactions, capture evidence, bind it to the candidate, validate IDs, and compute scores. The model decides which promise matters, which condition to try, what the evidence means to the owner, and the severity of the failure. A quote that exists in a capture can be checked mechanically. Whether it establishes the promised behavior is a judgment. The same rule applies at release. Preserve the builder's open work and the checker's unverified paths in the store. A passing script covers the behavior it exercised. The owner decides acceptance. (*Who Should Own Each Job in Seldon?*) [Seldon Charter](../design/CHARTER.md).
