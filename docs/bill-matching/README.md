# Bill look-alikes

A bill’s matches answer “which other bills share language or provisions with this one?” All readers see the same ranking. The dashboard’s personalized recommendations use a separate algorithm based on explicit follows.

| Evidence | How a pair qualifies |
| --- | --- |
| Whole bill | Compare topic slugs and distinct tokens from the title, summary and latest contract. Each overlap is a Jaccard score: the size of the intersection divided by the size of the union. Empty sets contribute zero. |
| Shared provision | Search active texts for overlapping windows of up to 56 tokens, advancing 32 tokens at a time. Rare three-token sequences and local U.S. Code citations retrieve candidates. Shared substantive words must corroborate the match. |
| Official relationship | For federal House and Senate bills in the same Congress, retain CRS-reported “identical bill” and “related bill” links. Compare the pair even if it missed the ordinary shortlist. |

The whole-bill score weights topics at 60% and text at 40%. A title word repeated ten times still counts once. For example, the following pair shares its topic and two of four distinct text tokens:

```python
from apps.legislation.match_policy import feature_score

left = {"topics": ["energy"], "tokens": ["grid", "storage", "grant"]}
right = {"topics": ["energy"], "tokens": ["grid", "storage", "credit"]}
assert feature_score(left, right) == 0.8
```

**Ranking.** An ordinary or shared-provision match needs 0.75. A CRS pair needs 0.70 using the stronger of its feature and provision scores. Eligible CRS pairs get slots first, with identical bills ahead of related bills. Remaining slots go to the highest scoring ordinary or provision matches. Each target appears once, up to 50 results. Scores measure overlap; inspect the cited language to assess legal effect.

**Freshness.** The similarity worker checkpoints bounded chunks against a fingerprint of the inputs. The provision index is separate: it stores matching section offsets and active-document hashes for each Congress. A read drops a provision match if either document has changed. The hourly similarity task refreshes the index for the current Congress after scheduling whole-bill comparisons. To refresh another Congress or run the check manually, run `python manage.py refresh_provision_matches --congress 119` from the backend.

[Feature extraction](../../legislation-tracker-backend/apps/legislation/tasks.py) · [Chunked computation](../../legislation-tracker-backend/apps/legislation/similarity.py) · [Provision scoring](../../legislation-tracker-backend/apps/legislation/provision_scoring.py) · [Index freshness](../../legislation-tracker-backend/apps/legislation/provision_index.py) · [Selection policy](../../legislation-tracker-backend/apps/legislation/match_policy.py) · [Dashboard recommendations](../recommendations/README.md)
