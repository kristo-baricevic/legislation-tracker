# Claim reader: frozen test cases

Compare exact text hashes, not bill IDs alone. No generated text was used to
write the following expectations. Do not grade a simulator as a semantic judge.

| Development bill | Document | SHA-256 of extracted text |
|---|---:|---|
| H.R. 10063 (732) | 892 | 8436a6755c6b39d78a15a58cea55c07012abe47c901ad9c4c560def7d581db68 |
| S. 5284 (15621) | 18407 | 8436a6755c6b39d78a15a58cea55c07012abe47c901ad9c4c560def7d581db68 |
| H.R. 9300 (463) | 511 | 3b85dc247ae09a49f809bafafd26dac07c13a31d8d62739ddb511f72f1e8577f |

The House and Senate housing bills have identical reader text and do not count
as independent generalization cases. For tax, appropriations and amendment
holdouts respectively use the existing **whole bills**, answer keys and pinned
manifest in docs/benchmarks/bill-understanding: BILLS-118hr7024eh,
BILLS-118hr4366enr and BILLS-117hr8404enr. Those historical versions are not
in the local app database. A replay without a candidate artifact is unevaluated.

**Independent short app canary:** S. 1177 (11996), document 13797, introduced,
17f7d2a875ab4ee833a4a8be55fa2e97a4fee8a7b079b1d92ff991de4c2b2118.
Section 2 keeps 14 cents per mile as the default. For transporting people
other than the taxpayer, or property, for an organization described in
subsection (c), the Secretary sets a rate no lower than the standard mileage
rate used under sections 162 and 212. Applies to tax years beginning after
December 31, 2024. This is a charitable mileage tax rule, not a cash payment.
The actual standard rate and complete outside-law definition of qualifying
organizations are not specified here. Reject a universal increase, a made-up
rate, omission of the taxpayer exception, or an assertion that the bill spends
a specified dollar amount.

## Running the release check without API calls

The ordinary Enhance flow has a separate, no-charge engineering check:
`rtk proxy .venv/bin/pytest -q apps/legislation/tests/test_product_claim_reader.py`.
It exercises estimation, confirmation, a partial publication, a confirmed
retry and the public reader payload. It also processes a synthetic long bill
with 2,250 distinct duties through the planner and worker. Only the model is
simulated; the inventory, budgets, citations and publication checks run in code.
An unavailable half of the synthesis must not become a whole-bill summary.

To check the actual omnibus inventory, set `LARGE_BILL_XML_PATH` to the
pinned S. 1071 XML and run the `product_claim_reader` case in
`test_large_bill_planning_regression.py`. This checks all 1,134 sections
and the request bounds, without generating any explanations. Neither test
substitutes for independent review of a model's published answers below.

From the backend run `rtk proxy .venv/bin/python manage.py evaluate_reader_quality --suite claim-verification --replay paired-review.json --output /tmp/claim-gate.json`.
Omit `--replay` to see exactly what's missing. A nonzero exit is intentional when
a case has no independent labels, an incomplete answer key, or a regression.
Do not use the authoring model or its verifier as the independent reviewer.

Key the JSON by the three holdout package IDs above. For each, supply
`answer_key_accepted` and two objects: `baseline` and `candidate`.
Each contains the actual `public_result`, the pinned `text_sha256` and
`answer_sha256`, measured `calls`, `cache_hits`, `usage` (input/output
tokens), and `cost_usd`. Include `repeated_paid_siblings` and
`content_caused_job_failures` for the candidate. The human review contains
`reviewer`, `result_sha256` (the canonical JSON fingerprint of the public
result), `reader_answers` (purpose, affected, money), `valid_paraphrases_rejected`,
and `obligations`: one {key, outcome} for each keyed answer, using
verified, source_fallback, missing, or critical_error. Mark a source fallback
only if the reader can actually reach the right original passage on screen.
Never substitute zero for an unmeasured field.

