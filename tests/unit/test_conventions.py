"""conventions Lambda: list, detail, fields, template, deadline settings and the 501 routes."""
import copy
import json
import re

from common import convention_doc
from support import (C, ROOT, handler_module, invoke, open_convention, read_item, stack,  # noqa: F401
                     store_convention_reference, store_student, store_user, table_of, walk_keys)

STU, ENT, RESP = ("stu-1", "ETU", "ETAB1"), ("comp-1", "ENT"), ("resp-1", "RESP", "ETAB1")
OTHER_STU, OTHER_ENT = ("stu-2", "ETU", "ETAB1"), ("comp-2", "ENT")
OTHER_RESP = ("resp-2", "RESP", "ETAB2")


def mod():
    return handler_module("conventions")


def call(route, user, body=None, path=None, query=None):
    return invoke(mod(), route, user, body, path, query)


def cid_of(conv):
    return {"id": conv["conventionId"]}


def put_fields(conv, user, values):
    return call("PUT /v1/conventions/{id}/fields", user, {"values": values}, cid_of(conv))


def get_conv(conv, user):
    return call("GET /v1/conventions/{id}", user, path=cid_of(conv))


STUDENT_VALUES = {"student_level": "3e année", "student_birth_date": "2002-05-04",
                  "student_birth_place": "Tunis", "student_phone": "+216 20 123 456",
                  "student_address": "1 rue X", "student_cin": "01234567"}
COMPANY_VALUES = {"company_address": "Rue 2, Tunis", "company_phone": "71 123 456",
                  "company_email": "rh@acme.tn", "company_representative": "A B",
                  "company_representative_title": "DG", "supervisor_name": "C D",
                  "supervisor_title": "CTO", "supervisor_email": "cto@acme.tn",
                  "supervisor_phone": "71 123 457", "start_date": "2027-02-01",
                  "end_date": "2027-06-01", "subject_objective": "Objectif",
                  "subject_environment": "Environnement"}


# ------------------------------------------------------------------------------- routes
def test_every_route_of_the_conventions_lambda_exists_and_unimplemented_ones_are_501(stack):
    routes = C.LAMBDAS["conventions"]["routes"]
    assert len(routes) == 13
    assert set(routes) == set(mod().router._routes)
    conv = open_convention()
    stubs = {
        "POST /v1/conventions/{id}/sign": STU, "POST /v1/conventions/{id}/reject": ENT,
        "POST /v1/conventions/{id}/submit": RESP,
        "POST /v1/conventions/{id}/request-modification": STU,
        "PUT /v1/conventions/{id}": RESP, "GET /v1/conventions/{id}/pdf-url": ENT}
    for route, user in stubs.items():
        status, body = call(route, user, {}, cid_of(conv))
        assert status == 501 and body["error"]["code"] == "NOT_IMPLEMENTED", route
        assert "not implemented" in body["error"]["message"]
    assert call("POST /v1/conventions/{id}/submit", STU, {}, cid_of(conv))[0] == 403  # roles kept


def test_no_scan_anywhere_in_the_new_code():
    for path in ("lambdas/conventions/handler.py", "lambdas/applications/handler.py",
                 "lambdas/common/convention_doc.py", "lambdas/common/convention_store.py"):
        assert ".scan(" not in (ROOT / path).read_text(encoding="utf-8"), path


# ----------------------------------------------------------------------------- list
def test_list_per_role(stack):
    conv = open_convention()
    status, body = call("GET /v1/conventions", STU)
    assert status == 200 and [i["conventionId"] for i in body["items"]] == [conv["conventionId"]]
    assert body["nextCursor"] is None
    item = body["items"][0]
    assert item["state"] == "SUBMITTED" and item["signatures"] == [] and item["studentName"]
    assert not {"values", "templateSnapshot"} & set(walk_keys(body))
    assert call("GET /v1/conventions", ENT)[1]["items"][0]["conventionId"] == conv["conventionId"]
    assert call("GET /v1/conventions", OTHER_ENT)[1]["items"] == []
    store_student("stu-2", etab="ETAB1")
    assert call("GET /v1/conventions", OTHER_STU)[1]["items"] == []


