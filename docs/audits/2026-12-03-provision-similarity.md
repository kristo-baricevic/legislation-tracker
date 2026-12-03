# Shared provisions: Congress 119 local benchmark

The old and new methods used the same frozen ordinary candidates, CRS evidence, manual labels, and top-50 cap. A pair counts once if either bill lists the other. The new method uses local section text, not model calls. A score describes overlap in the **best matching passage**, not the percentage of the entire bill that matches.

| Pair set | Whole-bill scoring | With provision scoring |
|---|---:|---:|
| Manually reviewed useful pairs (random CRS sample) | 2/41 | 41/41 |
| Manually reviewed useful pairs (cutoff-band sample) | 10/10 | 10/10 |
| CRS-related pairs with distinct titles and purposes | 196/1,882 | 1,829/1,882 |
| CRS-identical pairs | 1,692/1,767 | 1,762/1,767 |
| Known different-policy pairs incorrectly returned (development) | 1/28 | 1/28 |
| Known different-policy pairs incorrectly returned (holdout) | 2/33 | 2/33 |

Scored the active texts of 16,943 bills. Checked all 17,010 benchmark result lists for duplicates and the cap. Verified all 41 manual pairs through 68 local API endpoints, not just by inspecting the index. These results measure recall on a CRS-linked sample, not precision across all suggested pairs. Provisions written in very different language can still be missed.

H.R. 7567 went from zero results to 50, all CRS-linked. H.R. 1952's first result is H.R. 7567 (0.865). The stored evidence points to H.R. 1952 §2 and H.R. 7567 §7105. Both amend the food and agricultural sciences grants and fellowships authorization in 7 U.S.C. 3152(m), with different proposed terms. H.R. 1952 is not in the omnibus's first 50. The automated regression also removes the CRS link and shared topics to check that the provisions themselves retrieve the pair.

The local PostgreSQL match index took 12 MB including its indexes. The hourly similarity job checks the active-text and relationship revision before rebuilding; an unchanged second run skipped scoring.

## Reproduce

Use the same archives and frozen ranks described in [the direct-candidate benchmark](2026-12-03-direct-crs-candidates.md). In the scratch directory, create a gzip file named `provision-text.jsonl.gz` from the unaligned, tuples-only PostgreSQL output below (one JSON array per line):

```sql
SELECT json_build_array(b.id, d.id, d.reader_text_hash, coalesce(nullif(d.extracted_text,''), d.raw_text,''))
FROM legislation_billdocument d JOIN legislation_bill b ON b.id=d.bill_id
WHERE d.is_active_version AND b.session=119 AND b.jurisdiction='federal'
ORDER BY b.id, d.id;
```

```sh
rtk proxy python3 scripts/verification/bill-match-provisions.py ARCHIVE_DIR SCRATCH_DIR
rtk proxy python3 scripts/verification/check-provision-api.py SCRATCH_DIR/provision-http.json http://localhost:18001
```
