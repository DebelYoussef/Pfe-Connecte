"""conventions Lambda: sign, reject, request-modification, correct (PUT /{id}) and submit.

Every test runs on the real tables and indexes of infra/config.py (moto) and on a convention created
by the real `confirm` action. Notification texts are checked for field values, names and reasons.
"""
import json
import re

import pytest

from common import convention_doc, convention_state, enums
from support import (ROOT, handler_module, invoke, open_convention, read_item, stack,  # noqa: F401
                     store_user, table_of)

STU, ENT, RESP = ("stu-1", "ETU", "ETAB1"), ("comp-1", "ENT"), ("resp-1", "RESP", "ETAB1")
RESP2, OTHER_RESP = ("resp-2", "RESP", "ETAB1"), ("resp-9", "RESP", "ETAB2")
OTHER_STU, OTHER_ENT = ("stu-2", "ETU", "ETAB1"), ("comp-2", "ENT")
INDEX = ("currentActorId", "stepSince", "noSupervisorEtab", "approvedAt")

STUDENT_VALUES = {"student_level": "SENTINEL-niveau", "student_birth_date": "2002-05-04",
                  "student_birth_place": "SENTINEL-lieu", "student_phone": "+216 20 123 456",
                  "student_address": "SENTINEL-adresse", "student_cin": "SENTINEL-cin-0123"}
COMPANY_VALUES = {"company_address": "SENTINEL-rue", "company_phone": "71 123 456",
                  "company_email": "rh@acme.tn", "company_representative": "SENTINEL-dg",
                  "company_representative_title": "DG", "supervisor_name": "SENTINEL-tuteur",
                  "supervisor_title": "CTO", "supervisor_email": "cto@acme.tn",
                  "supervisor_phone": "71 123 457", "start_date": "2027-02-01",
                  "end_date": "2027-06-01", "subject_objective": "SENTINEL-objectif",
                  "subject_environment": "Environnement"}
SECRETS = [v for v in {**STUDENT_VALUES, **COMPANY_VALUES}.values() if v.startswith("SENTINEL")]
REASON = "SENTINEL-motif confidentiel"


def mod():
    return handler_module("conventions")


def call(route, user, body=None, cid=None):
    return invoke(mod(), route, user, body, {"id": cid} if cid else None)


def sign(user, cid):
    return call("POST /v1/conventions/{id}/sign", user, None, cid)


def reject(user, cid, body=None):
    return call("POST /v1/conventions/{id}/reject", user, {"reason": REASON} if body is None else body, cid)


def request_mod(user, cid, body=None):
    return call("POST /v1/conventions/{id}/request-modification", user, body, cid)


def correct(user, cid, body):
    return call("PUT /v1/conventions/{id}", user, body, cid)


def submit(user, cid):
    return call("POST /v1/conventions/{id}/submit", user, None, cid)


def item_of(cid):
    return read_item("conventions", conventionId=cid)


def index_view(item):
    return {k: item[k] for k in INDEX if k in item}


def events_of(cid):
    res = table_of("conventionevents").query(
        KeyConditionExpression="conventionId = :c", ExpressionAttributeValues={":c": cid})
    return sorted(res["Items"], key=lambda e: e["sk"])


def notes_of(user_id):
    return table_of("notifications").query(
        KeyConditionExpression="userId = :u", ExpressionAttributeValues={":u": user_id})["Items"]


def all_notes():
    return table_of("notifications").scan()["Items"]


def new_convention(resps=("resp-1",), fill_fields=True):
    conv = open_convention()
    for rid in resps:
        store_user(rid, "RESP", etab="ETAB1")
    if fill_fields:
        fill(conv["conventionId"])
    return conv


def fill(cid):
    for user, values in ((STU, STUDENT_VALUES), (ENT, COMPANY_VALUES)):
        status, body = call("PUT /v1/conventions/{id}/fields", user, {"values": values}, cid)
        assert status == 200, body


def reach(cid, signatures):
    """Sign the first `signatures` steps (student, company, responsable)."""
    for user in (STU, ENT, RESP)[:signatures]:
        status, body = sign(user, cid)
        assert status == 200, body


def clear_notifications():
    for note in all_notes():
        table_of("notifications").delete_item(Key={"userId": note["userId"], "sk": note["sk"]})


def error(res):
    return res[0], res[1]["error"]["code"]


