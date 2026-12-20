"""Check that every sentence of a generated answer is supported by a cited source.

The local model often writes faithful paraphrases but forgets a citation or puts
the period after "[1]". The earlier check accepted only word-for-word quotes, so
every answer fell back to raw excerpts. This module accepts a sentence when:

* every number and date in it appears in the source (or its publication date);
* every negation ("not", "no", "without", ...) appears in the source;
* every content word appears in the source, after light stemming;
* a sentence about a dataset field (for example ``driver_pay``) is checked against
  that field's own definition in the data dictionary, not the whole chunk, so a
  definition borrowed from a neighbouring field is rejected.

Question words are allowed only when the source chunk never uses them (framing
words such as "event" or "agency"). A substantive word that the source uses
elsewhere, such as "fees" in a ``driver_pay`` answer, must be supported by the
right definition. This is a conservative lexical check, not a semantic
entailment model: it can reject correct paraphrases, and it is meant to.
"""

import re

# Columns of the TLC High Volume FHV trip files. The dictionary defines each one.
DATASET_FIELDS = {
    "hvfhs_license_num",
    "dispatching_base_num",
    "originating_base_num",
    "request_datetime",
    "on_scene_datetime",
    "pickup_datetime",
    "dropoff_datetime",
    "pulocationid",
    "dolocationid",
    "trip_miles",
    "trip_time",
    "base_passenger_fare",
    "tolls",
    "bcf",
    "sales_tax",
    "congestion_surcharge",
    "airport_fee",
    "tips",
    "driver_pay",
    "shared_request_flag",
    "shared_match_flag",
    "access_a_ride_flag",
    "wav_request_flag",
    "wav_match_flag",
    "cbd_congestion_fee",
}
DICTIONARY_FILE = "hvfhs_dictionary.pdf"

NEGATIONS = {
    "not",
    "no",
    "never",
    "without",
    "none",
    "neither",
    "nor",
    "cannot",
    "excluding",
    "except",
    "exclude",
    "excludes",
    "excluded",
}
_SCOPE_END = re.compile(r"\band\b|\bbut\b|[,;.)]")

# Function words and verbs that only frame a definition ("X indicates whether ...").
FILLER = {
    "a",
    "about",
    "after",
    "all",
    "also",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "been",
    "before",
    "being",
    "both",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "each",
    "either",
    "for",
    "from",
    "has",
    "have",
    "how",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "may",
    "more",
    "most",
    "must",
    "of",
    "on",
    "or",
    "other",
    "per",
    "should",
    "so",
    "such",
    "than",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "to",
    "under",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "whom",
    "whose",
    "why",
    "will",
    "with",
    "would",
    "yes",
    "y",
    "n",
    "s",
    "i",
    "e",
    "g",
    "etc",
    "whereas",
    "however",
    "indicates",
    "indicate",
    "indicating",
    "records",
    "record",
    "recorded",
    "shows",
    "show",
    "means",
    "mean",
    "meaning",
    "refers",
    "refer",
    "represents",
    "represent",
    "describes",
    "describe",
    "identifies",
    "identify",
    "contains",
    "contain",
    "field",
    "column",
    "value",
    "whether",
    "definition",
    "defined",
    "define",
    "states",
    "state",
    "according",
    "provided",
    "specifies",
    "specify",
    "measured",
    "measure",
    "given",
    "listed",
    "says",
    "said",
    "set",
    "called",
    "known",
    "flag",
}

# Break after sentence punctuation, and after a citation that is followed by a new sentence.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[])|(?<=\])\s+(?=[A-Z])")
_CITATION = re.compile(r"\[(\d+)\]")
_NUMBER = re.compile(r"\$?\d+(?:[.,/:-]\d+)*%?")
_CLAUSE_BREAK = re.compile(r",?\s+(?:while|whereas|but)\s+|;\s+", re.I)


def words(text):
    """Lower-case word tokens; underscores are kept so field names stay whole."""
    return re.findall(r"[a-z0-9_]+", text.lower().replace("'s", ""))


IRREGULAR = {
    "began": "begin",
    "begun": "begin",
    "paid": "pay",
    "made": "make",
    "took": "take",
    "taken": "take",
    "rose": "rise",
    "risen": "rise",
    "fell": "fall",
    "fallen": "fall",
    "went": "go",
    "gone": "go",
    "got": "get",
    "gave": "give",
    "given": "give",
}


