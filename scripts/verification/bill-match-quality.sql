-- Read-only smoke benchmark: a deliberately narrow, weak positive label.
-- Cross-chamber bills with identical, distinctive titles in the same Congress.
-- NOT proof of policy equivalence, precision, or an optimal score threshold.
WITH titles AS (
    SELECT id, session, lower(trim(title)) AS name,
           split_part(upper(bill_number), ' ', 1) AS chamber
    FROM legislation_bill WHERE length(trim(title)) >= 32
), pairs AS (
    SELECT min(id) first_id, max(id) second_id FROM titles
    GROUP BY session, name
    HAVING count(*)=2 AND count(*) FILTER (WHERE chamber='HR')=1
       AND count(*) FILTER (WHERE chamber='S')=1
), expected AS (
    SELECT first_id source_id, second_id target_id FROM pairs
    UNION ALL SELECT second_id, first_id FROM pairs
)
SELECT count(*) AS directional_title_pairs,
       count(*) FILTER (WHERE m.rank=1) AS at_one,
       count(*) FILTER (WHERE m.rank<=10) AS in_top_ten,
       count(m.rank) AS in_top_fifty
FROM expected e LEFT JOIN legislation_billmatch m USING (source_id,target_id);

-- Separate cross-check with a long, identical official purpose; no modeled
-- similarity score is used to select the input pairs. House -> Senate only.
WITH texts AS (
    SELECT b.id, b.session, b.bill_number, lower(trim(b.title)) title,
           lower(trim(d.source_purpose)) purpose
    FROM legislation_bill b JOIN legislation_billdocument d
      ON d.bill_id=b.id AND d.is_active_version
    WHERE length(trim(d.source_purpose)) >= 100
), pairs AS (
    SELECT a.id source_id, b.id target_id, a.title=b.title same_title
    FROM texts a JOIN texts b USING (session,purpose)
    WHERE a.bill_number LIKE 'HR %' AND b.bill_number LIKE 'S %'
)
SELECT same_title, count(*) AS pairs, count(m.id) AS in_top_fifty,
       count(*) FILTER (WHERE m.rank=1) AS at_one
FROM pairs p LEFT JOIN legislation_billmatch m USING (source_id,target_id)
GROUP BY same_title ORDER BY same_title;

-- Shadow experiment; no writes. Give first place to a cross-chamber pair
-- only when the long official purpose occurs in exactly those two bills.
-- The benchmark uses titles; the challenger never consults titles to rank.
WITH texts AS MATERIALIZED (
    SELECT b.id, b.session, split_part(upper(b.bill_number),' ',1) chamber,
           lower(trim(b.title)) title, lower(trim(d.source_purpose)) purpose
    FROM legislation_bill b LEFT JOIN legislation_billdocument d
      ON d.bill_id=b.id AND d.is_active_version
), title_pairs AS (
    SELECT min(id) a,max(id) b FROM texts WHERE length(title)>=32
    GROUP BY session,title HAVING count(*)=2
      AND count(*) FILTER(WHERE chamber='HR')=1 AND count(*) FILTER(WHERE chamber='S')=1
), purpose_pairs AS (
    SELECT min(id) a,max(id) b FROM texts WHERE length(purpose)>=100
    GROUP BY session,purpose HAVING count(*)=2
      AND count(*) FILTER(WHERE chamber='HR')=1 AND count(*) FILTER(WHERE chamber='S')=1
), truth AS (
    SELECT a src,b dst FROM title_pairs UNION ALL SELECT b,a FROM title_pairs
), promoted AS (
    SELECT a src,b dst FROM purpose_pairs UNION ALL SELECT b,a FROM purpose_pairs
), comparison AS (
    SELECT old.rank old_rank,
       CASE WHEN p.dst=t.dst THEN 1
            WHEN p.dst IS NULL OR displaced.rank<old.rank THEN old.rank
            ELSE old.rank+1 END shadow_rank
    FROM truth t LEFT JOIN legislation_billmatch old ON old.source_id=t.src AND old.target_id=t.dst
    LEFT JOIN promoted p ON p.src=t.src
    LEFT JOIN legislation_billmatch displaced ON displaced.source_id=p.src AND displaced.target_id=p.dst
)
SELECT count(*) evaluated, count(*) FILTER(WHERE old_rank=1) old_first,
    count(*) FILTER(WHERE shadow_rank=1) shadow_first,
    count(*) FILTER(WHERE old_rank<=50) old_top_50, count(*) FILTER(WHERE shadow_rank<=50) shadow_top_50,
    count(*) FILTER(WHERE old_rank=1 AND shadow_rank<>1) lost_firsts
FROM comparison;
