"""Replay the previous benchmark with fresh direct candidates and production policy.

Same archive and scratch arguments as bill-match-middle.py. The scratch file
must be the original comparison snapshot when reproducing before/after metrics.
"""
import csv
import json
import runpy
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

root = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/"legislation-tracker-backend"))
from apps.legislation.match_policy import feature_score, shortlist

d=runpy.run_path(str(Path(__file__).with_name("bill-match-middle.py")))
features={}
with subprocess.Popen(["rtk","docker","exec","legislation-local-postgres-1","psql","-X","-qAt",
    "-v","ON_ERROR_STOP=1","-U","legislation","-d","legislation","-c",
    "SELECT bill_id,features FROM legislation_billsimilaritystate ORDER BY bill_id"],
    stdout=subprocess.PIPE,text=True) as p:
    for line in p.stdout:
        key,value=line.split("|",1)
        features[int(key)]=json.loads(value)
    if p.wait():
        raise RuntimeError("Feature export failed")
assert set(d["docs"])<=features.keys()
edges=defaultdict(list)
below=set()
for a,b in d["official_pairs"]:
    score=feature_score(features[a],features[b])
    if score<.70: below.add((a,b))
    kind="identical" if (a,b) in d["ident"] else "related"
    edges[a].append((b,score,kind))
    edges[b].append((a,score,kind))
found={}
control={}
rescued=[]
expected={}
for i in d["docs"]:
    ordinary=[(j,s,"deterministic-v1") for _,j,s in sorted(d["ranks"][i])]
    in_old={j for j,_,_ in ordinary}
    result=shortlist(ordinary,edges[i])
    assert len(result)<=50 and len({j for j,_,_ in result})==len(result)
    assert all(s>= (.70 if m.startswith("crs-") else .75) for _,s,m in result)
    found[i]={j for j,_,_ in result}
    expected[i]=result
    control[i]={j for j,_,_ in shortlist(ordinary,[e for e in edges[i] if e[0] in in_old])}
    rescued.extend((i,j,s,m) for j,s,m in result if j not in in_old)
for name,pairs in (("middle",d["truth"]),("identical",d["ident"])):
    print(name,"pairs",len(pairs),"below floor",len(pairs&below),"cached candidates only",
          sum(b in control[a] or a in control[b] for a,b in pairs),"direct candidates",
          sum(b in found[a] or a in found[b] for a,b in pairs))
with Path(__file__).with_name("bill-match-hard-negatives.tsv").open() as f:
    negatives=list(csv.DictReader(f,delimiter="\t"))
for split in ("development","holdout"):
    pairs=[(d["nums"][p["house"]],d["nums"][p["senate"]]) for p in negatives if p["split"]==split]
    print("distinct-policy pairs still shown",split,sum(b in found[a] for a,b in pairs),"of",len(pairs))
# Check the live evidence table itself, independently of the XML seed parser.
if "--check-live-evidence" in sys.argv:
    q="""SELECT a.id,b.id,l.kind FROM legislation_crsbilllink l
      JOIN legislation_bill a ON a.session=l.session AND a.bill_number=l.reporter
      JOIN legislation_bill b ON b.session=l.session AND b.bill_number=l.counterpart
      WHERE l.session=119"""
    rows=subprocess.check_output(["rtk","docker","exec","legislation-local-postgres-1","psql","-X","-qAt",
        "-v","ON_ERROR_STOP=1","-U","legislation","-d","legislation","-c",q],text=True)
    actual=set(); identical=set()
    for line in rows.splitlines():
        a,b,k=line.split("|"); pair=tuple(sorted((int(a),int(b))))
        actual.add(pair)
        if k=="identical": identical.add(pair)
    assert actual==d["official_pairs"] and identical==d["ident"]
    print("live evidence: all",len(actual),"ingested pairs agree with archive, including kind")
print("directional matches recovered from outside stored shortlist",len(rescued),
      "sample",sorted(rescued)[:5])
print("empty",sum(not v for v in found.values()),"max",max(map(len,found.values())),"sources",len(found))
for k in ("official-random","official-band"):
    part=[p for p in d["packet"] if k in p["groups"] and d["labels"][p["token"]]=="useful"]
    pairs=[(d["nums"][p["source"][0]],d["nums"][p["target"][0]]) for p in part]
    print(k,"useful pairs",len(pairs),"before/after",sum(b in control[a] or a in control[b] for a,b in pairs),
          sum(b in found[a] or a in found[b] for a,b in pairs))
# Save a small fixture to verify independent HTTP responses against complete ordered lists.
examples=[i for i,_,_,_ in sorted(rescued)[:5]] + [d["nums"]["HR 7785"],
       next(i for i,v in found.items() if len(v)==50),next(i for i,v in found.items() if not v)]
(Path(sys.argv[2])/"direct-http.json").write_text(json.dumps({i:expected[i] for i in examples}))
