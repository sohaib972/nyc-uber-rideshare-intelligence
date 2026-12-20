"""Snapshot topical English-language TLC source documents and their provenance."""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = ROOT / "data/documents"
SITE = "https://www.nyc.gov/site/tlc/about/"
INDEXES = (
    "industry-notices.page",
    "industry-notices-archives.page",
    "commissioner%27s-corner-archives.page",
    "tlc-rules.page",
)
TOPIC = re.compile(
    r"driver pay|minimum pay|congestion|toll|surcharge|fare|tipping|commission|"
    r"trip records?|trip data|data dictionary|dispatch|accessib|wheelchair|"
    r"\bFHV\b|for.hire|airport|driver fatigue|utilization|electric vehicle",
    re.I,
)
EXCLUDE = re.compile(
    r"withdrawn|espa.ol|chinese|translated|arabic|bengali|spanish|russian|"
    r"medallions selected|lottery|drawing|list of medallions|surcharge payment dates",
    re.I,
)


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.context = []
        self.anchor = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "li", "h2", "h3", "h4"}:
            self.context = []
        if tag == "a":
            self.anchor = dict(attrs).get("href")

    def handle_data(self, data):
        self.context.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor:
            self.links.append((self.anchor, " ".join(" ".join(self.context).split())))
            self.anchor = None


def fetch(url):
    """Download one official page or PDF."""
    with urlopen(Request(url, headers={"User-Agent": "NYC-Rideshare-Research/1.0"}), timeout=35) as response:
        return response.read(20 * 1024 * 1024)


def snapshot(candidate):
    """Download a candidate notice PDF (or reuse the saved copy) and keep it only if its text is readable."""
    url, title = candidate
    file_name = "tlc_" + hashlib.sha256(url.encode()).hexdigest()[:16] + ".pdf"
    path = DOCUMENTS / file_name
    try:
        data = path.read_bytes() if path.exists() else fetch(url)
        if not data.startswith(b"%PDF"):
            return None
        from io import BytesIO

        pages = PdfReader(BytesIO(data)).pages
        first_page = pages[0].extract_text() or ""
        if len(first_page.split()) < 45:
            return None
        path.write_bytes(data)
    except Exception as error:
        print(f"Skipped {url}: {error}", flush=True)
        return None
    return {
        "file": file_name,
        "title": title,
        "url": url,
        "publication_date": "See dated original",
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def main():
    """Fetch the listed official sources and update the corpus manifest."""
    candidates = {}
    for index in INDEXES:
        parser = Links()
        parser.feed(fetch(SITE + index).decode("utf-8", "replace"))
        for href, title in parser.links:
            url = urljoin(SITE + index, href).split("#", 1)[0]
            if (
                urlsplit(url).hostname in {"www.nyc.gov", "nyc.gov", "www1.nyc.gov"}
                and urlsplit(url).path.lower().endswith(".pdf")
                and TOPIC.search(title)
                and not EXCLUDE.search(title + " " + href)
            ):
                candidates.setdefault(url, title)
    snapshot_records = []
    seen_hashes = set()
    candidates = list(candidates.items())
    with ThreadPoolExecutor(max_workers=8) as pool:
        for start in range(0, len(candidates), 16):
            if len(snapshot_records) >= 60:
                break
            for record in pool.map(snapshot, candidates[start : start + 16]):
                if record and record["sha256"] not in seen_hashes:
                    snapshot_records.append(record)
                    seen_hashes.add(record["sha256"])
    snapshot_records = snapshot_records[:60]
    (DOCUMENTS / "corpus_manifest.json").write_text(json.dumps(snapshot_records, indent=2), encoding="utf-8")
    print(f"{len(snapshot_records)} distinct TLC PDFs with extractable text")
    if len(snapshot_records) < 50:
        raise SystemExit("Corpus target of 50 source PDFs was not reached.")


if __name__ == "__main__":
    main()
