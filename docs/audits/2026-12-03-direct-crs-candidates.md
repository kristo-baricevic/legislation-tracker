# Direct CRS candidates: local rollout

The related-bills API now returns up to 50 **distinct** matches. Ordinary matches require 0.75. Same-Congress CRS “Identical bill” and “Related bill” links are candidates in both directions even when absent from the stored top 50. They require an actual overlap score of at least 0.70; no fabricated score and no exception based solely on matching purpose text. Eligible official candidates take priority, identical then related. This is a local deployment, not a production release.

## Replaying the frozen benchmark

The [replay](../../scripts/verification/bill-match-direct.py) imports the same selection and scoring functions used by the API. The control below uses the **same** floors, evidence priority, and 50 cap, but only considers candidates that were already cached. A pair is found if reachable from either member.

| Set | Cached candidates only | Direct CRS candidates | Below the 0.70 floor |
|---|---:|---:|---:|
| CRS-related, distinct titles and purposes | 194 / 1,882 | 196 / 1,882 | 1,686 |
| CRS-identical, including same chamber | 1,689 / 1,767 | 1,692 / 1,767 | 75 |
| Manually reviewed useful middle-ground sample | 2 / 41 | 2 / 41 | — |

There were 36 new **directional** results across 17,010 bills, not 36 new unique non-identical pairs. In the held-out distinct-policy negatives, 2/33 remained. No list exceeded 50 or contained a duplicate. 5,353 had no eligible match. The previous shadow test's 5,024 empty lists included a below-floor exact-purpose promotion; this policy does not use that exemption. The production overlap formula weights shared topics at 60%: without shared tags even identical text can score no higher than 0.40. Direct retrieval fixes candidate loss, not low scores.

## Deployment verification

Loaded 10,475 directed reports from 17,023 GovInfo House/Senate XML records. All 5,242 distinct pairs with two local bills matched independent archive parsing, including which pairs were CRS-identical. Confirmed Congress.gov returned H.R. 4176 as CRS-related to H.R. 7785 and returned an empty collection for H.R. 6517. The database migration only adds the evidence table; no full rebuild or deletion of bill data.

After recreating the local API and the two relevant workers, compared the complete HTTP responses for IDs 317, 400, 413, 1216, 1337, 2462, and 4983 to the benchmark. All IDs, ranks, scores and methods matched, including full and empty lists. H.R. 7785's only match was H.R. 4176, score 0.746324, method `crs-related`.

The three bills with the most distinct CRS neighbors were a useful stress test: H.R. 7567 (97 ingested counterparts), H.R. 1768 (88), and S. 5526 (78) all returned **zero** eligible matches on the live endpoint. This is a failure of whole-bill overlap as a measure of shared provisions, not missing source data. If official links must always be visible, expose them separately as sourced relationships rather than giving them a made-up score.

Reproduce with the same archives and frozen ordinary shortlist from [the middle-ground benchmark](2026-12-03-similarity-middle-ground.md):
`rtk proxy python3 scripts/verification/bill-match-direct.py ARCHIVE_DIR SCRATCH_DIR --check-live-evidence`.