# ------------------------------------------------------------------------------ full flow
def test_full_flow_apply_to_approval(stack):
    conv = new_convention()
    cid = conv["conventionId"]
    assert index_view(conv) == {"currentActorId": "stu-1", "stepSince": conv["stepSince"]}

    status, body = sign(STU, cid)
    assert status == 200 and body["state"] == "SIGNED_STUDENT"
    item = item_of(cid)
    assert item["frozenHash"] == item["documentHash"] and item["frozenAt"]
    assert [(s["role"], s["signerId"], s["hash"]) for s in item["signatures"]] == [
        ("ETU", "stu-1", item["documentHash"])]
    assert index_view(item) == {"currentActorId": "comp-1", "stepSince": item["stepSince"]}

    assert sign(ENT, cid)[1]["state"] == "SIGNED_COMPANY"
    item = item_of(cid)
    assert index_view(item) == {"currentActorId": "RESP#ETAB1", "stepSince": item["stepSince"]}

    status, body = sign(RESP, cid)
    assert status == 200 and body["state"] == "APPROVED"
    item = item_of(cid)
    assert item["state"] == "APPROVED" and item["shortRef"] == conv["shortRef"]
    assert item["finalSha256"] == item["frozenHash"] == item["documentHash"]
    assert index_view(item) == {"approvedAt": item["approvedAt"], "noSupervisorEtab": "ETAB1"}
    assert [s["role"] for s in item["signatures"]] == ["ETU", "ENT", "RESP"]
    assert {s["hash"] for s in item["signatures"]} == {item["documentHash"]}
    assert "currentActorId" not in item and "stepSince" not in item
    student = read_item("users", userId="stu-1")
    assert student["stageEtab"] == "ETAB1" and student["lastJournal"] == item["approvedAt"][:10]

    chain = [(e["type"], e.get("fromState"), e.get("toState")) for e in events_of(cid)
             if e["type"] != "FIELDS_UPDATED"]
    assert chain == [("SUBMITTED", None, "SUBMITTED"),
                     ("SIGNED", "SUBMITTED", "SIGNED_STUDENT"),
                     ("SIGNED", "SIGNED_STUDENT", "SIGNED_COMPANY"),
                     ("SIGNED", "SIGNED_COMPANY", "APPROVED"),
                     ("APPROVED", "SIGNED_COMPANY", "APPROVED")]
    assert all(e["pdfSha256"] == item["documentHash"] for e in events_of(cid)
               if e["type"] in ("SIGNED", "APPROVED"))

    # the real indexes agree with the attributes
    t = table_of("conventions")
    no_sup = t.query(IndexName="noSupervisor", KeyConditionExpression="noSupervisorEtab = :e",
                     ExpressionAttributeValues={":e": "ETAB1"})["Items"]
    assert [i["conventionId"] for i in no_sup] == [cid]
    assert t.query(IndexName="pendingByActor", KeyConditionExpression="currentActorId = :a",
                   ExpressionAttributeValues={":a": "RESP#ETAB1"})["Count"] == 0
    for user in (STU, ENT, RESP):
        status, detail = call("GET /v1/conventions/{id}", user, cid=cid)
        assert status == 200 and detail["state"] == "APPROVED"
        assert [e["type"] for e in detail["events"]][-2:] == ["SIGNED", "APPROVED"]


def test_approval_without_shortref_takes_the_next_number(stack):
    conv = new_convention()
    cid = conv["conventionId"]
    table_of("conventions").update_item(Key={"conventionId": cid},
                                        UpdateExpression="REMOVE shortRef")
    reach(cid, 3)
    assert re.fullmatch(r"PFE-\d{4}-0002", item_of(cid)["shortRef"])


# ------------------------------------------------------------------ turn order, incompleteness
def test_turn_order_and_authorization(stack):
    cid = new_convention()["conventionId"]
    for user in (ENT, RESP):
        assert error(sign(user, cid)) == (409, "NOT_YOUR_TURN")
    for user in (OTHER_STU, OTHER_ENT, OTHER_RESP):
        assert sign(user, cid)[0] == 403
    assert sign(("adm-1", "ADM"), cid)[0] == 403
    assert sign(STU, "unknown")[0] == 404
    assert item_of(cid)["state"] == "SUBMITTED" and item_of(cid)["signatures"] == []

    assert sign(STU, cid)[0] == 200
    for user in (STU, RESP):
        assert error(sign(user, cid)) == (409, "NOT_YOUR_TURN")
    assert sign(ENT, cid)[0] == 200
    for user in (STU, ENT):
        assert error(sign(user, cid)) == (409, "NOT_YOUR_TURN")
    assert sign(RESP, cid)[0] == 200
    status, body = sign(RESP, cid)
    assert (status, body["error"]["code"], body["error"]["details"]) == (
        409, "INVALID_STATE", {"state": "APPROVED"})
    assert len(item_of(cid)["signatures"]) == 3
    assert len([e for e in events_of(cid) if e["type"] == "SIGNED"]) == 3


