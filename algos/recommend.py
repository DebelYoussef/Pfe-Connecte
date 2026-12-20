"""Offer recommendation: pure functions, no AWS, standard library only.

Score (0..100) = share of the offer's required skills that the student has:

    score = 100 * |student skills & offer skills| / |offer skills|

Ties are broken in a fixed order, so the same input always gives the same top 5:
more matched skills, then same gouvernorat as the student, then newest offer, then offerId.
Offers with no common skill (score 0) are never recommended, so the result can hold fewer than 5.
"""
from .similar import normalize_text

TOP_K = 5


def skill_set(values):
    """Normalized set of skills from a str, a list or a set (None and non-strings are ignored)."""
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(n for n in (normalize_text(v) for v in values if isinstance(v, str)) if n)


def offer_skill_set(offer):
    """Skills required by an offer; its keywords when it declares no skill."""
    skills = skill_set(offer.get("skills"))
    return skills or skill_set(offer.get("keywords"))


def skill_score(student_skills, offer_skills):
    """0..100, rounded to 2 decimals; 0 when the student or the offer has no skill."""
    student, required = skill_set(student_skills), skill_set(offer_skills)
    if not student or not required:
        return 0.0
    return round(100 * len(student & required) / len(required), 2)


def top_offers(student, offers, k=TOP_K, exclude=()):
    """Best open offers for a student: [{"rank", "offerId", "score"}], rank starting at 1.

    student  dict with "skills" and optionally "gouvernorat"
    offers   iterable of offer dicts (offerId, status, skills, keywords, gouvernorat, createdAt)
    exclude  offerIds to leave out (for instance the offers the student already applied to)
    Never raises on malformed offers: they are skipped.
    """
    student = student if isinstance(student, dict) else {}
    mine = skill_set(student.get("skills"))
    if not mine or k < 1:
        return []
    region = normalize_text(student.get("gouvernorat") or "")
    skip = set(exclude or ())

    ranked = []
    for offer in offers or []:
        try:
            offer_id = offer.get("offerId")
            if not offer_id or offer_id in skip or offer.get("status") != "OPEN":
                continue
            required = offer_skill_set(offer)
            matched = len(mine & required)
            if not matched:
                continue
            score = round(100 * matched / len(required), 2)
            same_region = bool(region) and normalize_text(offer.get("gouvernorat") or "") == region
            created = offer.get("createdAt") if isinstance(offer.get("createdAt"), str) else ""
            ranked.append((score, matched, same_region, created, str(offer_id)))
        except Exception:
            continue

    # best first on score, matched, region, createdAt; the offerId ascending as the last tie-break
    ranked.sort(key=lambda r: r[4])
    ranked.sort(key=lambda r: (r[0], r[1], r[2], r[3]), reverse=True)
    return [{"rank": i, "offerId": r[4], "score": r[0]} for i, r in enumerate(ranked[:k], 1)]
