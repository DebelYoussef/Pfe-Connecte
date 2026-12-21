"""The SQS worker writes fixed-text notifications idempotently."""
import json

from boto3.dynamodb.conditions import Key

from support import handler_module, stack, table_of

worker = handler_module("domain_notification_worker")


def _record(event, message_id="message-1"):
    return {"messageId": message_id, "body": json.dumps(event)}


def _event():
    return {
        "eventId": "event-123",
        "createdAt": "2026-12-07T12:00:00Z",
        "recipientId": "student-1",
        "type": "JOURNAL_CHANGES_REQUESTED",
        "refType": "JOURNAL",
        "refId": "student-1#2026-W49",
        "level": "WARNING",
    }


def test_worker_writes_fixed_text_and_deduplicates_sqs_redelivery(
        stack, monkeypatch, capsys):
    monkeypatch.setenv("SNS_NOTIFICATION_TOPIC_ARN", "arn:aws:sns:us-east-1:123:emails")
    monkeypatch.setenv("SNS_EMAIL_SUBSCRIPTIONS_ISOLATED", "true")
    record = _record(_event())

    assert worker.handler({"Records": [record]}, None) == {"batchItemFailures": []}
    assert worker.handler({"Records": [record]}, None) == {"batchItemFailures": []}

    items = table_of("notifications").query(
        KeyConditionExpression=Key("userId").eq("student-1"),
    )["Items"]
    assert len(items) == 1
    assert items[0]["title"] == "Modifications demandées"
    assert items[0]["body"] == (
        "Des modifications sont demandées pour une entrée de journal. "
        "Ouvrez PFE Connect pour la consulter.")
    assert items[0]["sk"] == "2026-12-07T12:00:00Z#event-123"
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [entry["result"] for entry in logs] == [
        "in_app_created_email_disabled",
        "in_app_duplicate_email_disabled",
    ]
    assert all(entry["eventId"] == "event-123" for entry in logs)
    assert all(entry["messageId"] == "message-1" for entry in logs)
    assert all(entry["notificationType"] == "JOURNAL_CHANGES_REQUESTED" for entry in logs)


def test_worker_ignores_sns_configuration_and_email_remains_disabled(
        stack, monkeypatch, capsys):
    monkeypatch.setenv("SNS_NOTIFICATION_TOPIC_ARN", "arn:aws:sns:us-east-1:123:emails")
    monkeypatch.setenv("SNS_EMAIL_SUBSCRIPTIONS_ISOLATED", "true")
    assert worker.handler({"Records": [_record(_event())]}, None) == {
        "batchItemFailures": [],
    }
    log = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert log["result"] == "in_app_created_email_disabled"


def test_worker_returns_malformed_events_for_sqs_redrive(stack, capsys):
    assert worker.handler({"Records": [_record({"unexpected": "shape"})]}, None) == {
        "batchItemFailures": [{"itemIdentifier": "message-1"}],
    }
    failure = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert failure["event"] == "domain_notification_failed"
    assert failure["messageId"] == "message-1"
    assert failure["errorType"] == "ValueError"
