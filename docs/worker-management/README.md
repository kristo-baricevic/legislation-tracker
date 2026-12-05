# Queues and workers

PostgreSQL records what work is owed. Redis carries Celery messages to worker processes. Beat schedules discovery, dispatch and recovery. A broker queue can be empty while pending database rows are waiting for capacity or a retry time.

| Lane | Durable record | Execution |
| --- | --- | --- |
| Ingestion | `IngestionWorkItem` | The dispatcher routes bill metadata, versions, downloads, contracts, votes and other stages by work kind. Discovery and vote discovery have their own queues. |
| Similarity and research | `IngestionWorkItem` | Each has its own capacity limit and worker. Similarity checkpoints a chunk of candidates. Research can checkpoint a page and continue in a new delivery. |
| Bill enhancement | `BillEnhancementAttempt` | Beat schedules the enhancement dispatcher every 15 seconds. Execution runs on the dedicated `enhancements` queue. Provider dispatch records govern whether a billed operation can be replayed. |

### Lifecycle of a durable ingestion job

1. Enqueue with a kind, logical key and source revision. The database enforces uniqueness on those three fields. For the same logical key, a newer revision can supersede unattempted pending work. The dispatch notification runs after commit.
2. The dispatcher claims eligible `pending` rows within stage capacity and marks them `dispatched`. The worker checks the dispatch token before entering `processing`. A lease is the time window during which that delivery owns the row.
3. Success marks the row `succeeded`. A retryable failure can return it to `pending` with a future `available_at`. Missing dependencies can put it in `blocked` until the required identities arrive. Exhausted jobs become `dead`.
4. Recovery checks expired claims. Handlers that write checkpoints verify ownership before committing. This matters when a worker resumes after another worker has already taken over.

### Inspecting a backlog

From a backend Django shell, get counts by lane and state, then inspect the affected rows:

```python
from django.db.models import Count
from apps.ingestion.models import IngestionWorkItem

jobs = IngestionWorkItem.objects
counts = jobs.values("kind", "status").annotate(n=Count("pk")).order_by("kind", "status")
print(list(counts))
print(list(jobs.filter(status="dead").order_by("-updated_at")
           .values("kind", "dedupe_key", "attempt_count", "last_error")[:10]))
```

For pending jobs check `available_at` and stage capacity. For blocked jobs inspect `dependency_keys`; for processing jobs compare `lease_expires_at` with the current time and inspect that worker’s logs. Check the API and worker image versions together when one service accepts an operation and another rejects it.

In the local Compose stack, `INGESTION_STAGE_IN_FLIGHT` limits outstanding stage work. `SIMILARITY_WORK_CONCURRENCY`, `RESEARCH_WORK_CONCURRENCY` and `ENHANCEMENT_WORK_CONCURRENCY` control the dedicated pools. Increasing workers alone cannot clear an upstream rate limit.

From the repository root, inspect the local Compose stack and the queues that running Celery workers actually consume:

```sh
rtk docker compose --project-name legislation-local --env-file .env.docker ps
rtk docker compose --project-name legislation-local --env-file .env.docker exec -T worker celery -A config inspect active_queues
```

[Routing](../../legislation-tracker-backend/apps/ingestion/queues.py) · [Enqueue and deduplication](../../legislation-tracker-backend/apps/ingestion/work_queue.py) · [Dispatch and recovery](../../legislation-tracker-backend/apps/ingestion/tasks.py) · [Local services](../../compose.yaml) · [Enhancement recovery](../bill-enhancement/README.md)