def test_sign_in_draft_is_invalid_state(stack):
    cid = new_convention()["conventionId"]
    assert reject(ENT, cid)[0] == 200
    for user in (STU, ENT, RESP):
        status, body = sign(user, cid)
        assert (status, body["error"]["code"], body["error"]["details"]) == (
            409, "INVALID_STATE", {"state": "DRAFT"})


def test_incomplete_document_lists_labels_only(stack):
    conv = new_convention(fill_fields=False)
    cid = conv["conventionId"]
    snapshot = conv["templateSnapshot"]
    expected = convention_doc.missing_required(snapshot, {})
    assert len(expected) == 18
    status, body = sign(STU, cid)
    assert (status, body["error"]["code"]) == (409, "DOCUMENT_INCOMPLETE")
    assert body["error"]["details"] == {"missing": expected}

    call("PUT /v1/conventions/{id}/fields", STU, {"values": STUDENT_VALUES}, cid)
    status, body = sign(STU, cid)  # the student's own part is done, the document is not
    assert (status, body["error"]["code"]) == (409, "DOCUMENT_INCOMPLETE")
    assert len(body["error"]["details"]["missing"]) == 13
    assert not any(s in json.dumps(body) for s in SECRETS)
    item = item_of(cid)
    assert item["state"] == "SUBMITTED" and item["signatures"] == [] and "frozenHash" not in item
    assert [e["type"] for e in events_of(cid)].count("SIGNED") == 0


# ------------------------------------------------------------------- freeze and DOCUMENT_CHANGED
def set_value(cid, key, value):
    table_of("conventions").update_item(
        Key={"conventionId": cid}, UpdateExpression="SET #v.#k = :x",
        ExpressionAttributeNames={"#v": "values", "#k": key}, ExpressionAttributeValues={":x": value})


def test_first_signature_freezes_the_document_then_a_changed_document_is_refused(stack):
    cid = new_convention()["conventionId"]
    sign(STU, cid)
    item = item_of(cid)
    assert item["frozenHash"] == item["documentHash"]
    status, body = call("PUT /v1/conventions/{id}/fields", ENT, {"values": {"supervisor_name": "X"}}, cid)
    assert (status, body["error"]["code"]) == (409, "DOCUMENT_FROZEN")

    original = item["values"]["supervisor_name"]
    set_value(cid, "supervisor_name", "Tampered")  # bypasses the API: the stored hash is now a lie
    assert error(sign(ENT, cid)) == (409, "DOCUMENT_CHANGED")
    item = item_of(cid)
    assert item["state"] == "SIGNED_STUDENT" and len(item["signatures"]) == 1
    set_value(cid, "supervisor_name", original)
    assert sign(ENT, cid)[0] == 200


def test_stored_hashes_are_never_trusted(stack):
    cid = new_convention()["conventionId"]
    table_of("conventions").update_item(Key={"conventionId": cid},
                                        UpdateExpression="SET documentHash = :h",
                                        ExpressionAttributeValues={":h": "0" * 64})
    assert error(sign(STU, cid)) == (409, "DOCUMENT_CHANGED")
    item = item_of(cid)
    assert item["state"] == "SUBMITTED" and "frozenHash" not in item and item["signatures"] == []

    good = convention_doc.hash_convention(
        json.loads(json.dumps(item["templateSnapshot"], default=int)), dict(item["values"]))
    table_of("conventions").update_item(Key={"conventionId": cid},
                                        UpdateExpression="SET documentHash = :h",
                                        ExpressionAttributeValues={":h": good})
    assert sign(STU, cid)[0] == 200
    table_of("conventions").update_item(Key={"conventionId": cid},
                                        UpdateExpression="SET frozenHash = :h",
                                        ExpressionAttributeValues={":h": "1" * 64})
    assert error(sign(ENT, cid)) == (409, "DOCUMENT_CHANGED")


