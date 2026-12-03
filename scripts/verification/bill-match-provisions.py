"""Replay the frozen candidate and label benchmark with a dated active-text export."""

import csv
import gc
import gzip
import json
from pathlib import Path
import runpy
import sys

base = runpy.run_path(str(Path(__file__).with_name("bill-match-direct.py")))
from apps.legislation.match_policy import shortlist
from apps.legislation.provision_scoring import build_scores

d, before, edges = (base[k] for k in ("d", "found", "edges"))
del base
gc.collect()
scratch = Path(sys.argv[2])
with gzip.open(scratch / "provision-text.jsonl.gz", "rt") as f:
    rules = build_scores(
        ((b, t) for b, _, _, t in map(json.loads, f)), d["official_pairs"]
    )
after = {}
for i in d["docs"]:
    ordinary = [(j, s, "deterministic-v1") for _, j, s in sorted(d["ranks"][i])]
    rows = shortlist(
        ordinary, edges[i], provisions=[(j, s) for j, s, *_ in rules.get(i, [])]
    )
    after[i] = {j for j, _, _ in rows}
    assert len(after[i]) == len(rows) <= 50


def count(label, pairs):
    previous = {(a, b) for a, b in pairs if b in before[a] or a in before[b]}
    current = {(a, b) for a, b in pairs if b in after[a] or a in after[b]}
    print(
        label,
        "before",
        len(previous),
        "now",
        len(current),
        "of",
        len(pairs),
        "gained",
        len(current - previous),
        "lost",
        len(previous - current),
    )


sample = []
for group in ("official-random", "official-band"):
    pairs = [
        (d["nums"][p["source"][0]], d["nums"][p["target"][0]])
        for p in d["packet"]
        if group in p["groups"] and d["labels"][p["token"]] == "useful"
    ]
    count(group, pairs)
    if group == "official-random":
        sample = pairs
count("all nonidentical, distinct purpose", d["truth"])
count("identical", d["ident"])
with Path(__file__).with_name("bill-match-hard-negatives.tsv").open() as f:
    negatives = list(csv.DictReader(f, delimiter="\t"))
for split in ("development", "holdout"):
    count(
        split + " distinct-policy negatives",
        [
            (d["nums"][p["house"]], d["nums"][p["senate"]])
            for p in negatives
            if p["split"] == split
        ],
    )
hr = d["nums"]["HR 7567"]
other = d["nums"]["HR 1952"]
print(
    "HR 7567 results",
    len(after[hr]),
    "CRS neighbors among results",
    len(after[hr] & {j for j, *_ in edges[hr]}),
    "of",
    len(edges[hr]),
)
print(
    "HR 1952 witness",
    next((r for r in rules.get(other, []) if r[0] == hr), None),
    "reachable in reverse",
    hr in after[other],
)
(scratch / "provision-http.json").write_text(
    json.dumps(
        {
            "pairs": [[a, b, b in after[a] or a in after[b]] for a, b in sample],
            "hr": sorted(after[hr]),
            "omnibus": hr,
            "companion": other,
        }
    )
)
