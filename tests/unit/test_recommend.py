"""algos/recommend.py: skill-overlap score and deterministic top 5."""
import random

import pytest

from algos import recommend as R


def offer(oid, skills, **extra):
    return {"offerId": oid, "status": "OPEN", "skills": skills, **extra}


# --------------------------------------------------------------- skill_score
def test_skill_score_is_the_share_of_required_skills_the_student_has():
    assert R.skill_score({"python", "aws"}, {"python", "aws"}) == 100.0
    assert R.skill_score({"python"}, {"python", "aws"}) == 50.0
    assert R.skill_score({"python", "java", "sql"}, {"python"}) == 100.0
    assert R.skill_score({"python"}, {"python", "aws", "docker"}) == pytest.approx(33.33)


def test_skill_score_no_overlap_or_empty_is_zero():
    assert R.skill_score({"java"}, {"python"}) == 0.0
    assert R.skill_score(set(), {"python"}) == 0.0
    assert R.skill_score({"python"}, set()) == 0.0
    assert R.skill_score(None, None) == 0.0
    assert R.skill_score([], []) == 0.0


def test_skill_score_normalizes_case_accents_and_spaces():
    assert R.skill_score(["Python", "Machine  Learning"], ["python", "machine learning"]) == 100.0
    assert R.skill_score(["Réseaux"], ["reseaux"]) == 100.0
    assert R.skill_score(["C++"], ["cpp"]) == 100.0


def test_skill_score_ignores_non_string_values():
    assert R.skill_score(["python", None, 3], ["python", 5]) == 100.0
    assert R.skill_set(42) == frozenset()
    assert R.skill_set("Python") == {"python"}


def test_skill_score_stays_between_0_and_100():
    for _ in range(50):
        pool = list("abcdefghij")
        a = random.sample(pool, random.randint(0, 10))
        b = random.sample(pool, random.randint(0, 10))
        assert 0 <= R.skill_score(a, b) <= 100


# ----------------------------------------------------------------- top_offers
def test_top_offers_ranks_by_score_and_starts_at_one():
    offers = [offer("low", ["python", "aws", "docker", "sql"]), offer("high", ["python"]),
              offer("mid", ["python", "aws"])]
    top = R.top_offers({"skills": ["python"]}, offers)
    assert top == [{"rank": 1, "offerId": "high", "score": 100.0},
                   {"rank": 2, "offerId": "mid", "score": 50.0},
                   {"rank": 3, "offerId": "low", "score": 25.0}]


def test_top_offers_keeps_five_at_most():
    offers = [offer(f"o{i}", ["python", f"x{i}"]) for i in range(12)]
    top = R.top_offers({"skills": ["python"]}, offers)
    assert len(top) == 5 and [t["rank"] for t in top] == [1, 2, 3, 4, 5]


def test_top_offers_fewer_than_five_when_few_match_and_zero_is_never_recommended():
    offers = [offer("a", ["python"]), offer("b", ["java"]), offer("c", [])]
    assert [t["offerId"] for t in R.top_offers({"skills": ["python"]}, offers)] == ["a"]


def test_top_offers_only_open_offers():
    offers = [offer("a", ["python"], status="CLOSED"), offer("b", ["python"], status="FILLED"),
              {"offerId": "c", "skills": ["python"]}, offer("d", ["python"])]
    assert [t["offerId"] for t in R.top_offers({"skills": ["python"]}, offers)] == ["d"]


def test_top_offers_excludes_given_offer_ids():
    offers = [offer("a", ["python"]), offer("b", ["python"])]
    assert [t["offerId"] for t in R.top_offers({"skills": ["python"]}, offers, exclude=["a"])] == ["b"]


def test_top_offers_empty_skills_or_empty_offers():
    assert R.top_offers({"skills": []}, [offer("a", ["python"])]) == []
    assert R.top_offers({}, [offer("a", ["python"])]) == []
    assert R.top_offers(None, [offer("a", ["python"])]) == []
    assert R.top_offers({"skills": ["python"]}, []) == []
    assert R.top_offers({"skills": ["python"]}, None) == []
    assert R.top_offers({"skills": ["python"]}, [offer("a", ["python"])], k=0) == []


def test_top_offers_uses_keywords_when_the_offer_has_no_skills():
    offers = [{"offerId": "a", "status": "OPEN", "keywords": ["python"]}]
    assert R.top_offers({"skills": ["python"]}, offers)[0]["score"] == 100.0


def test_ties_more_matched_skills_first():
    # same share (50 percent) but 2 matched skills against 1
    offers = [offer("one", ["python", "aws"]), offer("two", ["python", "java", "aws", "sql"])]
    top = R.top_offers({"skills": ["python", "java"]}, offers)
    assert [t["score"] for t in top] == [50.0, 50.0]
    assert [t["offerId"] for t in top] == ["two", "one"]


def test_ties_same_region_then_newest_then_offer_id():
    base = {"skills": ["python"]}
    offers = [
        offer("c", ["python"], gouvernorat="Sfax", createdAt="2026-09-02T00:00:00Z"),
        offer("b", ["python"], gouvernorat="Tunis", createdAt="2026-09-01T00:00:00Z"),
        offer("a", ["python"], gouvernorat="Tunis", createdAt="2026-09-01T00:00:00Z"),
        offer("d", ["python"], gouvernorat="Sfax", createdAt="2026-09-03T00:00:00Z"),
    ]
    top = R.top_offers({**base, "gouvernorat": "tunis"}, offers)
    # Tunis first (a before b: offerId), then Sfax newest first
    assert [t["offerId"] for t in top] == ["a", "b", "d", "c"]
    top = R.top_offers(base, offers)  # no region: newest first, then offerId
    assert [t["offerId"] for t in top] == ["d", "c", "a", "b"]


def test_top_offers_is_deterministic_whatever_the_input_order():
    offers = [offer(f"o{i}", ["python", "aws"][: 1 + i % 2], createdAt=f"2026-09-0{1 + i % 3}")
              for i in range(9)]
    expected = R.top_offers({"skills": ["python"]}, offers)
    for seed in range(20):
        shuffled = offers[:]
        random.Random(seed).shuffle(shuffled)
        assert R.top_offers({"skills": ["python"]}, shuffled) == expected


def test_top_offers_skips_malformed_offers_without_raising():
    offers = [None, 5, "x", {}, {"offerId": "x"}, {"offerId": "y", "status": "OPEN", "skills": 3},
              {"offerId": "z", "status": "OPEN", "skills": ["python"], "createdAt": 5},
              offer("ok", ["python"])]
    top = R.top_offers({"skills": ["python"]}, offers)
    assert [t["offerId"] for t in top] == ["ok", "z"]  # equal score: offerId ascending


def test_top_offers_accepts_dynamodb_style_sets():
    offers = [offer("a", frozenset({"python", "aws"}))]
    assert R.top_offers({"skills": {"python"}}, offers) == [{"rank": 1, "offerId": "a", "score": 50.0}]
