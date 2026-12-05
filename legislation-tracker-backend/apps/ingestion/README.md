# Federal bill ingestion

Beat schedules Congress discovery every ten minutes and a separate tracked-bill poll every five minutes. Separate jobs fetch their metadata, text, relationships and votes. A completed discovery poll means the changes are durably queued; a document or reader contract may still be processing.

| Stage | Input and output |
| --- | --- |
| Discover | `poll_congress` pages through House bills (`hr`) and Senate bills (`s`) in the selected Congress, 250 per page. It deduplicates bill keys and keeps the newest observed upstream timestamp. [Page through each bill type](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L808-L833) · [Keep the newest revision](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L852-L860) |
| Commit | The poller locks the jurisdiction/Congress cursor, persists the discovered work and advances the cursor in one transaction. A repeated page raises an error before the cursor advances. Dispatch happens after persistence. [Lock the cursor and persist discoveries](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L865-L896) |
| Hydrate | The bill worker fetches detail, resolves the sponsor and compares metadata hashes. It records material changes, updates topics and schedules versions, votes, relationships and search-index work. [Fetch bill details](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L1817-L1855) |
| Store text | Version processing creates document records. Download processing stores the original file, hashes it and extracts text. The document contract worker can then build a source-backed reader. Metadata-only contracts support bills without usable document text. [Download the version](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L2618-L2644) · [Extract document text](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/document_download.py#L537-L560) |
| Project | Downstream jobs maintain roll calls and member positions, committee relationships, topics, search and bill matches. Independent vote discovery can discover roll calls apart from bill updates. [Discover roll calls](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L919-L944) · [Schedule similarity updates](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/tasks.py#L1115-L1134) |

### Replaying a discovery page

In a fresh test database, follow the same bill across two overlapping polls and a later revision.

```python
from datetime import datetime, timedelta, timezone
from apps.ingestion.discovery_semantics import discovery_from_date_time
from apps.ingestion.tasks import bill_key
from apps.ingestion.work_queue import persist_ingestion_work

cursor = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
assert discovery_from_date_time(cursor) == "2026-01-01T11:55:00Z"

key = bill_key(119, "hr", 123)
job = dict(kind="bill", congress=119, dedupe_key=key, payload_json={"bill_key": key})
first, created = persist_ingestion_work(**job, source_updated_at=cursor)
assert created
replay, created = persist_ingestion_work(**job, source_updated_at=cursor)
assert not created and replay.pk == first.pk

later, created = persist_ingestion_work(**job, source_updated_at=cursor + timedelta(minutes=1))
assert created and later.pk != first.pk
assert not type(first).objects.filter(pk=first.pk).exists()
```

Replaying the overlap returns the same durable row. A newer revision replaces the pending row because the worker has never attempted it. The example calls the persistence step directly and sends no Celery message. [persist_ingestion_work](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/work_queue.py#L68)

To investigate missing bills, distinguish absence from the upstream inventory, absence from the local catalog, and incomplete downstream processing. From the backend, `python manage.py check_ingestion_readiness --congress 119 --json` observes Congress.gov inventory and local coverage without enqueuing bill work. Congress requests share a credential-scoped cooldown so independently running workers respect provider throttling.

[Beat schedule](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/config/celery.py#L39) · [Discovery and job handlers](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/tasks.py#L782) · [Cursor semantics](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/discovery_semantics.py#L41) · [Congress client](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/congress_client.py#L292) · [Document download](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/document_download.py#L537) · [Storage](../../docs/FILE_STORAGE.md) · [Worker management](../../../docs/worker-management/README.md) · [Deterministic extraction](../legislation/extraction/README.md)