def test_list_for_the_responsable_uses_the_queues_of_its_institution(stack):
    conv = open_convention()
    table = table_of("conventions")
    # a SUBMITTED convention is not waiting for the RESP
    assert call("GET /v1/conventions", RESP)[1]["items"] == []
    table.update_item(Key={"conventionId": conv["conventionId"]},
                      UpdateExpression="SET currentActorId = :a, #s = :s",
                      ExpressionAttributeNames={"#s": "state"},
                      ExpressionAttributeValues={":a": "RESP#ETAB1", ":s": "SIGNED_COMPANY"})
    status, body = call("GET /v1/conventions", RESP)
    assert status == 200 and body["items"][0]["state"] == "SIGNED_COMPANY"
    assert not {"values", "templateSnapshot"} & set(walk_keys(body))
    assert call("GET /v1/conventions", OTHER_RESP)[1]["items"] == []  # other institution
    # withoutSupervisor: the noSupervisor index of the caller's institution
    assert call("GET /v1/conventions", RESP, query={"withoutSupervisor": "true"})[1]["items"] == []
    table.update_item(Key={"conventionId": conv["conventionId"]},
                      UpdateExpression="SET noSupervisorEtab = :e, approvedAt = :t",
                      ExpressionAttributeValues={":e": "ETAB1", ":t": "2026-10-01T00:00:00Z"})
    body = call("GET /v1/conventions", RESP, query={"withoutSupervisor": "true"})[1]
    assert [i["conventionId"] for i in body["items"]] == [conv["conventionId"]]
    assert call("GET /v1/conventions", OTHER_RESP, query={"withoutSupervisor": "true"})[1]["items"] == []
    assert call("GET /v1/conventions", STU, query={"withoutSupervisor": "true"})[0] == 403
    assert call("GET /v1/conventions", RESP, query={"withoutSupervisor": "maybe"})[0] == 400


def test_list_pagination_and_forged_cursor(stack):
    conv = open_convention()
    store_user("comp-1", "ENT", companyName="Acme")
    for n in range(2, 4):  # two more conventions of the same company
        table_of("conventions").put_item(Item={**conv, "conventionId": f"c{n}", "studentId": f"s{n}"})
    seen, cursor = [], None
    for _ in range(5):
        status, body = call("GET /v1/conventions", ENT,
                            query={"limit": "2", **({"cursor": cursor} if cursor else {})})
        assert status == 200
        seen += [i["conventionId"] for i in body["items"]]
        cursor = body["nextCursor"]
        if not cursor:
            break
    assert sorted(seen) == sorted([conv["conventionId"], "c2", "c3"])
    import base64
    forged = base64.urlsafe_b64encode(json.dumps(
        {"conventionId": "c2", "companyId": "other"}).encode()).decode()
    assert call("GET /v1/conventions", ENT, query={"cursor": forged})[0] == 400
    assert call("GET /v1/conventions", ENT, query={"cursor": "%%%"})[0] == 400
    assert call("GET /v1/conventions", ENT, query={"limit": "0"})[0] == 400


# ---------------------------------------------------------------------------- detail
def test_detail_for_the_three_signatories_only(stack):
    conv = open_convention()
    assert put_fields(conv, STU, {"student_cin": "01234567"})[0] == 200
    for user in (STU, ENT, RESP):
        status, body = get_conv(conv, user)
        assert status == 200, user
        assert body["values"]["student_cin"] == "01234567"
        assert body["templateSnapshot"]["version"] == 1
        assert body["documentHash"] and body["completion"]["student"]["done"] == 0  # CIN is optional
        assert [e["type"] for e in body["events"]] == ["SUBMITTED", "FIELDS_UPDATED"]
        assert re.match(r"\d{4}-\d\d-\d\dT[\d:]+\.\d{3}Z", body["events"][1]["timestamp"])
    store_student("stu-2", etab="ETAB1")
    for user in (OTHER_STU, OTHER_ENT, OTHER_RESP, ("adm-1", "ADM"), ("ens-1", "ENS", "ETAB1")):
        assert get_conv(conv, user)[0] == 403, user
    assert call("GET /v1/conventions/{id}", STU, path={"id": "unknown"})[0] == 404


