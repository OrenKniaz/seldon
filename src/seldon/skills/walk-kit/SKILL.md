# Independent app walk

Use for real story checks and deciding which observations can replay.

1. Use `local-app-run` to start a fresh seeded app. Sign in as each relevant person and exercise the agreed actions. Capture the populated 390 px phone viewport and compare it to the approved look.
2. Use isolated browser contexts against the same server. Match the race to the agreed check. If independent updates should both succeed, race them on distinct records and verify that both succeed and that an already-open observer shows both changes. If only one request can succeed on the same record, race for that action and check one success, the losing reply and the losing tab's visible convergence. Observe convergence without reload, navigation or manual refresh.
3. Start a form, switch signed-in person in that same tab, and check the old draft disappears and cannot be submitted by the new person. Check ordinary live updates also preserve valid drafts for the same person.
4. Restart on the same data. Where recovery is agreed, use `local-backup-restore` to exercise the separate fresh-store path.
5. Save repeatable checks under `checks/walk/`. Use independent assertions, run the script on disposable data and return its basename where it covers the observed result.

Check visible state as well as server replies. Separate equipment or visual judgments from deterministic assertions.
