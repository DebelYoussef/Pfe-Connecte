"""applications Lambda: the notification producers (docs/schema.md 4.9.2, "Notifications par rôle")."""
import pytest

from support import (handler_module, invoke, open_convention, read_item, stack,  # noqa: F401
                     store_application, store_offer, store_student, store_user, table_of)

ROUTE = "PATCH /v1/applications/{offerId}/{studentId}"
STUDENT = ("stu-1", "ETU", "ETAB1")
COMPANY = ("comp-1", "ENT")
SECRETS = ("SENTINEL-Prenom", "SENTINEL-Nom", "SENTINEL-Societe", "SENTINEL-Titre", "SENTINEL-bio",
           "sentinel@pfe.test", "SENTINEL-skill")
FRENCH_MARK = "Ouvrez la page"


def mod():
    return handler_module("applications")


def setup(status="PENDING", active=1):
    store_student("stu-1", firstName="SENTINEL-Prenom", lastName="SENTINEL-Nom", activeCount=active,
                  email="sentinel@pfe.test", bio="SENTINEL-bio", skills={"SENTINEL-skill"})
    store_user("comp-1", "ENT", companyName="SENTINEL-Societe")
    store_user("comp-2", "ENT", companyName="Autre")
    store_offer("off-1", "comp-1", title="SENTINEL-Titre", companyName="SENTINEL-Societe")
    if status:
        store_application("stu-1", "off-1", "comp-1", status, offerTitle="SENTINEL-Titre",
                          studentName="SENTINEL-Prenom SENTINEL-Nom")


def apply(user=STUDENT):
    return invoke(mod(), "POST /v1/offers/{id}/applications", user, None, {"id": "off-1"})


def act(action, user):
    return invoke(mod(), ROUTE, user, {"action": action}, {"offerId": "off-1", "studentId": "stu-1"})


def notes(user_id):
    return table_of("notifications").query(
        KeyConditionExpression="userId = :u", ExpressionAttributeValues={":u": user_id})["Items"]


def shape(note):
    return (note["type"], note["refType"], note["refId"], note["level"])


def assert_clean(note):
    text = note["title"] + " " + note["body"]
    for secret in SECRETS + ("off-1", "stu-1", "comp-1", "#"):
        assert secret not in text
    assert FRENCH_MARK in note["body"]


# ----------------------------------------------------------------------------- apply
def test_apply_notifies_the_company_of_the_offer_once(stack):
    setup(status=None, active=0)
    status, body = apply()
    assert status == 201 and body["status"] == "PENDING"
    assert [shape(n) for n in notes("comp-1")] == [
        ("APPLICATION_RECEIVED", "APPLICATION", "off-1#stu-1", "INFO")]
    assert_clean(notes("comp-1")[0])
    assert notes("stu-1") == [] and notes("comp-2") == []


@pytest.mark.parametrize("prepare", ["duplicate", "limit", "closed"])
def test_a_refused_apply_notifies_nobody(stack, prepare):
    setup(status="PENDING" if prepare == "duplicate" else None,
          active=5 if prepare == "limit" else 1)
    if prepare == "closed":
        table_of("offers").update_item(Key={"offerId": "off-1"}, UpdateExpression="SET #s = :c",
                                       ExpressionAttributeNames={"#s": "status"},
                                       ExpressionAttributeValues={":c": "CLOSED"})
    assert apply()[0] == 409
    assert notes("comp-1") == [] and notes("stu-1") == []


# --------------------------------------------------------------- company actions -> student
@pytest.mark.parametrize("action,start", [("in_progress", "VIEWED"), ("accept", "PENDING"),
                                          ("accept", "IN_PROGRESS"), ("reject", "VIEWED")])
def test_company_action_notifies_the_student_once(stack, action, start):
    setup(start)
    assert act(action, COMPANY)[0] == 200
    assert [shape(n) for n in notes("stu-1")] == [
        ("APPLICATION_STATUS_CHANGED", "APPLICATION", "off-1#stu-1", "INFO")]
    assert_clean(notes("stu-1")[0])
    assert notes("comp-1") == [] and notes("comp-2") == []


# --------------------------------------------------------------- student actions -> company
@pytest.mark.parametrize("action,start", [("decline", "ACCEPTED"), ("withdraw", "PENDING"),
                                          ("withdraw", "IN_PROGRESS")])
