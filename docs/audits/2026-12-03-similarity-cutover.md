# Related bills: storage cutover and score baseline

Local PostgreSQL, December 3, 2026. Score formula and eligibility floor (0.20) unchanged.

| Measurement | Before | After |
|---|---:|---:|
| Similarity table and its indexes, bytes | 10,261,897,216 | 189,751,296 |
| Entire PostgreSQL database, bytes | 19,289,291,799 | 9,217,178,647 |
| Persistent result rows | 37,480,758 undirected pairs | 850,500 directed matches |

The scoped migrations locked writes, built and verified directed lists, and rechecked before dropping the old relation without CASCADE. Each of 17,010 bills returned the same targets, scores, methods and ordering. All 7 old indexes were absent after commit. Actual database reduction: **10,072,113,152 bytes** (9.38 GiB). This measures PostgreSQL, not a reduction in Docker Desktop’s host disk-image size.

HTTP results at limit 50 for bills 1, 8, 460, 9129 and 15778 matched before cutover, after switching the API, and after retiring the old table. See migrations 0043 and 0044 for the exhaustive check covering all bills; HTTP sampling was an additional integration check.

## Why a higher cutoff is not a better scorer

The 50th result's score ranged down to 0.251517; its median was 0.7050455. A 0.30 minimum would trim only 32 lists. This says nothing about whether the remaining results are relevant.

For example, H.R. 7227 (bill 3290) and S. 3698 (bill 11280) share the title *Mental Health and MAMA Act of 2026* and the same long official purpose. Both have current similarity fingerprints. One has the General Legislation tag; the other has Budget & Taxation. Because topics account for 60% of the current score, zero overlap there and 0.679245 text-token overlap produce **0.271698**. Neither bill appears in the other's top 50. A higher cutoff cannot fix that miss.

The [read-only benchmark](../../scripts/verification/bill-match-quality.sql) finds 1,731 pairs of House and Senate bills with the same distinctive title (3,462 directions). The current scorer puts the counterpart first in 3,058 directions and in the top 50 in 3,199. These are plausible positives, not independently judged labels or an accuracy percentage.

For the next scoring version, retrieve candidates by distinctive bill language as well as topics. Compare titles, official purposes and operative provisions; discount boilerplate and treat tags as supporting evidence. Evaluate the candidate model offline against official companion links and independently reviewed same-topic/different-policy examples. Measure relevance among the first 10 and missed companions before selecting a minimum; do not present an overlap score as confidence.
In a separate House-to-Senate check, **136 of 2,214 pairs** with both the same title and the same long official purpose were absent from the top 50. Of 581 pairs with different titles but the same long official purpose, 69 were absent. Identical wording is a useful signal, not proof that all provisions are identical.

A **read-only challenger** promoted a cross-chamber pair only when its official purpose was at least 100 characters and was unique to those two bills in that Congress. It did not use titles for ranking. On the 3,462 same-title directions above, first-place hits rose from 3,058 (88.3%) to 3,282 (94.8%); top-50 hits rose from 3,199 to 3,346. It lost no first-place hits on that narrow benchmark. This is evidence to test the signal on independently labeled bills, not an estimate of general accuracy. No live score or match was changed.


## Test scope

The isolated full PostgreSQL run reported 3,266 passed, 9 skipped and 3 failures. Two recommendation snapshot tests used the wrong socket for their second connection (`test_postgresql_continuation_owns_consistent_snapshot_during_follow_change` and `test_postgresql_initial_profile_and_candidate_queries_share_snapshot`). `test_partition_migration_preserves_data_indexes_sequences_and_relations` exposed the need to support schema rollback for an empty database. All three passed on a subsequent targeted PostgreSQL run (26 passed, 1 skipped), alongside the new populated-rollback refusal test. The full PostgreSQL suite was not rerun after that correction.

The supplementary SQLite run reported 3,248 passed, 26 skipped and 3 failures: `test_dashboard_clock_tracks_committed_bulk_changes_only` (the SQLite row-trigger setup) and both cases of `test_stalled_redis_defers_before_contacting_congress` (sandbox socket binding). These also passed on the isolated PostgreSQL/socket-capable rerun.
