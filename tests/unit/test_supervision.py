"""Supervision API access, status transitions, pagination and snapshots."""
import pytest
from boto3.dynamodb.conditions import Key

from support import (
    call, calls, handler_module, read_item, stack, store_student, store_user, table_of,
    token_for,
)

supervision = handler_module("supervision")


def pending_notifications():
    return table_of("notificationoutbox").query(
        IndexName="pendingByStatus",
        KeyConditionExpression=Key("status").eq("PENDING"),
    )["Items"]


def convention(student_id="s1", state="APPROVED", company_id="ent1", **attrs):
    item = {
        "conventionId": f"conv-{student_id}",
        "studentId": student_id,
        "companyId": company_id,
        "etab": "ETAB1",
        "state": state,
        "offerTitle": "Internship title",
        "companyName": "Acme",
        "noSupervisorEtab": "ETAB1",
        **attrs,
    }
    table_of("conventions").put_item(Item=item)
    return item


def setup_people(student_id="s1"):
    student = store_student(student_id, conventionId=f"conv-{student_id}")
    teacher = store_user("ens1", "ENS", etab="ETAB1", expertise={"cloud", "reseaux"})
    company = store_user("ent1", "ENT", companyName="Acme")
    responsable = store_user("resp1", "RESP", etab="ETAB1")
    convention(student_id)
    return student, teacher, company, responsable


def test_list_teachers_queries_institution_and_normalizes_expertise(stack, calls):
    setup_people()
    store_user("ens2", "ENS", etab="ETAB1", expertise={"python"})
    store_user("ens3", "ENS", etab="ETAB2", expertise={"reseaux"})

    status, body = call(
        supervision, "GET /v1/teachers", token=token_for("s1", "ETU", "ETAB1"),
        query={"expertise": "Réseaux"})

    assert status == 200
    assert [item["userId"] for item in body["items"]] == ["ens1"]
    assert body["items"][0]["expertise"] == ["cloud", "reseaux"]
    assert body["nextCursor"] is None
    assert calls == [(table_of("users").name, "byEtabRole")]


def test_list_teachers_paginates_without_losing_filtered_items(stack):
    setup_people()
    store_user("ens2", "ENS", etab="ETAB1", expertise={"cloud"})
    store_user("ens3", "ENS", etab="ETAB1", expertise={"python"})

    first = call(supervision, "GET /v1/teachers",
                 token=token_for("resp1", "RESP", "ETAB1"),
                 query={"expertise": "cloud", "limit": "1"})
    assert first[0] == 200 and len(first[1]["items"]) == 1
    assert first[1]["nextCursor"]
    second = call(supervision, "GET /v1/teachers",
                  token=token_for("resp1", "RESP", "ETAB1"),
                  query={"expertise": "cloud", "limit": "1",
                         "cursor": first[1]["nextCursor"]})
    assert second[0] == 200 and len(second[1]["items"]) == 1
    assert {first[1]["items"][0]["userId"], second[1]["items"][0]["userId"]} == {
        "ens1", "ens2"}


def test_request_requires_approved_convention_and_copies_snapshots(stack):
    student, _, _, _ = setup_people()
    status, body = call(
        supervision, "POST /v1/supervision/request", {"teacherId": "ens1"},
        token_for(student["userId"], "ETU", "ETAB1"))

    assert status == 201
    assert body["status"] == "REQUESTED"
    assert body["studentName"] == "Sara Ben Ali"
    assert body["teacherName"] == "First Last"
    assert body["subjectTitle"] == "Internship title"
    assert body["companyName"] == "Acme"
    assert read_item("supervisions", studentId="s1")["status"] == "REQUESTED"
    events = pending_notifications()
    assert len(events) == 1
    assert events[0]["recipientId"] == "ens1"
    assert events[0]["type"] == "SUPERVISION_REQUESTED"

    convention("s1", state="SIGNED_COMPANY")
    status, error = call(
        supervision, "POST /v1/supervision/request", {"teacherId": "ens1"},
        token_for("s1", "ETU", "ETAB1"))
    assert status == 409 and error["error"]["code"] == "CONFLICT"
    assert len(pending_notifications()) == 1


def test_supervision_request_rejects_cross_institution_teacher(stack):
    setup_people()
    store_user("ens2", "ENS", etab="ETAB2", expertise={"cloud"})

    status, error = call(
        supervision, "POST /v1/supervision/request", {"teacherId": "ens2"},
        token_for("s1", "ETU", "ETAB1"))

    assert status == 403 and error["error"]["code"] == "FORBIDDEN"
    assert read_item("supervisions", studentId="s1") is None


def test_teacher_lists_only_own_requests_by_requested_status(stack, calls):
    setup_people()
    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": "REQUESTED", "etab": "ETAB1",
    })
    table_of("supervisions").put_item(Item={
        "studentId": "s2", "teacherId": "ens2", "status": "REQUESTED", "etab": "ETAB1",
    })

    status, body = call(supervision, "GET /v1/supervision/requests",
                        token=token_for("ens1", "ENS", "ETAB1"))

    assert status == 200 and [item["studentId"] for item in body["items"]] == ["s1"]
    assert calls == [(table_of("supervisions").name, "byTeacher")]