# ---------------------------------------------------------------------------- fields
def test_each_party_writes_only_its_own_keys(stack):
    conv = open_convention()
    status, body = put_fields(conv, STU, {"student_level": "  3e année ", "student_cin": "1"})
    assert status == 200 and body["values"]["student_level"] == "3e année"
    status, body = put_fields(conv, STU, {"start_date": "2027-02-01"})  # COMPANY key
    assert status == 403 and body["error"]["code"] == "FIELD_NOT_ALLOWED"
    assert body["error"]["details"]["keys"] == ["start_date"]
    for key in ("student_level", "orig_name", "student_full_name"):  # student, STATIC, AUTO
        status, body = put_fields(conv, ENT, {key: "x"})
        assert status == 403 and body["error"]["code"] == "FIELD_NOT_ALLOWED", key
    assert put_fields(conv, ENT, {"start_date": "2027-02-01"})[0] == 200
    assert put_fields(conv, RESP, {"start_date": "2027-02-01"})[0] == 403
    assert put_fields(conv, OTHER_ENT, {"start_date": "2027-02-01"})[0] == 403
    assert put_fields(conv, STU, {"nope": "x"})[0] == 400
    values = read_item("conventions", conventionId=conv["conventionId"])["values"]
    assert values["start_date"] == "2027-02-01" and values["student_level"] == "3e année"


def test_validation_errors_map_each_key_to_a_message(stack):
    conv = open_convention()
    status, body = put_fields(conv, STU, {"student_phone": "abc", "student_birth_date": "2002-13-01",
                                          "student_level": "ok"})
    assert status == 400 and body["error"]["code"] == "VALIDATION_ERROR"
    assert set(body["error"]["details"]["fields"]) == {"student_phone", "student_birth_date"}
    assert read_item("conventions", conventionId=conv["conventionId"])["values"].get(
        "student_level") is None
    for bad in ({}, {"values": {}}, {"values": {"student_level": 5}}, {"values": [], "x": 1}):
        assert call("PUT /v1/conventions/{id}/fields", STU, bad, cid_of(conv))[0] == 400
    big = {"student_address": "x" * 2001}
    assert put_fields(conv, STU, big)[0] == 400


def test_hash_and_completion_are_recomputed_and_the_event_holds_no_value(stack):
    conv = open_convention()
    before = conv["documentHash"]
    status, body = put_fields(conv, STU, STUDENT_VALUES)
    assert status == 200 and body["documentHash"] != before
    assert body["completion"]["student"] == {"done": 5, "total": 5}
    item = read_item("conventions", conventionId=conv["conventionId"])
    assert item["documentHash"] == body["documentHash"] == convention_doc.hash_convention(
        copy.deepcopy(item["templateSnapshot"]), dict(item["values"]))
    status, body = put_fields(conv, ENT, COMPANY_VALUES)
    assert body["completion"] == {"student": {"done": 5, "total": 5},
                                  "company": {"done": 13, "total": 13}, "complete": True}
    events = table_of("conventionevents").query(
        KeyConditionExpression="conventionId = :c",
        ExpressionAttributeValues={":c": conv["conventionId"]})["Items"]
    fields_events = [e for e in events if e["type"] == "FIELDS_UPDATED"]
    assert [(e["actorRole"], int(e["fieldCount"])) for e in fields_events] == [("ETU", 6), ("ENT", 13)]
    dump = json.dumps(events, default=str)
    for value in list(STUDENT_VALUES.values()) + list(COMPANY_VALUES.values()):
        assert value not in dump
    # clearing a value removes the key and lowers the counter
    status, body = put_fields(conv, STU, {"student_level": ""})
    assert "student_level" not in body["values"] and body["completion"]["student"]["done"] == 4
    assert "student_level" not in read_item("conventions", conventionId=conv["conventionId"])["values"]


def test_a_write_that_changes_nothing_writes_nothing(stack):
    conv = open_convention()
    assert put_fields(conv, STU, {"student_level": "3e"})[0] == 200
    n_events = table_of("conventionevents").scan()["Count"]
    status, body = put_fields(conv, STU, {"student_level": " 3e ", "student_cin": ""})
    assert status == 200 and table_of("conventionevents").scan()["Count"] == n_events


