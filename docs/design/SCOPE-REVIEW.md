# Show what changes for the owner

Proposed for the scope card after vision lock. No change to approval rules.

A scripted queue plan changed a story, added public sharing and added 38 checks.
The full card listed all 40 entries together. Compact chat showed only the choices.
Neither the spec answer nor a combination of review choices currently records which
details change the agreement.

## One comparison for both paths

Use the same pending proposal from `planning_edits._propose` and
`planning_answers._answer`. Once the edits and selected options are resolved, compare
the proposed revision with its accepted parent. Include the locked vision and relevant
owner decisions. Keep the comparison bound to those revisions and the lock.

Code gives each changed node and link in `Delta` a handle, including removals,
replacements and both sides of edits. Ask the planner about one affected story at
a time, with its related promises and checks. Assign shared changes once and include
their other affected stories as context. Give unlinked changes their own subject.
Run this as a resumable planning step outside the write transaction. This costs a
planner call per subject and covers the actual combined proposal.

The planner groups related handles into findings. Each finding records the handles,
a judgment of new, removed, changed or detail, and a reason tied to the agreement.
For a material change it gives the owner a concrete consequence, including before
and after when applicable. Code checks each handle is covered once and the revision
is still current. Missing or conflicting judgments stay visible as unclassified.
Never infer meaning from a node type, a text match or an omitted row.

## The card

Show the material consequences first in both full and compact views. For the queue,
“Anyone with the link could read the shift queue” appears once. Put the complete
comparison under one **Show all changes** disclosure, retaining every original row.
If all findings are detail, say the planner found no change in meaning. If judgment
is unavailable, show the full comparison and explain why. Reopen the same saved
comparison after restart. A revised proposal needs its own judgment.

Keep the same request, approval and stale-reply checks. Every scope proposal still
waits for the owner, including a detail-only proposal.

Extend the locked-plan journey through both proposal paths. Verify that a paraphrase,
a removal, a changed condition and a new promise follow the recorded judgments, that
one click reveals every row, and that a missing verdict or stale reply cannot hide
or approve a change.