def test_concurrent_double_signature_the_second_fails(stack, monkeypatch):
    cid = new_convention()["conventionId"]
    stale = item_of(cid)  # what the second request read before the first one committed
    assert sign(STU, cid)[0] == 200
    real, served = mod()._load_convention, []

    def load(convention_id):
        if not served:
            served.append(1)
            return stale
        return real(convention_id)

    monkeypatch.setattr(mod(), "_load_convention", load)
    # the stale read passes every pre-check, the conditional transaction fails, the retry re-reads
    assert error(sign(STU, cid)) == (409, "NOT_YOUR_TURN")
    item = item_of(cid)
    assert item["state"] == "SIGNED_STUDENT" and len(item["signatures"]) == 1
    assert len([e for e in events_of(cid) if e["type"] == "SIGNED"]) == 1


def test_a_permanent_lost_race_ends_in_409_conflict(stack, monkeypatch):
    cid = new_convention()["conventionId"]
    stale = item_of(cid)
    assert sign(STU, cid)[0] == 200
    monkeypatch.setattr(mod(), "_load_convention", lambda convention_id: stale)
    assert error(sign(STU, cid)) == (409, "CONFLICT")
    assert len(item_of(cid)["signatures"]) == 1


# --------------------------------------------------------------------------------------- reject
@pytest.mark.parametrize("signatures,user", [(0, ENT), (1, RESP), (2, ENT), (2, RESP)])
def test_reject_from_every_allowed_state(stack, signatures, user):
    cid = new_convention()["conventionId"]
    reach(cid, signatures)
    before = item_of(cid)
    status, body = reject(user, cid)
    assert status == 200 and body["state"] == "DRAFT" and body["rejectionReason"] == REASON
    item = item_of(cid)
    assert item["signatures"] == [] and "frozenHash" not in item and "frozenAt" not in item
    assert index_view(item) == {"currentActorId": "RESP#ETAB1", "stepSince": item["stepSince"]}
    assert item["stepSince"] >= before["stepSince"]
    event = events_of(cid)[-1]
    assert (event["type"], event["reason"], event["fromState"], event["toState"],
            event["actorRole"], event["actorId"]) == (
        "REJECTED", REASON, before["state"], "DRAFT", user[1], user[0])
    queue = call("GET /v1/conventions", RESP)[1]["items"]
    assert [i["conventionId"] for i in queue] == [cid]
    assert call("PUT /v1/conventions/{id}/fields", STU, {"values": {"student_level": "x"}}, cid)[0] == 200


def test_reject_validation_roles_and_states(stack):
    cid = new_convention()["conventionId"]
    for body in ({}, {"reason": ""}, {"reason": "   "}, {"reason": "x" * 1001}, {"reason": 5},
                 {"reason": "ok", "extra": 1}):
        status, res = reject(ENT, cid, body)
        assert (status, res["error"]["code"]) == (400, "VALIDATION_ERROR"), body
    assert reject(ENT, cid, {"reason": "x" * 1000})[0] == 200
    assert reject(STU, cid)[0] == 403 and reject(OTHER_ENT, cid)[0] == 403
    assert reject(OTHER_RESP, cid)[0] == 403
    status, res = reject(RESP, cid)  # already DRAFT
    assert (status, res["error"]["code"], res["error"]["details"]) == (
        409, "INVALID_STATE", {"state": "DRAFT"})


def test_reject_is_refused_once_approved(stack):
    cid = new_convention()["conventionId"]
    reach(cid, 3)
    status, res = reject(RESP, cid)
    assert (status, res["error"]["code"], res["error"]["details"]) == (
        409, "INVALID_STATE", {"state": "APPROVED"})


# ------------------------------------------------------------------- request-modification
def test_request_modification_after_a_signature(stack):
    cid = new_convention()["conventionId"]
    assert error(request_mod(STU, cid)) == (409, "INVALID_STATE")  # nothing signed yet
    assert error(request_mod(ENT, cid)) == (409, "INVALID_STATE")
    reach(cid, 1)
    frozen = item_of(cid)["frozenHash"]
    assert request_mod(RESP, cid)[0] == 403 and request_mod(OTHER_ENT, cid)[0] == 403
    status, body = request_mod(ENT, cid, {"reason": REASON})
    assert status == 200 and body["state"] == "DRAFT"
    item = item_of(cid)
    assert item["signatures"] == [] and "frozenHash" not in item and "frozenAt" not in item
    assert index_view(item) == {"currentActorId": "RESP#ETAB1", "stepSince": item["stepSince"]}
    event = events_of(cid)[-1]
    assert (event["type"], event["actorRole"], event["oldHash"], event["reason"],
            event["fromState"], event["toState"]) == (
        "MODIFIED", "ENT", frozen, REASON, "SIGNED_STUDENT", "DRAFT")
    assert error(request_mod(STU, cid)) == (409, "INVALID_STATE")  # DRAFT: not frozen any more
    assert call("PUT /v1/conventions/{id}/fields", STU, {"values": {"student_level": "y"}}, cid)[0] == 200


