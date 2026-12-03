"""Rebuild the offline U.S. Code heading index from an OLRC release point.

Only titles of provisions, never substantive rules or notes, enter the index.
Run from the backend root. No runtime network access is needed.
"""

import gzip
import json
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import urlopen

RELEASE = "119-120"


class Headings(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchor = None
        self.rows = {}
        self.parents = []

    def handle_starttag(self, tag, attrs):
        if tag == "section":
            self.parents.append(None)
        if tag == "a":
            self.anchor = (dict(attrs).get("href", ""), [])

    def handle_data(self, data):
        if self.anchor:
            self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if tag == "section" and self.parents:
            self.parents.pop()
        if tag != "a" or self.anchor is None:
            return
        href, parts = self.anchor
        self.anchor = None
        label = " ".join("".join(parts).replace("\u2060", "").split())
        if "—" not in label:
            return
        name = label.split("—", 1)[1].strip()
        if name.lower().startswith(("repealed", "omitted", "transferred")):
            return
        if m := re.search(
            r"(?:^|-)chapter([0-9]+[A-Za-z]*)(?:-subchapter([IVXLC]+))?-front\.html$",
            href,
        ):
            key = "ch" + m[1] + ("/sub" + m[2] if m[2] else "")
            if self.parents:
                self.parents[-1] = name
        elif re.fullmatch(r"s[0-9][a-zA-Z0-9-]*/", href):
            key = href[:-1]
            parent = next((p for p in self.parents if p), None)
            if parent:
                name = f"{parent}: {name}"
        else:
            return
        if key in self.rows and self.rows[key] != name:
            name = None  # ambiguous labels cannot supply a meaning
        self.rows[key] = name


def fetch(title):
    url = f"https://uscode.house.gov/us/usc/{RELEASE}/t{title}/"
    with urlopen(url, timeout=45) as response:
        parser = Headings()
        parser.feed(response.read().decode("utf-8"))
    if not parser.rows:
        raise ValueError(f"No headings parsed: {url}")
    return str(title), {k: v for k, v in parser.rows.items() if v}


if __name__ == "__main__":
    # Title 53 is reserved.
    with ThreadPoolExecutor(max_workers=3) as pool:
        index = dict(pool.map(fetch, [*range(1, 53), 54]))
    data = json.dumps(
        {"release": RELEASE, "titles": index},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    Path("apps/legislation/enhancements/usc_headings.json.gz").write_bytes(
        gzip.compress(data, mtime=0)
    )
