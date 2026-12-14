"""lambdas/common/convention_doc.py: AUTO values, document, validation, completion, canonical hash."""
import copy
import json
import re
from decimal import Decimal

import pytest

from support import ROOT
from common import convention_doc as D
from common import enums

SCHEMA = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")
EXPECTED_HASH = "112fae1eaa0d85b1f898008f168ecc1e60b0f9dbb06e95fc1784958721d1f9c6"


def _example():
    """Input, canonical string and hash of section 11.5, read from schema.md itself."""
    part = SCHEMA[SCHEMA.index("### 11.5"):SCHEMA.index("### 11.6")]
    blocks = re.findall(r"```(?:json)?\n(.*?)```", part, re.S)
    hash_value = re.search(r"^([0-9a-f]{64})$", part, re.M).group(1)
    return json.loads(blocks[0]), blocks[1].rstrip("\n"), hash_value


# ------------------------------------------------------------------ parity (schema 11.5)
def test_worked_example_canonical_string_and_hash_byte_for_byte():
    document, canonical, expected = _example()
    assert expected == EXPECTED_HASH
    assert D.canonicalize(document) == canonical
    assert D.canonicalize(document).encode("utf-8") == canonical.encode("utf-8")
    assert D.document_hash(document) == EXPECTED_HASH


def test_worked_example_built_from_a_snapshot_and_values_gives_the_same_hash():
    snapshot = {
        "etab": "E1", "version": Decimal("1"), "createdAt": "2026-01-01T00:00:00Z",
        "header": {"lines": ["Universit\u00e9 de D\u00e9mo"]}, "title": "Convention de stage",
        "sections": [{"id": "s1", "title": "Stagiaire", "fields": [
            {"key": "etab_name", "label": "\u00c9tablissement", "type": "text", "source": "STATIC",
             "value": "  Universit\u00e9 de D\u00e9mo ", "required": False},
            {"key": "student_name", "label": "Nom", "type": "text", "source": "AUTO",
             "binding": "student.fullName"},
            {"key": "student_cin", "label": "CIN", "type": "text", "source": "STUDENT",
             "sensitive": True, "placeholder": "x"}]}],
        "articles": [{"id": "a1", "title": "Article 1", "text": "Texte \u00e0 ins\u00e9rer.\r\nLigne 2"}],
        "signatories": [{"role": "ETU", "label": "L'\u00e9l\u00e8ve", "hint": "Signature"}],
        "footer": {"code": "F-01", "revision": "A", "edition": "2026"},
    }
    values = {"student_name": "Cafe\u0301 Ben Ali"}
    assert D.canonicalize(D.build_document(snapshot, values)) == _example()[1]
    assert D.hash_convention(snapshot, values) == EXPECTED_HASH


def test_canonicalization_rules():
    doc = {"b": "x", "a": ["\u00a0 y\r\nz \u2003", {"d": 1, "c": "\u00e9\u0001/\u007f\"\\"}]}
    assert D.canonicalize(doc) == '{"a":["y\\nz",{"c":"\u00e9\\u0001/\u007f\\"\\\\","d":1}],"b":"x"}'
    assert D.canonicalize({"t": Decimal("1"), "m": None}) == '{"m":"","t":1}'
    assert D.norm("\u0085x\u0085") == "\u0085x\u0085"          # not in the trim set
    assert D.norm("\ufeff\u3000x\u2028") == "x"
    assert D.document_hash({"a": 1}) == D.document_hash({"a": Decimal(1)})


# ------------------------------------------------------------------------ AUTO values
CTX = {
    "student": {"firstName": "Sara", "lastName": "Ben Ali", "email": "sara@pfe.test",
                "department": "INFO", "specialty": "genie-logiciel", "gouvernorat": "Tunis"},
    "company": {"firstName": "Karim", "lastName": "Mansour", "email": "c@e.test",
                "companyName": "Acme"},
    "offer": {"title": "Cloud", "durationWeeks": Decimal("12"), "gouvernorat": "Sfax"},
    "institutionName": "Institut A", "departmentName": "Informatique",
    "specialtyName": "G\u00e9nie logiciel",
}


