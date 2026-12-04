# Can an AI agent verify an AI-built app?

Can an AI agent independently verify that an AI-built app really keeps the owner's promises? Seldon gives the checker the agreed plan and a running copy of the delivered app. The checker tries the owner's workflows, records what happened and sends concrete failures back for repair. The owner still decides whether to accept the result.

In eight runs across four fictional demo apps, **8/8 simulated owners stopped “satisfied”** after working with a plain coding agent. An independent judge still found gaps. The final scores ranged from **3/8 to 10/12**. Seldon's own release offers also omitted defects. A completion message tells you where an agent stopped. An observed result on the delivered app tells you what worked. (*Plain Loop*, *False Done*.)

| When | Question | What we learned |
| --- | --- | --- |
| Dec 2 · Benchmark the build | What do expansion, a full brief and independent checking buy? | The first DoorCount ranking depended on uneven test history and reused evidence prose. With common history, the expanded-prose arm scored 12/12 and the other four scored 11/12. One app cannot settle the workflow comparison. |
| Dec 2–4 · Follow the evidence | Where did the build time go? Can findings lead to safe repairs? | Assigning the builder the checker's scenarios drove repeated self-testing. A lean brief took DoorCount from about 24 to 5 build minutes with some loss of quality. Two of three checker-driven repairs verified. |
| Dec 3–4 · Recheck the checker | How much better was the benchmark judge? | The held-out plain recall ratio fell from 2.73× on a judge-shaped reference to 1.10× on a broader reference. Even there, each found only about a quarter of the defects per walk. |
| Dec 4 · Reach harder states | Can the checker find subtle failures? | It caught about 96% of Critical and 82% of Major faults on an obvious planted bank. On a separate deep bank, varying state lifted recall from 19% to 41%, with one more false claim on healthy behavior. |

Independent checking can catch real gaps and produce repairable evidence. The research still has to show that it consistently improves the final app, at an acceptable cost, on unseen projects. Start with the [methods](methodology.md), [experiment results and report citations](findings.md), [lessons](lessons.md) or [open questions](open-questions.md).
