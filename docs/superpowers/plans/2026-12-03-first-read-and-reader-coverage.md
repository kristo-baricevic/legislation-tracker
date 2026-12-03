# Read every bill before repairing it — implementation plan

> **For agentic workers:** Use `superpowers:executing-plans` in the current session, without subagents. Steps use checkboxes for tracking.

**Goal:** Give every passage a first read and review before optional repairs can spend its budget. Publish verified, plain-language explanations and retry only work the reader still needs.

**Architecture:** Keep one Enhance pipeline. A scheduler decides what runs next; a separate coverage ledger records what the reader actually has. The existing call journal remains the source for provider responses, errors, usage and safe replay. Do not build another provider harness, semantic regex validator, or user-facing dashboard.

**Tech stack:** Django, PostgreSQL, Celery, existing provider adapters and Next.js. Use the existing offline model, worker and client test harnesses.

**Spec:** This plan refines [claim-level bill verification](2026-12-02-claim-level-bill-verification.md). The product is a short whole-bill summary plus explanations of substantive rules for a nonexpert reader. Headings are not missing rules. Citations support individual explanations; they are not workflow status messages.

## Why this change is necessary

Bill 8's saved run is the regression, not a special case. It planned 70 batches. Of 306 allowed calls, 24 were protected for later work. Earlier batches consumed the other 282 before Section 204's four batches (41 passages) received a first review. The later rewrite refusal did not cause that omission.

The published result has 144 passage gaps. For 103 there was a review; 49 had a last verdict of complete or no material change. In **27 of those 49**, the very same review also listed the passage as omitted. In another example, the reviewer approved four grant-related claims and contradicted a fifth. These are not all missing pointers, and neither a “complete” verdict nor a citation proves every rule is explained. Do not set a target of reducing the count to zero.

## Global constraints

- Respect the confirmed call, input, output and spending limits; never raise a limit or change the selected model mid-run. Do not make paid calls during implementation or offline acceptance.
- Keep the existing verified publication visible during recovery. Preserve the original text for anything not safely enhanced. One refusal must not abort the bill or trigger an identical paid request.
- Keep **Retry unfinished parts** distinct from **Re-run enhancement**. Both require confirmation. Changing a prompt contract must not silently invalidate a user's publication or authorize a new full run.
- The guarantee is **no starvation by other work**, not guaranteed provider success. Distinguish never attempted, attempted without a usable response, and verified. Do not imply that a summary based on incomplete evidence covers a known missing rule.

## Review focus

1. A costly first batch or oversized audit must not take the final batch's first-read budget.
2. A passage with four supported rules and one unsupported rule must retain the four and keep the fifth open.
3. A heading, a cited neighboring passage, and a genuinely missing qualification must not be treated as interchangeable.
4. Redelivery, an ambiguous provider timeout, or a refusal must not double-charge or erase prior work.
5. A changed bill version must not inherit coverage from the old text; an unchanged bill must not lose its published reader during upgrade.

## Implementation sequence

Backend paths below are relative to `legislation-tracker-backend/apps/legislation/`. For each task, run the named regression red first, implement, run it green, then commit that independently reviewable change.

### 1. Freeze the evidence before changing the contract

- [ ] Add a sanitized, offline fixture under `tests/fixtures/claim_reader/` and `tests/test_reader_coverage_replay.py`. Keep passage IDs, relevant bill text, draft/verdict relationships, and dispatch order; exclude credentials, user data and operator payloads. Preserve examples from the traced sample: antitrust definition, grant reduction, recruiting direction, and Section 204. Also use a small unrelated synthetic bill so behavior cannot be keyed to bill 8.
- [ ] Record the historical baseline separately from expected new behavior: 718 passages, 41 unread, 103 reviewed but flagged, 27 contradictory receipts, 369 accepted claims, two summary sentences and 14 financial explanations. Test the historical reader without modifying a production row. Smaller fixtures must identify which subset of these totals they represent.

### 2. Ring-fence and execute the first pass

**Change:** `enhancements/reader_batches.py` (plan and estimate), `claim_reader.py` (split initial assessment from optional correction), `claim_execution.py` (orchestration), `reader_steps.py` (fenced reservations). Add `enhancements/claim_schedule.py` for ordering and budget math; test in `tests/test_claim_schedule.py`.

- [ ] Define `plan_first_pass(batches, capabilities, limits) -> FirstPassPlan`. Plan **bounded request batches**, not two calls per legal section: a section can need several requests. Reserve extract and initial audit capacity for every batch, including input and output bounds. Prepartition oversized evidence; budget audit partitions from bounded candidate output. Include required summary generation/verification separately from optional polishing. If the minimum cannot fit the confirmed limits, return an actionable estimate **before the first paid dispatch**.
- [ ] Run only extraction and first audit during pass one. No repair, semantic recheck, merging, reference polishing or optional wording calls until every planned batch has a recorded first-pass outcome. If an actual response cannot fit its planned audit, record the precise remainder for later; never borrow another batch's reservation or mark unreviewed text reviewed.
- [ ] Checkpoint pass, batch, disposition, actual usage and remaining reservations using the existing worker lease and call identities. On restart, advance from durable state and reuse exact validated responses. A cache hit is not a second paid call. A provider refusal is an explicit outcome; a timeout of unknown outcome retains the existing reconciliation guard.
- [ ] Regression: simulate bill 8's 70 batches with early disagreements. Assert that the final four receive their initial extract/audit before **any** repair; no confirmed ceiling is exceeded. Test insufficient budget makes zero dispatches, an oversized parent cannot consume a sibling's reserve, and redelivery halfway through does not repeat completed calls.

