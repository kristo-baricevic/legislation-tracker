# Queues and workers

PostgreSQL records what work is owed. Redis carries Celery messages to worker processes. Beat schedules discovery, dispatch and recovery. A broker queue can be empty while pending database rows are waiting for capacity or a retry time.

| Lane | Durable record | Execution |
| --- | --- | --- |
| Ingestion | `IngestionWorkItem` | The dispatcher routes bill metadata, versions, downloads, contracts, votes and other stages by work kind. Discovery and vote discovery have their own queues. |
| Similarity and research | `IngestionWorkItem` | Each has its own capacity limit and worker. Similarity checkpoints a chunk of candidates. Research can checkpoint a page and continue in a new delivery. |
| Bill enhancement | `BillEnhancementAttempt` | Beat schedules the enhancement dispatcher every 15 seconds. Execution runs on the dedicated `enhancements` queue. Provider dispatch records govern whether a billed operation can be replayed. |

### Lifecycle of a durable ingestion job

1. Enqueue with a kind, logical key and source revision. The database enforces uniqueness on those three fields. For the same logical key, a newer revision can supersede unattempted pending work. The dispatch notification runs after commit. [Persist then request dispatch](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/work_queue.py#L53-L66)
2. The dispatcher claims eligible `pending` rows within stage capacity and marks them `dispatched`. The worker checks the dispatch token before entering `processing`. A lease is the time window during which that delivery owns the row. [Check ownership and claim the row](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L1256-L1285)
3. Success marks the row `succeeded`. A retryable failure can return it to `pending` with a future `available_at`. Missing dependencies can put it in `blocked` until the required identities arrive. Exhausted jobs become `dead`. [Record blocked work](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L1297-L1315) · [Finish the owned job](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L1508-L1522)
4. Recovery checks expired claims. Handlers that write checkpoints verify ownership before committing. This matters when a worker resumes after another worker has already taken over. [Find expired leases](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/ingestion/tasks.py#L1639-L1661)

### Inspecting a backlog

From a backend Django shell, separate ready work, scheduled retries and expired leases for one stage:

```python
from django.utils import timezone
from apps.ingestion.models import IngestionWorkItem
from apps.ingestion.queues import STAGE_QUEUES

# Inspect document downloads when bill metadata has arrived but text is missing.
jobs = IngestionWorkItem.objects.filter(kind="document_download")
now = timezone.now()
ready = jobs.filter(status="pending", available_at__lte=now)
deferred = jobs.filter(status="pending", available_at__gt=now)
expired = jobs.filter(status="processing", lease_expires_at__lte=now)
print(STAGE_QUEUES["document_download"], ready.count(), deferred.count(), expired.count())

for job in jobs.filter(status="dead").order_by("-updated_at")[:10]:
    print(job.dedupe_key, job.attempt_count, job.last_error)
```

For example, `document_download 0 12 0` means twelve rows are waiting for their scheduled time. An expired processing lease instead points to worker recovery. The queries only read the backlog. [recover_stale_ingestion_work](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/tasks.py#L1639)

For pending jobs check `available_at` and stage capacity. For blocked jobs inspect `dependency_keys`; for processing jobs compare `lease_expires_at` with the current time and inspect that worker’s logs. Check the API and worker image versions together when one service accepts an operation and another rejects it.

In the local Compose stack, `INGESTION_STAGE_IN_FLIGHT` limits outstanding stage work. `LOCAL_WORK_CONCURRENCY`, `INGESTION_API_CONCURRENCY`, and `INGESTION_HEAVY_CONCURRENCY` control the three consolidated ingestion pools (`worker`, `ingestion-api-worker`, `ingestion-heavy-worker`), while `SIMILARITY_WORK_CONCURRENCY`, `RESEARCH_WORK_CONCURRENCY`, and `ENHANCEMENT_WORK_CONCURRENCY` control the dedicated user-facing pools. Increasing workers alone cannot clear an upstream rate limit.

From the repository root, inspect the local Compose stack and the queues that running Celery workers actually consume:

```sh
docker compose --project-name legislation-local --env-file .env.docker ps
docker compose --project-name legislation-local --env-file .env.docker exec -T worker celery -A config inspect active_queues
```

[Routing](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/queues.py#L3) · [Enqueue and deduplication](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/work_queue.py#L68) · [Dispatch and recovery](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/ingestion/tasks.py#L1639) · [Local services](../../compose.yaml) · [Enhancement recovery](../bill-enhancement/README.md)