@pytest.mark.parametrize("binding,expected", [
    ("student.fullName", "Sara Ben Ali"), ("student.firstName", "Sara"),
    ("student.lastName", "Ben Ali"), ("student.email", "sara@pfe.test"),
    ("student.specialty", "G\u00e9nie logiciel"), ("student.department", "Informatique"),
    ("student.gouvernorat", "Tunis"), ("institution.name", "Institut A"),
    ("company.name", "Acme"), ("company.contactName", "Karim Mansour"),
    ("company.email", "c@e.test"), ("offer.title", "Cloud"), ("offer.durationWeeks", "12"),
    ("offer.gouvernorat", "Sfax"), ("offer.workMode", "ONSITE"),
])
def test_resolve_auto_every_binding(binding, expected):
    assert D.resolve_auto(binding, CTX) == expected


def test_resolve_auto_covers_the_contract_and_falls_back():
    assert {b for b in enums.AUTO_BINDING} == {
        "student.fullName", "student.firstName", "student.lastName", "student.email",
        "student.specialty", "student.department", "student.gouvernorat", "institution.name",
        "company.name", "company.contactName", "company.email", "offer.title",
        "offer.durationWeeks", "offer.gouvernorat", "offer.workMode"}
    for binding in enums.AUTO_BINDING:
        assert isinstance(D.resolve_auto(binding, {}), str)
    assert D.resolve_auto("student.department", {"student": {"department": "INFO"}}) == "INFO"
    assert D.resolve_auto("offer.workMode", {"offer": {"workMode": "REMOTE"}}) == "REMOTE"
    with pytest.raises(ValueError):
        D.resolve_auto("student.password", CTX)


# ------------------------------------------------------------------------- field values
@pytest.mark.parametrize("ftype,good,bad", [
    ("text", "Tunis", "a\nb"),
    ("textarea", "ligne 1\nligne 2", "x" * 2001),
    ("email", "a.b@univ.tn", "a@b"),
    ("phone", "+216 71 123 456", "12ab"),
    ("date", "2026-02-28", "2026-02-30"),
    ("number", "12,5", "douze"),
])
def test_validate_field_by_type(ftype, good, bad):
    field = {"type": ftype}
    assert D.validate_field(field, good) is None
    message = D.validate_field(field, bad)
    assert message and isinstance(message, str)


def test_validate_field_empty_clears_and_rejects_bad_input():
    assert D.validate_field({"type": "email"}, "") is None
    assert D.validate_field({"type": "email"}, "  ") is None
    assert D.validate_field({"type": "text"}, "\ud800") is not None
    assert D.validate_field({"type": "text"}, 5) is not None
    assert D.validate_field({"type": "date"}, "20260228") is not None
    assert D.validate_field({"type": "phone"}, "1234567") is not None


# ----------------------------------------------------------------------------- template
def _template():
    seed = __import__("seed")
    return seed.default_template()


def test_seed_template_is_valid_and_has_5_student_and_13_company_required_fields():
    template = _template()
    assert D.validate_template(template) == {}
    completion = D.compute_completion(template, {})
    assert completion["student"] == {"done": 0, "total": 5}
    assert completion["company"] == {"done": 0, "total": 13}
    assert completion["complete"] is False


def _errors(mutate):
    template = _template()
    mutate(template)
    return D.validate_template(template)


def _first_field(t, source=None):
    return next(f for s in t["sections"] for f in s["fields"] if source in (None, f["source"]))