def test_request_modification_after_approval_reopens_everything(stack):
    cid = new_convention()["conventionId"]
    reach(cid, 3)
    approved = item_of(cid)
    status, body = request_mod(STU, cid)  # no body: reason is optional
    assert status == 200 and body["state"] == "DRAFT"
    item = item_of(cid)
    for attr in ("approvedAt", "finalSha256", "noSupervisorEtab", "frozenHash", "frozenAt"):
        assert attr not in item
    assert item["signatures"] == [] and item["shortRef"] == approved["shortRef"]
    assert index_view(item) == {"currentActorId": "RESP#ETAB1", "stepSince": item["stepSince"]}
    event = events_of(cid)[-1]
    assert (event["type"], event["actorRole"], event["oldHash"], event["fromState"]) == (
        "MODIFIED", "ETU", approved["frozenHash"], "APPROVED") and "reason" not in event
    student = read_item("users", userId="stu-1")
    assert "stageEtab" not in student and student["lastJournal"] == approved["approvedAt"][:10]
    t = table_of("conventions")
    assert t.query(IndexName="noSupervisor", KeyConditionExpression="noSupervisorEtab = :e",
                   ExpressionAttributeValues={":e": "ETAB1"})["Count"] == 0

    # re-approval: the cycle runs again, lastJournal is kept, the indexes are restored
    table_of("users").update_item(Key={"userId": "stu-1"}, UpdateExpression="SET lastJournal = :d",
                                  ExpressionAttributeValues={":d": "2026-11-30"})
    assert submit(RESP, cid)[0] == 200
    reach(cid, 3)
    item = item_of(cid)
    assert item["state"] == "APPROVED" and item["shortRef"] == approved["shortRef"]
    assert index_view(item) == {"approvedAt": item["approvedAt"], "noSupervisorEtab": "ETAB1"}
    student = read_item("users", userId="stu-1")
    assert student["stageEtab"] == "ETAB1" and student["lastJournal"] == "2026-11-30"


@pytest.mark.parametrize("status_,queued", [("ASSIGNED", False), ("ACCEPTED", False),
                                            ("REQUESTED", True), ("DECLINED", True)])
def test_an_existing_supervision_is_kept_and_not_requeued(stack, status_, queued):
    cid = new_convention()["conventionId"]
    supervision = {"studentId": "stu-1", "teacherId": "t-1", "status": status_, "etab": "ETAB1"}
    table_of("supervisions").put_item(Item=supervision)
    reach(cid, 3)
    assert ("noSupervisorEtab" in item_of(cid)) is queued
    assert "approvedAt" in item_of(cid)
    assert request_mod(ENT, cid)[0] == 200
    reach_again = submit(RESP, cid)
    assert reach_again[0] == 200
    reach(cid, 3)
    assert ("noSupervisorEtab" in item_of(cid)) is queued
    assert read_item("supervisions", studentId="stu-1") == supervision  # never touched


# ------------------------------------------------------------- correction and resubmission
def static_key(cid):
    snapshot = item_of(cid)["templateSnapshot"]
    return next(f["key"] for f in convention_doc.iter_fields(snapshot) if f["source"] == "STATIC")


