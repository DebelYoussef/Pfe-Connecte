"""SQS worker for supervision and journal notifications."""
import json
from botocore.exceptions import ClientError

from common.enums import NOTIFICATION_LEVEL, NOTIFICATION_REF_TYPE, NOTIFICATION_TYPE
from common.notify import create_notification
from common.domain_notify import TEXTS


def _log_event(level, event_name, event_id, message_id, notification_type,
               result, error_type=None):
    log = {
        "level": level,
        "event": event_name,
        "eventId": event_id,
        "messageId": message_id,
        "notificationType": notification_type,
        "result": result,
    }
    if error_type:
        log["errorType"] = error_type
    print(json.dumps(log, separators=(",", ":")))


def _validate_event(raw):
    event = json.loads(raw)
    if not isinstance(event, dict):
        raise ValueError("Notification event must be an object")
    required = {
        "eventId", "createdAt", "recipientId", "type", "refType", "refId", "level",
    }
    if set(event) != required:
        raise ValueError("Notification event has an invalid shape")
    if any(not isinstance(event[key], str) or not event[key] for key in required):
        raise ValueError("Notification event fields must be non-empty strings")
    if event["type"] not in NOTIFICATION_TYPE or event["type"] not in TEXTS:
        raise ValueError("Unknown notification type")
    if event["refType"] not in NOTIFICATION_REF_TYPE:
        raise ValueError("Unknown notification reference type")
    if event["level"] not in NOTIFICATION_LEVEL:
        raise ValueError("Unknown notification level")
    if not event["createdAt"].endswith("Z"):
        raise ValueError("Notification timestamp must be UTC")
    return event


def _write_notification(event):
    title, body = TEXTS[event["type"]]
    try:
        create_notification(
            event["recipientId"], event["type"], title, body,
            event["refType"], event["refId"], event["level"],
            notification_id=event["eventId"], created_at=event["createdAt"],
        )
        return "created"
    except ClientError as err:
        if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return "duplicate"


def handler(event, context):
    failures = []
    for record in event.get("Records", []):
        notification = None
        message_id = record.get("messageId")
        try:
            notification = _validate_event(record["body"])
            in_app_result = _write_notification(notification)
        except Exception as err:
            _log_event(
                "ERROR",
                "domain_notification_failed",
                notification.get("eventId") if notification else None,
                message_id,
                notification.get("type") if notification else None,
                "retry",
                type(err).__name__,
            )
            failures.append({"itemIdentifier": message_id})
        else:
            _log_event(
                "INFO",
                "domain_notification_processed",
                notification["eventId"],
                message_id,
                notification["type"],
                f"in_app_{in_app_result}_email_disabled",
            )
    return {"batchItemFailures": failures}
