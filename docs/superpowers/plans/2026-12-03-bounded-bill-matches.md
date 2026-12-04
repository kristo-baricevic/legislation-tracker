# Bounded bill matches implementation plan

> Single-agent execution. Steps use checkboxes so data verification and cleanup cannot be mistaken for completed work.

**Goal:** Keep the same ordered related-bills API response, using at most 50 stored results per source bill.

**Architecture:** Give each bill its own ranked list. A match can qualify for one bill without qualifying for the other. Read the old pairs while building the replacement; only switch after independently comparing the two outputs.

**Tech stack:** Django ORM and migrations, PostgreSQL, existing similarity worker.

**Spec:** The approved design is top 50 by descending similarity score, then ascending existing pair ID; remove the old table only after exact parity. The public limit remains 1–50 (default 10).

## Global constraints

- Keep the existing scoring formula and 0.20 eligibility floor during this migration. These are not probabilities.
- No constant-size assumption: an empty list and lists of 1–49 are valid.
- Never drop bill documents, features, checkpoints, or unrelated indexes; do not vacuum the whole database.

## Review focus

- Equal scores straddling rank 50; preserve the historical pair-ID tiebreaker for migrated rows.
- A match may rank near the top on only one side.
- A former top match falling below the cutoff must allow the previous number 51 to enter.
- Concurrent updates, deletions, and interrupted chunks must not publish half a replacement list.
- Count bills with no matches and compare scores and methods, not just IDs or counts.

### Task 1: Bounded storage, worker, and API

- [ ] In `apps/legislation/tests/test_similarity_batches.py` and `test_public_api.py`, add failing tests for asymmetric rankings, ties at 50, removal and refill, first-time bills, and stale/interrupted workers.
- [ ] In `apps/legislation/models.py` and a new legislation migration, create directed ranked matches; enforce unique slots 1–50 per source. Index target lookups for invalidation. Avoid duplicate implicit and explicit indexes.
- [ ] In `apps/legislation/similarity.py`, merge bounded chunk candidates, preserve existing tie keys, atomically publish completed results, and refresh affected neighbors when a candidate changes or disappears. Retain existing leases and fingerprints.
- [ ] In `apps/legislation/views.py`, read only the requested source's ranked rows and preserve API limits and serialization. Run the focused tests and backend suite in the test database.

### Task 2: Side-by-side migration and cleanup

- [ ] Stage the replacement without deleting the old table. Quiesce similarity writes for the comparison; fence other changes that could invalidate it. Keep unrelated workers running.
- [ ] Backfill from both ends of each old pair using the existing response order. Independently read the old API ordering for every bill and compare each position's target ID, method and exact score against the replacement. Fail closed on any discrepancy, missing bill or excess row. Test the gate with deliberately swapped tied rows.
- [ ] Switch readers and workers; smoke-test the running API, including ties and short lists. On failure retain the old table. On success remove precisely the old relation and its owned indexes without CASCADE or a whole-database rewrite.
- [ ] Report compared bills, stored matches, mismatch count, old and new relation bytes including indexes, and before/after database bytes. Distinguish PostgreSQL free space from host or Docker disk-image shrinkage.
