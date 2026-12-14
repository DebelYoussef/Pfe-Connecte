"""auth Lambda: signup, login, /me (bio and links included), student CV lifecycle, teacher expertise.

CV (docs/schema.md 12.1): one fixed object per student, cvs/{userId}/cv.pdf. `Users.cvUploadedAt`
decides whether a student has a CV. The S3 key is never returned.
"""
import datetime
import os
import re
import unicodedata

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common import auth as authlib
from common.cv import (CV_CONTENT_TYPE, CV_EXPIRES_IN, CV_MAX_BYTES, cv_bucket, cv_key,
                       presigned_cv_url, s3_client)
from common.db import client, new_id, now_iso, table, table_name
from common.enums import ACTIVE_APPLICATION_STATUS
from common.errors import BadRequest, Conflict, NotFound, Unauthorized
from common.response import Router
from common.users import LINK_KEYS, USER_FIELDS, cv_info, plain, public_user  # noqa: F401
from common.validate import as_enum, as_str, as_str_list, normalize

router = Router()

PUBLIC_ROLES = ("ETU", "ENT", "ENS")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TOKEN_TTL = 3600
BIO_MAX = 500
LINK_MAX = 200
SKILLS_MAX = 10
FILE_NAME_MAX = 150

BASE_SIGNUP = {"email", "password", "role", "firstName", "lastName"}
SIGNUP_FIELDS = {
    "ETU": BASE_SIGNUP | {"etab", "department", "specialty", "skills", "gouvernorat"},
    "ENT": BASE_SIGNUP | {"companyName"},
    "ENS": BASE_SIGNUP | {"etab", "expertise"},
}
EXTRAS = {"bio", "links"}
PROFILE_FIELDS = {
    "ETU": {"firstName", "lastName", "department", "specialty", "skills", "gouvernorat"} | EXTRAS,
    "ENT": {"firstName", "lastName", "companyName"} | EXTRAS,
    "ENS": {"firstName", "lastName"} | EXTRAS,
    "RESP": {"firstName", "lastName"} | EXTRAS,
    "ADM": {"firstName", "lastName"} | EXTRAS,
}
RECOMMENDER_FIELDS = ("department", "specialty", "skills", "gouvernorat")
# Never matches a real hash: login still burns one PBKDF2 run for unknown emails.
DUMMY_HASH = f"pbkdf2_sha256${authlib.PBKDF2_ITERATIONS}${'00' * 16}${'00' * 32}"

_URL_RE = re.compile(r"^(?P<scheme>[a-z][a-z0-9+.\-]*)://(?P<auth>[^/?#\s]*)(?P<rest>(?:[/?#]\S*)?)$",
                     re.IGNORECASE)
_PORTFOLIO_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
_FIXED_HOSTS = {"linkedin": ("linkedin.com", "www.linkedin.com"),
                "github": ("github.com", "www.github.com")}


# ------------------------------------------------------------------ helpers
def _reject_unknown(body, allowed):
    unknown = sorted(set(body) - set(allowed))
    if unknown:
        raise BadRequest("Unknown fields", details={"unknown": unknown})


def _reject_fields(body, allowed):
    """updateMe: a field outside the role whitelist is a 400 with details.fields (an array)."""
    bad = sorted(set(body) - set(allowed))
    if bad:
        raise BadRequest("Unknown or forbidden fields", details={"fields": bad, "unknown": bad})


def _email(body):
    email = as_str(body, "email", 3, 254).lower()
    if not EMAIL_RE.match(email):
        raise BadRequest("email is not valid", details={"field": "email"})
    return email


def _normalized_list(body, field, required=True, max_items=30):
    values = as_str_list(body, field, max_items=max_items, required=required)
    if values is None:
        return None
    return sorted({n for n in (normalize(v) for v in values) if n})


def _get_user(user_id):
    item = table("users").get_item(Key={"userId": user_id}, ConsistentRead=True).get("Item")
    if not item:
        raise NotFound("User not found")
    return item


def _issue_token(user):
    claims = {"sub": user["userId"], "role": user["role"]}
    if user.get("etab"):
        claims["etab"] = user["etab"]
    return authlib.sign_token(claims, TOKEN_TTL)


class _LinksRace(Exception):
    """The links map changed between the read and the write: re-read and retry."""


