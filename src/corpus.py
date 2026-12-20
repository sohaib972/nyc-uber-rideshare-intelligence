"""Extract article text and preserve dates without claiming current policy validity.

Raw snapshots remain unchanged. Cleaning decisions are recorded alongside chunks.
"""

import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from html.parser import HTMLParser

from pypdf import PdfReader

VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
SKIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "noscript", "head"}
SKIP_CLASSES = {
    "agencies-about-links",
    "agencies-about-share",
    "agency-header",
    "main-header",
    "language-selector",
    "share",
    "print-event",
    "accordion",
}
ARTICLE_CLASSES = {"about-description", "main-content"}
# This PDF's extracted letters are interleaved by columns and are not readable prose.
# Keep the original document in the archive; do not embed its corrupted extraction.
EXCLUDED_SOURCES = {"tlc_e25b8044358a5eea.pdf": "Interleaved PDF extraction; requires OCR/manual recovery."}


class ArticleParser(HTMLParser):
    """Use balanced element boundaries, rather than slicing at a heading string."""

    def __init__(self, article_only=True):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = []
        self.article_only = article_only
        self.found_article = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set(attrs.get("class", "").split())
        parent_skip = self.stack[-1][1] if self.stack else False
        parent_selected = self.stack[-1][2] if self.stack else False
        selected = parent_selected or bool(classes & ARTICLE_CLASSES) or tag == "main"
        self.found_article |= selected
        skipped = parent_skip or tag in SKIP_TAGS or bool(classes & SKIP_CLASSES)
        skipped |= attrs.get("role") in {"navigation", "banner", "contentinfo"}
        if tag in {"p", "div", "li", "h1", "h2", "h3", "br"} and not skipped:
            self.parts.append("\n")
        if tag not in VOID_TAGS:
            self.stack.append((tag, skipped, selected))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in {"p", "div", "li", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.stack:
            return
        _, skipped, selected = self.stack[-1]
        if not skipped and (selected or not self.article_only):
            self.parts.append(data)


def clean_html(html):
    """Article text from an NYC/MTA page, without navigation, footers or link lists."""
    parser = ArticleParser()
    parser.feed(html)
    if not parser.found_article:
        parser = ArticleParser(article_only=False)
        parser.feed(html)
    lines = []
    seen = set()
    for line in "".join(parser.parts).splitlines():
        line = " ".join(line.split())
        if not line or line in seen:
            continue
        # The remaining download control marks the start of the annual link lists.
        if line.startswith(("Expand All", "Collapse All", "NYC.gov footer", "Directory of City Agencies")):
            break
        if re.fullmatch(r"(Share|Print|Menu|Text-Size|Search|Select)", line):
            continue
        if re.fullmatch(r"(?:Yellow|Green|FHV|High Volume FHV) Trips Data Dictionary", line):
            continue
        if re.match(r"Taxi Zone (?:Map|Lookup Table|Shapefile)", line):
            continue
        seen.add(line)
        lines.append(line)
    return "\n".join(lines)


def notice_date(text):
    """Read an explicit publication date near the notice header, not a policy date."""
    flat = " ".join(text.split())
    header = re.search(r"Industry\s+Notice\s*#?\s*\d{2}\s*[-–]\s*\d+(.{0,180})", flat, re.I)
    if not header:
        return None
    # Most notices print the date after the number; a few print it just before.
    before = flat[max(0, header.start() - 40) : header.start()]
    nearby = header.group(1).split("For Immediate", 1)[0] + " " + before
    numeric = re.search(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", nearby)
    named = re.search(
        r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4})\b",
        nearby,
        re.I,
    )
    try:
        if numeric:
            return datetime.strptime(numeric.group(1), "%m/%d/%Y").date().isoformat()
        if named:
            return datetime.strptime(named.group(1).replace(",", ""), "%B %d %Y").date().isoformat()
    except ValueError:
        pass
    return None


