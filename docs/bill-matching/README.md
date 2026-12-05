# Bill look-alikes

A bill’s matches answer “which other bills share language or provisions with this one?” All readers see the same ranking. The dashboard’s personalized recommendations use a separate algorithm based on explicit follows.

| Evidence | How a pair qualifies |
| --- | --- |
| Whole bill | Compare topic slugs and distinct tokens from the title, summary and latest contract. Each overlap is a Jaccard score: the size of the intersection divided by the size of the union. Empty sets contribute zero. [Calculate overlap](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/match_policy.py#L8-L14) |
| Shared provision | Search active texts for overlapping windows of up to 56 tokens, advancing 32 tokens at a time. Rare three-token sequences and local U.S. Code citations retrieve candidates. Shared substantive words must corroborate the match. [Build text windows](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/provision_scoring.py#L34-L56) |
| Official relationship | For federal House and Senate bills in the same Congress, retain CRS-reported “identical bill” and “related bill” links. Compare the pair even if it missed the ordinary shortlist. [Prioritize CRS pairs](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/match_policy.py#L25-L36) |

The whole-bill score weights topics at 60% and text at 40%.

### Ranking three candidates for one bill

Start with whole-bill features, then combine their score with provision and official relationship evidence.

```python
from apps.legislation.match_policy import feature_score, shortlist

source = {"topics": ["energy"], "tokens": ["grid", "storage", "grant"]}
candidate = {"topics": ["energy"], "tokens": ["grid", "storage", "credit"]}
score = feature_score(source, candidate)
assert score == 0.8  # All topics match, and two of four distinct words match.

matches = shortlist(
    ordinary=[(42, score, "overlap"), (43, 0.74, "overlap")],
    official=[(44, 0.68, "related")],
    provisions=[(44, 0.72), (42, 0.79)],
)
assert matches == [(44, 0.72, "crs-related-provision"), (42, 0.8, "overlap")]
```

Bill 44 clears the official threshold using its provision evidence and takes the first slot. Bill 42 appears once despite matching twice. Bill 43 misses the ordinary threshold. [shortlist](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/match_policy.py#L16)

**Ranking.** An ordinary or shared-provision match needs 0.75. A CRS pair needs 0.70 using the stronger of its feature and provision scores. Eligible CRS pairs get slots first, with identical bills ahead of related bills. Remaining slots go to the highest scoring ordinary or provision matches. Each target appears once, up to 50 results. Scores measure overlap; inspect the cited language to assess legal effect.

**Freshness.** The similarity worker checkpoints bounded chunks against a fingerprint of the inputs. The provision index is separate: it stores matching section offsets and active-document hashes for each Congress. A read drops a provision match if either document has changed. The hourly similarity task refreshes the index for the current Congress after scheduling whole-bill comparisons. To refresh another Congress or run the check manually, run `python manage.py refresh_provision_matches --congress 119` from the backend.

[Feature extraction](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/tasks.py#L343) · [Chunked computation](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/similarity.py#L57) · [Provision scoring](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/provision_scoring.py#L106) · [Index freshness](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/provision_index.py#L101) · [Selection policy](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/match_policy.py#L16) · [Dashboard recommendations](../recommendations/README.md)
