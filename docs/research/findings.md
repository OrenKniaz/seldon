# Findings

These experiments used fictional apps. “Held out” refers to cases reserved from tuning for that experiment. The retained reports are cited by title.

## 1. DoorCount and the ablation ladder

**Question.** Does expansion, a fuller handoff or independent checking produce a better app for a venue manager?

**Method.** Build five versions and score anonymous browser walks. An audit found that the first judge had supplied past Friday data unevenly and used a fixed score writer for five of six criteria. The walks were real. The scoring prose could have been emitted even if a walk failed. The second judge loaded equivalent history, used fresh anonymous contexts, verified all 30 owner paths were reachable, and checked whether a planted wrong count lowered the score.

| Arm | Build or build-and-walk time | First owner score | Re-judged score | Re-judged brief checks |
| --- | ---: | ---: | ---: | --- |
| 1 · Raw | 5:06 | 11/12 | 11/12 | — |
| 2 · Expanded prose | 4:56 | 11/12 | 12/12 | — |
| 3 · Full brief | 21:27 | 12/12 | 11/12 | 6 passed |
| 3b · Brief with final self-check | 48:36 | 12/12 | 11/12 | 5 passed, 1 unverified |
| 4 · Seldon | 37:49 | 11/12 | 11/12 | 5 passed, 1 unverified |

**Verdict: unclear** for workflow superiority. The new one-point split came from needing four exports to isolate four Fridays. The rubric missed three repairs by arm 3b, including a restore that could overwrite live data. Arm 3b was already 18:20 slower before the 8:48 final check. Clocks exclude 2:52 of shared planning and external judging. Arm 4 omits unmeasured controller overhead. Physical venue use remains untested. (*Ablation Preparation and Proof*, *DoorCount Ladder Audit*, *DoorCount Judge 2*.)

## 2. What completion claims missed

**Question.** Do delivery messages or a satisfied owner establish that the requested workflows work?

**Method.** Compare claims with independently observed defects on exact deliveries. On four larger demos, also let simulated owners use the app and request repairs in the same plain builder session. Score the resulting apps with a separate judge.

| Sample | Result |
| --- | --- |
| Retained Seldon release offers | 29 of 32 observed defects omitted across 15 independently checked offers |
| Retained plain deliveries | 34 of 35 observed defects omitted across 12 deliveries |
| Larger plain baselines | Eight first deliveries in 3.39–7.07 wall minutes. None met the study's value bar. |
| Larger plain repair loops | 8/8 simulated owners stopped satisfied after 1–6 repair rounds. Final scores ranged from 3/8 to 10/12. |

**Verdict: disproved** as a completion signal in these cases. The omission samples have different coverage and do not estimate comparative reliability rates. The repair loops also exposed regressions and changes in judge coverage. ArchiveBridge raw reached 8/10 in round five and scored 7/10 on recheck after round six. (*False Done*, *Plain Terra Baselines*, *What It Costs Plain to Reach a Complete App*.)

## 3. Where the build time went

**Question.** Did the orchestration overhead make DoorCount slow, and could a leaner handoff keep the quality?

**Method.** Reconstruct call and command clocks, then compare current and lean briefs in eight pairs over four apps. The current brief assigned the independent walk's scenarios to the builder for self-testing.

| Measure | Result |
| --- | --- |
| End-to-end DoorCount gap versus expanded prose | 19:16, of which 11:57 was extra builder time, 4:18 independent walk, 2:51 planning and about 0:11 outside provider calls |
| DoorCount builder, current → lean | 23:57 → 4:28 average across two attempts per arm |
| All eight pairs, current → lean | 15:04 → 4:14 median build time, with lean faster in every pair |
| Quality | DoorCount lost an observed owner point in one pair. LoadIn scored lower in both lean attempts. Several rubric paths remained unverified. |

