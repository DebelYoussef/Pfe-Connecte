"""applications Lambda: the `confirm` action (Confirm transaction, docs/schema.md section 6)."""
import datetime

from botocore.exceptions import ClientError

from common import convention_doc
from support import (handler_module, invoke, open_convention, read_item, stack,  # noqa: F401
                     store_application, store_convention_reference, store_offer, store_student,
                     store_user, table_of, token_for)

ROUTE = "PATCH /v1/applications/{offerId}/{studentId}"
YEAR = datetime.datetime.now(datetime.timezone.utc).year


def confirm(student="stu-1", offer="off-1", user=None):
    return invoke(handler_module("applications"), ROUTE, user or (student, "ETU", "ETAB1"),
                  {"action": "confirm"}, {"offerId": offer, "studentId": student})


def prepare(statuses=("ACCEPTED",), active=None):
    """Student with one application per status (offer off-1 is the first), company comp-1."""
    store_convention_reference()
    store_student("stu-1", etab="ETAB1", email="sara@pfe.test",
                  activeCount=active if active is not None else len(statuses))
    store_user("comp-1", "ENT", companyName="Acme", firstName="Karim", lastName="Mansour",
               email="c@acme.test")
    for i, status in enumerate(statuses, 1):
        store_offer(f"off-{i}", "comp-1", title=f"Offer {i}", companyName="Acme")
        store_application("stu-1", f"off-{i}", "comp-1", status, studentName="Sara Ben Ali",
                          companyName="Acme", offerTitle=f"Offer {i}")


def test_confirm_creates_the_convention_and_updates_everything(stack):
    prepare(("ACCEPTED", "PENDING", "VIEWED", "IN_PROGRESS", "ACCEPTED"), active=5)
    store_application("stu-1", "old", "comp-1", "REJECTED")
    status, body = confirm()
    assert status == 200 and body["status"] == "CONFIRMED"
    assert read_item("applications", studentId="stu-1", offerId="old")["status"] == "REJECTED"
    for offer in ("off-2", "off-3", "off-4", "off-5"):  # the 4 other active ones
        assert read_item("applications", studentId="stu-1", offerId=offer)["status"] == "WITHDRAWN"
    user = read_item("users", userId="stu-1")
    assert user["activeCount"] == 0 and "sansStageEtab" not in user
    conv = read_item("conventions", conventionId=user["conventionId"])
    assert (conv["state"], conv["currentActorId"], conv["etab"]) == ("SUBMITTED", "stu-1", "ETAB1")
    assert (conv["studentId"], conv["companyId"], conv["offerId"]) == ("stu-1", "comp-1", "off-1")
    assert (conv["studentName"], conv["companyName"], conv["offerTitle"]) == (
        "Sara Ben Ali", "Acme", "Offer 1")
    assert conv["signatures"] == [] and conv["stepSince"] == conv["createdAt"]
    assert conv["shortRef"] == f"PFE-{YEAR}-0001"
    assert conv["templateVersion"] == 1 and conv["templateSnapshot"]["version"] == 1
    assert conv["templateSnapshot"]["etab"] == "ETAB1"
    values = {k: str(v) for k, v in conv["values"].items()}
    assert conv["documentHash"] == convention_doc.hash_convention(conv["templateSnapshot"], values)
    assert conv["completion"] == {"student": {"done": 0, "total": 5},
                                  "company": {"done": 0, "total": 13}, "complete": False}
    assert "frozenHash" not in conv
    events = table_of("conventionevents").query(
        KeyConditionExpression="conventionId = :c",
        ExpressionAttributeValues={":c": conv["conventionId"]})["Items"]
    assert len(events) == 1 and events[0]["type"] == "SUBMITTED"
    assert events[0]["sk"].endswith("#SUBMITTED") and events[0]["toState"] == "SUBMITTED"
    assert events[0]["actorId"] == "stu-1" and events[0]["actorRole"] == "ETU"


def test_auto_values_come_from_the_users_the_offer_and_reference(stack):
    conv = open_convention()
    assert dict(conv["values"]) == {
        "company_name": "Entreprise 1", "student_full_name": "Sara Ben Ali",
        "student_email": "sara@pfe.test", "student_department": "Informatique",
        "student_specialty": "G\u00e9nie logiciel", "duration_weeks": "12",
        "subject_title": "Plateforme cloud"}


def test_company_is_notified_without_any_content(stack):
    conv = open_convention()
    notes = table_of("notifications").query(
        KeyConditionExpression="userId = :u", ExpressionAttributeValues={":u": "comp-1"})["Items"]
    assert len(notes) == 1
    note = notes[0]
    assert (note["type"], note["level"], note["refType"], note["refId"]) == (
        "CONVENTION_SIGNATURE_REQUIRED", "WARNING", "CONVENTION", conv["conventionId"])
    text = note["title"] + note["body"]
    for secret in ("Sara", "Acme", "Entreprise", "Plateforme", "sara@pfe.test"):
        assert secret not in text
    assert table_of("notifications").query(
        KeyConditionExpression="userId = :u", ExpressionAttributeValues={":u": "stu-1"})["Count"] == 0


def test_wrong_status_other_student_and_wrong_role(stack):
    prepare(("PENDING",))
    status, body = confirm()
    assert status == 409 and body["error"]["code"] == "INVALID_STATE"
    assert body["error"]["details"]["state"] == "PENDING"
    assert confirm("stu-1", user=("stu-2", "ETU", "ETAB1"))[0] == 403
    assert confirm("stu-1", user=("comp-1", "ENT"))[0] == 403
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == "PENDING"
    assert "conventionId" not in read_item("users", userId="stu-1")
    assert read_item("reference", type="COUNTER", id=f"ETAB1#{YEAR}") is None  # no number burned


