# Research normalization and identity matching

The research pipeline normalizes two different inputs. A **candidate match** decides whose campaign the application may read. A **transaction classification** decides whether a reported amount belongs in a donor total. A normalized name alone establishes neither.

### Candidate discovery

Collection first checks saved candidate mappings for the requested cycle. A confirmed choice is usable only while its mapping remains verified with evidence for that cycle. Discovery uses these rules when it needs to identify a candidate.

1. Strip recognized titles and affiliation suffixes for the provider search. For comparison, decompose accents, case-fold and compare sorted name tokens. Exact automatic verification requires one distinct candidate ID for a current member in the current cycle, matching name tokens, office, state and House district. The discovery worker also checks that the search results fit on one page. [Verify exact identity](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/campaign_finance/identity.py#L21-L46)
2. When exact verification fails, search by surname and combine the results. Review choices must match the normalized surname, office and state. House candidates must also match the numeric district (`3` equals `03`). A different given name is allowed. For Senate choices, at least one pair of given-name tokens of length two or more must reach a `SequenceMatcher` ratio of 0.8. [Search by surname](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/campaign_finance/research.py#L249-L268) · [Filter candidate choices](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/campaign_finance/identity.py#L74-L98)
3. The worker presents the remaining candidate IDs for confirmation. It does not silently join “Mike” to “Michael.” The API reruns the review rule against the saved candidates, excludes rejected mappings and rejects stale reviews. A new confirmation records the chosen candidate, reviewer and cycle. [Reject stale choices](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/research/views.py#L278-L304) · [Save and resume finance](https://github.com/kristo-baricevic/legislation-tracker/blob/aede2e63b9259099da94df57756ba739c5be032b/legislation-tracker-backend/apps/research/views.py#L328-L345)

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

### From three filings to two totals

A committee reports a contribution, a transfer, and a refund. Here is how the collector classifies them before aggregation.

```python
from decimal import Decimal
from apps.campaign_finance.normalization import normalize_receipt, normalize_refund

committee = "C00367862"
receipt = dict(committee_id=committee, sub_id="101", line_number="11AI",
               entity_type="IND", contribution_receipt_amount="100.00")
transfer = {**receipt, "sub_id": "102", "line_number": "12"}
refund = dict(committee_id=committee, sub_id="103", line_number="20A",
              entity_type="IND", disbursement_amount="25.00")

rows = [normalize_receipt(receipt), normalize_receipt(transfer), normalize_refund(refund)]
totals = {"contribution": Decimal(0), "refund": Decimal(0)}
for row in rows:
    if row["effective"]:
        totals[row["kind"]] += row["amount"]

assert totals == {"contribution": Decimal("100.00"), "refund": Decimal("25.00")}
assert rows[1]["exclusion_reason"] == "not_classified_as_contribution"
assert rows[2]["source_key"] == "B:C00367862:103"
```

The transfer still has a source record. Only the contribution enters the contribution total, and the refund remains separately traceable to Schedule B. [normalize_refund](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/campaign_finance/normalization.py#L114)

`normalize_refund` adapts eligible Schedule B lines to the shared receipt checks and writes a separate refund key. Outside spending uses its own normalizer: it validates the candidate, cycle, spender ID, category, position and amount. It preserves support, opposition and mentions separately. An invalid row fails the scan; treating that cycle as zero would understate spending.

[Congress name cleanup](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/congress/names.py#L12) · [Candidate matching](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/campaign_finance/identity.py#L67) · [Receipt and refund rules](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/campaign_finance/normalization.py#L46) · [Outside-spending validation](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/campaign_finance/outside.py#L58) · [Confirmation regression tests](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/congress/tests/test_candidate_discovery.py#L369) · [Research pipeline](../research/README.md)