### 3. Track reader coverage separately from draft history

**Change:** `enhancements/claim_reader.py`, `claim_execution.py`, and the audit schema/prompt builder in `enhancements/financial_claims.py`. Add pure projection in `enhancements/claim_coverage.py`; test in `tests/test_claim_coverage.py`.

- [ ] Introduce a versioned coverage object in the saved claim inventory, keyed by pinned source version and passage ID. Store first-pass outcome, active verified claim IDs, specific outstanding rule IDs with evidence, and a coverage decision. Record dispute/replacement links separately, with stable IDs across requests; local IDs such as `c1` are not durable. Store per-rule retry count across worker deliveries.
- [ ] Use **one coverage decision per passage** in initial and repair reviews; remove the redundant omissions list from the new contract. Give the reviewer the actual active explanations, the source, and any outstanding rule questions. A replacement may address more than one dispute or be published from an adjacent passage; require explicit evidence-backed resolution, not a matching sentence or a mandatory one-to-one parent pointer.
- [ ] Implement `derive_reader_coverage(passage, review, active_claims, disputes) -> CoverageDecision`. Complete means the active verified text covers the material rules; no material change means the reviewed passage needs no independent explanation. A rejected alternative does not reopen a rule already covered. A specific uncovered condition remains open even when other rules passed. Conflicting or inconclusive evidence goes to targeted verification, **not** automatic completion. Missing draft ancestry alone is an operator issue, not a reader gap.
- [ ] Test the 27-style contradictory legacy receipt, four-of-five grant rules, heading with no operative effect, one explanation covering related passages, two rules sharing one passage, and a replacement lacking an obsolete draft link. Assert the displayed claims and the exact remaining rule, not just counts.

### 4. Repair by rule, publish what is ready, and resume cheaply

**Change:** `claim_schedule.py`, `claim_execution.py`, `reader_steps.py`, `enhancements/service.py`, `tasks.py`; extend `test_product_claim_reader.py` and `test_reader_enhancement_pipeline.py`.

- [ ] For an explicit scoped retry, first handle unread or unreviewed batches, then adjudicate contradictory reviews against saved text, then repair confirmed missing or uncertain rules. Use remaining budget for optional wording last. Rotate across passages within each priority; do not let one rule monopolize recovery. Cap automatic repair at **two attempts per rule per confirmed run**, counting across redeliveries. No identical refused prompt; explicit confirmation is not an instruction to bypass a refusal.
- [ ] Publish a verified partial at the end of the first pass once a reader is available, and promote improvements at durable repair checkpoints. Keep the last valid reader visible during further work. Never downgrade approved text or publish an unverified draft. Generate the whole-bill summary from supported material even when some clauses remain unresolved; recheck it only if newly verified facts change its basis.
- [ ] Derive the scoped retry estimate from the unfinished work, not the original whole-bill ceiling. Report unread work, specific content gaps and optional wording separately internally. Keep the reader UI concise: existing partial status, scoped retry and full rerun; no diagnostic footnotes. Keep historical private errors available to operators.
- [ ] Worker/API/UI regressions: confirm retries only after the estimate, verify the known-good reader remains visible while queued and after a refusal, and assert zero model dispatches for already verified siblings. Cover a no-improvement retry and worker death between verification and publication.

### 5. Reconcile existing bills and verify on the actual page

**Change:** add a dry-run management command beside `management/commands/recover_claim_publication.py`; add acceptance coverage to `legislation-tracker-client/e2e/reader-offline.spec.ts`.

- [ ] Make reconciliation **offline and dry-run by default**. Read existing steps and the published source fingerprint, derive new states without rewriting prose, and report before/after plus the reason for every transition. Do not invent a missing resolution. Preserve legacy rendering, historical responses and prior publications. Pin running attempts to their original contract; use the new contract for new work. Reapply only on the same source/publication revision, transactionally and idempotently.
- [ ] Run the dry run on bill 8 and an unrelated small bill. Verify Section 204 is classified **unread**, not rejected; contradictory historical receipts are not blindly cleared; saved summary and money rows survive. Exercise the complete new schedule with an offline provider and injected failures. Offline replay alone cannot produce verified new explanations for the 41 never-read passages.
- [ ] Verify the real bill page and both confirmation dialogs. Record first-pass coverage, time to first publication, provider calls by phase, cache hits, projected versus actual usage, remaining rules with reasons, and whether existing reader text changed. No release claim based solely on unit tests.
- [ ] **Live gate:** only with explicit spending approval, run the scoped retry for bill 8. Verify the actual Section 204 text was read and reviewed, inspect its reader-facing explanations against the source, and confirm already-approved sections were not rebilled. Stop at the approved cap and report precisely what remains.

## Verification and release gate

Run from the backend directory with `rtk proxy .venv/bin/python -m pytest -q` followed by the task's test file(s) under `apps/legislation/tests/`. Run the existing client component tests and the offline reader end-to-end spec from the client directory. Compare the saved before/after reader on desktop and mobile. Do not bulk-update saved analyses until the bill 8 dry run and unrelated-bill regression pass and the source/version and no-double-charge guards have been exercised.

**Done means:** every planned passage has a truthful first-pass outcome; no optional work starves unread text; approved explanations remain visible; and each item on a content retry identifies an actual missing or uncertain rule, not a bookkeeping defect. A provider outage, refusal or insufficient approved budget is reported distinctly, never disguised as complete coverage.
