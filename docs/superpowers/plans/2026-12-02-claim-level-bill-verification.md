# Claim-level verification for bill enhancements — implementation plan

> **For the implementer:** Use `superpowers:executing-plans` task by task. Work in the main agent unless the user explicitly requests delegation. This is a plan, not an implemented change.

**Goal:** A reader can see what a bill does, who it affects, and what money is involved in about 30 seconds. One disputed financial explanation must neither poison the summary nor discard the rest of a useful analysis.

**Architecture:** Extract independently verifiable claims from pinned bill passages. Check structure and evidence mechanically; check meaning against the source. Publish accepted claims, retain unresolved passages, and retry only what needs work.

**Stack:** Django, Celery, the existing provider harness, Next.js, pytest, the existing reader-quality harness and frontend tests. No new orchestration framework or evaluation platform.

**Spec:** The product contract and worked example below are the spec for this change. Related designs: [reader batching](2026-11-22-durable-reader-batching.md), [provider harness](2026-11-23-bill-enhancement-harness.md), [source-first analysis](../../../legislation-tracker-backend/docs/SOURCE_FIRST_ANALYSIS.md), [reader-quality evals](../../../legislation-tracker-backend/docs/READER_QUALITY_EVALS.md).

## Context for someone new to the project

Original is the non-AI reader. Enhanced is a shared, source-version-specific analysis generated on confirmation using the initiating user's configured provider and model. The product is an explanation for an untrained reader, not a legal memo. Users need short prose and numbered source links; operators need detailed diagnostics. These are different audiences.

H.R. 10063 (app bill **732**) is the motivating incident. Its text requires community-space staff to earn the higher of the local prevailing wage or $17/hour. The model explained that correctly; our validator split the numbered alternatives at a semicolon, losing the governing verb. Later retries exposed a repair instruction that misclassified a **$25 million project-cost threshold**, and problems attaching annual timing to unspecified appropriations rather than to a separate **$1 billion** administration appropriation. The bill eventually published on attempt 147. The aim here is not to get 732 green again: it already is. It is to make the next unfamiliar phrasing safe and inexpensive.

Do not assume the code lacks structured extraction or caching. In backend `apps/legislation/enhancements/`, `reader_facts.py` already maps owned passages and context, `reader_partial.py` retains independently valid groups, and `reader_work.py` and `reader_steps.py` preserve work and fence paid dispatches. But those mechanisms do not by themselves guarantee that a terminal claim dispute yields a usable, honestly partial publication. Bill 732 ran **reader 1.4**, not **2.0-source-first**. In `apps/legislation/tasks.py` those versions even use different publication pointers. Do not fix only the alternate pipeline, enable it globally, or relabel old output as newly verified.

## Global constraints

- No bill IDs, lists of English synonyms, or bill-specific retry rules in production logic. IDs below are fixtures.
- A valid schema, matching number, exact quote, or second model's agreement is not by itself proof of meaning. Never publish known contradictions. Never claim all sections were checked if some were omitted.
- Analyze the **whole pinned text**, not just NLP discoveries. Keep the owned passage, governing introduction, conditions, exceptions, and necessary definitions together. Missing outside-law context is uncertainty, not permission to guess.
- Keep user-selected provider/model, per-run pin, estimate/confirm flow, privacy boundaries, and existing cost ceilings. No new model subscriptions, automatic paid backfills, or silent second-provider calls.
- No manual edits to saved Enhanced results. No change to the Original pipeline or card-summary fallback. Keep existing good publications available during retries and rollback.

## Review focus

| Failure that matters | Expected behavior | Task |
|---|---|---|
| One bad claim among good claims, including two in one passage | Preserve independent siblings; retain linked conditions with their claim | 1 |
| Correct number attached to the wrong actor, base, or time period | Reject the interpretation, not the whole bill | 2–3 |
| Fluent paragraph quietly drops an exception or cites a failed claim | Withhold or repair that sentence; it cannot enter a card or summary | 3–4 |
| Crash, duplicate delivery, exhausted budget, or unavailable verifier | No duplicate paid call or false “verified” status | 1, 3 |
| Partial retry would replace a better saved result or hide a missing section | Monotonic promotion and visible, source-linked coverage gaps | 4 |

## Delivery sequence

Paths prefixed **BE** are under `legislation-tracker-backend/`; **FE** under `legislation-tracker-client/`. Run backend commands from BE. Each task is a separately reviewable increment: write the named failing test, run it red, implement, run it green, then commit only its scoped files. Keep new behavior behind a default-off rollout flag until task 5.

### 1. Contain content failures before changing how facts are extracted