def test_correction_then_resubmission_restarts_at_the_student(stack):
    cid = new_convention()["conventionId"]
    reach(cid, 1)
    assert reject(RESP, cid)[0] == 200
    before = item_of(cid)
    key = static_key(cid)
    body = {"staticValues": {key: "  Nouvelle valeur  "},
            "articles": [{"id": "art1", "title": "Article 1", "text": "Texte corrigé"}]}
    status, res = correct(RESP, cid, body)
    assert status == 200 and res["state"] == "DRAFT"
    item = item_of(cid)
    snap = item["templateSnapshot"]
    assert {f["key"]: f.get("value") for f in convention_doc.iter_fields(snap)}[key] == "Nouvelle valeur"
    assert [a["id"] for a in snap["articles"]] == ["art1"]
    assert dict(item["values"]) == dict(before["values"]) and item["templateVersion"] == 1
    plain = json.loads(json.dumps(snap, default=int))
    assert item["documentHash"] == convention_doc.hash_convention(plain, dict(item["values"]))
    assert item["documentHash"] != before["documentHash"]
    assert (item["state"], item["stepSince"], item["currentActorId"]) == (
        "DRAFT", before["stepSince"], "RESP#ETAB1")
    event = events_of(cid)[-1]
    assert (event["type"], event["oldHash"], event["newHash"]) == (
        "CORRECTED", before["documentHash"], item["documentHash"])
    template = read_item("reference", type="CONV_TEMPLATE", id="ETAB1#v1")
    assert len(template["structure"]["articles"]) == 12  # the institution template is untouched

    assert correct(RESP, cid, body)[0] == 200  # same content: nothing written
    assert [e["type"] for e in events_of(cid)].count("CORRECTED") == 1

    status, res = submit(RESP, cid)
    assert status == 200 and res["state"] == "SUBMITTED"
    item = item_of(cid)
    assert index_view(item) == {"currentActorId": "stu-1", "stepSince": item["stepSince"]}
    assert "rejectionReason" not in item and item["signatures"] == [] and "frozenHash" not in item
    assert events_of(cid)[-1]["type"] == "RESUBMITTED"
    assert error(sign(ENT, cid)) == (409, "NOT_YOUR_TURN")
    assert error(sign(RESP, cid)) == (409, "NOT_YOUR_TURN")
    assert sign(STU, cid)[0] == 200
    assert item_of(cid)["frozenHash"] == item["documentHash"]
    for fn in (lambda: submit(RESP, cid), lambda: correct(RESP, cid, body)):
        assert error(fn()) == (409, "INVALID_STATE")


def test_submit_requires_a_complete_document(stack):
    cid = new_convention(fill_fields=False)["conventionId"]
    assert reject(ENT, cid)[0] == 200
    status, res = submit(RESP, cid)
    assert (status, res["error"]["code"]) == (409, "DOCUMENT_INCOMPLETE")
    assert len(res["error"]["details"]["missing"]) == 18
    assert item_of(cid)["state"] == "DRAFT"
    assert "RESUBMITTED" not in [e["type"] for e in events_of(cid)]
    assert submit(STU, cid)[0] == 403 and submit(OTHER_RESP, cid)[0] == 403


def test_correction_changes_only_static_fields_and_articles(stack):
    cid = new_convention()["conventionId"]
    assert error(correct(RESP, cid, {"staticValues": {static_key(cid): "x"}})) == (
        409, "INVALID_STATE")  # SUBMITTED
    assert reject(ENT, cid)[0] == 200
    before = item_of(cid)
    status, res = correct(RESP, cid, {"staticValues": {"student_phone": "+216 99 999 999"}})
    assert (status, res["error"]["code"], res["error"]["details"]) == (
        403, "FIELD_NOT_ALLOWED", {"keys": ["student_phone"]})
    assert correct(RESP, cid, {"staticValues": {"student_email": "x"}})[0] == 403  # AUTO
    bad = [{}, {"staticValues": {}}, {"staticValues": {"nope": "x"}},
           {"staticValues": {static_key(cid): ""}}, {"staticValues": {static_key(cid): "x" * 5001}},
           {"staticValues": {static_key(cid): 3}}, {"values": {"student_phone": "1"}},
           {"articles": [{"id": "a", "text": "t"}]}, {"articles": "no"},
           {"articles": [{"id": "a", "title": "T", "text": "t"}, {"id": "a", "title": "U", "text": ""}]}]
    for body in bad:
        status, res = correct(RESP, cid, body)
        assert (status, res["error"]["code"]) == (400, "VALIDATION_ERROR"), body
        assert isinstance(res["error"]["details"]["fields"], dict)
    assert correct(STU, cid, {"articles": []})[0] == 403 and correct(ENT, cid, {"articles": []})[0] == 403
    assert correct(OTHER_RESP, cid, {"articles": []})[0] == 403
    assert item_of(cid)["documentHash"] == before["documentHash"]
    assert item_of(cid)["templateSnapshot"] == before["templateSnapshot"]
    assert "CORRECTED" not in [e["type"] for e in events_of(cid)]
    assert correct(RESP, cid, {"articles": []})[0] == 200  # articles may be emptied
    assert item_of(cid)["templateSnapshot"]["articles"] == []