def _update_user(user_id, sets, removes=(), link_sets=None, link_removes=(), links_exist=False):
    """SET / REMOVE on the caller's own Users item. Returns the new item.

    links are updated key by key (SET links.#k / REMOVE links.#k) when the map exists. When it does
    not exist yet, the first keys create it with one SET guarded by attribute_not_exists(links).
    """
    names, values, set_parts, rem_parts = {"#uid": "userId"}, {}, [], []
    condition = "attribute_exists(#uid)"
    for i, (field, value) in enumerate(sets.items()):
        names[f"#f{i}"] = field
        values[f":v{i}"] = value
        set_parts.append(f"#f{i} = :v{i}")
    for i, field in enumerate(removes):
        names[f"#r{i}"] = field
        rem_parts.append(f"#r{i}")
    uses_links = bool(link_sets or link_removes)
    if uses_links:
        names["#links"] = "links"
        if links_exist:
            condition += " AND attribute_exists(#links)"
            for i, (key, value) in enumerate(sorted((link_sets or {}).items())):
                names[f"#lk{i}"] = key
                values[f":lv{i}"] = value
                set_parts.append(f"#links.#lk{i} = :lv{i}")
            for i, key in enumerate(sorted(link_removes)):
                names[f"#lr{i}"] = key
                rem_parts.append(f"#links.#lr{i}")
        elif link_sets:
            condition += " AND attribute_not_exists(#links)"
            values[":lmap"] = dict(link_sets)
            set_parts.append("#links = :lmap")
    expr = ""
    if set_parts:
        expr += "SET " + ", ".join(set_parts)
    if rem_parts:
        expr += (" " if expr else "") + "REMOVE " + ", ".join(rem_parts)
    kwargs = {}
    if values:
        kwargs["ExpressionAttributeValues"] = values
    try:
        res = table("users").update_item(
            Key={"userId": user_id},
            UpdateExpression=expr,
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            ReturnValues="ALL_NEW",
            **kwargs,
        )
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            if uses_links:
                raise _LinksRace()
            raise NotFound("User not found")
        raise
    return res["Attributes"]


def _trigger_recommender(req, student_id):
    """Best effort: ask the recommender Lambda to recompute (only if configured)."""
    fn = os.environ.get("RECOMMENDER_FUNCTION")
    if not fn:
        return
    try:
        boto3.client("lambda").invoke(
            FunctionName=fn, InvocationType="Event",
            Payload=('{"studentId": "%s"}' % student_id).encode())
    except Exception as exc:  # never fail the profile update because of this
        req.log.warn("recommender_trigger_failed", error=str(exc))


# ------------------------------------------------------- bio and links
def _clean_bio(value):
    """NFC, line endings \\n, trimmed. Returns None when invalid."""
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFC", value).replace("\r\n", "\n").replace("\r", "\n").strip()
    return text if len(text) <= BIO_MAX else None