def test_a_frozen_document_is_refused(stack):
    conv = open_convention()
    key = {"conventionId": conv["conventionId"]}
    table_of("conventions").update_item(
        Key=key, UpdateExpression="SET frozenHash = :h, #s = :s",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={":h": conv["documentHash"], ":s": "SIGNED_STUDENT"})
    for user, values in ((STU, {"student_level": "x"}), (ENT, {"start_date": "2027-02-01"})):
        status, body = put_fields(conv, user, values)
        assert status == 409 and body["error"]["code"] == "DOCUMENT_FROZEN"
    table_of("conventions").update_item(Key=key, UpdateExpression="REMOVE frozenHash")
    assert put_fields(conv, STU, {"student_level": "x"})[0] == 409  # state is not SUBMITTED or DRAFT
    table_of("conventions").update_item(
        Key=key, UpdateExpression="SET #s = :s", ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={":s": "DRAFT"})
    assert put_fields(conv, STU, {"student_level": "x"})[0] == 200  # DRAFT stays editable


def test_a_lost_hash_race_is_retried_with_a_fresh_read(stack):
    conv = open_convention()
    module = mod()
    real, state = module._write_fields, {"n": 0}

    def racing(item, req, changed, completion, new_hash):
        if state["n"] == 0:  # the other party writes first: the hash read is now stale
            state["n"] = 1
            put_fields(conv, ENT, {"start_date": "2027-02-01"})
        return real(item, req, changed, completion, new_hash)
    module._write_fields = racing
    try:
        status, body = put_fields(conv, STU, {"student_level": "3e"})
    finally:
        module._write_fields = real
    assert status == 200
    assert body["values"]["start_date"] == "2027-02-01" and body["values"]["student_level"] == "3e"
    item = read_item("conventions", conventionId=conv["conventionId"])
    assert item["documentHash"] == body["documentHash"] == convention_doc.hash_convention(
        copy.deepcopy(item["templateSnapshot"]), dict(item["values"]))


def test_a_persistent_race_is_a_409(stack):
    conv = open_convention()
    module = mod()
    real, count = module._write_fields, iter(range(100))

    def always_stale(item, req, changed, completion, new_hash):
        table_of("conventions").update_item(
            Key={"conventionId": conv["conventionId"]}, UpdateExpression="SET documentHash = :h",
            ExpressionAttributeValues={":h": f"{next(count):064x}"})
        return real(item, req, changed, completion, new_hash)
    module._write_fields = always_stale
    try:
        status, body = put_fields(conv, STU, {"student_level": "3e"})
    finally:
        module._write_fields = real
    assert status == 409 and body["error"]["code"] == "CONFLICT"


# -------------------------------------------------------------------------- template
def template_body():
    return {k: v for k, v in __import__("seed").default_template().items()}


def test_template_get_and_put_create_version_n_plus_1(stack):
    conv = open_convention()
    status, body = call("GET /v1/templates/convention", RESP)
    assert status == 200 and body["version"] == 1 and body["etab"] == "ETAB1"
    assert body["createdAt"] and body["title"] == "Convention de stage"
    new = template_body()
    new["title"] = "Convention de stage 2027"
    status, saved = call("PUT /v1/templates/convention", RESP, new)
    assert status == 200 and saved["version"] == 2 and saved["title"] == "Convention de stage 2027"
    assert call("GET /v1/templates/convention", RESP)[1]["version"] == 2
    assert read_item("reference", type="SETTINGS", id="ETAB1")["templateVersion"] == 2
    assert read_item("reference", type="SETTINGS", id="ETAB1")["deadlineEnabled"] is True
    assert read_item("reference", type="CONV_TEMPLATE", id="ETAB1#v1")["structure"]["title"] == (
        "Convention de stage")  # versions are kept
    assert read_item("reference", type="CONV_TEMPLATE", id="ETAB1#v2")["version"] == 2
    # the existing convention keeps its version
    item = read_item("conventions", conventionId=conv["conventionId"])
    assert item["templateVersion"] == 1 and item["templateSnapshot"]["title"] == "Convention de stage"
    assert get_conv(conv, STU)[1]["templateSnapshot"]["version"] == 1
    # an institution of the other RESP is untouched
    assert call("GET /v1/templates/convention", OTHER_RESP)[0] == 404


