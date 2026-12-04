"""Offline comparison; read-only PostgreSQL snapshot, no API/model calls.

Usage: rtk proxy python3 scripts/verification/bill-match-cutoff.py /folder/containing/both/zips
Archives: https://www.govinfo.gov/bulkdata/BILLSTATUS/119/{hr,s}/BILLSTATUS-119{hr,s}.zip
"""
import csv
import hashlib
import io
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from zipfile import ZipFile


def official(folder):
    identical, related = set(), set()
    for chamber in ("hr", "s"):
        path = folder / (chamber + ".zip")
        print(chamber, "archive SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
        with ZipFile(path) as archive:
            for name in archive.namelist():
                if not name.endswith(".xml"):
                    continue
                with archive.open(name) as f:
                    bill = ET.parse(f).getroot().find("bill")
                assert bill.findtext("congress") == "119" and bill.findtext("type") == chamber.upper()
                for rel in bill.findall("./relatedBills/item"):
                    other = rel.findtext("type")
                    if rel.findtext("congress") != "119" or {other, chamber.upper()} != {"S", "HR"}:
                        continue
                    a = chamber.upper() + " " + str(int(bill.findtext("number")))
                    b = other + " " + str(int(rel.findtext("number")))
                    pair = tuple(sorted((a, b)))
                    related.add(pair)
                    if any(d.findtext("type") == "Identical bill" and d.findtext("identifiedBy") == "CRS"
                           for d in rel.findall("./relationshipDetails/item")):
                        identical.add(pair)
    return identical, related


def snapshot():
    sql = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
COPY (
    WITH texts AS MATERIALIZED (
      SELECT b.id,b.bill_number,lower(trim(d.source_purpose)) purpose
      FROM legislation_bill b LEFT JOIN legislation_billdocument d
        ON d.bill_id=b.id AND d.is_active_version WHERE b.session=119
    ), uniq AS (
      SELECT min(id) a,max(id) b FROM texts WHERE length(purpose)>=100 GROUP BY purpose
      HAVING count(*)=2 AND count(*) FILTER (WHERE bill_number LIKE 'HR %')=1
                        AND count(*) FILTER (WHERE bill_number LIKE 'S %')=1
    )
    SELECT 'bill',id,bill_number,0,0 FROM texts
    UNION ALL SELECT 'promote',a,b::text,0,0 FROM uniq
    UNION ALL SELECT 'rank',m.source_id,m.target_id::text,m.rank,m.similarity_score
      FROM legislation_billmatch m JOIN texts a ON a.id=m.source_id JOIN texts b ON b.id=m.target_id
      WHERE (a.bill_number LIKE 'HR %' AND b.bill_number LIKE 'S %')
         OR (a.bill_number LIKE 'S %' AND b.bill_number LIKE 'HR %')
) TO STDOUT WITH (FORMAT CSV);
COMMIT;"""
    data = subprocess.run(["rtk","docker","exec","-i","legislation-local-postgres-1","psql",
                           "-X","-q","-v","ON_ERROR_STOP=1","-U","legislation","-d","legislation"],
                          input=sql, text=True, capture_output=True, check=True)
    ids, promotions, matches = {}, {}, {}
    for tag, src, dst, rank, score in csv.reader(io.StringIO(data.stdout)):
        src = int(src)
        if tag == "bill":
            assert dst not in ids
            ids[dst] = src
        elif tag == "promote":
            dst = int(dst)
            assert src not in promotions and dst not in promotions
            promotions[src], promotions[dst] = dst, src
        else:
            assert tag == "rank"
            matches[src, int(dst)] = (int(rank), float(score))
    return ids, promotions, matches


def main():
    truth, related = official(Path(sys.argv[1]))
    ids, promoted, ranks = snapshot()
    eligible = sorted((a,b) for a,b in truth if a in ids and b in ids)
    sets = {"HR->S":[(ids[a],ids[b]) for a,b in eligible],
            "S->HR":[(ids[b],ids[a]) for a,b in eligible]}
    names = {v:k for k,v in ids.items()}
    extra = [(names[a],names[b]) for a,b in promoted.items() if names[a].startswith("HR ")]
    print("official pairs",len(truth),"both ingested",len(eligible),"local bills",len(ids))
    print("unique promoted pairs",len(extra),"official identical",sum(p in truth for p in extra),
          "other official relationship",sum(p in related-truth for p in extra))
    excluded = Counter()
    seen = set()
    with Path(__file__).with_name("bill-match-hard-negatives.tsv").open() as f:
        for r in csv.DictReader(f,delimiter="\t"):
            p = r["house"],r["senate"]
            assert p not in seen
            seen.add(p)
            if p in related or not all(k in ids for k in p):
                excluded[r["split"]]+=1
                continue
            sets.setdefault(r["split"],[]).append(tuple(ids[k] for k in p))
    print("excluded reviewed pairs (official relationship or not ingested)",dict(excluded))
    absent = 1000

    def rank(pair, floor, shadow):
        a,b = pair
        old, score = ranks.get(pair,(absent,-1))
        partner = promoted.get(a) if shadow else None
        if partner == b:
            return 1
        if score < floor:
            return absent
        # Promote ahead of this row if it was formerly lower-ranked or absent.
        if partner is not None and ranks.get((a,partner),(absent,-1))[0]>old:
            old+=1
        return old if old<=50 else absent

    print("cutoff | method | each set: #1/top10/top50")
    print("denominators", {k:len(v) for k,v in sets.items()})
    for floor in (.20,.40,.50,.55,.60,.65,.70,.75,.80,.85,.90,.95):
        for shadow in (False,True):
            row=[]
            for pairs in sets.values():
                rs=[rank(p,floor,shadow) for p in pairs]
                row.append("/".join(str(sum(x<=k for x in rs)) for k in (1,10,50)))
            print(floor, "shadow" if shadow else "current", *row)
    for split in ("development","holdout"):
        worst=sorted(sets[split],key=lambda p:ranks.get(p,(absent,0))[1],reverse=True)[:3]
        print("high-scoring mismatches",split,[(names[a],names[b],ranks.get((a,b))) for a,b in worst])
    rescued=[p for p in sets["HR->S"] if rank(p,.20,False)>50 and rank(p,.20,True)==1]
    print("rescued from outside top 50",len(rescued),[(names[a],names[b]) for a,b in rescued[:5]])
    for split in ("HR->S","S->HR"):
        lost=[p for p in sets[split] if rank(p,.20,False)==1 and rank(p,.20,True)!=1]
        print("confirmed first-place losses",split,len(lost),[(names[a],names[b]) for a,b in lost[:4]])


if __name__=="__main__":
    main()
