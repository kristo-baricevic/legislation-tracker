# Choosing a cutoff for related, non-identical bills

**Recommendation: 0.75 for ordinary scored suggestions. Keep a match in [0.70, 0.75) if CRS specifically identifies the two bills as related or identical.** Do not lower the floor simply because the list would otherwise be empty. No live changes. This decision values a useful short list over a filled list.

## Catalog results

The same 17,010 bills and exact-purpose promotion were used at each floor. The independent reference set contains 1,882 distinct 119th-Congress H.R./S. pairs, including same-chamber pairs, labeled “Related bill” by CRS in GovInfo. We excluded CRS-identical pairs and required distinct normalized titles and purposes, with at least 45 characters in each purpose. This removes obvious duplicates, not every near-copy; an official relationship is not necessarily a useful reading suggestion. A pair counts once if found from either bill.

| Rule | Reference pairs found / 1,882 | Bills with no suggestions |
|---|---:|---:|
| 0.20, with same promotion | 310 | 0 |
| 0.70 | 194 | 1,683 |
| 0.75 | 180 | 5,063 |
| 0.75; keep CRS-linked pairs down to 0.70 | 194 | 5,024 |

We reviewed all 14 official pairs lost in at least one direction between these floors. Ten were useful, distinct policies and four appeared to describe essentially the same rule. The exception retained all ten **by construction**, not because the numeric scorer could distinguish them. An independent random sample of 48 reference pairs yielded 41 judged useful and distinct, two near-copies and five unclear. Only **3/41** were present even at 0.20, **2/41** at 0.70, and **1/41** at 0.75. Reference pairs often link a narrow standalone bill to one section of a much broader bill. This is a hard use case, not a precision estimate for the whole product.

## Bills that would go blank

3,380 bills had results at 0.70 and none at 0.75. Of those, 365 had exactly one result before the change; many others lost a whole list. Two nonoverlapping samples:

| Sample | Pairs read | Useful, distinct policy | Near-same rule | Different policy | Unclear |
|---|---:|---:|---:|---:|---:|
| Up to the top three for 24 randomly selected newly empty bills | 67 | 5 | 2 | 57 | 3 |
| All results for 16 additional random one-match bills | 16 | 3 | 4 | 9 | 0 |

Four of the first 24 bills had a useful, distinct recommendation among the inspected results. Lower-ranked suggestions for these bills were not reviewed. The exception does **not** save all useful connections: none of those five distinct-policy suggestions survived it; one of the three in the one-match sample did. These samples should not be pooled or generalized into a catalog precision rate.

- **Keep:** H.R. 7785 covers ICE accountability, including officer identification in section 3. H.R. 4176 specifically requires immigration officers to display identifying information. This was H.R. 7785’s sole suggestion at 0.70 and survives the CRS exception.
- **Drop:** H.R. 5933 funds highway safety; its only suggestion was H.R. 9861, about mortgage tax rules for veterans’ spouses. Returning nothing is better.
- **Real cost:** H.R. 7514 finances rural health facilities; H.R. 8145 expands rural telemedicine infrastructure grants. Readers could reasonably want both, but neither a strict 0.75 nor the CRS exception saves that suggestion. The exception is narrow on purpose.
- **Why retrieval matters:** H.R. 1262 sounds like a pediatric cancer bill, but section 8 covers the organ transplant network fee provision in S. 532 section 2. A whole-bill title or broad topic match is not enough.

## Reproduce

Use the [read-only evaluation script](../../scripts/verification/bill-match-middle.py) and [pair-by-pair verdicts](../../scripts/verification/bill-match-middle-labels.tsv) with the same [House and Senate archives and hashes as the first audit](2026-12-03-similarity-cutoff.md). Run `rtk proxy python3 scripts/verification/bill-match-middle.py ARCHIVE_DIR SCRATCH_DIR --refresh` to snapshot current rankings. Omit `--refresh` to replay the saved scratch snapshot. SHA-256 seeded sampling uses bill numbers; reviewer packets were read without scores/ranks. Verdicts reflect policy purposes, supplemented where needed by bill passages and official summaries. One reviewer; unclear cases and near-copies are not counted as distinct-policy matches. For future scoring, retrieve confirmed relationships directly and compare individual provisions; a threshold can only filter pairs the ranker found.
