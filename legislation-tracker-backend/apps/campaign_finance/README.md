# Research normalization and identity matching

The research pipeline normalizes two different inputs. A **candidate match** decides whose campaign the application may read. A **transaction classification** decides whether a reported amount belongs in a donor total. A normalized name alone establishes neither.

### Candidate discovery

Collection first checks saved candidate mappings for the requested cycle. A confirmed choice is usable only while its mapping remains verified with evidence for that cycle. Discovery uses these rules when it needs to identify a candidate.

1. Strip recognized titles and affiliation suffixes for the provider search. For comparison, decompose accents, case-fold and compare sorted name tokens. Exact automatic verification requires one distinct candidate ID for a current member in the current cycle, matching name tokens, office, state and House district. The discovery worker also checks that the search results fit on one page.
2. When exact verification fails, search by surname and combine the results. Review choices must match the normalized surname, office and state. House candidates must also match the numeric district (`3` equals `03`). A different given name is allowed. For Senate choices, at least one pair of given-name tokens of length two or more must reach a `SequenceMatcher` ratio of 0.8.
3. The worker presents the remaining candidate IDs for confirmation. It does not silently join “Mike” to “Michael.” The API reruns the review rule against the saved candidates, excludes rejected mappings and rejects stale reviews. A new confirmation records the chosen candidate, reviewer and cycle.

```python
from types import SimpleNamespace
from apps.campaign_finance.identity import review_choices, verified_match

rep = SimpleNamespace(name="Rogers, Mike D.", first_name="", last_name="",
                      chamber="house", state="AL", district="3", is_current=True)
rows = [dict(name="ROGERS, MICHAEL", candidate_id="H2AL03032",
             office="H", state="AL", district="03")]
assert verified_match(rep, rows, 2026, 2026) is None
assert review_choices(rep, rows)[0]["candidate_id"] == "H2AL03032"
```

### Receipts, refunds and outside spending

`normalize_receipt` validates the reporting committee ID, source record ID, decimal amount and any supplied receipt date, then classifies the Schedule A line. A memo, transfer, loan, negative adjustment or unresolved earmark can retain source evidence while being excluded from contribution totals. Committee contributors with a valid FEC ID can be linked across records. Individual identities stay source-scoped to avoid joining unrelated donors who share a name.

```python
from apps.campaign_finance.normalization import normalize_receipt

record = normalize_receipt({
    "committee_id": "C00367862", "sub_id": "123", "line_number": "12",
    "contribution_receipt_amount": "100.00",
})
assert record["kind"] == "transfer" and not record["effective"]
```

`normalize_refund` adapts eligible Schedule B lines to the shared receipt checks and writes a separate refund key. Outside spending uses its own normalizer: it validates the candidate, cycle, spender ID, category, position and amount. It preserves support, opposition and mentions separately. An invalid row fails the scan; treating that cycle as zero would understate spending.

[Congress name cleanup](../congress/names.py) · [Candidate matching](identity.py) · [Receipt and refund rules](normalization.py) · [Outside-spending validation](outside.py) · [Confirmation regression tests](../congress/tests/test_candidate_discovery.py) · [Research pipeline](../research/README.md)