def _clean_link(key, value):
    """Normalized https URL, "" (remove the key) or None (invalid).

    Scheme and host are lowercased before validation. https only, at most 200 characters, no
    credentials, no whitespace or control characters. linkedin and github: the exact host or its
    www form, no port. portfolio: any host, optional port.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text == "":
        return ""
    if len(text) > LINK_MAX or any(unicodedata.category(c).startswith("C") for c in text):
        return None
    match = _URL_RE.match(text)
    if not match or match.group("scheme").lower() != "https":
        return None  # also rejects javascript: and data: (no "//" or another scheme)
    auth = match.group("auth")
    if "@" in auth:
        return None  # credentials
    host, sep, port = auth.partition(":")
    host = host.lower()
    if sep:
        if key != "portfolio" or not port.isdigit() or len(port) > 5 or not 0 < int(port) < 65536:
            return None
    if key in _FIXED_HOSTS:
        if host not in _FIXED_HOSTS[key]:
            return None
    elif not _PORTFOLIO_HOST_RE.match(host):
        return None
    return f"https://{host}{':' + port if sep else ''}{match.group('rest')}"


def _profile_extras(body):
    """Validate bio and links. Returns (bio, link_sets, link_removes); bio is None when absent.

    Every invalid field is reported at once in details.fields (an array of field names).
    """
    bad, bio, link_sets, link_removes = [], None, {}, []
    if "bio" in body:
        bio = _clean_bio(body["bio"])
        if bio is None:
            bad.append("bio")
    if "links" in body:
        links = body["links"]
        if not isinstance(links, dict):
            bad.append("links")
        else:
            for key, raw in links.items():
                if key not in LINK_KEYS:
                    bad.append(f"links.{key}")
                    continue
                cleaned = _clean_link(key, raw)
                if cleaned is None:
                    bad.append(f"links.{key}")
                elif cleaned == "":
                    link_removes.append(key)
                else:
                    link_sets[key] = cleaned
    if bad:
        raise BadRequest("Invalid profile fields", details={"fields": sorted(bad)})
    return bio, link_sets, link_removes


# ------------------------------------------------------------------- signup
@router.route("POST /v1/auth/signup", public=True)
def signup(req):
    body = req.json_body()
    role = as_enum(body.get("role"), "role", PUBLIC_ROLES)
    _reject_unknown(body, SIGNUP_FIELDS[role])

    email = _email(body)
    as_str(body, "password", 8, 128)
    item = {
        "userId": new_id(),
        "email": email,
        "passwordHash": authlib.hash_password(body["password"]),
        "role": role,
        "firstName": as_str(body, "firstName", 1, 100),
        "lastName": as_str(body, "lastName", 1, 100),
        "createdAt": now_iso(),
        "gsiAll": "ALL",  # constant partition key of the allByCreatedAt index
    }

    if role in ("ETU", "ENS"):
        etab = as_str(body, "etab", 1, 100)
        known = table("reference").get_item(Key={"type": "ETAB", "id": etab}).get("Item")
        if not known:
            raise BadRequest("Unknown institution", details={"field": "etab"})
        item["etab"] = etab

    if role == "ETU":
        item["department"] = as_str(body, "department", 1, 100)
        item["specialty"] = as_str(body, "specialty", 1, 100)
        item["gouvernorat"] = as_str(body, "gouvernorat", 1, 100)
        skills = _normalized_list(body, "skills", required=False)
        if skills:
            item["skills"] = set(skills)
        item["activeCount"] = 0
        item["sansStageEtab"] = item["etab"]  # sparse: no internship confirmed yet
    elif role == "ENT":
        item["companyName"] = as_str(body, "companyName", 1, 200)
    else:
        expertise = _normalized_list(body, "expertise", required=False)
        if expertise:
            item["expertise"] = set(expertise)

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
                "Item": to_dynamo({"type": "EMAIL", "id": email, "userId": item["userId"]}),
                "ConditionExpression": "attribute_not_exists(#t)",
                "ExpressionAttributeNames": {"#t": "type"},
            }},
        ])
    except ClientError as err:
        if err.response["Error"]["Code"] == "TransactionCanceledException":
            raise Conflict("Email already registered", code="EMAIL_TAKEN")
        raise

    req.log.info("signup", userId=item["userId"], role=role)
    return 201, {"token": _issue_token(item), "user": public_user(item)}


# -------------------------------------------------------------------- login
@router.route("POST /v1/auth/login", public=True)
def login(req):
    body = req.json_body()
    _reject_unknown(body, {"email", "password"})
    email = _email(body)
    as_str(body, "password", 1, 128)
    password = body["password"]

    ref = table("reference").get_item(
        Key={"type": "EMAIL", "id": email}, ConsistentRead=True).get("Item")
    user = None
    if ref:
        user = table("users").get_item(
            Key={"userId": ref["userId"]}, ConsistentRead=True).get("Item")
    stored = user["passwordHash"] if user else DUMMY_HASH
    if not authlib.check_password(password, stored) or not user:
        raise Unauthorized("Invalid credentials")
    return {"token": _issue_token(user), "user": public_user(user)}


# --------------------------------------------------------------------- /me
@router.route("GET /v1/me")
def get_me(req):
    return public_user(_get_user(req.user_id))


@router.route("PUT /v1/me")
def update_me(req):
    body = req.json_body()
    allowed = PROFILE_FIELDS.get(req.role, {"firstName", "lastName"} | EXTRAS)
    _reject_fields(body, allowed)
    if not body:
        raise BadRequest("No fields to update")

    sets, removes = {}, []
    for field in ("firstName", "lastName"):
        if field in body:
            sets[field] = as_str(body, field, 1, 100)
    for field in ("department", "specialty", "gouvernorat"):
        if field in body:
            sets[field] = as_str(body, field, 1, 100)
    if "companyName" in body:
        sets["companyName"] = as_str(body, "companyName", 1, 200)
    if "skills" in body:
        skills = _normalized_list(body, "skills", max_items=SKILLS_MAX)
        if skills:
            sets["skills"] = set(skills)
        else:
            removes.append("skills")  # DynamoDB cannot store an empty set
    bio, link_sets, link_removes = _profile_extras(body)
    if "bio" in body:
        if bio:
            sets["bio"] = bio
        else:
            removes.append("bio")  # omit the attribute when empty

    user = None
    for _ in range(3):
        current = _get_user(req.user_id) if (link_sets or link_removes) else None
        links_exist = bool(current and current.get("links"))
        if not (sets or removes or link_sets or (link_removes and links_exist)):
            user = current  # only removals of links that are not there: nothing to write
            break
        try:
            user = _update_user(req.user_id, sets, removes, link_sets, link_removes,
                                links_exist=links_exist)
            break
        except _LinksRace:
            continue
    if user is None:
        raise Conflict("Profile was modified concurrently, retry")
    if user.get("links") == {}:  # omit the attribute when the map is empty (best effort)
        try:
            table("users").update_item(
                Key={"userId": req.user_id}, UpdateExpression="REMOVE #l",
                ConditionExpression="size(#l) = :zero",
                ExpressionAttributeNames={"#l": "links"},
                ExpressionAttributeValues={":zero": 0})
        except ClientError as err:
            req.log.warn("empty_links_cleanup_failed", error=str(err))
        user.pop("links", None)

    if req.role == "ETU" and any(f in body for f in RECOMMENDER_FIELDS):
        _trigger_recommender(req, req.user_id)
    return public_user(user)


# ----------------------------------------------------------------- CV (ETU)
def _sanitize_file_name(raw):
    """Base name only, no path separators or control characters, trimmed. "" when nothing is left."""
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip()
    return "" if name in (".", "..") else name[:FILE_NAME_MAX].strip()


def _active_application_keys(student_id):
    """Keys of the student's ACTIVE applications (at most 5): Query by studentId with a filter."""
    values = {f":a{i}": s for i, s in enumerate(ACTIVE_APPLICATION_STATUS)}
    kwargs = {
        "KeyConditionExpression": Key("studentId").eq(student_id),
        "FilterExpression": f"#s IN ({', '.join(values)})",
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": values,
        "ProjectionExpression": "studentId, offerId",
        "ConsistentRead": True,
    }
    keys = []
    while True:
        res = table("applications").query(**kwargs)
        keys.extend({"studentId": i["studentId"], "offerId": i["offerId"]}
                    for i in res.get("Items", []))
        last = res.get("LastEvaluatedKey")
        if not last:
            return keys
        kwargs["ExclusiveStartKey"] = last


