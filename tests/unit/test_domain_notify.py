"""Outbox event construction and conditional writes."""
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

from support import boto3, stack

domain_notify = __import__("common.domain_notify", fromlist=["domain_notify"])


def _deserialize(item):
    decoder = TypeDeserializer()
    return {key: decoder.deserialize(value) for key, value in item.items()}


def test_event_contains_only_minimal_notification_fields(stack):
    event = domain_notify.create_event(
        "teacher-1", "SUPERVISION_REQUESTED", "SUPERVISION", "student-1", "WARNING")

    assert set(event) == set(domain_notify.EVENT_FIELDS)
    assert event["recipientId"] == "teacher-1"
    assert event["type"] == "SUPERVISION_REQUESTED"
    assert event["refId"] == "student-1"
    assert event["createdAt"].endswith("Z")

    put = domain_notify.outbox_put(event)["Put"]
    stored = _deserialize(put["Item"])
    assert stored["status"] == "PENDING"
    assert stored["dispatchAt"] == stored["createdAt"]
    assert stored["attempts"] == 0
    assert not {"values", "templateSnapshot", "journalContent", "comment"} & set(stored)


def test_missing_recipient_does_not_create_an_outbox_write(stack):
    assert domain_notify.create_event(
        None, "SUPERVISION_ASSIGNED", "SUPERVISION", "student-1") is None
    assert domain_notify.outbox_put(None) is None


def test_outbox_event_id_is_a_conditional_deduplication_key(stack):
    event = {
        "eventId": "stable-event-id",
        "createdAt": "2026-12-07T12:00:00Z",
        "recipientId": "student-1",
        "type": "JOURNAL_VALIDATED",
        "refType": "JOURNAL",
        "refId": "student-1#2026-W49",
        "level": "INFO",
    }
    client = boto3.client("dynamodb")
    client.transact_write_items(
        TransactItems=[domain_notify.outbox_put(event)])

    try:
        client.transact_write_items(
            TransactItems=[domain_notify.outbox_put(event)])
    except ClientError as err:
        assert err.response["Error"]["Code"] == "TransactionCanceledException"
    else:
        raise AssertionError("A duplicate event id must not overwrite an outbox event")

    item = boto3.resource("dynamodb").Table(
        domain_notify.table_name("notificationoutbox")
    ).get_item(Key={"eventId": "stable-event-id"})["Item"]
    assert item["eventId"] == event["eventId"]
    assert item["status"] == "PENDING"
