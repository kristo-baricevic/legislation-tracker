# Federal bill ingestion

Beat schedules Congress discovery every ten minutes and a separate tracked-bill poll every five minutes. Separate jobs fetch their metadata, text, relationships and votes. A completed discovery poll means the changes are durably queued; a document or reader contract may still be processing.

| Stage | Input and output |
| --- | --- |
| Discover | `poll_congress` pages through House bills (`hr`) and Senate bills (`s`) in the selected Congress, 250 per page. It deduplicates bill keys and keeps the newest observed upstream timestamp. |
| Commit | The poller locks the jurisdiction/Congress cursor, persists the discovered work and advances the cursor in one transaction. A repeated page raises an error before the cursor advances. Dispatch happens after persistence. |
| Hydrate | The bill worker fetches detail, resolves the sponsor and compares metadata hashes. It records material changes, updates topics and schedules versions, votes, relationships and search-index work. |
| Store text | Version processing creates document records. Download processing stores the original file, hashes it and extracts text. The document contract worker can then build a source-backed reader. Metadata-only contracts support bills without usable document text. |
| Project | Downstream jobs maintain roll calls and member positions, committee relationships, topics, search and bill matches. Independent vote discovery can discover roll calls apart from bill updates. |

### Why the cursor overlaps

Incremental discovery starts five minutes before the last observed update. Re-reading an upstream revision is safe because durable work is keyed by kind, bill key and source revision. This example uses the same helper as the poller:

```python
from datetime import datetime, timezone
from apps.ingestion.discovery_semantics import discovery_from_date_time

cursor = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
assert discovery_from_date_time(cursor) == "2026-01-01T11:55:00Z"
```

To investigate missing bills, distinguish absence from the upstream inventory, absence from the local catalog, and incomplete downstream processing. From the backend, `python manage.py check_ingestion_readiness --congress 119 --json` observes Congress.gov inventory and local coverage without enqueuing bill work. Congress requests share a credential-scoped cooldown so independently running workers respect provider throttling.

[Beat schedule](../../config/celery.py) · [Discovery and job handlers](tasks.py) · [Cursor semantics](discovery_semantics.py) · [Congress client](congress_client.py) · [Document download](document_download.py) · [Storage](../../docs/FILE_STORAGE.md) · [Worker management](../../../docs/worker-management/README.md) · [Deterministic extraction](../legislation/extraction/README.md)
