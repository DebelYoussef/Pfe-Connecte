"""Journal authorization, state transitions, convention gates and pagination."""
import re

import pytest
from boto3.dynamodb.conditions import Key

from support import (
    call, calls, handler_module, read_item, stack, store_student, store_user, table_of,
    token_for,
)

journals = handler_module("journals")
WEEK = "2026-W42"


def pending_notifications():
    return table_of("notificationoutbox").query(
        IndexName="pendingByStatus",
        KeyConditionExpression=Key("status").eq("PENDING"),
    )["Items"]


def setup_domain(convention_state="APPROVED", company_id="ent1"):
    student = store_student(
        "s1", conventionId="conv1", stageEtab="ETAB1",
        lastJournal="2026-10-01T10:00:00Z")
    teacher = store_user("ens1", "ENS", etab="ETAB1")
    company = store_user("ent1", "ENT", companyName="Acme")
    other_company = store_user("ent2", "ENT", companyName="Other")
    table_of("conventions").put_item(Item={
        "conventionId": "conv1", "studentId": "s1", "companyId": company_id,
        "etab": "ETAB1", "state": convention_state, "companyName": "Acme",
    })
    return student, teacher, company, other_company


def save(body=None, week=WEEK, user=("s1", "ETU", "ETAB1")):
    return call(journals, "PUT /v1/journals/{week}", body, token_for(*user),
                path={"week": week})


def test_student_saves_journal_and_updates_utc_last_journal(stack):
    setup_domain()
    status, body = save({"content": "First entry"})

    assert status == 200
    assert body["state"] == "SUBMITTED" and body["validated"] is False
    assert body["changeHistory"] == []
    assert body["submittedAt"].endswith("Z")
    assert read_item("users", userId="s1")["lastJournal"] == body["submittedAt"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", body["submittedAt"])
    events = pending_notifications()
    assert len(events) == 1
    assert events[0]["recipientId"] == "ent1"
    assert events[0]["type"] == "JOURNAL_SUBMITTED"


@pytest.mark.parametrize("state", ["SIGNED_COMPANY", "DRAFT", "SUBMITTED"])
def test_student_cannot_save_before_current_convention_is_approved(stack, state):
    setup_domain(convention_state=state)

    status, error = save({"content": "Not yet"})

    assert status == 409 and error["error"]["code"] == "CONFLICT"
    assert read_item("journals", studentId="s1", week=WEEK) is None
    assert read_item("users", userId="s1")["lastJournal"] == "2026-10-01T10:00:00Z"
    assert pending_notifications() == []


def test_student_resubmission_appends_change_history_and_updates_last_journal(stack):
    setup_domain()
    assert save({"content": "Original"})[0] == 200
    status, requested = call(
        journals, "POST /v1/journals/{studentId}/{week}/request-changes",
        {"comment": "Please add the outcome."}, token_for("ent1", "ENT"),
        path={"studentId": "s1", "week": WEEK})
    assert status == 200 and requested["state"] == "CHANGES_REQUESTED"
    requested_at = requested["changeRequest"]["requestedAt"]

    status, revised = save({"content": "Revised entry"})

    assert status == 200 and revised["state"] == "SUBMITTED"
    assert revised["changeHistory"] == [{
        "comment": "Please add the outcome.",
        "requestedAt": requested_at,
        "resolvedAt": revised["submittedAt"],
    }]
    assert "changeRequest" not in revised
    assert read_item("users", userId="s1")["lastJournal"] == revised["submittedAt"]
    events = pending_notifications()
    assert {event["type"] for event in events} == {
        "JOURNAL_SUBMITTED", "JOURNAL_CHANGES_REQUESTED", "JOURNAL_RESUBMITTED",
    }


def test_validated_journal_is_final_and_company_can_validate(stack):
    setup_domain()
    assert save({"content": "Final entry"})[0] == 200

    status, validated = call(
        journals, "POST /v1/journals/{studentId}/{week}/validate",
        {"comment": "Looks good"}, token_for("ent1", "ENT"),
        path={"studentId": "s1", "week": WEEK})
    assert status == 200 and validated["state"] == "VALIDATED"
    assert validated["validated"] is True and validated["comment"] == "Looks good"
    events = pending_notifications()
    assert {event["type"] for event in events} == {
        "JOURNAL_SUBMITTED", "JOURNAL_VALIDATED",
    }
    assert next(event for event in events
                if event["type"] == "JOURNAL_VALIDATED")["recipientId"] == "s1"

    status, error = save({"content": "Changed"})
    assert status == 409 and error["error"]["code"] == "JOURNAL_VALIDATED"


def test_ent_must_own_convention_to_read_or_validate(stack):
    setup_domain()
    assert save({"content": "Private entry"})[0] == 200

    status, error = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("ent2", "ENT"), path={"id": "s1"})
    assert status == 403 and error["error"]["code"] == "FORBIDDEN"

    status, error = call(
        journals, "POST /v1/journals/{studentId}/{week}/validate",
        {}, token_for("ent2", "ENT"), path={"studentId": "s1", "week": WEEK})
    assert status == 403 and error["error"]["code"] == "FORBIDDEN"