The four recorded provider responses in
`apps/legislation/tests/fixtures/claim_reader/volunteer_mileage_replay.json`
are public legislative text and model output, without provider credentials,
response IDs, or account data. Replay these without paying to generate them again.

## December 2 shadow results (not a release approval)

Used estimate → confirmation → worker → public serializer with the selected
gpt-6-luna model; rolled database changes back. No public enhancement was replaced.

| Check | Observed, not inferred from job status |
|---|---|
| Volunteer mileage, final whole-bill run | 13.8 s, 4 accepted claims, 3 unresolved introductory passages. The default, exception/benchmark and effective date were present. Original summary fallback, not a newly verified headline. |
| Housing, initial whole-bill run | 525.6 s, 41 paid calls, 212 accepted claims and 239 unresolved passage IDs. Correct project-cost threshold and separate administration appropriation; the wage and annual appropriation were missing from Money. |
| Housing, targeted wage/funding rerun | 60.0 s, 2 original batch extractions replayed, 6 live verifier/repair calls. The higher-of wage rule appeared, but in three overlapping entries. Not a whole-bill coverage figure. |
| Housing, final annual-funding check | Reused the preceding real extraction, first audit and actual repair. One fresh audit, 11.8 s including worker overhead. The annual appropriation and administration appropriation both appeared with their distinct timing and citations. |

The rejected funding draft initially used “section 6” without citing its
heading. After correction the old verifier acknowledged the sentence was
faithful but rejected it for not repeating a separate backlog appropriation.
The new repair audit sees verified siblings that share governing evidence and
assesses omissions separately from contradictions. It accepted the annual
rule without requiring English phrases to match. Another verdict still
called a reporting claim contradicted while its rationale said it was faithful;
do not assume the verifier is a gold standard or publish its disputed prose.

Across all exploratory runs, including unsuccessful attempts: 63 paid requests,
996,078 input tokens, 106,460 output tokens. The conservative spend ledger
settled at $1.209 against the $2 pre-dispatch cap. No account invoice was queried.
Desktop and mobile Chromium replayed both actual whole-bill outputs using
isolated supporting API fixtures. This is not a production screen or evidence
that every provision is present. The final code has not passed a full new
housing run, human readability review, or the three independent paired holdouts.

### Follow-up: duplicate wage rule and inconsistent reporting verdict (bill 732)

Replayed the three accepted wage statements and the rejected reporting statement
from the original provider responses. Two new model calls adjudicated the
report and identified duplicates. The worker's public result has **one** wage
row (“Higher of $17.00 per hour or local prevailing wage”) and keeps the
original reporting statement with the governing heading and clauses cited.
All four verified raw statements remain in the private evidence inventory.
The unchanged packet and both model decisions also replay through the worker
without a provider call. The public result was exercised in Chromium at desktop
and mobile widths with fixture bill metadata.

Including an earlier unsuccessful adjudication, this follow-up used three
paid calls (2,628 input and 311 output tokens). The cumulative conservative
spending bound was $1.213; this is not an invoice. These were targeted checks
in a rolled-back transaction, not a complete regeneration or a rollout.

### Paid leave (bill 9129): summaries are not completeness certificates

The original run verified 67 statements but skipped synthesis because 17 clause
IDs were unresolved. Two IDs contained only numbering. One attempted repair
combined several independent enforcement rules and ended mid-sentence at the
800-character field limit. Its rejection was appropriate; suppressing the
entire summary and citing the gap list were not.

The local published repair reused all 67 statements, removed only the two
standalone markers from the gap list, generated two summary sentences and
audited their individual supporting passages. Two actual provider requests
used 11,926 input and 495 output tokens in total. The other 15 passage IDs
remain unresolved; this summary-only run did not retry those obligations.
Browser check: the first source for the leave-accrual sentence opens document
10699 at offsets 5187–5381, with no pagination or gap excerpts.
