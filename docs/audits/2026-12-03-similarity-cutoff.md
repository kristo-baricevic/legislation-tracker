# Similar bills: offline cutoff test, December 3, 2026

Recommendation: trial **0.70** for ordinary matches with the exact-purpose promotion evaluated here. Do not interpret scores as probabilities. No application or database setting was changed.

## Test

The positives are 119th-Congress H.R./S. pairs explicitly marked **Identical bill** by CRS in either [House](https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hr) or [Senate](https://www.govinfo.gov/bulkdata/BILLSTATUS/119/s) BILLSTATUS XML. Deduplication gives 1,743 pairs; both bills are ingested for 1,735. We tested both lookup directions, without using the official relationship to rank. Other relationship types do not establish identical bills.

The negatives are [61 purpose-reviewed pairs](../../scripts/verification/bill-match-hard-negatives.tsv) drawn from real House-to-Senate top-50 matches with a common local topic. For each topic and rank band (1–5, 6–50), we selected the first pair by MD5 of seed, source ID and target ID, using separate seeds for development and holdout. We reviewed purposes without scores, kept pairs with distinct objectives, deduplicated pairs, and excluded any with an official relationship. Seeds: `test-119-v1` and `test-119-heldout`. These are stress tests, **not** an estimate of the fraction of irrelevant recommendations in the product. Some distinct policies may still interest a reader.

The challenger promotes a uniquely shared, exact official purpose of at least 100 characters between chambers to first place, including matches absent from the stored top 50. That promotion is exempt from the numerical cutoff. All other scores and relative order stay unchanged. Of 2,619 promoted pairs, 1,355 were CRS-identical and 950 had another official relationship; the remaining 314 were not confirmed by these archives.

## Results

Each positive column counts confirmed companions found in the source bill's top 50 (denominator 1,735 per direction). Negative columns count distinct-policy pairs **still shown**. A lower negative count is better.

| Method | Floor | House → Senate | Senate → House | Development / 28 | Holdout / 33 |
|---|---:|---:|---:|---:|---:|
| Current | .20 | 1,664 | 1,678 | 28 | 33 |
| Challenger | .20 | 1,714 | 1,720 | 28 | 33 |
| Current | .70 | 1,655 | 1,659 | 9 | 12 |
| Challenger | .70 | 1,708 | 1,711 | 9 | 12 |
| Challenger | .75 | 1,706 | 1,709 | 1 | 2 |
| Challenger | .80 | 1,702 | 1,704 | 0 | 0 |

At .20 the challenger's House→Senate first-place count rose from 1,639 to 1,695, and Senate→House from 1,644 to 1,701; no confirmed first-place companion lost first place in either direction. At .70 those counts were 1,693 and 1,699. The promotion improves companion ranking; the floor does the filtering.

Decision rule set before scoring: choose the lowest tested floor rejecting at least half the development negatives while losing at most five percentage points of companion top-50 coverage vs. the challenger at .20. **.70** met that rule; .65 still showed 17/28 development negatives. On holdout .70 removed 21/33. H.R. 9150 vs. S. 5177, for example, concerns coverage for boxing exercise for veterans with movement disorders vs. moving two New Mexico counties into a VA service network; they score .77415 and pass .75.

Catalog impact matters. Across 17,010 bills, including the promotion, .70 leaves 1,683 with no matches (median list length 50), .75 leaves 5,063 (median 1), and .80 leaves 7,362 (median 1). The live .20 lists all have 50. We do not know that the recommendations removed from these lists are all poor. Before a stricter rollout, label **usefully similar, non-identical bills**, especially those falling just below the threshold and on bills that would lose their last match. This benchmark is not proof that an exact-purpose match is identical or that all unconfirmed pairs are wrong.

## Reproduce

Download both official 119th-Congress BILLSTATUS ZIPs as `hr.zip` and `s.zip` in one directory. Run [the benchmark](../../scripts/verification/bill-match-cutoff.py) from the repository with `rtk proxy python3 scripts/verification/bill-match-cutoff.py /path/to/archives`. It reads a repeatable, read-only snapshot of local PostgreSQL; results can change as either source updates.

Archive SHA-256: House `2620e8e111c4e2faabf91ffb06891f4f1edab625202ab5e26867331a6a10a317`; Senate `54e401ddf230f788fddf83f388d7dbae5c310cceb492b401c620e0ba03157e74`.