# --------------------------------------------------------------------- sparse attributes
def test_sparse_attribute_helper_for_every_state():
    item = {"studentId": "s", "companyId": "c", "etab": "E"}
    now = "2026-12-01T10:00:00Z"
    f = convention_state.index_attributes
    assert f("SUBMITTED", item, now) == ({"currentActorId": "s", "stepSince": now},
                                         ["noSupervisorEtab", "approvedAt"])
    assert f("SIGNED_STUDENT", item, now)[0] == {"currentActorId": "c", "stepSince": now}
    assert f("SIGNED_COMPANY", item, now)[0] == {"currentActorId": "RESP#E", "stepSince": now}
    assert f("DRAFT", item, now)[0] == {"currentActorId": "RESP#E", "stepSince": now}
    assert f("APPROVED", item, now) == ({"approvedAt": now, "noSupervisorEtab": "E"},
                                        ["currentActorId", "stepSince"])
    assert f("APPROVED", item, now, supervised=True) == (
        {"approvedAt": now}, ["currentActorId", "stepSince", "noSupervisorEtab"])
    with pytest.raises(ValueError):
        f("NOPE", item, now)


def test_sparse_attributes_at_every_state_of_a_whole_cycle(stack):
    cid = new_convention()["conventionId"]
    t = table_of("conventions")

    def queues(item):
        out = {}
        for index, key in (("pendingByActor", "currentActorId"), ("stuckByEtab", "etab"),
                           ("noSupervisor", "noSupervisorEtab")):
            if key in item:
                res = t.query(IndexName=index, KeyConditionExpression=f"{key} = :k",
                              ExpressionAttributeValues={":k": item[key]})
                if cid in [i["conventionId"] for i in res["Items"]]:
                    out[index] = True
        return out

    def check(state, expected, in_queues):
        item = item_of(cid)
        assert item["state"] == state
        assert index_view(item) == {k: (item[k] if v is None else v) for k, v in expected.items()}
        assert set(queues(item)) == in_queues, state

    check("SUBMITTED", {"currentActorId": "stu-1", "stepSince": None}, {"pendingByActor", "stuckByEtab"})
    sign(STU, cid)
    check("SIGNED_STUDENT", {"currentActorId": "comp-1", "stepSince": None}, {"pendingByActor", "stuckByEtab"})
    sign(ENT, cid)
    check("SIGNED_COMPANY", {"currentActorId": "RESP#ETAB1", "stepSince": None}, {"pendingByActor", "stuckByEtab"})
    reject(RESP, cid)
    check("DRAFT", {"currentActorId": "RESP#ETAB1", "stepSince": None}, {"pendingByActor", "stuckByEtab"})
    submit(RESP, cid)
    reach(cid, 3)
    check("APPROVED", {"approvedAt": None, "noSupervisorEtab": "ETAB1"}, {"noSupervisor"})
    request_mod(ENT, cid)
    check("DRAFT", {"currentActorId": "RESP#ETAB1", "stepSince": None}, {"pendingByActor", "stuckByEtab"})


# ------------------------------------------------------------------------------ notifications
def received(user_id):
    return sorted((n["type"], n["level"]) for n in notes_of(user_id))


def test_notifications_follow_the_table_of_the_schema(stack):
    cid = new_convention(resps=("resp-1", "resp-2"))["conventionId"]
    clear_notifications()

    sign(STU, cid)
    assert received("comp-1") == [("CONVENTION_SIGNATURE_REQUIRED", "WARNING")]
    assert not received("stu-1") and not received("resp-1")

    clear_notifications()
    sign(ENT, cid)
    assert received("stu-1") == [("CONVENTION_SIGNED", "INFO")]
    for rid in ("resp-1", "resp-2"):
        assert received(rid) == [("CONVENTION_SIGNATURE_REQUIRED", "WARNING")]
    assert not received("comp-1")

    clear_notifications()
    sign(RESP, cid)
    assert received("stu-1") == received("comp-1") == [("CONVENTION_APPROVED", "INFO")]
    assert not received("resp-1") and not received("resp-2")

    clear_notifications()
    request_mod(STU, cid, {"reason": REASON})
    assert received("comp-1") == [("CONVENTION_MODIFIED", "INFO")]
    for rid in ("resp-1", "resp-2"):
        assert received(rid) == [("CONVENTION_MODIFIED", "WARNING")]
    assert not received("stu-1")

    clear_notifications()
    submit(RESP, cid)
    for uid in ("stu-1", "comp-1"):
        assert received(uid) == [("CONVENTION_SIGNATURE_REQUIRED", "WARNING")]
    assert not received("resp-1")

    clear_notifications()
    sign(STU, cid)
    clear_notifications()
    request_mod(ENT, cid)
    assert received("stu-1") == [("CONVENTION_MODIFIED", "INFO")]
    assert received("resp-1") == [("CONVENTION_MODIFIED", "WARNING")]

    clear_notifications()
    correct(RESP, cid, {"articles": [{"id": "a1", "title": "T", "text": "t"}]})
    for uid in ("stu-1", "comp-1"):
        assert received(uid) == [("CONVENTION_CORRECTED", "INFO")]
    assert not received("resp-1") and not received("resp-2")

    clear_notifications()
    submit(RESP, cid)
    clear_notifications()
    reject(ENT, cid)  # the company rejects: the student and every responsable
    assert received("stu-1") == [("CONVENTION_REJECTED", "WARNING")]
    for rid in ("resp-1", "resp-2"):
        assert received(rid) == [("CONVENTION_REJECTED", "WARNING")]
    assert not received("comp-1")

    submit(RESP, cid)
    clear_notifications()
    reject(RESP, cid)  # the responsable rejects: the other parties
    assert received("stu-1") == [("CONVENTION_REJECTED", "WARNING")]
    assert received("comp-1") == [("CONVENTION_REJECTED", "INFO")]
    assert not received("resp-1") and not received("resp-2")