**Touch:** BE `apps/legislation/enhancements/{reader_batches,reader_partial,reader_work,reader_steps}.py`; test in `apps/legislation/tests/test_reader_enhancement_pipeline.py`.

- [ ] Add `test_claim_failure_preserves_verified_siblings`: one good wage claim, one bad appropriation, and an independent policy in the same batch. Assert a targeted repair sees only the disputed claim and its necessary evidence. After a second rejection, assert two accepted claims, one unresolved entry referencing the original source, and no rejected prose in the candidate publication. Repeat with two claims sharing a passage and with one claim relying on a condition in another passage.
- [ ] Introduce an internal outcome per claim: `verified | unresolved`, with stable source-version/owned-passage/claim-slot identity, immutable evidence IDs, reason code, and repair count. Plan slots from the source inventory, not regenerated array positions. When ownership cannot be safely separated, isolate the smallest linked group. An omitted passage must remain an explicit coverage obligation even if the model emits no claim.
- [ ] Route **local content** failures through at most one targeted correction per disputed claim/group within the approved budget. Persist terminal unresolved outcomes and resume at the next independent unit. Keep source mismatch, unauthorized credentials, lost lease, and ambiguous paid dispatch under their existing stop/fencing rules. Never turn those into successful content checks.
- [ ] Run `rtk proxy .venv/bin/pytest -q apps/legislation/tests/test_reader_enhancement_pipeline.py apps/legislation/tests/test_reader_work_plan.py`. Include crash/resume and zero remaining repair budget; accepted siblings must not be sent again. This task produces an internal partial result; public promotion comes in task 4.

### 2. Give money claims a typed, evidence-backed contract

**Touch:** BE `apps/legislation/enhancements/{reader_facts,reader_discovery,reader_sizing,source_first_schema}.py`; add `financial_claims.py` in that directory and `apps/legislation/tests/test_financial_claim_contract.py`.

- [ ] Write paired fixtures: higher versus lower; $17/hour versus $17/day; at least versus exactly $25M; 20% of remaining funds versus 20% of the original total; unspecified annual funding plus a separate one-time dollar amount. Assert distinct decisions for each pair, not just the presence of each number.
- [ ] Extend the existing factual records rather than introducing another full-bill extraction call. Define one versioned schema for initial extraction, repair, and local decoding. Give each claim its kind, actor/recipient, legal force, purpose, amount expression, unit/base, timing/recurrence, material conditions/exceptions, and owned/governing evidence references. Distinguish unknown, unspecified by the bill, and not applicable. Preserve decimal values exactly. Allow an unmodeled rule to be unresolved rather than forcing it into the nearest enum.
- [ ] Example contract for 732: a mandatory wage with expression `max(benchmark(local_prevailing_wage), USD(17)/hour)`. A large-project labor requirement is a **condition triggered by project cost**, not a $25M payment. An applicant-income cutoff belongs in eligibility unless the passage independently governs a payment. Put these distinctions in the shared contract, not separate prompts. Mechanical checks establish valid references, ownership, units and expression shape; they do **not** establish which party owes the wage.
- [ ] Run `rtk proxy .venv/bin/pytest -q apps/legislation/tests/test_financial_claim_contract.py apps/legislation/tests/test_financial_coverage_repair.py`. Assert initial and repair requests use the same contract, including on providers that strip unsupported wire-schema keywords. Include a bill with zero financial provisions.

### 3. Verify meaning selectively, without adding a new single point of failure

**Touch:** BE `apps/legislation/enhancements/{reader_integrity,reader_summary,reader_steps,reader_cache,token_budget}.py`; add `claim_verification.py` and `apps/legislation/tests/test_claim_verification.py`.

- [ ] Test `assess_claim(claim, evidence, displayed_text)`: equivalent wording is supported; changing the recipient or wage benchmark is contradicted; missing governing context is insufficient evidence. Include a case where the JSON is right but the displayed sentence is wrong, and a fluent summary that drops a material exception.
- [ ] For simple claims whose fields **and relationships** are established directly from bound source evidence, render a short deterministic explanation. Do not parse that sentence again. For ambiguous source-to-field mappings or novel prose, send a separate verification request containing only the claim, its original evidence and dependencies, and the exact proposed display text. Verify both the structured interpretation and the prose. Return per-claim `supported | contradicted | insufficient_evidence`, affected field, and evidence IDs. A verifier cannot override an invalid citation, an explicit numerical conflict, or missing evidence. No prose matching as a substitute for grounding.
- [ ] Use the existing harness and confirmed model; batch independent checks by size, reserve verifier and repair costs **in preflight**, include them in the estimate, and cache by source, claim, display-text hash, contract/verifier version, and provider/model identity. Changed prose invalidates its verdict. If the budget, response, or verifier is unavailable, use the source fallback—not automatic approval or unlimited retries.
- [ ] Run `rtk proxy .venv/bin/pytest -q apps/legislation/tests/test_claim_verification.py apps/legislation/tests/test_reader_work_plan.py`. Assert zero verification calls for safely rendered cases, cache hits on identical inputs, no charges for unchanged siblings, and withheld prose when the verifier abstains. Fake-provider tests prove orchestration only; task 5 measures verifier quality.

