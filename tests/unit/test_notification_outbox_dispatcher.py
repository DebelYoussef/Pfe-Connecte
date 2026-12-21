"""Scheduled outbox dispatch, retry, and duplicate delivery behavior."""
import datetime
import json
from types import SimpleNamespace

from botocore.exceptions import ClientError
from boto3.dynamodb.conditions import Key

from support import handler_module, stack, table_of

dispatcher = handler_module("notification_outbox_dispatcher")


def _event(event_id="event-1"):
    return {
        "eventId": event_id,
        "createdAt": "2000-12-07T12:00:00Z",
        "recipientId": "student-1",
        "type": "JOURNAL_VALIDATED",
        "refType": "JOURNAL",
        "refId": "student-1#2026-W49",
        "level": "INFO",
    }


def _put(event):
    table_of("notificationoutbox").put_item(
        Item={**event, "status": "PENDING", "dispatchAt": event["createdAt"],
              "attempts": 0})


def _pending(event_id):
    return table_of("notificationoutbox").get_item(
        Key={"eventId": event_id}).get("Item")


def test_missing_queue_url_leaves_outbox_item_pending(stack, monkeypatch, capsys):
    _put(_event())
    monkeypatch.delenv("DOMAIN_NOTIFICATION_QUEUE_URL", raising=False)

    assert dispatcher.handler({}, None) == {"dispatched": 0, "pending": 1}
    assert _pending("event-1")["status"] == "PENDING"
    log = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert log["event"] == "notification_outbox_dispatch_failed"
    assert log["eventId"] == "event-1"
    assert log["errorType"] == "MissingQueueUrl"


def test_enqueue_failure_is_logged_and_retried_on_next_scheduled_run(
        stack, monkeypatch, capsys):
    _put(_event())
    monkeypatch.setenv("DOMAIN_NOTIFICATION_QUEUE_URL", "https://sqs.test/queue")
    clock = [datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)]
    monkeypatch.setattr(dispatcher, "_now", lambda: clock[0])
    calls = []

    def enqueue(events, queue_url):
        calls.append((events, queue_url))
        if len(calls) == 1:
            raise ClientError(
                {"Error": {"Code": "ServiceUnavailable", "Message": "offline"}},
                "SendMessageBatch",
            )
        return {"event-1": "sqs-message-1"}, {}

    monkeypatch.setattr(dispatcher, "_enqueue", enqueue)

    assert dispatcher.handler({}, None) == {"dispatched": 0, "pending": 1}
    assert _pending("event-1")["status"] == "PENDING"
    clock[0] += datetime.timedelta(seconds=61)
    assert dispatcher.handler({}, None) == {"dispatched": 1, "pending": 0}
    assert _pending("event-1") is None
    assert len(calls) == 2
    dispatched_event = calls[1][0][0]
    assert dispatched_event == _event() | {
        "dispatchAt": "2020-01-01T00:01:00Z", "attempts": 1,
    }
    assert calls[1][1] == "https://sqs.test/queue"
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert logs[0]["eventId"] == "event-1"
    assert logs[0]["errorType"] == "ClientError"
    assert logs[-1]["messageId"] == "sqs-message-1"
    assert logs[-1]["result"] == "enqueued"


def test_partial_batch_failure_defers_only_failed_event(stack, monkeypatch):
    _put(_event("event-1"))
    _put(_event("event-2"))
    monkeypatch.setenv("DOMAIN_NOTIFICATION_QUEUE_URL", "https://sqs.test/queue")
    clock = [datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)]
    monkeypatch.setattr(dispatcher, "_now", lambda: clock[0])

    def enqueue(events, queue_url):
        return (
            {"event-1": "sqs-message-1"},
            {"event-2": {"Code": "ServiceUnavailable"}},
        )

    monkeypatch.setattr(dispatcher, "_enqueue", enqueue)

    assert dispatcher.handler({}, None) == {"dispatched": 1, "pending": 1}
    assert _pending("event-1") is None
    pending = _pending("event-2")
    assert pending["attempts"] == 1
    assert pending["dispatchAt"] == "2020-01-01T00:01:00Z"


def test_successful_sqs_send_with_failed_outbox_delete_reuses_event_id(
        stack, monkeypatch, capsys):
    _put(_event())
    monkeypatch.setenv("DOMAIN_NOTIFICATION_QUEUE_URL", "https://sqs.test/queue")
    clock = [datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)]
    monkeypatch.setattr(dispatcher, "_now", lambda: clock[0])
    calls = []

    def enqueue(events, queue_url):
        calls.append((events, queue_url))
        return {"event-1": f"sqs-message-{len(calls)}"}, {}

    monkeypatch.setattr(dispatcher, "_enqueue", enqueue)
    real_remove = dispatcher._remove_pending_event
    removal_count = []

    def fail_first_remove(event_id):
        removal_count.append(event_id)
        if len(removal_count) == 1:
            raise RuntimeError("temporary DynamoDB failure")
        real_remove(event_id)

    monkeypatch.setattr(dispatcher, "_remove_pending_event", fail_first_remove)

    assert dispatcher.handler({}, None) == {"dispatched": 0, "pending": 1}
    assert _pending("event-1")["status"] == "PENDING"
    clock[0] += datetime.timedelta(seconds=61)
    assert dispatcher.handler({}, None) == {"dispatched": 1, "pending": 0}
    assert _pending("event-1") is None

    events = [call[0][0] for call in calls]
    assert events[0]["eventId"] == events[1]["eventId"] == "event-1"
    failure = json.loads(capsys.readouterr().out.splitlines()[0])
    assert failure["result"] == "outbox_delete_failed"
    assert failure["errorType"] == "RuntimeError"


def test_dispatcher_queries_pending_index_without_scan(stack):
    _put(_event())
    events = dispatcher._pending_events()
    assert [event["eventId"] for event in events] == ["event-1"]
    assert table_of("notificationoutbox").query(
        IndexName="pendingByStatus",
        KeyConditionExpression=Key("status").eq("PENDING"),
    )["Count"] == 1


def test_sqs_payload_contains_only_the_notification_event_fields(monkeypatch):
    captured = {}

    class FakeSQS:
        def send_message_batch(self, **kwargs):
            captured.update(kwargs)
            return {"Successful": [{"Id": "event-1", "MessageId": "sqs-message-1"}]}

    monkeypatch.setattr(
        dispatcher, "boto3", SimpleNamespace(client=lambda service: FakeSQS()))
    event = {
        **_event(),
        "status": "PENDING",
        "dispatchAt": "2000-12-07T12:00:00Z",
        "attempts": 2,
    }

    successful, failed = dispatcher._enqueue([event], "https://sqs.test/queue")

    assert captured["QueueUrl"] == "https://sqs.test/queue"
    assert set(json.loads(captured["Entries"][0]["MessageBody"])) == {
        "eventId", "createdAt", "recipientId", "type", "refType", "refId", "level",
    }
    assert successful == {"event-1": "sqs-message-1"}
    assert failed == {}
