"""algos/similar.py: normalization, Jaccard, find_similar, and the threshold on labeled pairs."""
import itertools

import pytest

from algos import similar as S
from similar_pairs import PAIRS


# ------------------------------------------------------------ normalization
def test_normalize_text_lowercase_accents_punctuation():
    assert S.normalize_text("  Réseaux, SÉCURITÉ !! (Wi-Fi) ") == "reseaux securite wi fi"


def test_normalize_text_keeps_tech_names():
    assert S.tokenize("C++ et C# avec .NET et Node.js, CI/CD") == {
        "cpp", "csharp", "dotnet", "nodejs", "cicd"}


@pytest.mark.parametrize("value", [None, 12, ["a"], {"a": 1}, b"bytes"])
def test_normalize_text_non_string_is_empty(value):
    assert S.normalize_text(value) == ""
    assert S.tokenize(value) == frozenset()


def test_tokenize_drops_french_and_english_stopwords_and_domain_words():
    tokens = S.tokenize("Le stage de fin d'études: the project for a platform using Python")
    assert tokens == {"platform", "python"}


def test_tokenize_stems_plurals_only():
    assert S.tokenize("services réseaux classes") == {"service", "reseau", "classe"}
    assert S.stem("bus") == "bus"      # 3 letters or fewer: left alone
    assert S.stem("class") == "class"  # double s: not a plural


def test_stem_keeps_tech_names():
    assert S.tokenize("Kubernetes Node.js PostgreSQL Jenkins") == {
        "kubernetes", "nodejs", "postgresql", "jenkins"}


def test_tokenize_accents_do_not_matter():
    assert S.tokenize("Détection Réseaux") == S.tokenize("detection reseaux")


def test_tokenize_empty_text():
    assert S.tokenize("") == frozenset()
    assert S.tokenize("   ...  ") == frozenset()
    assert S.tokenize("le la de") == frozenset()


# ------------------------------------------------------------------ jaccard
def test_jaccard_values():
    assert S.jaccard({"a", "b"}, {"a", "b"}) == 1.0
    assert S.jaccard({"a", "b"}, {"c"}) == 0.0
    assert S.jaccard({"a", "b", "c"}, {"b", "c", "d"}) == pytest.approx(0.5)


def test_jaccard_is_symmetric_and_empty_is_zero():
    assert S.jaccard({"a", "b"}, {"b", "c"}) == S.jaccard({"b", "c"}, {"a", "b"})
    assert S.jaccard(set(), set()) == 0.0
    assert S.jaccard(set(), {"a"}) == 0.0


# -------------------------------------------------------------- find_similar
def subject(sid, title, description="", **extra):
    return {"subjectId": sid, "title": title, "description": description, **extra}


OFFER = {"title": "Chatbot de support client", "description": "Assistant pour répondre aux clients"}


def test_find_similar_returns_matching_subject_with_score():
    found = S.find_similar(OFFER, [subject("s1", "Chatbot pour le support client",
                                           "Assistant pour répondre aux clients")])
    assert found == [{"subjectId": "s1", "score": 1.0}]


def test_find_similar_ignores_subjects_below_threshold():
    assert S.find_similar(OFFER, [subject("s1", "Supervision réseau", "Zabbix")]) == []


def test_find_similar_threshold_is_inclusive_and_overridable():
    pair = subject("s1", "chatbot support client")   # offer has more tokens: score below 1
    score = S.similarity(OFFER, pair)
    assert 0 < score < 1
    assert S.find_similar(OFFER, [pair], threshold=score)[0]["subjectId"] == "s1"
    assert S.find_similar(OFFER, [pair], threshold=min(score + 0.01, 1.0)) == []


def test_find_similar_sorted_by_score_then_subject_id_and_limited():
    subjects = [subject(f"s{i}", "Chatbot support client", "Assistant pour répondre aux clients")
                for i in (3, 1, 2)]
    subjects.append(subject("best", "Chatbot de support client", "Assistant pour répondre aux clients"))
    subjects.append(subject("weaker", "Chatbot support client", ""))
    found = S.find_similar(OFFER, subjects, threshold=0.1, limit=4)
    assert [f["subjectId"] for f in found] == ["best", "s1", "s2", "s3"]


def test_find_similar_is_deterministic_whatever_the_input_order():
    subjects = [subject(f"s{i}", "Chatbot support client " + "x" * (i % 2)) for i in range(6)]
    results = {tuple(f["subjectId"] for f in S.find_similar(OFFER, list(p), threshold=0.1))
               for p in itertools.islice(itertools.permutations(subjects), 50)}
    assert len(results) == 1