def _set_cv_available(req, student_id, flag):
    """cvAvailable on the ACTIVE applications only (updatedAt untouched). Best effort: a failure is
    logged and never fails the request once the Users item is written. Returns the count updated."""
    try:
        keys = _active_application_keys(student_id)
    except Exception as exc:
        req.log.error("cv_available_query_failed", studentId=student_id, error=str(exc))
        return 0
    statuses = {f":a{i}": s for i, s in enumerate(ACTIVE_APPLICATION_STATUS)}
    values = {**statuses, ":flag": flag}
    condition = f"attribute_exists(#sid) AND #s IN ({', '.join(statuses)})"
    updated = 0
    for key in keys:
        try:
            table("applications").update_item(
                Key=key,
                UpdateExpression="SET #cv = :flag",
                ConditionExpression=condition,
                ExpressionAttributeNames={"#cv": "cvAvailable", "#sid": "studentId", "#s": "status"},
                ExpressionAttributeValues=values,
            )
            updated += 1
        except ClientError as err:
            code = err.response["Error"]["Code"]
            log = req.log.warn if code == "ConditionalCheckFailedException" else req.log.error
            log("cv_available_update_failed", studentId=student_id, offerId=key["offerId"],
                error=code)
        except Exception as exc:
            req.log.error("cv_available_update_failed", studentId=student_id,
                          offerId=key["offerId"], error=str(exc))
    return updated


def _clear_cv(req):
    """CV delete: clear the profile attributes, cvAvailable=false on active applications, then
    delete the object (also when there was no CV). A failed S3 delete is logged: every read path
    checks cvUploadedAt first, so the orphan is unreachable."""
    try:
        table("users").update_item(
            Key={"userId": req.user_id},
            UpdateExpression="REMOVE #n, #sz, #at, #k",
            ConditionExpression="attribute_exists(#uid)",
            ExpressionAttributeNames={"#n": "cvFileName", "#sz": "cvSize", "#at": "cvUploadedAt",
                                      "#k": "cvKey", "#uid": "userId"})
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise NotFound("User not found")
        raise
    _set_cv_available(req, req.user_id, False)
    try:
        s3_client().delete_object(Bucket=cv_bucket(), Key=cv_key(req.user_id))
    except Exception as exc:
        req.log.error("cv_object_delete_failed", studentId=req.user_id, error=str(exc))


