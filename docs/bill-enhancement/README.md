# Bill enhancement pipeline

A signed-in reader can request a cited explanation of a federal bill using a provider key saved in Settings. Opening the bill first looks for an existing reader. Generating a new one requires an estimate and explicit confirmation. The original bill text and deterministic analysis remain available throughout.

## How the claim reader works

The enhancement worker uses **reader schema `1.4` with claim contract `claims-1`**. The schema identifies the output format. The worker selects the claim executor from `source_manifest_json["execution_settings"]["claim_contract"]`. The claim reader is enabled by `LLM_CLAIM_READER_ENABLED`. [Settings](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/config/settings/base.py#L185) · [Executor selection](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/enhancements/reader_batches.py#L894)

1. **Plan source batches.** Pin the bill version and divide the source into passages. Each batch owns the passages it must explain and may include governing text as context. The estimate accounts for both extraction and review. [Pin document version and hash](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/reader_batches.py#L709-L719) · [Assign owned passages and context](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/reader_batches.py#L579-L600) · [Count extraction and audit calls](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/reader_batches.py#L799-L806)
2. **Extract and audit claims.** Generate proposed rules with evidence IDs. Audit them against the supplied text and account for the owned passages. The executor tracks accepted claims and outstanding coverage so a compatible retry can target unfinished work. [Audit each candidate against its evidence](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/claim_reader.py#L202-L228) · [Record accepted claims and gaps](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/claim_execution.py#L1114-L1128)
3. **Write the reader.** Build and audit the summary from supported claims. Section explanations and cross-reference explanations have their own review steps. A citation points back to the stored bill text. [Review the summary](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/claim_execution.py#L1166-L1176) · [Review section copy](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/claim_execution.py#L1208-L1233) · [Select claims needing reference explanations](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/claim_execution.py#L1243-L1256)
4. **Publish checked progress.** The executor can save a validated milestone before the final result, including before a summary call. A successful provider response by itself is insufficient for publication. [Save before the summary call](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/claim_execution.py#L1034-L1041) · [Validate and persist the milestone](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/tasks.py#L1679-L1686)

### From one passage to an audited claim

Run this example in a backend Django shell. It exercises the batch decision used by the claim reader without calling a provider.

```python
from apps.legislation.enhancements.claim_reader import assess_batch

source = {"s2": "The Secretary shall publish a report."}
draft = dict(owner="s2", title="Report", text="The Secretary must publish a report.",
             evidence=["s2"], money=None, actor=None, recipient=None,
             modality="stated", conditions=[], exceptions=[])

def offline_provider(stage, packet):
    if stage == "extract":
        return {"claims": [draft]}
    assert stage == "audit"
    candidate_id, = packet["candidates"]
    return {"coverage": [{"owner": "s2", "status": "complete"}],
            "verdicts": [{"id": candidate_id, "status": "supported",
                          "evidence": ["s2"], "field": "relationship"}],
            "omitted": []}

accepted, gaps = assess_batch(source, ["s2"], offline_provider)
assert not gaps
assert [(c["text"], c["anchor"]) for c in accepted] == [(draft["text"], source["s2"])]
```

Here the provider is a local stub. Extraction proposes the sentence; audit returns its verdict against the candidate ID assigned by the executor. The accepted claim carries its source anchor into reader assembly. The [wage, funding and exception regression](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/tests/test_claim_verification.py#L48) also exercises a contradicted claim and targeted repair. [assess_batch](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/enhancements/claim_reader.py#L128)

## From bill page to worker

1. **Look up existing work.** The bill page loads the latest enhancement and any compatible published reader. Signed-in users can share completed results or follow work already in progress for the same source. Compatibility depends on the document and its text, plus the extraction contract where the reader uses contract items. Attempt history and credentials remain private to the payer. [Choose the latest compatible reader](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/views.py#L460-L478)
2. **Prepare an estimate.** When the user requests one, Django selects the stored bill document and plans work for the selected provider and model. It returns source and request fingerprints and the applicable limits. This step makes no generation call. For new free OpenRouter requests, the model must be a selectable concrete ID from the catalog. Operators can exclude incompatible IDs with `LLM_OPENROUTER_EXCLUDED_MODELS`. [Return the estimate and fingerprints](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/views.py#L341-L366)
3. **Confirm and queue.** The client submits the confirmation from that estimate. The API locks the bill and checks for reusable work again so concurrent confirmations can share one job. Before authorizing new work it validates the source, request, credential identity and revision, and execution configuration. A stale confirmation requires a refreshed estimate. The accepted attempt goes to the Celery enhancement worker. [Lock and check reuse](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/service.py#L375-L400) · [Validate confirmation](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/service.py#L415-L422) · [Dispatch after commit](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/service.py#L350-L367)
4. **Execute and publish.** The worker checks its authority to run and executes the confirmed plan through the selected adapter. The worker records each dispatch before contacting the provider, retains available usage, and checks the approved identity again before publication. The client polls the job and displays the saved result when available. [Run the confirmed batches](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/tasks.py#L1679-L1691) · [Expose the published reader](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/legislation/enhancements/views.py#L432-L443)

### Inspect the plan before generation

The estimate endpoint is an authenticated GET. In a Django API test with an authenticated DRF `client` and an eligible `bill`, inspect the response before submitting a confirmation:

```python
estimate = client.get(f"/api/bills/{bill.pk}/enhancements/estimate/").json()
if estimate["can_enhance"]:
    print(estimate["provider"], estimate["requested_model"])
    print(estimate["source_fingerprint"], estimate["aggregate_budget"])
else:
    print(estimate["unavailable_reason"])
```

A shared result can satisfy the request without a new estimate. For new work, the confirmation serializer checks the request body on POST to `/api/bills/{id}/enhancements/`. The endpoint returns 202 for a new attempt or 200 for reuse. The confirmation fields are `source_fingerprint`, `request_fingerprint`, `credential_revision` and, for a rerun when supplied, `rerun_after`. The public reader is served separately at `GET /api/bills/{id}/reader/`. [API views](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/enhancements/views.py#L388)

## When a provider may already have charged

If a reader call times out after dispatch and its outcome is unknown, the reservation stays in place. The bill page shows the possible-charge warning and offers **Check current model estimate**. The fence survives planner upgrades. For older reservations, the worker checks any surviving source snapshot and can reconstruct historical request keys from the verified original XML. Selecting the same pinned OpenRouter model directly also keeps an identical operation blocked. Rotating the credential alone leaves the same call blocked pending reconciliation. Selecting a different eligible provider or model can yield a distinct estimate. The user must confirm that estimate before a new request starts. A failed attempt leaves the previous published reader available.

For provider setup, diagnostic retention, and the bounded transport-comparison harness, see the [AI enhancement guide](../../legislation-tracker-backend/docs/LLM_ENHANCEMENTS.md).
