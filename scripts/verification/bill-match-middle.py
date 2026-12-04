"""Pair-level recall + blind reader audit. No write access to the app database.

Usage: python3 bill-match-middle.py ARCHIVE_DIR SCRATCH_DIR [--refresh]
The scratch folder holds the local evaluation snapshot, not application state.
"""
import csv
import gzip
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

archives, scratch = map(Path, sys.argv[1:3])
scratch.mkdir(exist_ok=True, parents=True)
cache = scratch / "snapshot-all.csv.gz"
if not cache.exists() or "--refresh" in sys.argv:
    query = """BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
    COPY (
      WITH docs AS MATERIALIZED (
        SELECT b.id,b.bill_number,b.title,d.source_purpose,
               lower(trim(d.source_purpose)) purpose
        FROM legislation_bill b LEFT JOIN legislation_billdocument d
        ON b.id=d.bill_id AND d.is_active_version WHERE b.session=119
      ), uniq AS (
        SELECT min(id) a,max(id) b FROM docs WHERE length(purpose)>=100 GROUP BY purpose
        HAVING count(*)=2 AND count(*) FILTER(WHERE bill_number LIKE 'HR %')=1
                         AND count(*) FILTER(WHERE bill_number LIKE 'S %')=1
      )
      SELECT 'bill',id,bill_number,title,source_purpose FROM docs
      UNION ALL SELECT 'promote',a,b::text,'','' FROM uniq
      UNION ALL SELECT 'rank',source_id,target_id::text,rank::text,similarity_score::text
       FROM legislation_billmatch m JOIN docs a ON a.id=m.source_id JOIN docs b ON b.id=m.target_id
    ) TO STDOUT WITH (FORMAT CSV);
    COMMIT;"""
    output = subprocess.run(["rtk","docker","exec","-i","legislation-local-postgres-1","psql",
        "-X","-q","-v","ON_ERROR_STOP=1","-U","legislation","-d","legislation"],
        input=query.encode(),capture_output=True,check=True).stdout
    cache.write_bytes(gzip.compress(output))

docs, nums, promo, ranks = {}, {}, {}, defaultdict(list)
with gzip.open(cache, "rt") as f:
    for tag, i, j, a, b in csv.reader(f):
        i=int(i)
        if tag=="bill":
            assert i not in docs and j not in nums
            docs[i]=(j,a,b); nums[j]=i
        elif tag=="promote":
            j=int(j); promo[i]=j; promo[j]=i
        else:
            assert tag=="rank"
            ranks[i].append((int(a),int(j),float(b)))

known,ident=set(),set()
for chamber in ("hr","s"):
    with ZipFile(archives/(chamber+".zip")) as z:
        for filename in z.namelist():
            if not filename.endswith(".xml"): continue
            with z.open(filename) as f:
                bill=ET.parse(f).getroot().find("bill")
            for r in bill.findall("relatedBills/item"):
                if r.findtext("congress")!="119" or r.findtext("type") not in ("HR","S"): continue
                a=nums.get(chamber.upper()+" "+bill.findtext("number"))
                b=nums.get(r.findtext("type")+" "+r.findtext("number"))
                if a is None or b is None or a==b: continue
                pair=tuple(sorted((a,b)))
                details={(d.findtext("identifiedBy"),d.findtext("type")) for d in r.findall("relationshipDetails/item")}
                if ("CRS","Related bill") in details: known.add(pair)
                if ("CRS","Identical bill") in details: ident.add(pair)

def norm(s): return " ".join(re.findall(r"\w+",s.lower()))
# Exclude companions and same-title/same-purpose bills to stress related but
# genuinely different measures. "Related bill" is a proxy, not a judgment
# that the pair makes a useful recommendation in either direction.
truth=set()
for a,b in known-ident:
    _,t,p=docs[a]; _,u,q=docs[b]
    if min(len(norm(p)),len(norm(q)))>=45 and norm(t)!=norm(u) and norm(p)!=norm(q):
        truth.add((a,b))

def result(i,floor):
    p=promo.get(i)
    return (([p] if p else [])+[j for _,j,s in sorted(ranks[i]) if s>=floor and j!=p])[:50]