def test_find_similar_empty_offer_or_archive():
    assert S.find_similar({"title": "", "description": ""}, [subject("s1", "Chatbot")]) == []
    assert S.find_similar({}, [subject("s1", "Chatbot")]) == []
    assert S.find_similar("", [subject("s1", "Chatbot")]) == []
    assert S.find_similar(OFFER, []) == []
    assert S.find_similar(OFFER, None) == []


def test_find_similar_accepts_plain_text_and_sets():
    sub = subject("s1", "Chatbot", tokens={"support", "client"}, keywords={"chatbot"})
    assert S.find_similar("Chatbot support client", [sub], threshold=0.5)[0]["subjectId"] == "s1"


def test_find_similar_never_raises_on_bad_input():
    bad_subjects = [None, 5, "text", {}, {"subjectId": None, "title": "chatbot support client"},
                    {"subjectId": "s", "title": 42, "tokens": 7}, subject("ok", "Chatbot support client")]
    found = S.find_similar(OFFER, bad_subjects, threshold=0.1)
    assert [f["subjectId"] for f in found] == ["ok"]
    assert S.find_similar(object(), bad_subjects) == []
    assert S.find_similar(OFFER, object()) == []

    def broken():
        yield subject("s1", "Chatbot support client")
        raise RuntimeError("read error")
    assert S.find_similar(OFFER, broken(), threshold=0.1) == []


def test_find_similar_scores_are_rounded_to_two_decimals():
    found = S.find_similar({"title": "alpha beta gamma"}, [subject("s", "alpha beta delta")],
                           threshold=0.1)
    assert found == [{"subjectId": "s", "score": 0.5}]
    found = S.find_similar({"title": "alpha beta gamma delta epsilon zeta eta"},
                           [subject("s", "alpha beta gamma delta epsilon zeta theta")], threshold=0.1)
    assert found[0]["score"] == round(found[0]["score"], 2) == 0.75


def test_subject_stored_tokens_use_the_same_pipeline():
    # tokens saved by the seed may hold stopwords or accents: they are normalized again
    sub = subject("s1", "", tokens={"de", "Santé", "mobile"})
    assert S.subject_tokens(sub) == {"sante", "mobile"}


# ------------------------------------------------------- threshold evaluation
def _scores():
    out = []
    for (ot, od), (st, sd), label in PAIRS:
        score = S.jaccard(S.offer_tokens({"title": ot, "description": od}),
                          S.subject_tokens({"title": st, "description": sd}))
        out.append((score, label))
    return out


def _metrics(scores, threshold):
    tp = sum(1 for s, y in scores if y and s >= threshold)
    fp = sum(1 for s, y in scores if not y and s >= threshold)
    fn = sum(1 for s, y in scores if y and s < threshold)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def test_evaluation_set_is_balanced_and_unique():
    assert len(PAIRS) == 40
    assert sum(1 for *_, label in PAIRS if label) == 20
    assert len({(o, s) for o, s, _ in PAIRS}) == 40


def test_threshold_precision_and_recall_on_labeled_pairs(capsys):
    scores = _scores()
    precision, recall, f1 = _metrics(scores, S.SIMILARITY_THRESHOLD)
    sweep = {round(t / 100, 2): _metrics(scores, t / 100)[2] for t in range(5, 80)}
    best = max(sweep.values())
    with capsys.disabled():
        print(f"\nthreshold={S.SIMILARITY_THRESHOLD} precision={precision:.2f} "
              f"recall={recall:.2f} f1={f1:.2f} (best f1 over the sweep: {best:.2f})")
    # a warning list: missing a duplicate costs more than a needless warning, so recall first
    assert recall >= 0.90
    assert precision >= 0.80
    assert f1 >= best - 0.10


def test_threshold_sits_on_a_stable_plateau():
    scores = _scores()
    base = _metrics(scores, S.SIMILARITY_THRESHOLD)[2]
    for delta in (-0.04, 0.04):
        assert abs(_metrics(scores, S.SIMILARITY_THRESHOLD + delta)[2] - base) <= 0.10


def test_known_miss_translation_is_not_detected():
    # Jaccard compares words: an English offer and a French subject with no shared stem score 0.
    # The labeled set keeps this pair on purpose (recall below 100 percent is expected).
    misses = [(o, s) for (o, s, label), (score, _) in zip(PAIRS, _scores())
              if label and score < S.SIMILARITY_THRESHOLD]
    assert len(misses) <= 1