### 4. Publish usable partial results across the real reader surfaces

**Touch:** BE `apps/legislation/tasks.py`, `apps/legislation/enhancements/{schema,serializers,shared,reader_summary}.py`; FE `app/bills/[id]/{bill-brief,reviewed-money,bill-enhancement-panel}.tsx` and the dashboard's existing shared-reader projection. Test in BE `apps/legislation/tests/{test_shared_enhancements,test_reader_enhancement_pipeline}.py` and FE `tests/`.

- [ ] Add acceptance tests for mixed results, no verified claims, and a retry with fewer verified claims than the current publication. Exercise both the initiating account and a second reader. Test page **and dashboard**: neither may show a rejected claim or promote an unresolved amount to the headline.
- [ ] Introduce a new versioned reader contract rather than changing saved 1.4 semantics in place. Define coverage separately from job status: complete only if every required unit and material dependency is accounted for; partial if useful verified content and gaps coexist; no new publication if nothing useful is verified. Gate the final summary sentence by sentence against approved facts and their evidence; allow fresh phrasing. If a missing fact makes a summary misleading, omit that sentence or use the Original summary clearly labeled as Original.
- [ ] Use the same promotion and retrieval rules in job completion, public lookup, serialization, cards, and reader mode selection. Never replace a same-source verified claim with a gap. Keep prior complete results over partial candidates; compare partials by covered obligations, not raw count. Never merge across different source versions. Give the unresolved item a short label such as **“See bill text”** with its pinned passage; use one compact partial indicator, no error dump. Keep the full reasoning private.
- [ ] Run the two backend test modules above; add and run a focused frontend test in the existing runner. Verify in the browser with a mixed-result fixture: summary, Money, Original switch and shared dashboard card. A partial result must be visibly distinguishable from both failure and complete success.

### 5. Prove generalization and roll out without reprocessing the library

**Touch:** BE `apps/legislation/management/commands/evaluate_reader_quality.py`, `apps/legislation/tests/test_reader_quality.py`, `docs/READER_QUALITY_EVALS.md`, and the existing annotated corpus. Keep gold labels independent of generated output.

- [ ] Freeze exact source versions/hashes for development cases **732, 15621, 463**; include wage comparisons, income eligibility vs spending, project thresholds, annual unspecified sums, administrative funding, and percentage bases. Reserve at least three **different**, unseen bills covering tax changes, appropriations, and cross-referenced amendments. Hold out whole bills, not paraphrases of development passages.
- [ ] Compare old and proposed readers on identical evidence. Report numerators and denominators separately for critical wrong claims accepted, valid paraphrases rejected, material claims/conditions omitted, unresolved rate, whole-job failures caused by content, readable answers to the three reader questions, calls, tokens, estimated cost and cache hits. Separate source inventory coverage from claim accuracy. Report missing labels as unevaluated. A system that abstains on everything must fail.
- [ ] Release gate on the fixed corpus: **zero critical false acceptances, zero unlabeled material gaps, zero whole-job failures from a single local dispute, zero repeated paid generation of unchanged accepted siblings**. All annotated material financial obligations must be reachable as verified facts or explicit source fallbacks. Verified coverage must not regress against baseline; fewer valid paraphrases must be rejected. Have an independent human check semantics and readability on the held-out sample; do not use the same judge as its own answer key.
- [ ] Run `rtk proxy .venv/bin/python manage.py evaluate_reader_quality --suite correctness --output /tmp/reader-correctness.json` plus the new paired/holdout cases and the backend suite. Then, **with an approved spend cap**, canary through the real estimate → confirm → worker → shared publication → browser path on a known case and a held-out bill. Record resolved model, versions, actual tokens, elapsed time, repair counts and rendered examples. Offline success is not live acceptance.
- [ ] Roll out to new enhancements behind the flag only after gates pass. Keep cache namespaces versioned and old readers renderable. Roll back by disabling new generation, not deleting results. No mass regeneration; reassess costs before any optional backfill.

**First deliverable:** a reproducible end-to-end test where one wrong dollar claim survives neither in the Money tab nor in the summary, its source remains accessible, and the other verified claims still reach the reader. That is the behavior change the rest of the architecture must protect.