def test_template_put_validation_and_roles(stack):
    store_convention_reference()
    bad = template_body()
    bad["sections"][1]["fields"][0]["key"] = "orig_name"
    bad["articles"][0]["title"] = ""
    status, body = call("PUT /v1/templates/convention", RESP, bad)
    assert status == 400 and body["error"]["code"] == "VALIDATION_ERROR"
    assert set(body["error"]["details"]["fields"]) == {"sections.1.fields.0.key", "articles.0.title"}
    assert call("PUT /v1/templates/convention", RESP, {**template_body(), "version": 5})[0] == 400
    assert read_item("reference", type="SETTINGS", id="ETAB1")["templateVersion"] == 1
    for user in (STU, ENT):
        assert call("GET /v1/templates/convention", user)[0] == 403
        assert call("PUT /v1/templates/convention", user, template_body())[0] == 403


def test_template_first_version_and_concurrent_save(stack):
    assert call("PUT /v1/templates/convention", OTHER_RESP, template_body())[1]["version"] == 1
    assert read_item("reference", type="SETTINGS", id="ETAB2")["templateVersion"] == 1
    # two responsables saving at once: the second one read version 1 and finds version 2
    module = mod()
    real = module._to_dynamo
    state = {"n": 0}

    def racing(d):
        if d.get("id") == "ETAB2#v2" and state["n"] == 0:
            state["n"] = 1
            table_of("reference").update_item(
                Key={"type": "SETTINGS", "id": "ETAB2"}, UpdateExpression="SET templateVersion = :v",
                ExpressionAttributeValues={":v": 2})
        return real(d)
    module._to_dynamo = racing
    try:
        status, body = call("PUT /v1/templates/convention", OTHER_RESP, template_body())
    finally:
        module._to_dynamo = real
    assert status == 409
    assert read_item("reference", type="SETTINGS", id="ETAB2")["templateVersion"] == 2


# --------------------------------------------------------------------------- deadline
def test_deadline_get_and_put(stack):
    store_convention_reference()
    store_student("stu-1", etab="ETAB1")
    assert call("GET /v1/settings/deadline", STU)[1] == {"deadline": "2027-02-15",
                                                          "deadlineEnabled": True}
    assert call("GET /v1/settings/deadline", RESP)[0] == 200
    assert call("GET /v1/settings/deadline", ENT)[0] == 403
    # no SETTINGS item
    assert call("GET /v1/settings/deadline", OTHER_RESP)[1] == {"deadline": None,
                                                                 "deadlineEnabled": False}
    status, body = call("PUT /v1/settings/deadline", RESP,
                        {"deadlineEnabled": True, "deadline": "2027-03-01"})
    assert status == 200 and body == {"deadline": "2027-03-01", "deadlineEnabled": True}
    assert read_item("reference", type="SETTINGS", id="ETAB1")["templateVersion"] == 1  # untouched
    status, body = call("PUT /v1/settings/deadline", RESP, {"deadlineEnabled": False})
    assert body == {"deadline": None, "deadlineEnabled": False}
    assert call("GET /v1/settings/deadline", STU)[1] == {"deadline": None, "deadlineEnabled": False}
    assert call("PUT /v1/settings/deadline", OTHER_RESP,
                {"deadlineEnabled": True, "deadline": "2027-01-01"})[0] == 200  # creates SETTINGS


def test_deadline_put_rules(stack):
    store_convention_reference()
    for body in ({}, {"deadline": "2027-03-01"}, {"deadlineEnabled": "yes"},
                 {"deadlineEnabled": True}, {"deadlineEnabled": True, "deadline": "2027-02-30"},
                 {"deadlineEnabled": True, "deadline": "01/03/2027"},
                 {"deadlineEnabled": False, "deadline": "tomorrow"},
                 {"deadlineEnabled": True, "deadline": "2027-03-01", "x": 1}):
        status, res = call("PUT /v1/settings/deadline", RESP, body)
        assert status == 400 and res["error"]["code"] == "VALIDATION_ERROR", body
    for user in (STU, ENT):
        assert call("PUT /v1/settings/deadline", user,
                    {"deadlineEnabled": False})[0] == 403
