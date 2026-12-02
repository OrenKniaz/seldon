# Test data: what we keep and for how long

Agreed 2 December 2026, after `C:/seldon` grew to about 160 GB.

| Keep | What |
|---|---|
| **Forever** (small) | Round reports, `runs.jsonl` and retros, scorecards, the benchmark bank (seeds, frozen B checkpoints, briefs, mocks, sealed intents, scorecards), and a zip of each scored candidate's source |
| **7 days** | Full run folders: logs, worktrees, screenshots, call transcripts |
| **Never keep** | `node_modules`, virtual environments, pip/npm/Playwright caches per run, browser profiles, the `.git` folders of disposable worktrees, temp folders |

- Runs share one pip cache and one npm cache instead of one per run.
- Every run launcher removes its never-keep folders when the run ends.
- A cleanup script applies the 7-day rule. Above 40 GB, launchers warn and clean the regenerable folders first, and the lead pushes for an expired-evidence cleanup. Runs are never blocked by size.
- Deleting evidence (anything outside the never-keep list) needs the owner's OK.