def test_confirm_twice_and_unknown_application(stack):
    open_convention()
    status, body = confirm()
    assert status == 409 and body["error"]["code"] == "INVALID_STATE"
    assert confirm(offer="nope")[0] == 404
    assert table_of("conventions").scan()["Count"] == 1


def test_no_template_is_409_and_nothing_is_written(stack):
    prepare()
    table_of("reference").delete_item(Key={"type": "SETTINGS", "id": "ETAB1"})
    status, body = confirm()
    assert status == 409 and body["error"]["code"] == "TEMPLATE_NOT_FOUND"
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == "ACCEPTED"
    assert read_item("reference", type="COUNTER", id=f"ETAB1#{YEAR}") is None


def test_the_snapshot_is_the_current_version_read_just_before(stack):
    prepare()
    ref = table_of("reference")
    seed = __import__("seed")
    for version, title in ((2, "Convention v2"), (10, "Convention v10")):
        structure = seed.default_template()
        structure["title"] = title
        ref.put_item(Item={"type": "CONV_TEMPLATE", "id": f"ETAB1#v{version}", "version": version,
                           "structure": structure, "createdAt": "2026-10-01T00:00:00Z"})
    ref.update_item(Key={"type": "SETTINGS", "id": "ETAB1"},
                    UpdateExpression="SET templateVersion = :v", ExpressionAttributeValues={":v": 2})
    assert confirm()[0] == 200
    conv = read_item("conventions", conventionId=read_item("users", userId="stu-1")["conventionId"])
    assert conv["templateVersion"] == 2 and conv["templateSnapshot"]["title"] == "Convention v2"
    # a later version does not touch the existing convention
    ref.update_item(Key={"type": "SETTINGS", "id": "ETAB1"},
                    UpdateExpression="SET templateVersion = :v", ExpressionAttributeValues={":v": 10})
    again = read_item("conventions", conventionId=conv["conventionId"])
    assert again["templateSnapshot"]["title"] == "Convention v2"


def _concurrent_apply(module, times):
    """Wraps the transaction: before the real one, a concurrent Apply lands (new application and
    activeCount + 1), exactly what makes `activeCount = :n` fail."""
    real, state = module._confirm_transaction, {"n": 0}

    def wrapper(data, *args):
        if state["n"] < times:
            state["n"] += 1
            offer = f"late-{state['n']}"
            store_offer(offer, "comp-1")
            store_application("stu-1", offer, "comp-1", "PENDING")
            table_of("users").update_item(
                Key={"userId": "stu-1"}, UpdateExpression="SET activeCount = activeCount + :one",
                ExpressionAttributeValues={":one": 1})
        return real(data, *args)
    module._confirm_transaction = wrapper
    return state


def test_a_concurrent_apply_cancels_the_transaction_and_it_is_retried_once(stack):
    prepare(("ACCEPTED", "PENDING"))
    module = handler_module("applications")
    original = module._confirm_transaction
    try:
        state = _concurrent_apply(module, 1)
        status, body = confirm()
    finally:
        module._confirm_transaction = original
    assert status == 200 and state["n"] == 1
    for offer in ("off-2", "late-1"):  # the application that arrived meanwhile is withdrawn too
        assert read_item("applications", studentId="stu-1", offerId=offer)["status"] == "WITHDRAWN"
    user = read_item("users", userId="stu-1")
    assert user["activeCount"] == 0 and user["conventionId"]
    assert table_of("conventions").scan()["Count"] == 1
    assert read_item("reference", type="COUNTER", id=f"ETAB1#{YEAR}")["seq"] == 1  # one number only


def test_a_second_concurrent_failure_is_a_409_and_changes_nothing(stack):
    prepare(("ACCEPTED", "PENDING"))
    module = handler_module("applications")
    original = module._confirm_transaction
    try:
        _concurrent_apply(module, 2)
        status, body = confirm()
    finally:
        module._confirm_transaction = original
    assert status == 409 and body["error"]["code"] == "CONFLICT"
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == "ACCEPTED"
    assert "conventionId" not in read_item("users", userId="stu-1")
    assert table_of("conventions").scan()["Count"] == 0
    assert table_of("conventionevents").scan()["Count"] == 0


def test_the_other_actions_still_work(stack):
    prepare(("ACCEPTED", "PENDING"))
    handler = handler_module("applications")
    status, body = invoke(handler, ROUTE, ("stu-1", "ETU"), {"action": "withdraw"},
                          {"offerId": "off-2", "studentId": "stu-1"})
    assert status == 200 and body["status"] == "WITHDRAWN"
    assert invoke(handler, ROUTE, ("stu-1", "ETU"), {"action": "decline"},
                  {"offerId": "off-1", "studentId": "stu-1"})[1]["status"] == "DECLINED"
    assert read_item("users", userId="stu-1")["activeCount"] == 0


def test_unrelated_transaction_errors_are_not_swallowed(stack, monkeypatch):
    prepare()
    module = handler_module("applications")

    def boom(*args):
        raise ClientError({"Error": {"Code": "ValidationException", "Message": "x"}}, "Transact")
    monkeypatch.setattr(module, "_confirm_transaction", boom)
    assert confirm()[0] == 500
