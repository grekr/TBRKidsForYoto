"""Books of the Bible, and reading book/chapter references from text.

Used for TBR episode titles ("Day 103 (1 Samuel 18-20; Psalm 11, 59)") and for
audiobook file names or chapter titles ("... - 0003 - Genesis 1").
"""

import re

BOOKS = [
    ("Genesis", 50), ("Exodus", 40), ("Leviticus", 27), ("Numbers", 36),
    ("Deuteronomy", 34), ("Joshua", 24), ("Judges", 21), ("Ruth", 4),
    ("1 Samuel", 31), ("2 Samuel", 24), ("1 Kings", 22), ("2 Kings", 25),
    ("1 Chronicles", 29), ("2 Chronicles", 36), ("Ezra", 10), ("Nehemiah", 13),
    ("Esther", 10), ("Job", 42), ("Psalms", 150), ("Proverbs", 31),
    ("Ecclesiastes", 12), ("Song of Songs", 8), ("Isaiah", 66),
    ("Jeremiah", 52), ("Lamentations", 5), ("Ezekiel", 48), ("Daniel", 12),
    ("Hosea", 14), ("Joel", 3), ("Amos", 9), ("Obadiah", 1), ("Jonah", 4),
    ("Micah", 7), ("Nahum", 3), ("Habakkuk", 3), ("Zephaniah", 3),
    ("Haggai", 2), ("Zechariah", 14), ("Malachi", 4),
    ("Matthew", 28), ("Mark", 16), ("Luke", 24), ("John", 21), ("Acts", 28),
    ("Romans", 16), ("1 Corinthians", 16), ("2 Corinthians", 13),
    ("Galatians", 6), ("Ephesians", 6), ("Philippians", 4), ("Colossians", 4),
    ("1 Thessalonians", 5), ("2 Thessalonians", 3), ("1 Timothy", 6),
    ("2 Timothy", 4), ("Titus", 3), ("Philemon", 1), ("Hebrews", 13),
    ("James", 5), ("1 Peter", 5), ("2 Peter", 3), ("1 John", 5),
    ("2 John", 1), ("3 John", 1), ("Jude", 1), ("Revelation", 22),
]
CHAPTERS = dict(BOOKS)


BOOK_ORDER = {name: i for i, (name, _) in enumerate(BOOKS)}

EXTRA_ALIASES = {
    "Psalms": ["psalm", "psalms", "ps"],
    "Song of Songs": ["song of songs", "song of solomon", "songs", "canticles", "song"],
    "Revelation": ["revelation", "revelations"],
    "Philippians": ["philippians", "phillipians"],
}
NUM_PREFIX = {"1": ["1", "1st", "first", "i"], "2": ["2", "2nd", "second", "ii"],
              "3": ["3", "3rd", "third", "iii"]}


def build_aliases():
    alias = {}
    for name, _ in BOOKS:
        forms = EXTRA_ALIASES.get(name, [name.lower()])
        m = re.match(r"([123]) (.+)", name)
        if m:
            n, base = m.groups()
            forms = [f"{p} {base.lower()}" for p in NUM_PREFIX[n]] + \
                    [f"{p}{base.lower()}" for p in NUM_PREFIX[n][:2]]
        for f in forms:
            alias[f] = name
    # longest first so "1 john" wins over "john", "song of songs" over "song"
    return sorted(alias.items(), key=lambda kv: -len(kv[0]))


ALIASES = build_aliases()


def norm(text):
    text = text.replace("\u2013", "-").replace("\u2014", "-").lower()
    text = re.sub(r"[_.,()\[\]{}'\"]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# --------------------------------------------------------------------------
# Passage parsing  ("Genesis 1-3", "Psalms 73, 77-78; Job 3", "2 Samuel 5:11-25")
# --------------------------------------------------------------------------
SPEC_RE = re.compile(r"^(\d+)(?::(\d+))?(?:\s*-\s*(\d+)(?::(\d+))?)?")


def parse_spec(spec):
    """Return (first_chapter, last_chapter, partial) or None."""
    m = SPEC_RE.match(spec.strip())
    if not m:
        return None
    c1, v1, x2, v2 = m.groups()
    start = int(c1)
    partial = v1 is not None or v2 is not None
    if x2 is None:
        end = start
    elif v1 is not None and v2 is None:   # 5:11-25  -> verse range in ch 5
        end = start
    else:
        end = int(x2)
    return start, max(start, end), partial


def parse_passage(passage):
    """'Genesis 1-3; Job 1' -> ([(book, ch), ...], partial_flag, problems)"""
    text = passage.replace("\u2013", "-").replace("\u2014", "-")
    parts = re.split(r"\s*(?:;|,|&|\band\b)\s*", text)
    chapters, partial, problems = [], False, []
    book = None
    for part in parts:
        part = part.strip()
        if not part:
            continue
        low = norm(part)
        matched = None
        for a, canon in ALIASES:
            if low == a or low.startswith(a + " ") or (
                    re.match(re.escape(a) + r"\d", low) and a[-1].isalpha()):
                matched = (a, canon)
                break
        if matched:
            book = matched[1]
            spec = low[len(matched[0]):].strip()
        elif book and re.match(r"^\d", low):
            spec = low
        else:
            problems.append(part)
            continue
        if not spec:
            if CHAPTERS[book] != 1:
                problems.append(part)      # e.g. "Matthew" with no chapter
                continue
            rng = (1, 1, False)
        else:
            rng = parse_spec(spec)
            if not rng:
                problems.append(part)
                continue
        s, e, p = rng
        partial |= p
        for ch in range(s, min(e, CHAPTERS[book]) + 1):
            if (book, ch) not in chapters:
                chapters.append((book, ch))
    return chapters, partial, problems


# --------------------------------------------------------------------------
# Indexing the Bible audio files
# --------------------------------------------------------------------------
def find_book_and_chapters(label):
    """Find a book name + chapter (or range) inside a file/chapter title."""
    tail = re.search(r"\s-\s\d{3,5}\s-\s(.+)$", label)
    if tail:                       # Libation: "<long book title> - 0003 - Genesis 1"
        label = tail.group(1)
    low = " " + norm(label) + " "
    best = None
    for a, canon in ALIASES:          # longest alias first, so first hit wins
        if a in ("ps", "song"):       # too ambiguous inside free text
            continue
        m = re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z])", low)
        if m:
            best = (canon, m.end())
            break
    if not best:
        return None
    book, pos = best
    rest = low[pos:]
    m = re.match(r"[\s\-:#]*(?:chapter|chap|ch)?[\s\-:#]*(\d{1,3})"
                 r"(?:\s*(?:-|to|thru|through|and|&)\s*(\d{1,3}))?(?!\d)", rest)
    if m:
        s = int(m.group(1))
        e = int(m.group(2)) if m.group(2) else s
        if 1 <= s <= CHAPTERS[book]:
            return book, s, min(max(s, e), CHAPTERS[book])
        return None
    if CHAPTERS[book] == 1:
        return book, 1, 1
    return book, None, None   # book named but no chapter (intro, whole book...)