def test_ens_can_read_only_journals_of_active_supervisees(stack):
    setup_domain()
    assert save({"content": "Teacher-visible entry"})[0] == 200

    status, error = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("ens1", "ENS", "ETAB1"), path={"id": "s1"})
    assert status == 403

    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": "REQUESTED", "etab": "ETAB1",
    })
    status, error = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("ens1", "ENS", "ETAB1"), path={"id": "s1"})
    assert status == 403

    table_of("supervisions").put_item(Item={
        "studentId": "s1", "teacherId": "ens1", "status": "ACCEPTED", "etab": "ETAB1",
    })
    status, body = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("ens1", "ENS", "ETAB1"), path={"id": "s1"})
    assert status == 200 and body["items"][0]["content"] == "Teacher-visible entry"


def test_student_access_is_self_only_and_journal_list_is_paginated(stack, calls):
    setup_domain()
    for week in ("2026-W40", "2026-W41", "2026-W42"):
        table_of("journals").put_item(Item={
            "studentId": "s1", "week": week, "content": week,
            "submittedAt": "2026-10-01T00:00:00Z", "state": "SUBMITTED",
            "validated": False, "changeHistory": [],
        })

    status, error = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("other", "ETU", "ETAB1"), path={"id": "s1"})
    assert status == 403

    first = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("s1", "ETU", "ETAB1"), path={"id": "s1"},
        query={"limit": "2"})
    assert first[0] == 200 and len(first[1]["items"]) == 2 and first[1]["nextCursor"]
    second = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("s1", "ETU", "ETAB1"), path={"id": "s1"},
        query={"limit": "2", "cursor": first[1]["nextCursor"]})
    assert second[0] == 200 and len(second[1]["items"]) == 1
    assert all(table_name == table_of("journals").name for table_name, _ in calls)


def test_change_request_and_validation_reject_non_submitted_state(stack):
    setup_domain()
    assert save({"content": "Entry"})[0] == 200
    assert call(
        journals, "POST /v1/journals/{studentId}/{week}/request-changes",
        {"comment": "Revise"}, token_for("ent1", "ENT"),
        path={"studentId": "s1", "week": WEEK})[0] == 200

    status, error = call(
        journals, "POST /v1/journals/{studentId}/{week}/validate",
        {}, token_for("ent1", "ENT"), path={"studentId": "s1", "week": WEEK})
    assert status == 409 and error["error"]["code"] == "JOURNAL_NOT_SUBMITTED"


def test_legacy_journal_reads_as_submitted_and_is_normalized_on_update(stack):
    setup_domain()
    table_of("journals").put_item(Item={
        "studentId": "s1", "week": WEEK, "content": "Legacy",
        "submittedAt": "2026-10-01T00:00:00Z", "validated": False,
    })

    status, body = call(
        journals, "GET /v1/students/{id}/journals",
        token=token_for("s1", "ETU", "ETAB1"), path={"id": "s1"})
    assert status == 200
    assert body["items"][0]["state"] == "SUBMITTED"
    assert body["items"][0]["changeHistory"] == []

    status, saved = save({"content": "Updated"})
    assert status == 200 and saved["state"] == "SUBMITTED"
    stored = read_item("journals", studentId="s1", week=WEEK)
    assert stored["changeHistory"] == [] and stored["state"] == "SUBMITTED"


@pytest.mark.parametrize("week", ["2025-W53", "2026-W00", "bad"])
def test_put_rejects_invalid_iso_week(stack, week):
    setup_domain()
    status, error = save({"content": "Entry"}, week=week)
    assert status == 400 and error["error"]["code"] == "BAD_REQUEST"