def test_no_notification_ever_carries_a_value_a_name_or_a_reason(stack):
    cid = new_convention(resps=("resp-1",))["conventionId"]
    reach(cid, 1)
    request_mod(STU, cid, {"reason": REASON})
    reach_after = submit(RESP, cid)
    assert reach_after[0] == 200
    reach(cid, 2)
    reject(ENT, cid, {"reason": REASON})
    correct(RESP, cid, {"staticValues": {static_key(cid): "SENTINEL-statique"}})
    submit(RESP, cid)
    reach(cid, 3)
    request_mod(ENT, cid, {"reason": REASON})
    notes = all_notes()
    assert len(notes) >= 10
    text = " ".join(n["title"] + " " + n["body"] for n in notes)
    for secret in SECRETS + [REASON, "SENTINEL", "Sara", "Ben Ali", "Entreprise", "Plateforme",
                             "sara@pfe.test", "Karim"]:
        assert secret not in text
    for n in notes:
        assert (n["refType"], n["refId"]) == ("CONVENTION", cid)
        assert n["type"] in enums.NOTIFICATION_TYPE
    # events keep the reasons (audit trail) but never a field value
    dump = json.dumps([{k: str(v) for k, v in e.items()} for e in events_of(cid)])
    assert REASON in dump
    assert not any(s in dump for s in SECRETS)


def test_company_signature_without_any_responsable_raises_the_admin_warning(stack):
    cid = new_convention(resps=())["conventionId"]
    store_user("adm-1", "ADM")
    reach(cid, 2)
    issue = read_item("reference", type="ISSUE", id=f"CONVENTION_WAITING_NO_RESPONSABLE#{cid}")
    assert issue is not None
    kinds = {n["type"] for n in notes_of("adm-1")}
    assert "CONVENTION_WAITING_NO_RESPONSABLE" in kinds
    assert received("stu-1") == [("CONVENTION_SIGNED", "INFO")]


def test_company_signature_with_a_responsable_raises_no_issue(stack):
    cid = new_convention()["conventionId"]
    store_user("adm-1", "ADM")
    reach(cid, 2)
    assert read_item("reference", type="ISSUE", id=f"CONVENTION_WAITING_NO_RESPONSABLE#{cid}") is None
    assert not notes_of("adm-1")
    assert received("resp-1") == [("CONVENTION_SIGNATURE_REQUIRED", "WARNING")]


def test_a_notification_failure_never_undoes_the_transition(stack, monkeypatch):
    cid = new_convention()["conventionId"]

    def boom(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr("common.convention_notify.create_notification", boom)
    assert sign(STU, cid)[0] == 200
    assert item_of(cid)["state"] == "SIGNED_STUDENT"


# ------------------------------------------------------------------------------ contract
def test_notification_enum_matches_the_contract():
    schema = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")
    row = next(line for line in schema.splitlines() if line.startswith("| NotificationType |"))
    assert tuple(re.findall(r"`([A-Z_]+)`", row)) == enums.NOTIFICATION_TYPE


def test_pdf_url_is_still_501(stack):
    cid = new_convention()["conventionId"]
    status, body = call("GET /v1/conventions/{id}/pdf-url", STU, None, cid)
    assert (status, body["error"]["code"]) == (501, "NOT_IMPLEMENTED")
