# Representative research pipeline

Research collects a representative’s biography, portrait and campaign finance records. A Bioguide ID identifies the member in congressional sources. A separate, verified FEC candidate ID identifies whose campaign records may be collected. The research run coordinates both identities for a selected two-year election cycle.

| Stage | Work and observable result |
| --- | --- |
| Request | An authenticated POST to `/api/representatives/{id}/research/` accepts an even `period` and optional `refresh`. The service locks the representative, reuses eligible work or creates a `ResearchRun` and durable work item. GET on the same route reads saved progress. |
| Profile | When a non-refresh run finds a saved biography and portrait and finance collection is configured, it reuses both and advances to finance. Otherwise the worker consults approved biography sources, congressional member data and, when enabled, identity-checked Wikimedia data. It records provenance or a reason for missing data separately for biography and photo. |
| Identify | Resolve the candidate for this cycle. A verified match permits collection. A suggested match pauses for confirmation. The confirmation endpoint rechecks the saved choice, current run and exclusions under lock, then queues finance. |
| Collect | Discover authorized campaign committees. Store official committee totals separately from processed contributions and refunds. Capture independent expenditures, communication costs and electioneering communications against the candidate. Each bounded page advances its checkpoint alongside its writes. |
| Publish and read | A valid draft can provide an initial preview. An existing published snapshot remains readable during refresh. The API exposes snapshot identity, progress and coverage so a reader can distinguish partial observations from official totals. |

### Why one confirmation can start several jobs

Confirming the **current cycle** resumes that cycle’s finance stage and explicitly schedules history discovery. History reads the verified candidate’s available cycles, queues donation research for cycles overlapping the last ten calendar years and requests outside-spending scans across available cycles. Each child rechecks identity for its period. A historical confirmation resumes its own period. Completed scans can be reused. Inspect `failed_periods` and `history_failed` before interpreting an empty all-years view.

Example read-only requests against the local Compose API:

```sh
rtk proxy curl -fsS 'http://localhost:18001/api/representatives/19/research/?period=2026'
rtk proxy curl -fsS 'http://localhost:18001/api/representatives/19/outside-spending/?all_periods=true&scope=all_years'
```

For a missing record, inspect `run.sections.finance` first. `needs_review` can expose candidate choices; `candidate_not_found` means discovery produced no usable choice on that path. For a verified candidate, inspect the snapshot, completed streams and covered periods. A terminal `partial` result can contain useful records.

[Request service](services.py) · [Worker stages](tasks.py) · [Confirmation and public reads](views.py) · [Finance checkpoints](../campaign_finance/research.py) · [History fan-out](../campaign_finance/history.py) · [Normalization rules](../campaign_finance/README.md) · [Deployment and source policy](../../docs/REPRESENTATIVE_RESEARCH.md)
