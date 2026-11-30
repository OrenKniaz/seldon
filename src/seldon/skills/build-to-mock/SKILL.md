# Build to the approved mock

Use when implementing or repairing a visual app with an approved look.

1. Open the approved HTML and phone capture. Start the real app with `local-app-run`. Get one approved journey working on a populated 390 px phone early.
2. Compare layout, typography, colour, the signed-in identity, meaningful state treatments and which actions are visible in the first viewport. Try long labels, populated and empty views, pending and confirmed states, readable local dates and times, and comfortable touch targets. Make destructive controls deliberate and make results clear.
3. Before handoff, capture the actual populated screen. Batch related fixes and rerun the affected journeys together. Use `walk-kit` to try risky interactions while keeping the independent walker's assertions separate.

A styled placeholder or empty fixture hides layout and workflow defects. Exercise the workflow that produces each status.
