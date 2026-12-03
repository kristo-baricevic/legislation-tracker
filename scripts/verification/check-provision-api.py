"""Verify the benchmark through the running API, including both directions of each pair."""
from functools import lru_cache
import json
from pathlib import Path
import sys
from urllib.request import urlopen

fixture = json.loads(Path(sys.argv[1]).read_text())
base = sys.argv[2].rstrip("/")


@lru_cache(maxsize=None)
def results(bill):
    with urlopen(f"{base}/api/bills/{bill}/related/?limit=50", timeout=30) as response:
        rows = json.load(response)["results"]
    targets = {r["bill"]["id"]: (rank, r["similarity_score"], r["method"])
               for rank, r in enumerate(rows, 1)}
    assert len(rows) == len(targets) <= 50
    return targets


matched = 0
for a, b, expected in fixture["pairs"]:
    forward, backward = results(a), results(b)
    actual = b in forward or a in backward
    assert actual == expected, (a, b, actual, expected)
    matched += actual
print("Live useful pairs:", matched, "of", len(fixture["pairs"]))
omnibus, counterpart = fixture.get("omnibus", 886), fixture["companion"]
assert sorted(results(omnibus)) == fixture["hr"]
print("H.R. 7567 results:", len(results(omnibus)), "all IDs agree")
print("H.R. 1952 to H.R. 7567 (rank, score, method):", results(counterpart).get(omnibus))
print("Verified endpoints:", results.cache_info().currsize)
