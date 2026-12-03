"""Name an external law from its official heading; never infer its legal effect."""

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

# Numbered titles also exist in the bill itself and in other codes.
_US_CODE_TITLE = r"(?=\s*(?:,\s*|of\s+(?:the\s+)?)United States Code\b)"
_CHAPTER = re.compile(
    r"\b(?:subchapter\s+([IVXLC]+)\s+of\s+)?chapter\s+(\d+[a-z]?)\s+of\s+title\s+(\d+)\b" + _US_CODE_TITLE,
    re.I,
)
_SECTION = re.compile(
    r"\b(\d+)\s+U\.?\s*S\.?\s*C\.?\s*§?\s*(\d+[a-z]*(?:[-–]\w+)*)\b", re.I
)
_LONG_SECTION = re.compile(
    r"\bsection\s+(\d+[a-z]*(?:[-–]\w+)*)(?:\(\w+\))*\s+of\s+title\s+(\d+)\b" + _US_CODE_TITLE, re.I
)


@lru_cache(maxsize=1)
def _index():
    with gzip.open(
        Path(__file__).with_name("usc_headings.json.gz"), "rt", encoding="utf-8"
    ) as f:
        return json.load(f)


def official_references(text):
    candidates = (
        [
            (m[3], "ch" + m[2].upper() + ("/sub" + m[1].upper() if m[1] else ""), m[0])
            for m in _CHAPTER.finditer(text)
        ]
        + [(m[1], "s" + m[2].replace("–", "-"), m[0]) for m in _SECTION.finditer(text)]
        + [
            (m[2], "s" + m[1].replace("–", "-"), m[0])
            for m in _LONG_SECTION.finditer(text)
        ]
    )
    if not candidates:
        return {}
    index = _index()
    return {
        label: {
            "heading": index["titles"][t][k],
            "url": f"https://uscode.house.gov/us/usc/{index['release']}/t{t}/"
            + (k + "/" if k.startswith("s") else ""),
        }
        for t, k, label in candidates
        if k in index["titles"].get(t, {})
    }


def heading_context(text):
    return {label: r["heading"] for label, r in official_references(text).items()}