def test_template_rules():
    dup = _errors(lambda t: t["sections"][1]["fields"][0].update(key="orig_name"))
    assert "sections.1.fields.0.key" in dup
    assert "sections.0.fields.0.label" in _errors(lambda t: _first_field(t).update(label=" "))
    assert "sections.0.fields.0.value" in _errors(lambda t: _first_field(t).pop("value"))
    assert "sections.1.fields.0.binding" in _errors(
        lambda t: t["sections"][1]["fields"][0].update(binding="student.password"))
    assert "sections.1.fields.0.binding" in _errors(
        lambda t: t["sections"][1]["fields"][0].pop("binding"))
    assert "sections.0.fields.0.binding" in _errors(
        lambda t: _first_field(t).update(binding="student.email"))
    assert "sections.1.fields.1.value" in _errors(
        lambda t: t["sections"][1]["fields"][1].update(value="x"))
    assert "articles.0.title" in _errors(lambda t: t["articles"][0].update(title=""))
    assert "articles.1.id" in _errors(lambda t: t["articles"][1].update(id="art1"))
    assert "sections.1.id" in _errors(lambda t: t["sections"][1].update(id="etab_origine"))
    assert "signatories" in _errors(lambda t: t["signatories"].pop())
    assert "signatories.0.role" in _errors(lambda t: t["signatories"].reverse())
    assert "title" in _errors(lambda t: t.update(title=""))
    assert "extra" in _errors(lambda t: t.update(extra=1))
    assert "version" in _errors(lambda t: t.update(version=2))


def test_template_needs_a_student_and_a_company_field():
    def only(source):
        def mutate(t):
            for s in t["sections"]:
                s["fields"] = [f for f in s["fields"] if f["source"] != source]
            t["sections"] = [s for s in t["sections"] if s["fields"]]
        return mutate
    assert "sections" in _errors(only("STUDENT"))
    assert "sections" in _errors(only("COMPANY"))


def test_template_limits_and_surrogates():
    def too_many(t):
        t["sections"][0]["fields"] = [
            {"key": f"k{i}", "label": "l", "type": "text", "source": "COMPANY"} for i in range(81)]
    assert "template" in _errors(too_many)
    assert "template" in _errors(lambda t: t["articles"][0].update(text="x" * 20000) or t.update(
        header={"lines": ["y" * 20000] * 6}))
    assert "title" in _errors(lambda t: t.update(title="a\ud800"))
    assert "sections.0.fields.0.key" in _errors(lambda t: _first_field(t).update(key="bad key"))
    assert D.validate_template([]) == {"template": "Objet attendu"}


# ------------------------------------------------------------------------- completion
def test_completion_counts_required_party_fields_only():
    t = _template()
    values = {"company_address": "Rue 1", "student_level": "3e", "student_cin": "123",
              "company_name": "Acme", "orig_name": "ignored"}
    c = D.compute_completion(t, values)
    assert c["student"] == {"done": 1, "total": 5} and c["company"] == {"done": 1, "total": 13}
    full = {f["key"]: "x" for f in D.iter_fields(t) if f["source"] in ("STUDENT", "COMPANY")}
    assert D.compute_completion(t, full)["complete"] is True
    assert D.compute_completion(t, {**full, "student_level": "  "})["complete"] is False
    assert D.missing_required(t, {**full, "start_date": ""}) == ["Date de début"]


def test_build_document_resolves_values_and_ignores_unlisted_attributes():
    t = copy.deepcopy(_template())
    t.update(etab="E", version=3, createdAt="x")
    doc = D.build_document(t, {"company_name": "Acme", "student_cin": "  99 "})
    assert doc["templateVersion"] == 3 and doc["header"]["logoKey"] == ""
    fields = {f["key"]: f for s in doc["sections"] for f in s["fields"]}
    assert fields["company_name"]["value"] == "Acme" and fields["student_level"]["value"] == ""
    assert fields["orig_name"]["value"] == "[Nom de l'\u00e9tablissement]"
    assert set(fields["student_cin"]) == {"key", "label", "type", "source", "value"}
    assert D.hash_convention(t, {"student_cin": "99"}) == D.hash_convention(t, {"student_cin": " 99"})
