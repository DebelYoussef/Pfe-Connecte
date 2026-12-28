"""Scheduled dispatcher for the supervision and journal notification outbox."""
import datetime
import json
import os

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import BotoCoreError, ClientError

from common.db import client as dynamodb_client, table_name

BATCH_SIZE = 10
RETRY_DELAY_SECONDS = 60
_DESERIALIZER = TypeDeserializer()
_EVENT_FIELDS = (
    "eventId", "createdAt", "recipientId", "type", "refType", "refId", "level",
)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(event_name, event_id=None, message_id=None, notification_type=None,
         result=None, error_type=None):
    record = {
        "level": "ERROR" if error_type else "INFO",
        "event": event_name,
        "eventId": event_id,
        "messageId": message_id,
        "notificationType": notification_type,
        "result": result,
    }
    if error_type:
        record["errorType"] = error_type
    print(json.dumps(record, separators=(",", ":")))


def _deserialize(item):
    return {key: _DESERIALIZER.deserialize(value) for key, value in item.items()}


def _pending_events():
    response = dynamodb_client().query(
        TableName=table_name("notificationoutbox"),
        IndexName="pendingByStatus",
        KeyConditionExpression="#status = :pending AND #dispatch <= :due",
        ExpressionAttributeNames={
            "#status": "status", "#id": "eventId", "#dispatch": "dispatchAt",
            "#attempts": "attempts", "#created": "createdAt",
            "#recipient": "recipientId", "#type": "type", "#refType": "refType",
            "#refId": "refId", "#level": "level",
        },
        ExpressionAttributeValues={
            ":pending": {"S": "PENDING"},
            ":due": {"S": _iso(_now())},
        },
        ProjectionExpression=(
            "#id,#created,#dispatch,#attempts,#recipient,#type,#refType,#refId,#level"),
        Limit=BATCH_SIZE,
    )
    return [_deserialize(item) for item in response.get("Items", [])]


def _enqueue(events, queue_url):
    entries = [
        {"Id": event["eventId"], "MessageBody": json.dumps(
            {key: event[key] for key in _EVENT_FIELDS}, separators=(",", ":"))}
        for event in events
    ]
    response = boto3.client("sqs").send_message_batch(
        QueueUrl=queue_url,
        Entries=entries,
    )
    return (
        {entry["Id"]: entry.get("MessageId") for entry in response.get("Successful", [])},
        {entry["Id"]: entry for entry in response.get("Failed", [])},
    )


def _remove_pending_event(event_id):
    dynamodb_client().delete_item(
        TableName=table_name("notificationoutbox"),
        Key={"eventId": {"S": event_id}},
        ConditionExpression="#status = :pending",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={":pending": {"S": "PENDING"}},
    )


def _defer_pending_event(event_id):
    next_attempt = _iso(_now() + datetime.timedelta(seconds=RETRY_DELAY_SECONDS))
    dynamodb_client().update_item(
        TableName=table_name("notificationoutbox"),
        Key={"eventId": {"S": event_id}},
        UpdateExpression="SET #dispatch = :next, #attempts = if_not_exists(#attempts, :zero) + :one",
        ConditionExpression="#status = :pending",
        ExpressionAttributeNames={
            "#status": "status", "#dispatch": "dispatchAt", "#attempts": "attempts",
        },
        ExpressionAttributeValues={
            ":pending": {"S": "PENDING"},
            ":next": {"S": next_attempt},
            ":zero": {"N": "0"},
            ":one": {"N": "1"},
        },
    )


def _log_deferred(item, result, error_type, message_id=None):
    try:
        _defer_pending_event(item["eventId"])
    except (BotoCoreError, ClientError, RuntimeError) as err:
        _log(
            "notification_outbox_dispatch_failed",
            event_id=item["eventId"],
            message_id=message_id,
            notification_type=item["type"],
            result="retry_schedule_failed",
            error_type=type(err).__name__,
        )
        return
    _log(
        "notification_outbox_dispatch_failed",
        event_id=item["eventId"],
        message_id=message_id,
        notification_type=item["type"],
        result=result,
        error_type=error_type,
    )


def handler(event, context):
    try:
        events = _pending_events()
    except (BotoCoreError, ClientError, RuntimeError) as err:
        _log("notification_outbox_dispatch_failed",
             result="query_failed", error_type=type(err).__name__)
        return {"dispatched": 0, "pending": None}

    if not events:
        return {"dispatched": 0, "pending": 0}

    queue_url = os.environ.get("DOMAIN_NOTIFICATION_QUEUE_URL")
    if not queue_url:
        for item in events:
            _log_deferred(item, "queue_url_missing", "MissingQueueUrl")
        return {"dispatched": 0, "pending": len(events)}

    try:
        successful, failed = _enqueue(events, queue_url)
    except (BotoCoreError, ClientError, RuntimeError) as err:
        for item in events:
            _log_deferred(item, "enqueue_failed", type(err).__name__)
        return {"dispatched": 0, "pending": len(events)}

    dispatched = 0
    for item in events:
        event_id = item["eventId"]
        if event_id in failed or event_id not in successful:
            failure = failed.get(event_id, {})
            _log_deferred(
                item, "enqueue_failed", failure.get("Code", "SendMessageBatchFailed"))
            continue
        try:
            _remove_pending_event(event_id)
        except (BotoCoreError, ClientError, RuntimeError) as err:
            _log_deferred(
                item, "outbox_delete_failed", type(err).__name__,
                message_id=successful[event_id])
            continue
        dispatched += 1
        _log(
            "notification_outbox_dispatched",
            event_id=event_id,
            message_id=successful[event_id],
            notification_type=item["type"],
            result="enqueued",
        )

    return {"dispatched": dispatched, "pending": len(events) - dispatched}
