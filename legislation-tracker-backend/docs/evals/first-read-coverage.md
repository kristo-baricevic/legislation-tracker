# First-read coverage — local acceptance, December 3, 2026

The reader now gives the whole bill a first pass before repairing individual passages.
This is an ordering guarantee, not a prediction that a model will explain everything correctly.

| Read-only reconciliation | Bill 8 | Bill 1474 |
|---|---:|---:|
| Previously accepted claims | 369 | 34 |
| Historically checked passages with no open gap | 574 | 66 |
| Reviewed but marked missing | 41 | 0 |
| Review inconclusive or contradictory | 62 | 0 |
| No recorded first read | 41 | 0 |
| Existing summary sentences / Money rows | 2 / 14 | 2 / 1 |

No publication was modified. The 41 missing and 41 unread are different sets.
The historical reader for bill 8 still contains repetitive wording, including two similar NIL disclosure rows. This test does not revise or independently certify that wording.

**Scheduling regression.** Ran the production reader with bill 8's source fingerprint, a local provider that always reports a missing rule, and no key. All 718 passages received an initial review before the first repair, in 70 simulated extraction calls and 70 simulated audits. This includes all 41 previously unread passages. In this intentionally hostile fixture there is nothing to publish; the separate worker tests exercise publication of mixed successes, refusals, and restart from checkpoints. Simulation duration is not a live latency or cost estimate.

**Reader UI.** Checked the published summary and Money tab on localhost and the Money layout at mobile width. Opened and canceled both dialogs in the signed-in browser: **Retry unfinished parts** showed up to 164 calls; **Re-run enhancement** showed up to 306. These are confirmation ceilings, not predictions. No live calls were made.

**Repeat without model access.** From the repository root:

```sh
rtk docker compose --env-file .env.docker exec -T api python manage.py reconcile_reader_coverage 8
rtk docker compose --env-file .env.docker exec -T api python manage.py reconcile_reader_coverage 1474
rtk run "docker compose --env-file .env.docker exec -T -e BILL_ID=8 api python manage.py shell < legislation-tracker-backend/scripts/check_published_first_pass.py"
```

The next live check is a separately authorized **scoped retry**, not a full rerun. Compare its Section 204 explanations to the official text and check actual charged calls against the saved journal; do not count the simulated review as enhanced content.