def stem(word):
    """Strip common English suffixes so 'requested' matches 'request'."""
    word = IRREGULAR.get(word, word)
    for suffix in ("ing", "ed", "es", "s", "ly"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def same_root(a, b):
    """Two stems match when equal, or when one is a 4+ letter prefix of the other."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 4 and long_.startswith(short)


_MONTHS = "january february march april may june july august september october november december".split()
_NAMED_DATE = re.compile(r"\b(" + "|".join(_MONTHS) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")


def numbers(text):
    """Numbers, dates, money and percentages, normalised for comparison."""
    return {n.strip(".,").lstrip("$") for n in _NUMBER.findall(text)}


def dates(text):
    """Full dates as YYYY-MM-DD, so 'March 1, 2025' cannot borrow '2025' from elsewhere."""
    found = set()
    for month, day, year in _NAMED_DATE.findall(text):
        found.add(f"{int(year):04d}-{_MONTHS.index(month.lower()) + 1:02d}-{int(day):02d}")
    for month, day, year in _NUMERIC_DATE.findall(text):
        year = int(year) + (2000 if len(year) == 2 else 0)
        found.add(f"{year:04d}-{int(month):02d}-{int(day):02d}")
    found.update(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text))
    return found


def field_definitions(text):
    """Split a data-dictionary chunk into {field: definition text}."""
    # A definition starts where a field name is followed by a capitalised word, a
    # dollar amount or a digit ("tips Total amount ..."). Inside a definition the
    # same word is ordinary text ("before tolls, tips, taxes"), so it is skipped.
    tokens = re.finditer(r"\b([A-Za-z_]+)\b(?=\s+[A-Z$0-9])", text)
    starts = [(m.start(), m.end(), m.group().lower()) for m in tokens if m.group().lower() in DATASET_FIELDS]
    definitions = {}
    for index, (_, end, name) in enumerate(starts):
        stop = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        definitions.setdefault(name, text[end:stop])
    return definitions


def negated_words(text):
    """Stems that a definition places under a negation ('not including tolls or tips')."""
    scoped = set()
    for match in re.finditer(r"\b(" + "|".join(sorted(NEGATIONS)) + r")\b", text, re.I):
        rest = text[match.end() :]
        end = _SCOPE_END.search(rest)
        for word in words(rest[: end.start() if end else len(rest)]):
            if word not in FILLER and not word.startswith("includ"):
                scoped.add(stem(word))
    return scoped


def split_sentences(text):
    """Return [(sentence, [citation numbers])], attaching a bare '[1]' to the sentence before it."""
    pieces = [piece.strip() for piece in _SENTENCE_BREAK.split(text.strip()) if piece.strip()]
    sentences = []
    for piece in pieces:
        citations = _CITATION.findall(piece)
        claim = _CITATION.sub("", piece).strip()
        if not claim.strip(" .") and sentences:
            sentences[-1][1].extend(citations)
            continue
        sentences.append((claim, citations))
    return sentences


def supported_claim(claim, source, question=""):
    """True when one sentence (without its citation) is supported by one source."""
    if source is None:
        return False
    claim = re.sub(r"^(yes|no)\s*,\s*", "", claim.strip(), flags=re.I).strip()
    if not claim:
        return False
    text = source["text"]
    metadata = source.get("metadata", {})
    flat_claim = " ".join(claim.split()).rstrip(".").casefold()
    if flat_claim in " ".join(text.split()).casefold():
        return True

    claim_fields = [w for w in words(claim) if w in DATASET_FIELDS]
    is_dictionary = metadata.get("file") == DICTIONARY_FILE
    if claim_fields and not is_dictionary:
        # Fields are defined only in the data dictionary; other sources cannot support them.
        return False

    publication = str(metadata.get("publication_date", ""))
    if not numbers(claim) <= numbers(text) | numbers(publication):
        return False
    if not dates(claim) <= dates(text) | dates(publication):
        return False

    source_words = set(words(text))
    title_words = set(words(str(metadata.get("title", ""))))
    # Framing words from the question are fine only if the source never uses them.
    source_stems = {stem(w) for w in source_words}
    frame_stems = {
        stem(w) for w in words(question) if not any(same_root(stem(w), known) for known in source_stems)
    }
    definitions = field_definitions(text) if is_dictionary else {}

    subject = None
    for clause in _CLAUSE_BREAK.split(claim):
        clause_words = words(clause)
        clause_fields = [w for w in clause_words if w in DATASET_FIELDS]
        # A clause about a field is checked against that field's definition only.
        # A clause with no field ("it is net of ...") keeps the sentence's last field.
        # Fields named inside the current subject's definition ("excludes tolls and
        # tips") are objects of that definition, not a new subject.
        carried = subject in definitions and all(f in words(definitions[subject]) for f in clause_fields)
        if clause_fields and not carried:
            subject = clause_fields[0]
        if subject and subject not in definitions:
            return False
        reference = definitions[subject] if subject else text
        reference_words = set(words(reference))
        reference_stems = {stem(w) for w in reference_words}
        for other in clause_fields[1:]:
            if other != subject and other not in reference_words:
                return False
        negated = any(w in NEGATIONS for w in clause_words)
        if negated and not reference_words & NEGATIONS:
            return False
        if subject and not negated:
            # "driver_pay includes tips" drops the "not" in "not including ... tips".
            under_negation = negated_words(reference)
            if any(same_root(stem(w), s) for w in clause_words if w not in FILLER for s in under_negation):
                return False
        for word in clause_words:
            if word in NEGATIONS:
                continue
            if word in FILLER or word in DATASET_FIELDS or word.isdigit():
                continue
            if word in title_words or any(same_root(stem(word), f) for f in frame_stems):
                continue
            if not any(same_root(stem(word), known) for known in reference_stems):
                return False
    return True


def check_answer(text, evidence, question=""):
    """Validate a generated answer sentence by sentence.

    Returns (accepted, answer_text). Sentences that cite a source must be supported
    by one of their cited sources. A sentence without a citation is accepted only if
    a retrieved source supports it, and that source's citation is then added, so
    every accepted sentence ends up cited.
    """
    by_number = {source["citation"].strip("[]"): source for source in evidence}
    sentences = split_sentences(text)
    if not sentences:
        return False, text
    output = []
    for claim, citations in sentences:
        if citations:
            if any(number not in by_number for number in citations):
                return False, text
            if not any(supported_claim(claim, by_number[n], question) for n in citations):
                return False, text
            cited = citations
        else:
            supporting = [n for n, source in by_number.items() if supported_claim(claim, source, question)]
            if not supporting:
                return False, text
            cited = supporting[:1]
        output.append(claim + " " + "".join(f"[{n}]" for n in cited))
    return True, " ".join(output)