def _iso(moment):
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.route("POST /v1/me/cv-upload-url", roles=("ETU",))
def cv_upload_url(req):
    key = cv_key(req.user_id)
    post = s3_client().generate_presigned_post(
        Bucket=cv_bucket(),
        Key=key,
        Fields={"Content-Type": CV_CONTENT_TYPE},
        Conditions=[
            {"Content-Type": CV_CONTENT_TYPE},
            ["content-length-range", 1, CV_MAX_BYTES],
        ],
        ExpiresIn=CV_EXPIRES_IN,
    )
    return {"url": post["url"], "fields": post["fields"], "key": key,
            "expiresIn": CV_EXPIRES_IN}


@router.route("POST /v1/me/cv/confirm", roles=("ETU",))
def cv_confirm(req):
    body = req.json_body()
    _reject_fields(body, {"fileName"})
    raw_name = body.get("fileName")
    if not isinstance(raw_name, str) or not 1 <= len(raw_name.strip()) <= FILE_NAME_MAX:
        raise BadRequest("fileName must be a string of 1-150 characters",
                         details={"fields": ["fileName"], "field": "fileName"})
    file_name = _sanitize_file_name(raw_name)
    if not file_name:
        raise BadRequest("fileName is empty once sanitized",
                         details={"fields": ["fileName"], "field": "fileName"})

    s3, bucket, key = s3_client(), cv_bucket(), cv_key(req.user_id)
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as err:
        if err.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            raise Conflict("No CV has been uploaded", code="CV_NOT_UPLOADED")
        raise

    size = int(head["ContentLength"])
    reason = None
    if size > CV_MAX_BYTES:
        reason = "FILE_TOO_LARGE"
    elif size < 1 or head.get("ContentType") != CV_CONTENT_TYPE:
        reason = "NOT_A_PDF"
    else:
        first = s3.get_object(Bucket=bucket, Key=key, Range="bytes=0-4")["Body"].read()
        if first != b"%PDF-":
            reason = "NOT_A_PDF"
    if reason:
        # the invalid object overwrote the previous CV: delete it and clear the profile
        try:
            _clear_cv(req)
        except Exception as exc:
            req.log.error("cv_invalid_cleanup_failed", error=str(exc))
        raise BadRequest("The uploaded file is not a valid CV",
                         details={"reason": reason, "fields": ["file"]})

    uploaded_at = _iso(head["LastModified"])
    try:
        table("users").update_item(
            Key={"userId": req.user_id},
            UpdateExpression="SET #n = :n, #sz = :sz, #at = :at REMOVE #k",
            ConditionExpression="attribute_exists(#uid)",
            ExpressionAttributeNames={"#n": "cvFileName", "#sz": "cvSize", "#at": "cvUploadedAt",
                                      "#k": "cvKey", "#uid": "userId"},
            ExpressionAttributeValues={":n": file_name, ":sz": size, ":at": uploaded_at})
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise NotFound("User not found")
        raise
    updated = _set_cv_available(req, req.user_id, True)
    req.log.info("cv_confirmed", studentId=req.user_id, size=size, applications=updated)
    return {"fileName": file_name, "size": size, "uploadedAt": uploaded_at}


@router.route("GET /v1/me/cv-url", roles=("ETU",))
def my_cv_url(req):
    user = _get_user(req.user_id)
    if not user.get("cvUploadedAt"):
        raise NotFound("No CV on this profile", code="CV_NOT_FOUND")
    return {"url": presigned_cv_url(req.user_id), "expiresIn": CV_EXPIRES_IN}


@router.route("DELETE /v1/me/cv", roles=("ETU",))
def delete_my_cv(req):
    _clear_cv(req)
    req.log.info("cv_deleted", studentId=req.user_id)
    return 204, None


# --------------------------------------------------------- teacher expertise
@router.route("PUT /v1/teachers/me/expertise", roles=("ENS",))
def update_expertise(req):
    body = req.json_body()
    _reject_unknown(body, {"expertise"})
    expertise = _normalized_list(body, "expertise")
    if expertise:
        user = _update_user(req.user_id, {"expertise": set(expertise)})
    else:
        user = _update_user(req.user_id, {}, ["expertise"])
    return public_user(user)


handler = router.handle