def test_student_action_notifies_the_company_once(stack, action, start):
    setup(start)
    assert act(action, STUDENT)[0] == 200
    assert [shape(n) for n in notes("comp-1")] == [
        ("APPLICATION_STATUS_CHANGED", "APPLICATION", "off-1#stu-1", "INFO")]
    assert_clean(notes("comp-1")[0])
    assert notes("stu-1") == [] and notes("comp-2") == []


def test_the_status_change_text_is_the_same_for_both_recipients(stack):
    setup("PENDING")
    act("accept", COMPANY)
    act("decline", STUDENT)
    student_note, company_note = notes("stu-1")[0], notes("comp-1")[0]
    assert (student_note["title"], student_note["body"]) == (company_note["title"], company_note["body"])


# ------------------------------------------------------------------- confirm: not duplicated
def test_confirm_keeps_its_single_convention_notification(stack):
    conv = open_convention()
    assert [shape(n) for n in notes("comp-1")] == [
        ("CONVENTION_SIGNATURE_REQUIRED", "CONVENTION", conv["conventionId"], "WARNING")]
    assert notes("stu-1") == []


# -------------------------------------------------------------- no notification, no side effect
def test_opening_the_list_marks_viewed_without_any_notification(stack):
    setup("PENDING")
    status, body = invoke(mod(), "GET /v1/offers/{id}/applications", COMPANY, None, {"id": "off-1"})
    assert status == 200 and body["items"][0]["status"] == "VIEWED"
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == "VIEWED"
    assert notes("comp-1") == [] and notes("stu-1") == []


@pytest.mark.parametrize("action,user,start,expected", [
    ("accept", COMPANY, "REJECTED", 409), ("in_progress", COMPANY, "PENDING", 409),
    ("decline", STUDENT, "PENDING", 409), ("accept", ("comp-2", "ENT"), "PENDING", 403),
    ("accept", STUDENT, "PENDING", 403), ("withdraw", ("stu-2", "ETU", "ETAB1"), "PENDING", 403)])
def test_a_refused_action_notifies_nobody(stack, action, user, start, expected):
    setup(start)
    assert act(action, user)[0] == expected
    assert notes("comp-1") == [] and notes("stu-1") == [] and notes("comp-2") == []


# ------------------------------------------------------------------------------ best effort
def boom(*args, **kwargs):
    raise RuntimeError("notifications down")


def test_a_notification_failure_never_fails_apply(stack, monkeypatch, capsys):
    setup(status=None, active=0)
    monkeypatch.setattr("common.application_notify.create_notification", boom)
    status, body = apply()
    assert status == 201 and body["status"] == "PENDING"
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == "PENDING"
    assert read_item("users", userId="stu-1")["activeCount"] == 1
    assert "notification_failed" in capsys.readouterr().out


@pytest.mark.parametrize("action,user,start,target", [
    ("in_progress", COMPANY, "VIEWED", "IN_PROGRESS"), ("accept", COMPANY, "PENDING", "ACCEPTED"),
    ("reject", COMPANY, "PENDING", "REJECTED"), ("decline", STUDENT, "ACCEPTED", "DECLINED"),
    ("withdraw", STUDENT, "PENDING", "WITHDRAWN")])
def test_a_notification_failure_never_fails_a_status_change(stack, monkeypatch, action, user,
                                                            start, target):
    setup(start)
    monkeypatch.setattr("common.application_notify.create_notification", boom)
    status, body = act(action, user)
    assert status == 200 and body["status"] == target
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == target
    if target in ("REJECTED", "DECLINED", "WITHDRAWN"):
        assert read_item("users", userId="stu-1")["activeCount"] == 0


def test_a_missing_notifications_table_never_fails_the_operation(stack, monkeypatch):
    setup(status=None, active=0)
    monkeypatch.delenv("TABLE_NOTIFICATIONS")
    assert apply()[0] == 201
    assert act("accept", COMPANY)[0] == 200
    assert read_item("applications", studentId="stu-1", offerId="off-1")["status"] == "ACCEPTED"


# ----------------------------------------------------------------------------------- texts
def test_texts_never_contain_user_written_content(stack):
    setup(status=None, active=0)
    apply()
    act("accept", COMPANY)
    act("decline", STUDENT)
    all_notes = notes("comp-1") + notes("stu-1")
    assert len(all_notes) == 3
    for note in all_notes:
        assert_clean(note)
