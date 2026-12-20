"""Similar-subject detection: pure functions, no AWS, standard library only.

A new offer is compared with the archived subjects (Jaccard similarity over normalized tokens).
The result is a warning list stored in Offer.similar: it never blocks the publication.

    tokens = tokenize("Plateforme de e-commerce en Python")   # frozenset of normalized stems
    find_similar(offer, archived_subjects)                    # [{"subjectId": ..., "score": 0.42}]
"""
import re
import unicodedata

# Jaccard score (0..1) from which an archived subject is reported as similar.
# Verified on the labeled pairs of tests/unit/similar_pairs.py (see test_similar.py).
SIMILARITY_THRESHOLD = 0.30
MAX_SIMILAR = 5

_STOPWORDS_FR = """
a au aux avec ce ces cet cette dans de des du elle elles en entre et il ils je la le les leur
leurs lui ma mais me mes moi mon ne nos notre nous on ou par pas pour qu que qui sa se ses si
son sur ta te tes toi ton tu un une vos votre vous c d j l m n s t y est sont etre avoir fait
faire peut ainsi aussi comme donc dont lors puis sans sous tout tous tres plus moins afin
"""
_STOPWORDS_EN = """
a an and are as at be been but by for from has have had he her his i in into is it its me my of
on or our she so than that the their them then there these they this those to us was we were
what when where which who will with you your using use used based can also all any more most
"""
# Words that appear in almost every internship subject: they would inflate every similarity.
_STOPWORDS_DOMAIN = """
stage stages pfe projet projets sujet sujets etude etudes fin internship project projects
thesis subject student etudiant etudiants mise place realisation
"""
STOPWORDS = frozenset((_STOPWORDS_FR + _STOPWORDS_EN + _STOPWORDS_DOMAIN).split())

# Tech names that punctuation stripping would destroy.
_SPECIAL = (("c++", " cpp "), ("c#", " csharp "), (".net", " dotnet "),
            ("node.js", " nodejs "), ("ci/cd", " cicd "))
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def strip_accents(text):
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def normalize_text(text):
    """Lowercase, no accents, no punctuation, single spaces. Never raises."""
    if not isinstance(text, str):
        return ""
    text = strip_accents(text.lower())
    for raw, repl in _SPECIAL:
        text = text.replace(raw, repl)
    return _NON_ALNUM.sub(" ", text).strip()


# Tech names that end with an "s" which is not a plural.
_NO_STEM = frozenset({"kubernetes", "postgres", "redis", "jenkins", "analytics", "https"})


def stem(word):
    """Very light stemming: plurals only (services -> service, reseaux -> reseau)."""
    if word in _NO_STEM or word.endswith("js"):
        return word
    if len(word) > 4 and word.endswith("eaux"):
        return word[:-1]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text):
    """Set of normalized stems: no stopwords, no 1-character tokens."""
    out = set()
    for word in normalize_text(text).split():
        if len(word) < 2 or word in STOPWORDS:
            continue
        word = stem(word)
        if len(word) >= 2 and word not in STOPWORDS:
            out.add(word)
    return frozenset(out)


def jaccard(a, b):
    """|a & b| / |a | b|; 0.0 when either set is empty (two empty texts are not 'similar')."""
    a, b = frozenset(a), frozenset(b)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _texts(value):
    """Strings found in a str, an iterable of str (set, list) or None."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set, frozenset)):
        return [v for v in value if isinstance(v, str)]
    return []


def offer_tokens(offer):
    """Tokens of an offer (dict or plain text): title, description, keywords and skills."""
    if isinstance(offer, str):
        return tokenize(offer)
    if not isinstance(offer, dict):
        return frozenset()
    fields = ("title", "description", "keywords", "skills")
    parts = []
    for field in fields:
        parts.extend(sorted(_texts(offer.get(field))) if field in ("keywords", "skills")
                     else _texts(offer.get(field)))
    return tokenize(" ".join(parts))


def subject_tokens(subject):
    """Tokens of an archived subject. The stored `tokens` and `keywords` go through the same
    pipeline as the new offer, so seeds or older items cannot skew the comparison."""
    if not isinstance(subject, dict):
        return frozenset()
    parts = []
    for field in ("title", "description"):
        parts.extend(_texts(subject.get(field)))
    for field in ("tokens", "keywords"):
        parts.extend(sorted(_texts(subject.get(field))))
    return tokenize(" ".join(parts))


def similarity(offer, subject):
    """Jaccard score (0..1) between a new offer and an archived subject."""
    return jaccard(offer_tokens(offer), subject_tokens(subject))


def find_similar(offer, subjects, threshold=SIMILARITY_THRESHOLD, limit=MAX_SIMILAR):
    """Archived subjects whose score reaches the threshold: [{"subjectId", "score"}].

    Best first; ties broken by subjectId so the result is deterministic. Score rounded to 2
    decimals. A warning only: this function never raises and an unreadable subject is skipped.
    """
    try:
        wanted = offer_tokens(offer)
        if not wanted:
            return []
        found = []
        for subject in subjects or []:
            try:
                subject_id = subject.get("subjectId")
                score = jaccard(wanted, subject_tokens(subject))
            except Exception:
                continue
            if subject_id and score > 0 and score >= threshold:
                found.append((score, str(subject_id)))
        found.sort(key=lambda pair: (-pair[0], pair[1]))
        return [{"subjectId": sid, "score": round(score, 2)} for score, sid in found[:limit]]
    except Exception:
        return []
