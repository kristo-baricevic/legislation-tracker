# Representative research pipeline

Research collects a representative’s biography, portrait and campaign finance records. A Bioguide ID identifies the member in congressional sources. A separate, verified FEC candidate ID identifies whose campaign records may be collected. The research run coordinates both identities for a selected two-year election cycle.

| Stage | Work and observable result |
| --- | --- |
| Request | An authenticated POST to `/api/representatives/{id}/research/` accepts an even `period` and optional `refresh`. The service locks the representative, reuses eligible work or creates a `ResearchRun` and durable work item. GET on the same route reads saved progress. [Read and request research](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/research/views.py#L210-L233) |
| Profile | When a non-refresh run finds a saved biography and portrait and finance collection is configured, it reuses both and advances to finance. Otherwise the worker consults approved biography sources, congressional member data and, when enabled, identity-checked Wikimedia data. It records provenance or a reason for missing data separately for biography and photo. [Reuse biography and portrait](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/research/tasks.py#L94-L125) |
| Identify | Resolve the candidate for this cycle. A verified match permits collection. A suggested match pauses for confirmation. The confirmation endpoint rechecks the saved choice, current run and exclusions under lock, then queues finance. [Recheck the candidate and run](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/research/views.py#L274-L304) |
| Collect | Discover authorized campaign committees. Store official committee totals separately from processed contributions and refunds. Capture independent expenditures, communication costs and electioneering communications against the candidate. Each bounded page advances its checkpoint alongside its writes. [Persist a finance page](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/campaign_finance/research.py#L47-L78) |
| Publish and read | A valid draft can provide an initial preview. An existing published snapshot remains readable during refresh. The API exposes snapshot identity, progress and coverage so a reader can distinguish partial observations from official totals. [Select snapshot and progress](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/research/views.py#L173-L190) |

### Why one confirmation can start several jobs

Confirming the **current cycle** resumes that cycle’s finance stage and explicitly schedules history discovery. History reads the verified candidate’s available cycles, queues donation research for cycles overlapping the last ten calendar years and requests outside-spending scans across available cycles. Each child rechecks identity for its period. A historical confirmation resumes its own period. Completed scans can be reused. Inspect `failed_periods` and `history_failed` before interpreting an empty all-years view.

### Why a successful delivery can still show a failed research run

This backend Django shell example exercises the serializer used by the research endpoint.

```python
from apps.ingestion.models import IngestionWorkItem
from apps.research.models import ResearchRun
from apps.research.views import run_data

# Unsaved models reproduce the state the research GET endpoint serializes.
work = IngestionWorkItem(pk=1, status="pending")
run = ResearchRun(period=2026, status="running", work_item=work,
                  sections={"biography": {"status": "succeeded"},
                            "finance": {"status": "running"}})
progress = run_data(run)
assert progress["status"] == "running"
assert progress["retry_at"] == work.available_at

# The queue delivery ended without finishing the finance stage.
work.status = "succeeded"
progress = run_data(run)
assert progress["status"] == "failed"
assert progress["sections"]["biography"]["status"] == "succeeded"
assert progress["error"] == "Research failed. You can retry."
```

A completed delivery and a completed research run are separate facts. The reader can retain the biography while reporting that finance needs another attempt. [ResearchRun.display_status](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/research/models.py#L22)

For a missing record, inspect `run.sections.finance` first. `needs_review` can expose candidate choices; `candidate_not_found` means discovery produced no usable choice on that path. For a verified candidate, inspect the snapshot, completed streams and covered periods. A terminal `partial` result can contain useful records.

[Request service](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/research/services.py#L23) · [Worker stages](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/research/tasks.py#L76) · [Confirmation and public reads](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/research/views.py#L251) · [Finance checkpoints](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/campaign_finance/research.py#L47) · [History fan-out](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/campaign_finance/history.py#L42) · [Normalization rules](../campaign_finance/README.md) · [Deployment and source policy](../../docs/REPRESENTATIVE_RESEARCH.md)
