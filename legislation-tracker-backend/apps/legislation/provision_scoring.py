"""Local text retrieval: compare bounded windows within sections, not whole bills.

An anchor retrieves a candidate; it is never by itself proof of a shared rule.
This is language overlap, not an assertion of equivalent legal effect.
"""

import re
from array import array
from collections import Counter, defaultdict

from .match_policy import CRS_FLOOR, MATCH_LIMIT, ORDINARY_FLOOR

VERSION = "provision-windows-3"
SECTION = re.compile(r"(?im)^\s*(?:SEC\.|SECTION)\s+([0-9]+[A-Za-z]?)\s*[.:]\s*")
CITE = re.compile(
    r"\b(\d+)\s+U\.?\s*S\.?\s*C\.?\s*§?\s*(\d+[a-z]?(?:[-–]\d+[a-z]?)*)", re.I
)
ACT_REFERENCE = re.compile(
    r"\b(?:under|of|in) the [^.;\n()]{2,170}?\bAct(?: of \d{4})?\s*(?=\(\d+\s+U\.?)",
    re.I,
)
STOP = set(
    """the and for with this that such shall may under which than from have has including
any other thereof provided provision section sections amended amend striking inserting paragraph
subparagraph subsection following adding inserted clause title subtitle chapter paragraphs subparagraphs
means term date enactment notwithstanding purposes purposes thereof united states code quoted block
start end secretary administrator director fiscal years year each after before within later than
appropriated necessary sums authorized authorization appropriations act regulations appropriate
congress public law thereof general short table contents cited otherwise made addition except
carrying carry period amount accordance respect described heading effective requirements""".split()
)


def windows(text, vocab):
    bounds = list(SECTION.finditer(text))
    # If structured sections exist, do not score the introductory long title,
    # sponsors, or enacting clause as rules.
    spans = [
        (
            m.start(),
            m.end(),
            bounds[n + 1].start() if n + 1 < len(bounds) else len(text),
        )
        for n, m in enumerate(bounds)
    ] or [(0, 0, len(text))]
    contents_entries = None
    remaining = Counter(match[1].lower() for match in bounds)
    for index, (start, body, end) in enumerate(spans):
        section = text[body:end].strip()
        head, _, rest = section.partition("\n")
        if bounds:
            number = bounds[index][1].lower()
            remaining[number] -= 1
        if (
            bounds
            and "table of contents" in head.lower()
            and head.lower().startswith(("short title", "table of contents"))
        ):
            contents_entries = set()
            continue
        if contents_entries is not None:
            # The contents list uses the same numbered markers as the body.
            # An entry can wrap across lines before the actual section appears.
            if number not in contents_entries and (
                remaining[number] or not rest.strip()
            ):
                contents_entries.add(number)
                continue
            contents_entries = None
        if not section or head.lower().startswith(
            ("short title", "table of contents", "findings")
        ):
            continue
        # A section number can introduce an operative sentence on the same line.
        ambiguous = bool(
            bounds
            and not rest.strip()
            and not re.search(
                r"\b(?:shall|must|may|requires?|prohibits?|establishes)\b", head, re.I
            )
        )
        if ambiguous and not head.endswith("."):
            continue
        section = ACT_REFERENCE.sub(" ", section)
        # Citation tokens refer only to this local window, never to the rest of an omnibus.
        section = CITE.sub(
            lambda m: " citekey" + m[1] + "x" + m[2].lower().replace("–", "-") + " ",
            section,
        )
        raw = re.findall(r"citekey\d+x[\da-z-]+|[a-z]{3,}|[0-9]+", section.lower())
        tokens = [
            (
                vocab.setdefault(w, len(vocab) + 1)
                if not w.startswith("citekey")
                else -vocab.setdefault(w, len(vocab) + 1)
            )
            for w in raw
            if w not in STOP
        ]
        for offset in range(0, len(tokens), 32):
            seq = tokens[offset : offset + 56]
            if len(set(seq)) >= 6:
                yield start, seq, ambiguous
            if offset + 56 >= len(tokens):
                break


def build_scores(documents, official=()):
    """documents: (bill id, active text); output: bounded lists and witness section offsets.

    Stop posting a seed after 64 occurrences, so common boilerplate cannot
    generate quadratic candidate lists. No dense bill-by-bill comparisons.
    """
    official = set(official)
    vocab, postings = {}, {}
    owners = array("q")
    offsets = array("I")
    sequences = []
    ambiguous_sections = bytearray()
    seeds = []
    groups = defaultdict(list)
    for bill, text in documents:
        for offset, seq, ambiguous in windows(text, vocab):
            i = len(owners)
            gram = {
                hash((a, b, c)) & 0x7FFFFFFFFFFFFFFF
                for a, b, c in zip(seq, seq[1:], seq[2:], strict=False)
                if min(a, b, c) > 0
            }
            keys = sorted(gram)[:10] + sorted({t for t in seq if t < 0})
            groups[bill].append(i)
            owners.append(bill)
            offsets.append(offset)
            ambiguous_sections.append(ambiguous)
            seeds.append(keys)
            sequences.append(array("i", seq))
            for h in keys:
                if h not in postings:
                    postings[h] = [i]
                elif postings[h] is not None:
                    if len(postings[h]) >= 64:
                        postings[h] = None
                    else:
                        postings[h].append(i)
    result = {}
    for bill, indices in groups.items():
        best = {}
        for i in indices:
            counts = Counter()
            citations = set()
            for h in seeds[i]:
                ps = postings[h]
                if not ps or len(ps) < 2:
                    continue
                if h < 0:
                    citations.update(ps)
                else:
                    counts.update(ps)
            left = None
            for j in counts.keys() | citations:
                target = owners[j]
                if target == bill or (counts[j] < 2 and j not in citations):
                    continue
                # Two bare captions cannot corroborate one another. A compact
                # sentence can still match a provision with a separate body.
                if ambiguous_sections[i] and ambiguous_sections[j]:
                    continue
                if left is None:
                    left = {x for x in sequences[i] if x > 0}
                right = {x for x in sequences[j] if x > 0}
                shared = len(left & right)
                if shared < 6:
                    continue
                overlap = shared / max(1, min(len(left), len(right)))
                if j in citations and counts[j] >= 1:
                    score = min(0.98, 0.55 + 0.45 * overlap)
                elif counts[j] >= 2 and shared >= 9:
                    score = min(0.99, overlap)
                else:
                    continue
                pair = (min(bill, target), max(bill, target))
                if score < (CRS_FLOOR if pair in official else ORDINARY_FLOOR):
                    continue
                entry = (round(score, 6), -offsets[i], -offsets[j])
                if target not in best or entry > best[target]:
                    best[target] = entry
        ranked = sorted(
            best,
            key=lambda t: (
                (min(bill, t), max(bill, t)) not in official,
                -best[t][0],
                t,
            ),
        )
        result[bill] = [
            (t, best[t][0], -best[t][1], -best[t][2]) for t in ranked[:MATCH_LIMIT]
        ]
    return result