def test_teacher_response_accepts_and_declines_only_its_request(stack):
    setup_people()
    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": "REQUESTED", "etab": "ETAB1",
    })
    status, accepted = call(
        supervision, "POST /v1/supervision/{studentId}/respond",
        {"decision": "ACCEPTED"}, token_for("ens1", "ENS", "ETAB1"),
        path={"studentId": "s1"})
    assert status == 200 and accepted["status"] == "ACCEPTED"
    assert "noSupervisorEtab" not in read_item("conventions", conventionId="conv-s1")

    table_of("supervisions").put_item(Item={
        "studentId": "s2", "teacherId": "ens1", "status": "REQUESTED", "etab": "ETAB1",
    })
    status, declined = call(
        supervision, "POST /v1/supervision/{studentId}/respond",
        {"decision": "DECLINED"}, token_for("ens1", "ENS", "ETAB1"),
        path={"studentId": "s2"})
    assert status == 200 and declined["status"] == "DECLINED"
    status, error = call(
        supervision, "POST /v1/supervision/{studentId}/respond",
        {"decision": "ACCEPTED"}, token_for("ens1", "ENS", "ETAB1"),
        path={"studentId": "s2"})
    assert status == 409 and error["error"]["code"] == "CONFLICT"


@pytest.mark.parametrize("old_status", ["ACCEPTED", "ASSIGNED"])
def test_responsable_replaces_an_existing_supervisor(stack, old_status):
    setup_people()
    store_user("ens2", "ENS", etab="ETAB1", expertise={"aws"})
    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": old_status, "etab": "ETAB1",
    })

    status, body = call(
        supervision, "POST /v1/supervision/{studentId}/assign",
        {"teacherId": "ens2"}, token_for("resp1", "RESP", "ETAB1"),
        path={"studentId": "s1"})

    assert status == 200
    assert body["teacherId"] == "ens2" and body["status"] == "ASSIGNED"
    assert body["assignedBy"] == "resp1"
    assert read_item("supervisions", studentId="s1")["teacherId"] == "ens2"
    events = pending_notifications()
    assert {item["recipientId"] for item in events} == {"s1", "ens2"}
    assert all(item["type"] == "SUPERVISION_ASSIGNED" for item in events)


@pytest.mark.parametrize("old_status", ["REQUESTED", "DECLINED"])
def test_responsable_does_not_replace_non_supervised_records(stack, old_status):
    setup_people()
    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": old_status, "etab": "ETAB1",
    })

    status, error = call(
        supervision, "POST /v1/supervision/{studentId}/assign",
        {"teacherId": "ens1"}, token_for("resp1", "RESP", "ETAB1"),
        path={"studentId": "s1"})

    assert status == 409 and error["error"]["code"] == "CONFLICT"
    assert read_item("supervisions", studentId="s1")["status"] == old_status


def test_student_gets_its_record_or_null(stack):
    setup_people()
    status, body = call(
        supervision, "GET /v1/students/me/supervision",
        token=token_for("s1", "ETU", "ETAB1"))
    assert status == 200 and body == {"supervision": None}

    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": "DECLINED", "etab": "ETAB1",
    })
    status, body = call(
        supervision, "GET /v1/students/me/supervision",
        token=token_for("s1", "ETU", "ETAB1"))
    assert status == 200 and body["supervision"]["status"] == "DECLINED"


@pytest.mark.parametrize("state", ["DRAFT", "SUBMITTED", "SIGNED_STUDENT", "SIGNED_COMPANY"])
def test_assign_refuses_a_convention_that_is_not_approved(stack, state):
    setup_people()
    convention("s1", state=state)

    status, error = call(
        supervision, "POST /v1/supervision/{studentId}/assign",
        {"teacherId": "ens1"}, token_for("resp1", "RESP", "ETAB1"),
        path={"studentId": "s1"})

    assert status == 409 and error["error"]["code"] == "CONFLICT"
    assert read_item("supervisions", studentId="s1") is None
    assert pending_notifications() == []


def test_assign_checks_the_convention_state_inside_the_transaction(stack, monkeypatch):
    setup_people()
    stale = convention("s1")
    convention("s1", state="DRAFT")  # reopened after the handler's read
    reads = iter([stale])
    real = supervision._get_convention
    monkeypatch.setattr(supervision, "_get_convention",
                        lambda cid: next(reads, None) or real(cid))

    status, error = call(
        supervision, "POST /v1/supervision/{studentId}/assign",
        {"teacherId": "ens1"}, token_for("resp1", "RESP", "ETAB1"),
        path={"studentId": "s1"})

    assert status == 409 and error["error"]["code"] == "CONFLICT"
    assert read_item("supervisions", studentId="s1") is None
    assert read_item("conventions", conventionId="conv-s1")["noSupervisorEtab"] == "ETAB1"
    assert pending_notifications() == []