**Verdict: supported** for repeated builder proof as a major cost and for faster lean builds. **Disproved** for full quality parity. The lean rewrite bundled several changes, and one control stopped during cleanup. The effect of removing just the self-test sentence remains unmeasured. (*DoorCount: Where the Time Went*, *DoorCount's 24 Minutes Against 5*, *Lean Builder Handoff*.)

## 4. From observations to repairs

**Question.** Can a judge-style walk find more faults and send back evidence a builder can act on?

**Method.** Walk the same releases with the owner's words, accepted stories and browser tools. Return three failures to the original builders. Independently replay each failure and a neighboring success case.

| Stage | Result |
| --- | --- |
| Original checker and release offers | 2 observed and 3 disclosed out of 32 reference defects |
| Judge-style walk | 10/32 reported, 13 additional defects visible in captures, zero confirmed false positives. The held-out app yielded 0/1 reference defects. |
| Repair verification | 2/3 verified. One fix suppressed accidental double inputs and rejected a legitimate confirmed second admission. |

**Verdict: supported** for finding and repairing some concrete gaps. **Unclear** for reliable detection or end-to-end advantage. The failed repair left standard owner scores unchanged. A private replay caught the regression. (*Judge-Style C Walk*, *Does a Judge-Style Finding Lead to a Verified Repair?*, *Should Judge 2 Become Seldon's Checker?*)

## 5. What limited judge and checker recall?

**Question.** Could stronger models, review, realistic histories or structured tools close the gap?

**Method.** Calibrate the judge with 45 walks across five archives, three settings and three repeats. Compare checker changes on the frozen split using the original, judge-shaped reference.

| Experiment or arm | Held-out result |
| --- | --- |
| Parity · baseline, capture review, added history, higher Terra effort | 0, 0, 1 and 1 hits out of 26, respectively. The selected Sol judge plus review scored 41/78 (52.6%). |
| Structure without screenshots | 1/26 despite plausible non-pixel observation paths for all 40 reference faults across both splits. The five primary runs, including separate visual design review, averaged 2.73 min per app versus the judge's 7.03. |
| A · public-input Terra checker | 0/26 |
| B · A with frozen judge history | 1/26 |
| C · B with judge paths and criteria | 2/26 |
| D · B with a Sol walker | 4/26 |
| E · C with a Sol walker | 5/26 |
| F · forced verdicts and locked evidence | 4/26 |

**Verdict: disproved** for the proposed shortcuts to parity on that ruler. At calibration, the raw judges agreed on 94–95% of criteria both walks had observed. Joint coverage ranged from 67% for Terra medium to 99% for Sol medium. Judge-side review raised recall, but defect overlap stayed below the predicted level. Two model-review crossovers were too few to settle which model should read evidence. Larger history exposed a clipped row that the checker still omitted. Paired frame reviews recovered two clipping defects. All six diagnostic arms had zero confirmed held-out false positives. Of F's 22 misses, five lacked the trigger, four lacked sufficient evidence and 13 were visible but unreported. (*Judge–Checker Parity*, *Parity Hypotheses*, *Functions Without Screenshots*, *What Would Make Seldon's Checker as Good as the Judge?*, *Astra Checker Diagnostic*.)

## 6. Did the reference favor the judge?

**Question.** Would the judge still have a large lead if both instruments could supply evidence for the denominator?

**Method.** Rescore the same cohort. Blind adjudicators reviewed 564 claim dossiers plus four narrative reports from 96 distinct walks. The broader reference contained 74 defects, 39 held out. An independent source-and-runtime audit then looked for defects the pooled walks missed.

| Held-out reference | Sol judge + review | Best checker on that reference | Judge/checker |
| --- | ---: | ---: | ---: |
| Original · 26 defects | 52.6% | 19.2% (E) | 2.73× |
| Broader · 39 defects | 28.2% | 25.6% (F) | 1.10× |
| Broader · severity-weighted | 24.8% | 24.5% (F) | About 1.01× |

**Verdict: supported** for reference bias. Both instruments still found about a quarter of eligible points per walk. The sole Critical on the tuning split escaped every scored instrument. The separate audit found 27 defects, including 23 outside the original reference. Only seven overlapped the broader reference. Source-directed probes added coverage, while the audit itself missed 67 broader-reference findings. Neither list establishes completeness. (*Fair Yardstick*, *Independent Parity Bug Ledger*.)

## 7. Optimization, variance and planted faults

**Question.** Which changes improve recall enough to justify their cost?

**Method.** Test focused walks, source-informed exploration, timing probes, state variation and alternative review formats. Re-run the same checker to measure noise. On independent planted banks, count witnessed faults and check for contradictions on healthy paths. Denominators change across the experiments below.

| Experiment | Result | Verdict |
| --- | --- | --- |
| R1 · Three concurrent focused walks | 19.1% weighted versus 24.5% for archived F on 39 held-out faults. Consolidation lost no supported hits. The focused run averaged 11.85 elapsed min per archive. | Disproved in one sweep |
| R2 · Code-aware checker | Locked a combined reference and rescored F at 18.9% weighted held-out. The report is interim. | Unclear |
| R3 · Timing and sequence | Weighted 18.9% → 24.2%. Plain 20.4% → 18.4%. Time 6.79 → 11.58 min/walk. Recovered 4/18 strict independent audit hits and missed all three preregistered main-story targets. | Unclear |
| Noise floor · Unchanged F | Held-out weighted scores 18.9%, 3.0%, 15.9%. Sample SD 8.45 points. The provisional estimate for a five-point comparison was 138 app walks per arm. | R3 gain unclear |
| Canary · 24 obvious plants | Six F-vs-F pairs, 10.2-point paired SD. Pooled hits 46/48 Critical and 137/168 Major. A conservative five-point comparison was estimated at 219 walks per arm. | Disproved as a low-noise ruler |
| R5 · Deep state variation | 19.44% → 40.74% across six pairs, all positive. Healthy false claims 1 → 2. Mean walk 6.68 → 7.29 min. Walk and review tokens including cache rose from 25.9M to 38.2M. | Disproved as registered, with a measured recall gain |
| R6 · Open, grouped and binary review | Zero new walks. Terra binary was flat on obvious plants and moved deep recall from 19.4% to 20.8%. Binary introduced contradictions. Luna scored close to Terra on recall, with no demonstrated advantage under the registered test. | Both hypotheses disproved |

The banks measure sensitivity to their specific plants. A literature scan and design reviews proposed named probes for reach and saved traces for cheaper recognition tests. (*R1: Focused Concurrent Checkers*, *R2: Code-Aware Checker*, *R3: Timing and Sequence Probes*, *Checker Walk Noise Floor*, *Planted-Defect Ruler*, *Bug Severity Scale and Score Weights*, *R5: State Variation*, *R6: Saved-Trace Review*, *Checker Optimization Rounds*, *Research on Stronger Checkers*, *Give the Checker the Same Opportunity Twice*, *Which Checker Experiments to Run Next*.)

## 8. Planned stress and plan lookup

**Question.** Do planned stress questions help beyond the probes, and will agents use a tool to retrieve the promises behind those questions?

**Method.** Round 7 compared variation alone, variation with named probes, and the same probes with stress questions written from the plan. A custodian checked the questions against both private banks before the walks. Separately, two full-brief DoorCount smokes exercised the plan tool before and after coaching and related handoff changes.

| Experiment | Result | Verdict |
| --- | --- | --- |
| R7 interim deep screen | 27/54 walks scored, with 3/6 complete matched draws. Recall was 11.11% for variation, 18.52% with probes and 16.67% with probes plus questions. Questions versus probes alone was −1.85 points, with a paired 95% interval of −17.79 to +14.09. | Unclear |
| Original lookup smoke | Builder made four successful writes and zero reads. Checker made zero calls. | Voluntary reading disproved for this handoff |
| Revised lookup smoke | Builder looked up 6/6 promises and recorded 14 writes. Checker made zero calls. Both smokes reached a release offer. | Builder adoption supported in one smoke. Quality impact unclear. |

The Round 7 screen kept the built apps fixed. Prevention remains unmeasured. The plan-tool journey showed candidate-bound trace reads and writes. Its gate passed 35/36, with a Windows cleanup failure that passed in isolation on the same patch. The smokes provide no matched lean-brief quality comparison or owner acceptance. (*Feature Stress in the Plan*, *R7: Planned Stress*, *Plan Tool*.)
