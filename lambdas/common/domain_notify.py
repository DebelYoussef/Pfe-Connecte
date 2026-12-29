"""Outbox event helpers for supervision, journal and report notifications."""
import uuid

from boto3.dynamodb.types import TypeSerializer

from .db import now_iso, table_name

TEXTS = {
    "SUPERVISION_REQUESTED": (
        "Nouvelle demande de supervision",
        "Une demande de supervision vous attend. Ouvrez PFE Connect pour la consulter.",
    ),
    "SUPERVISION_RESPONDED": (
        "Demande de supervision mise à jour",
        "Votre demande de supervision a reçu une réponse. Ouvrez PFE Connect pour la consulter.",
    ),
    "SUPERVISION_ASSIGNED": (
        "Supervision attribuée",
        "Une supervision vous a été attribuée. Ouvrez PFE Connect pour la consulter.",
    ),
    "JOURNAL_SUBMITTED": (
        "Nouveau journal de stage",
        "Une nouvelle entrée de journal attend votre action. Ouvrez PFE Connect pour la consulter.",
    ),
    "JOURNAL_VALIDATED": (
        "Journal validé",
        "Une entrée de journal a été validée. Ouvrez PFE Connect pour la consulter.",
    ),
    "JOURNAL_CHANGES_REQUESTED": (
        "Modifications demandées",
        "Des modifications sont demandées pour une entrée de journal. Ouvrez PFE Connect pour la consulter.",
    ),
    "JOURNAL_RESUBMITTED": (
        "Journal corrigé",
        "Une entrée de journal corrigée attend votre action. Ouvrez PFE Connect pour la consulter.",
    ),
    "REPORT_SUBMITTED": (
        "Nouveau rapport à évaluer",
        "Un rapport de stage attend votre évaluation. Ouvrez PFE Connect pour le consulter.",
    ),
    "REPORT_REVIEWED": (
        "Rapport évalué",
        "Votre rapport de stage a reçu une évaluation. Ouvrez PFE Connect pour la consulter.",
    ),
    "REPORT_VALIDATED": (
        "Rapport validé",
        "Un rapport de stage a été validé. Ouvrez PFE Connect pour le consulter.",
    ),
}

EVENT_FIELDS = (
    "eventId", "createdAt", "recipientId", "type", "refType", "refId", "level",
)
_SERIALIZER = TypeSerializer()


def create_event(recipient_id, type_, ref_type, ref_id, level="INFO"):
    """Build the minimal, immutable event that is stored with a business transaction."""
    if not recipient_id:
        return None
    if type_ not in TEXTS:
        raise ValueError(f"Unknown domain notification type: {type_}")
    return {
        "eventId": str(uuid.uuid4()),
        "createdAt": now_iso(),
        "recipientId": recipient_id,
        "type": type_,
        "refType": ref_type,
        "refId": ref_id,
        "level": level,
    }


def outbox_put(event):
    """Return a conditional TransactWrite Put for a NotificationOutbox event."""
    if event is None:
        return None
    item = {
        **event,
        "status": "PENDING",
        "dispatchAt": event["createdAt"],
        "attempts": 0,
    }
    return {
        "Put": {
            "TableName": table_name("notificationoutbox"),
            "Item": {key: _SERIALIZER.serialize(value) for key, value in item.items()},
            "ConditionExpression": "attribute_not_exists(#id)",
            "ExpressionAttributeNames": {"#id": "eventId"},
        },
    }