def clean_pdf(text, is_notice):
    """Flatten PDF text; for notices, keep the notice itself and drop letterhead and contacts."""
    text = text or ""
    if is_notice:
        match = re.search(r"Industry\s+Notice\s*#?\s*\d{2}\s*[-–]\s*\d+", text, re.I)
        if match:
            # Remove contact/address letterhead, retaining the dated notice itself.
            text = text[match.start() :]
        text = re.split(r"\b(?:If you have (?:any )?questions|Sincerely\s*,)", text, maxsplit=1, flags=re.I)[
            0
        ]
        text = " ".join(text.split())
        # Most notices repeat the same press block before the title:
        # "For Immediate Release <names, roles, emails> 33 Beaver Street ... NY 10004 NOTICE: ...".
        # It dominated the embedding of every first chunk, so the press block is removed.
        text = re.sub(r"\bFor Immediate Release\b.{0,400}?(?=\bNOTICE\s*:)", "", text, count=1, flags=re.I)
        text = re.sub(r"\bFor Immediate Release\b", "", text, count=1, flags=re.I)
        text = re.sub(r"\S+@\S+\.\w+", "", text)
        text = re.sub(r"\b\d{1,4}\s+Beaver Street\b.{0,40}?\bNY\s+\d{5}\b", "", text, flags=re.I)
    return " ".join(text.split())


def is_withdrawn(text):
    """True when the notice header marks the notice as withdrawn."""
    return bool(re.search(r"Industry\s+Notice\s*#?\s*\d{2}\s*[-–]\s*\d+\s+WITHDRAWN", text or "", re.I))


def build_chunks(directory, base_sources):
    """Clean every source, split it into overlapping chunks and return (chunks, audit)."""
    sources = {
        file: {"title": values[0], "url": values[1], "publication_date": values[2], "snapshot": "2026-12-02"}
        for file, values in base_sources.items()
    }
    manifest = directory / "corpus_manifest.json"
    if manifest.exists():
        for entry in json.loads(manifest.read_text(encoding="utf-8")):
            sources[entry["file"]] = {**entry, "snapshot": entry.get("snapshot", "2026-12-03")}
    rows, decisions, seen_documents, seen_chunks = [], [], set(), set()
    for filename, entry in sources.items():
        path = directory / filename
        if not path.exists():
            continue
        reason = EXCLUDED_SOURCES.get(filename)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in seen_documents:
            reason = "Duplicate source bytes; canonical source retained."
        if reason:
            decisions.append({"file": filename, "decision": "excluded_from_index", "reason": reason})
            continue
        seen_documents.add(digest)
        historical = filename.startswith("tlc_")
        if path.suffix == ".pdf":
            pages = [
                (number + 1, page.extract_text() or "") for number, page in enumerate(PdfReader(path).pages)
            ]
        else:
            pages = [(0, clean_html(path.read_text(encoding="utf-8", errors="replace")))]
        explicit_date = notice_date(pages[0][1]) if historical else None
        status = "withdrawn" if historical and is_withdrawn(pages[0][1]) else "active"
        document_type = (
            "historical_notice"
            if historical
            else ("data_dictionary" if filename.endswith(".pdf") else "reference_page")
        )
        publication_date = explicit_date or entry["publication_date"]
        if publication_date == "See dated original":
            publication_date = "unresolved; consult original"
        count = 0
        for page, raw in pages:
            text = clean_pdf(raw, historical) if path.suffix == ".pdf" else raw
            words = text.split()
            for offset in range(0, len(words), 130):
                piece = " ".join(words[offset : offset + 180])
                if len(piece) < 80:
                    continue
                normalized = " ".join(piece.casefold().split())
                if normalized in seen_chunks:
                    continue
                seen_chunks.add(normalized)
                identifier = hashlib.sha256(f"{filename}:{page}:{offset}:{piece}".encode()).hexdigest()[:24]
                rows.append(
                    {
                        "id": identifier,
                        "text": piece,
                        "metadata": {
                            "title": entry["title"],
                            "url": entry["url"],
                            "publication_date": publication_date,
                            "snapshot": entry["snapshot"],
                            "page": page,
                            "file": filename,
                            "document_type": document_type,
                            "status": status,
                            "applicability": "Historical notice; current applicability not verified"
                            if historical
                            else "Reference snapshot; current applicability not verified",
                            "date_basis": "explicit notice header" if explicit_date else "source metadata",
                        },
                    }
                )
                count += 1
        decisions.append(
            {
                "file": filename,
                "decision": "indexed",
                "chunks": count,
                "document_type": document_type,
                "publication_date": publication_date,
                "status": status,
                "source_sha256": digest,
            }
        )
    audit = {
        "cleaning_version": 2,
        "documents": len({row["metadata"]["file"] for row in rows}),
        "chunks": len(rows),
        "types": dict(Counter(row["document_type"] for row in decisions if row["decision"] == "indexed")),
        "decisions": decisions,
        "method": "Article DOM boundaries, navigation removal, exact duplicate suppression, notice letterhead "
        "and press-contact removal, withdrawn-notice flag; raw sources unchanged.",
    }
    return rows, audit
