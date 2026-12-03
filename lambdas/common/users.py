"""Helpers shared by the Lambdas that write or return Users items (admin and auth)."""
from decimal import Decimal

from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from .db import client, table_name
from .errors import Conflict

# Only the openapi User fields: never passwordHash, gsiAll, the internal sparse keys or the S3 key
# of the CV. `cv` is computed from cvFileName, cvSize and cvUploadedAt (see cv_info).
USER_FIELDS = (
    "userId", "email", "role", "etab", "firstName", "lastName", "department",
    "specialty", "skills", "gouvernorat", "expertise", "companyName",
    "activeCount", "conventionId", "createdAt",
)
LINK_KEYS = ("linkedin", "github", "portfolio")


def plain(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (set, frozenset)):
        return sorted(plain(v) for v in value)
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def cv_info(item):
    """{fileName, size, uploadedAt} of the student's CV, or None. cvUploadedAt decides (schema 4.1)."""
    if not item.get("cvUploadedAt"):
        return None
    return {"fileName": item.get("cvFileName", ""), "size": plain(item.get("cvSize", 0)),
            "uploadedAt": item["cvUploadedAt"]}


def public_links(item):
    """Explicit allow-list of the link keys; {} when none."""
    links = item.get("links") or {}
    return {k: links[k] for k in LINK_KEYS if isinstance(links.get(k), str) and links[k]}


def public_user(item):
    out = {k: plain(item[k]) for k in USER_FIELDS if k in item}
    out["bio"] = item.get("bio") or ""
    out["links"] = public_links(item)
    if item.get("role") == "ETU":
        out["cv"] = cv_info(item)
    return out


def create_user_item(item):
    """Users + Reference EMAIL in one transaction, both attribute_not_exists (schema.md section 6).

    The same transaction as signup. 409 EMAIL_TAKEN when the user id or the e-mail already exists.
    """
    ser = TypeSerializer()

    def to_dynamo(d):
        return {k: ser.serialize(v) for k, v in d.items()}

    try:
        client().transact_write_items(TransactItems=[
            {"Put": {
                "TableName": table_name("users"),
                "Item": to_dynamo(item),
                "ConditionExpression": "attribute_not_exists(#uid)",
                "ExpressionAttributeNames": {"#uid": "userId"},
            }},
            {"Put": {
                "TableName": table_name("reference"),
                "Item": to_dynamo({"type": "EMAIL", "id": item["email"], "userId": item["userId"]}),
                "ConditionExpression": "attribute_not_exists(#t)",
                "ExpressionAttributeNames": {"#t": "type"},
            }},
        ])
    except ClientError as err:
        if err.response["Error"]["Code"] == "TransactionCanceledException":
            reasons = err.response.get("CancellationReasons") or []
            # a throttled or conflicting transaction is not a duplicate e-mail
            if not reasons or any(r.get("Code") == "ConditionalCheckFailed" for r in reasons):
                raise Conflict("Email already registered", code="EMAIL_TAKEN")
        raise