lo={i:result(i,.70) for i in docs}
hi={i:result(i,.75) for i in docs}
base={i:result(i,.20) for i in docs}
lost={i for i in docs if lo[i] and not hi[i]}
single={i for i in lost if len(lo[i])==1}
peer=defaultdict(set)
for a,b in truth:
    peer[a].add(b); peer[b].add(a)
def digest(*v):
    return hashlib.sha256((":".join(map(str,("middle-v1",*v)))).encode()).hexdigest()
def sample(s,group,n):
    return sorted(s,key=lambda i:digest(group,docs[i][0]))[:n]
def common(p): return sum(bool(peer[i].intersection(p[i])) for i in p)
# Replay a narrow exception: only keep an ordinary sub-.75 match with
# independent CRS relationship evidence, never just to fill a blank card.
official_pairs=known|ident
guarded={i:[j for j in v if j in hi[i] or tuple(sorted((i,j))) in official_pairs] for i,v in lo.items()}
for floor,rs in ((.20,base),(.70,lo),(.75,hi),("guarded",guarded)):
    dirs=sum(len(peer[i].intersection(v)) for i,v in rs.items())
    anydir=sum(b in rs[a] or a in rs[b] for a,b in truth)
    print("floor",floor,"directed hits",dirs,"of",2*len(truth),"unique-pair hits",anydir,"of",len(truth),
          "sources with cited match",common(rs),"empty",sum(not v for v in rs.values()))
print("newly empty",len(lost),"of which exactly one at .70",len(single),
      "losing CRS-related match",sum(bool(peer[i].intersection(lo[i])) for i in lost))
print("newly empty list lengths",Counter(min(len(lo[i]),6) for i in lost))
general=sample(lost,"new-empty",24)
exact=sample(single-set(general),"single",16)
cases=defaultdict(list)
for group,ids in (("new-empty",general),("single-extra",exact)):
    for i in ids:
        for j in lo[i][:3]: cases[i,j].append(group)
# Independent positive spot check in the discarded band, irrespective of
# whether the source loses its entire list.
band=sorted(((a,b) for a,b in truth if any(j in lo[i] and j not in hi[i] for i,j in ((a,b),(b,a)))),
            key=lambda p:digest("related",*sorted(docs[i][0] for i in p)))[:16]
for p in band: cases[p].append("official-band")
for p in sorted(truth,key=lambda p:digest("official-blind",*sorted(docs[i][0] for i in p)))[:48]:
    cases[p].append("official-random")
packet=[]
for (i,j),groups in cases.items():
    token=digest("blind",docs[i][0],docs[j][0])[:8]
    packet.append({"token": token, "source": docs[i], "target": docs[j], "groups": groups,
                   "rank": lo[i].index(j)+1 if j in lo[i] else None,
                   "found20": j in base[i] or i in base[j],
                   "guarded": j in guarded[i] or i in guarded[j],
                   "found70": j in lo[i] or i in lo[j], "found75": j in hi[i] or i in hi[j]})
assert len({p["token"] for p in packet})==len(packet)
packet.sort(key=lambda p:p["token"])
(scratch/"packet.json").write_text(json.dumps(packet))
labels_path=Path(__file__).with_name("bill-match-middle-labels.tsv")
if labels_path.exists():
    with labels_path.open() as f: labels={r["token"]:r["verdict"] for r in csv.DictReader(f,delimiter="\t")}
    if not all(p["token"] in labels for p in packet):
        print("Label set does not match snapshot; review new pairs before reporting manual metrics.")
    else:
        for group in ("new-empty","single-extra","official-band","official-random"):
            part=[p for p in packet if group in p["groups"]]
            groups=defaultdict(list)
            for p in part: groups[p["source"][0]].append(labels[p["token"]])
            print(group,"pair labels",Counter(labels[p["token"]] for p in part),
                  "source bills",len(groups),"with useful nonidentical",sum("useful" in g for g in groups.values()))
            if group.startswith("official"):
                print("verified useful pairs found at .20/.70/.75",
                      [sum(labels[p["token"]]=="useful" and p[k] for p in part) for k in ("found20","found70","found75")])
