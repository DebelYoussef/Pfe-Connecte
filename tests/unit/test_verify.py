"""verify Lambda: GET /v1/verify/{id}, public."""
import json
import uuid

import pytest

from support import (COMPANY, RESP, STUDENT, approved_convention, call, conventions_call,
                     handler_module, new_filled_convention, read_item, sign_as, stack,  # noqa: F401
                     table_of, STUDENT_VALUES, COMPANY_VALUES)

ROUTE = "GET /v1/verify/{id}"
ALLOWED = {"verified", "message", "shortRef", "approvedAt", "etab"}
NEGATIVE = {"verified": False, "message": "Convention non vérifiée : aucune convention approuvée "
                                          "ne correspond à ce code."}


@pytest.fixture
def verify(stack):
    module = handler_module("verify")
    module._hits.clear()
    yield module
    module._hits.clear()


def check(module, convention_id, ip="10.0.0.1"):
    return call(module, ROUTE, path={"id": convention_id}, ip=ip)  # no token: the route is public


def test_an_approved_convention_returns_exactly_the_allowed_keys(verify):
    cid = approved_convention()
    item = read_item("conventions", conventionId=cid)
    status, body = check(verify, cid)
    assert status == 200
    assert set(body) == ALLOWED
    assert body == {"verified": True, "message": "Convention vérifiée et validée",
                    "shortRef": item["shortRef"], "approvedAt": item["approvedAt"],
                    "etab": "Institut A"}  # the institution NAME, not the id


def test_nothing_private_is_in_any_response(verify):
    cid = approved_convention()
    item = read_item("conventions", conventionId=cid)
    secrets = [*STUDENT_VALUES.values(), *COMPANY_VALUES.values(), "Sara", "Ben Ali", "Karim",
               "Mansour", "Entreprise 1", "Plateforme cloud", item["finalSha256"],
               item["documentHash"], item["studentId"], item["companyId"], "stu-1", "comp-1"]
    answers = [check(verify, cid)[1], check(verify, str(uuid.uuid4()))[1], check(verify, "x")[1]]
    text = json.dumps(answers, ensure_ascii=False)
    for secret in secrets:
        assert secret not in text, secret


def test_every_state_but_approved_answers_false_with_the_same_shape(verify):
    cid = new_filled_convention()
    assert check(verify, cid) == (200, NEGATIVE)                     # SUBMITTED
    sign_as(STUDENT, cid)
    assert check(verify, cid) == (200, NEGATIVE)                     # SIGNED_STUDENT
    sign_as(COMPANY, cid)
    assert check(verify, cid) == (200, NEGATIVE)                     # SIGNED_COMPANY
    sign_as(RESP, cid)
    assert check(verify, cid)[1]["verified"] is True                 # APPROVED
    conventions_call("POST /v1/conventions/{id}/request-modification", STUDENT, None, cid)
    assert read_item("conventions", conventionId=cid)["state"] == "DRAFT"
    assert check(verify, cid) == (200, NEGATIVE)                     # DRAFT (reopened)


def test_an_unknown_id_and_an_invalid_id_look_like_a_draft(verify):
    cid = new_filled_convention()
    draft = check(verify, cid)
    for value in (str(uuid.uuid4()), "not-a-uuid", "x" * 500, "", "' OR 1=1 --", "../../etc",
                  str(uuid.uuid4()).upper(), "g" * 36, None):
        assert check(verify, value) == draft, value


def test_a_tampered_stored_value_is_not_verified_and_logs_an_error(verify, capsys):
    cid = approved_convention()
    table_of("conventions").update_item(
        Key={"conventionId": cid}, UpdateExpression="SET #v.#k = :x",
        ExpressionAttributeNames={"#v": "values", "#k": "company_address"},
        ExpressionAttributeValues={":x": "SENTINEL-modifiée"})
    capsys.readouterr()
    status, body = check(verify, cid)
    assert (status, body) == (200, {"verified": False,
                                    "message": "Le document ne correspond plus à la version signée"})
    logs = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith("{")]
    errors = [l for l in logs if l["level"] == "ERROR"]
    assert [e["message"] for e in errors] == ["verify_hash_mismatch"]
    assert errors[0]["conventionId"] == cid
    assert "SENTINEL" not in json.dumps(logs)


def test_a_tampered_snapshot_is_detected_too(verify):
    cid = approved_convention()
    item = read_item("conventions", conventionId=cid)
    snapshot = item["templateSnapshot"]
    snapshot["title"] = "Autre titre"
    table_of("conventions").put_item(Item={**item, "templateSnapshot": snapshot})
    assert check(verify, cid)[1]["verified"] is False


def test_an_approved_item_without_final_hash_is_not_verified(verify):
    cid = approved_convention()
    table_of("conventions").update_item(Key={"conventionId": cid}, UpdateExpression="REMOVE finalSha256")
    assert check(verify, cid)[1]["verified"] is False


def test_the_institution_id_is_the_fallback_when_it_has_no_name(verify):
    cid = approved_convention()
    table_of("reference").delete_item(Key={"type": "ETAB", "id": "ETAB1"})
    assert check(verify, cid)[1]["etab"] == "ETAB1"


# ------------------------------------------------------------------ rate limiting
def test_the_per_ip_limit_answers_429_in_the_standard_error_format(verify):
    for _ in range(verify.RATE_LIMIT):
        assert check(verify, str(uuid.uuid4()), ip="9.9.9.9")[0] == 200
    status, body = check(verify, str(uuid.uuid4()), ip="9.9.9.9")
    assert status == 429
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details", "requestId"}
    assert body["error"]["code"] == "TOO_MANY_REQUESTS"
    assert body["error"]["details"]["retryAfterSeconds"] >= 1
    assert check(verify, str(uuid.uuid4()), ip="8.8.8.8")[0] == 200  # another source is not limited


def test_the_limit_counts_invalid_ids_too_and_resets_with_the_window(verify, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(verify, "_now", lambda: clock[0])
    for _ in range(verify.RATE_LIMIT):
        check(verify, "bad", ip="7.7.7.7")
    assert check(verify, "bad", ip="7.7.7.7")[0] == 429
    clock[0] += verify.RATE_WINDOW + 1
    assert check(verify, "bad", ip="7.7.7.7")[0] == 200


def test_the_ip_table_stays_bounded(verify, monkeypatch):
    monkeypatch.setattr(verify, "MAX_TRACKED_IPS", 5)
    for n in range(20):
        check(verify, "bad", ip=f"1.1.1.{n}")
    assert len(verify._hits) <= 5


def test_the_lambda_reads_one_item_with_get_item_and_never_scans():
    source = (handler_module("verify").__file__)
    text = open(source, encoding="utf-8").read()
    assert ".scan(" not in text and ".query(" not in text
