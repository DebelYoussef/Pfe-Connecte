"""Convention notifications (docs/schema.md 4.9.2, "Notifications par rôle").

Titles and bodies are FIXED texts per type: they say that something happened and the client opens the
convention designated by refType / refId. Nothing else goes in: no field value, no name, no comment,
no reason of a rejection or a modification. The same text is used for every recipient of a type.
Recipients are explicit user ids; every send is best effort (the transaction already succeeded).
"""
from boto3.dynamodb.conditions import Key

from .db import table
from .notify import create_notification

TEXTS = {
    "CONVENTION_SIGNATURE_REQUIRED": (
        "Convention de stage à signer",
        "Une convention de stage attend votre action. Ouvrez la page de la convention."),
    "CONVENTION_SIGNED": (
        "Convention signée",
        "Une signature a été ajoutée à votre convention de stage. Ouvrez la page de la convention."),
    "CONVENTION_APPROVED": (
        "Convention approuvée",
        "La convention de stage est approuvée. Ouvrez la page de la convention."),
    "CONVENTION_REJECTED": (
        "Convention refusée",
        "La convention de stage a été refusée et renvoyée en correction. "
        "Ouvrez la page de la convention."),
    "CONVENTION_MODIFIED": (
        "Modification de la convention demandée",
        "Une modification de la convention a été demandée : les signatures sont annulées. "
        "Ouvrez la page de la convention."),
    "CONVENTION_CORRECTED": (
        "Convention corrigée",
        "Le responsable a corrigé la convention. Ouvrez la page de la convention."),
}


def resp_ids(etab):
    """userId of every RESP of the institution: Users.byEtabRole, all pages (no Scan)."""
    kwargs = {"IndexName": "byEtabRole",
              "KeyConditionExpression": Key("etab").eq(etab) & Key("role").eq("RESP"),
              "ProjectionExpression": "userId"}
    ids = []
    while True:
        res = table("users").query(**kwargs)
        ids.extend(item["userId"] for item in res.get("Items", []))
        if not res.get("LastEvaluatedKey"):
            return ids
        kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]


def send(req, convention_id, deliveries, exclude=()):
    """deliveries: iterable of (user_id, type, level). One notification per (user, type); the ids
    in `exclude` (the actor) get nothing. A failure is logged and never raised. Returns the count."""
    sent, seen = 0, set(exclude)
    for user_id, type_, level in deliveries:
        if not user_id or (user_id, type_) in seen or user_id in exclude:
            continue
        seen.add((user_id, type_))
        title, body = TEXTS[type_]
        try:
            create_notification(user_id, type_, title, body, "CONVENTION", convention_id, level)
            sent += 1
        except Exception as err:
            req.log.warn("notification_failed", conventionId=convention_id, type=type_,
                         error=type(err).__name__)
    return sent
