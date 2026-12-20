"""auth Lambda: Cognito identity (signup, confirm, resend-code, login, config, complete-profile), /me
(bio and links included), student CV lifecycle, teacher expertise.

Identity lives in Amazon Cognito (lambdas/common/cognito.py is the only module that talks to it). The
Users item is keyed by the `sub` of the person's FIRST (native) account; a later sign-in with another
Cognito user of the same verified e-mail (Google) resolves to it through an ALIAS item (common/auth.py).
Role and etab never travel in a token. Passwords are never
stored and never logged: they go to Cognito only.

CV (docs/schema.md 12.1): one fixed object per student, cvs/{userId}/cv.pdf. `Users.cvUploadedAt`
decides whether a student has a CV. The S3 key is never returned.
"""
import base64
import datetime
import functools
import json
import os
import re
import time
import unicodedata

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from common import cognito
from common.auth import is_email_verified
from common.cv import (CV_CONTENT_TYPE, CV_EXPIRES_IN, CV_MAX_BYTES, cv_bucket, cv_key,
                       presigned_cv_url, s3_client)
from common.db import now_iso, table
from common.enums import ACTIVE_APPLICATION_STATUS
from common.errors import (BadGateway, BadRequest, Conflict, Forbidden, NotFound, TooManyRequests,
                           Unauthorized)
from common.response import Router
from common.users import (LINK_KEYS, USER_FIELDS, ProfileConflict, cv_info, plain,  # noqa: F401
                          public_user, write_profile)
from common.validate import as_enum, as_str, as_str_list, normalize

router = Router()

PUBLIC_ROLES = ("ETU", "ENT", "ENS")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PENDING_TTL_SECONDS = 24 * 3600
CODE_RE = re.compile(r"^[0-9]{6}$")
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
# complete-profile: the same bodies without email and password (the e-mail comes from the token)
PROFILE_BODY_FIELDS = {role: fields - {"email", "password"} for role, fields in SIGNUP_FIELDS.items()}
FORBIDDEN_SELF_ROLES = ("RESP", "ADM")
EXTRAS = {"bio", "links"}
PROFILE_FIELDS = {
    "ETU": {"firstName", "lastName", "department", "specialty", "skills", "gouvernorat"} | EXTRAS,
    "ENT": {"firstName", "lastName", "companyName"} | EXTRAS,
    "ENS": {"firstName", "lastName"} | EXTRAS,
    "RESP": {"firstName", "lastName"} | EXTRAS,
    "ADM": {"firstName", "lastName"} | EXTRAS,
}
RECOMMENDER_FIELDS = ("department", "specialty", "skills", "gouvernorat")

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


# ------------------------------------------------------- validation errors (auth operations)
def _fields_details(details):
    """details.fields as an object { field: message } (the contract fixes it for password only),
    next to the keys the validators already set (field, missing, unknown)."""
    out = dict(details or {})
    fields = {}
    if isinstance(out.get("field"), str):
        fields[out["field"]] = "invalid"
    for name in out.get("missing") or []:
        fields[name] = "required"
    for name in out.get("unknown") or []:
        fields[name] = "unknown field"
    out["fields"] = fields
    return out


def _validation(fn):
    """The shared validators raise BadRequest (BAD_REQUEST). The authentication operations answer
    400 VALIDATION_ERROR with details.fields (docs/schema.md section 8)."""
    @functools.wraps(fn)
    def wrapper(req):
        try:
            return fn(req)
        except BadRequest as err:
            if err.code != "BAD_REQUEST":
                raise
            raise BadRequest(err.message, code="VALIDATION_ERROR",
                             details=_fields_details(err.details)) from None
    return wrapper


def _api_error(err):
    """Domain exception of the Cognito adapter -> ApiError for the cases every operation shares."""
    if isinstance(err, cognito.TooManyRequests):
        return TooManyRequests("Too many requests; try again later")
    return BadGateway("Authentication service error")


# ----------------------------------------------------------------- profile data
def _profile_payload(body, role, email):
    """The validated profile of a signup or complete-profile body, WITHOUT the password. It is the
    `payload` of a PENDING_SIGNUP record: JSON types only (lists, no sets)."""
    payload = {
        "email": email,
        "role": role,
        "firstName": as_str(body, "firstName", 1, 100),
        "lastName": as_str(body, "lastName", 1, 100),
    }
    if role in ("ETU", "ENS"):
        etab = as_str(body, "etab", 1, 100)
        known = table("reference").get_item(Key={"type": "ETAB", "id": etab}).get("Item")
        if not known:
            raise BadRequest("Unknown institution", details={"field": "etab"})
        payload["etab"] = etab
    if role == "ETU":
        payload["department"] = as_str(body, "department", 1, 100)
        payload["specialty"] = as_str(body, "specialty", 1, 100)
        payload["gouvernorat"] = as_str(body, "gouvernorat", 1, 100)
        skills = _normalized_list(body, "skills", required=False)
        if skills:
            payload["skills"] = skills
    elif role == "ENT":
        payload["companyName"] = as_str(body, "companyName", 1, 200)
    else:
        expertise = _normalized_list(body, "expertise", required=False)
        if expertise:
            payload["expertise"] = expertise
    return payload


def _user_item(payload, user_id, provider):
    """The Users item (schema 4.1) of a validated profile payload."""
    item = {
        "userId": user_id,
        "email": payload["email"],
        "role": payload["role"],
        "firstName": payload["firstName"],
        "lastName": payload["lastName"],
        "authProvider": provider,
        "createdAt": now_iso(),
        "gsiAll": "ALL",  # constant partition key of the allByCreatedAt index
    }
    for field in ("etab", "department", "specialty", "gouvernorat", "companyName"):
        if payload.get(field):
            item[field] = payload[field]
    if payload.get("skills"):
        item["skills"] = set(payload["skills"])
    if payload.get("expertise"):
        item["expertise"] = set(payload["expertise"])
    if payload["role"] == "ETU":
        item["activeCount"] = 0
        item["sansStageEtab"] = item["etab"]  # sparse: no internship confirmed yet
    return item


# ------------------------------------------------------------- PENDING_SIGNUP records
def _now():
    return time.time()


def _pending_raw(email):
    return table("reference").get_item(
        Key={"type": "PENDING_SIGNUP", "id": email}, ConsistentRead=True).get("Item")


def _get_pending(email):
    """The pending signup of this e-mail, or None. DynamoDB TTL deletes late: a record whose ttl is
    in the past counts as absent."""
    item = _pending_raw(email)
    if item and int(item.get("ttl", 0)) <= _now():
        return None
    return item


def _put_pending(email, payload):
    table("reference").put_item(Item={
        "type": "PENDING_SIGNUP", "id": email, "payload": payload, "role": payload["role"],
        "createdAt": now_iso(), "ttl": int(_now()) + PENDING_TTL_SECONDS})


def _rollback_pending(req, email, previous):
    """Undo the put of this call: restore the record that was there, or delete ours."""
    try:
        if previous:
            table("reference").put_item(Item=previous)
        else:
            table("reference").delete_item(Key={"type": "PENDING_SIGNUP", "id": email})
    except Exception as exc:  # the TTL removes it in 24 hours anyway
        req.log.error("pending_rollback_failed", error=str(exc))


def _email_taken(email):
    return table("reference").get_item(
        Key={"type": "EMAIL", "id": email}, ConsistentRead=True).get("Item") is not None


def _email_taken_error(email=None):
    """409 EMAIL_TAKEN with details.provider: GOOGLE when the account that owns the e-mail was created
    with Google (Users.authProvider), PASSWORD otherwise, so the frontend can say "sign in with Google"."""
    provider = "PASSWORD"
    if email:
        owner = table("reference").get_item(
            Key={"type": "EMAIL", "id": email}, ConsistentRead=True).get("Item")
        if owner and owner.get("userId"):
            user = table("users").get_item(Key={"userId": owner["userId"]},
                                           ConsistentRead=True).get("Item")
            if user and user.get("authProvider") == "GOOGLE":
                provider = "GOOGLE"
    return Conflict("Email already registered", code="EMAIL_TAKEN", details={"provider": provider})


def _create_profile(item, pending_email):
    """Users + EMAIL + delete of the pending record, in ONE transaction."""
    write_profile(item, pending_email=pending_email)


# ------------------------------------------------------------------- signup
def _cognito_sign_up(email, password):
    """SignUp; an e-mail that already exists in Cognito is replaced when its account is UNCONFIRMED
    (the old code and password stop working), refused with EMAIL_TAKEN when it is confirmed."""
    taken = Conflict("Email already registered", code="EMAIL_TAKEN", details={"provider": "PASSWORD"})
    try:
        return cognito.sign_up(email, password)
    except cognito.UserExists:
        existing = cognito.admin_get_user(email)
        if existing is not None and existing["status"] != "UNCONFIRMED":
            raise taken from None
        if existing is not None:
            cognito.admin_delete_user(email)
        try:
            return cognito.sign_up(email, password)
        except cognito.UserExists:
            raise taken from None


@router.route("POST /v1/auth/signup", public=True)
@_validation
def signup(req):
    body = req.json_body()
    role = as_enum(body.get("role"), "role", PUBLIC_ROLES)
    _reject_unknown(body, SIGNUP_FIELDS[role])

    email = _email(body)
    as_str(body, "password", 8, 128)
    password = body["password"]
    payload = _profile_payload(body, role, email)

    if _email_taken(email):
        raise _email_taken_error(email)

    previous = _pending_raw(email)
    _put_pending(email, payload)
    try:
        delivery = _cognito_sign_up(email, password)
    except cognito.InvalidPassword:
        _rollback_pending(req, email, previous)
        raise BadRequest("Password does not meet the password policy", code="VALIDATION_ERROR",
                         details={"fields": {"password": "does not meet the password policy"}}) from None
    except cognito.CognitoError as err:
        _rollback_pending(req, email, previous)
        raise _api_error(err) from None
    except Exception:
        _rollback_pending(req, email, previous)
        raise

    req.log.info("signup_pending", role=role)
    return 202, {"status": "CONFIRMATION_REQUIRED", "email": email,
                 "codeDelivery": {"medium": "EMAIL", "destination": delivery["destination"]}}


# ------------------------------------------------------------------ confirm
@router.route("POST /v1/auth/confirm", public=True)
@_validation
def confirm(req):
    body = req.json_body()
    _reject_unknown(body, {"email", "code"})
    email = _email(body)
    code = body.get("code")
    if not isinstance(code, str) or not CODE_RE.match(code):
        raise BadRequest("code must be 6 digits", details={"field": "code"})

    pending = _get_pending(email)
    if not pending:
        raise Conflict("Signup expired; start again", code="SIGNUP_EXPIRED")

    try:
        try:
            cognito.confirm_sign_up(email, code)
        except cognito.AlreadyConfirmed:
            pass  # a retry after a failure between ConfirmSignUp and the transaction
        account = cognito.admin_get_user(email)
    except cognito.CodeMismatch:
        raise BadRequest("Invalid confirmation code", code="INVALID_CODE") from None
    except cognito.CodeExpired:
        raise BadRequest("Confirmation code expired", code="CODE_EXPIRED") from None
    except cognito.UserNotFound:
        raise Conflict("Signup expired; start again", code="SIGNUP_EXPIRED") from None
    except cognito.CognitoError as err:
        raise _api_error(err) from None
    if not account or not account.get("sub"):
        req.log.error("confirm_no_sub")
        raise BadGateway("Authentication service error")

    item = _user_item(pending["payload"], account["sub"], "PASSWORD")
    try:
        _create_profile(item, pending_email=email)
    except Exception as exc:
        # Cognito already confirmed the account: the pending record stays, so a retry or the next
        # login creates the profile (see login).
        req.log.error("confirm_profile_failed", userId=account["sub"], error=str(exc))
        raise BadGateway("Could not create the profile; try again") from None
    req.log.info("signup_confirmed", userId=item["userId"], role=item["role"])
    return {"status": "CONFIRMED"}


# -------------------------------------------------------------- resend-code
@router.route("POST /v1/auth/resend-code", public=True)
@_validation
def resend_code(req):
    body = req.json_body()
    _reject_unknown(body, {"email"})
    email = _email(body)
    answer = {"status": "SENT_IF_PENDING"}
    if _get_pending(email):
        try:
            cognito.resend_code(email)
        except cognito.TooManyRequests:
            raise TooManyRequests("Too many requests; try again later") from None
        except cognito.CognitoError as exc:
            req.log.warn("resend_code_failed", error=str(exc))  # hidden from the client
    return 202, answer


# -------------------------------------------------------------------- login
def _sub_of(id_token):
    # The ID token comes straight from Cognito, over TLS, in the answer to OUR InitiateAuth call: it
    # was not sent by a client, so decoding its payload WITHOUT verifying the signature is acceptable
    # here. Tokens sent by clients are never decoded by this code: API Gateway validates them.
    try:
        payload = id_token.split(".")[1]
        decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return decoded["sub"]
    except Exception:
        raise BadGateway("Authentication service error") from None


@router.route("POST /v1/auth/login", public=True)
@_validation
def login(req):
    body = req.json_body()
    _reject_unknown(body, {"email", "password"})
    email = _email(body)
    as_str(body, "password", 1, 128)

    try:
        result = cognito.initiate_password_auth(email, body["password"])
    except (cognito.BadCredentials, cognito.UserNotFound):
        raise Unauthorized("Invalid credentials") from None
    except cognito.UserNotConfirmed:
        raise Forbidden("E-mail address not confirmed", code="EMAIL_NOT_CONFIRMED",
                        details={"email": email}) from None
    except cognito.TooManyRequests:
        raise TooManyRequests("Too many attempts; try again later",
                              code="TOO_MANY_ATTEMPTS") from None
    except cognito.CognitoError:
        raise BadGateway("Authentication service error") from None

    sub = _sub_of(result["id_token"])
    user = table("users").get_item(Key={"userId": sub}, ConsistentRead=True).get("Item")
    if not user:
        user = _self_heal(req, sub, email)
    return {"token": result["id_token"], "expiresIn": result["expires_in"],
            "user": public_user(user)}


def _self_heal(req, sub, email):
    """The account is confirmed in Cognito but has no profile (the process stopped between ConfirmSignUp
    and the transaction): build it from the pending record, like confirm does."""
    pending = _get_pending(email)
    if not pending:
        raise Forbidden("Complete your profile", code="PROFILE_REQUIRED")
    item = _user_item(pending["payload"], sub, "PASSWORD")
    try:
        _create_profile(item, pending_email=email)
    except Exception as exc:
        req.log.error("login_self_heal_failed", userId=sub, error=str(exc))
        raise BadGateway("Could not create the profile; try again") from None
    req.log.info("login_self_heal", userId=sub, role=item["role"])
    return item


# ------------------------------------------------------------- auth config
@router.route("GET /v1/auth/config", public=True)
def auth_config(req):
    host = os.environ.get("HOSTED_UI_DOMAIN") or None
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    if host and "." not in host:  # a bare prefix
        host = f"{host}.auth.{region}.amazoncognito.com"
    return {
        "region": region,
        "clientId": os.environ.get("COGNITO_CLIENT_ID", ""),
        "hostedUiDomain": host,
        "googleEnabled": os.environ.get("GOOGLE_ENABLED", "").lower() in ("true", "1"),
        "callbackPath": "/auth/callback",
    }


# --------------------------------------------------------- complete-profile
@router.route("POST /v1/auth/complete-profile", allow_no_profile=True)
@_validation
def complete_profile(req):
    body = req.json_body()
    if body.get("role") in FORBIDDEN_SELF_ROLES:  # before any other validation
        raise Forbidden("This role cannot be self-assigned", code="ROLE_NOT_ALLOWED")
    if req.has_profile:  # the sub, or its alias, already resolves to a Users item
        raise Conflict("Profile already exists", code="PROFILE_EXISTS")
    token = req.jwt
    email = (token.get("email") or "").strip().lower()
    if not email or not is_email_verified(token):
        raise Forbidden("E-mail address not verified", code="EMAIL_NOT_VERIFIED")

    role = as_enum(body.get("role"), "role", PUBLIC_ROLES)
    _reject_unknown(body, PROFILE_BODY_FIELDS[role])
    item = _user_item(_profile_payload(body, role, email), req.new_user_id, "GOOGLE")
    try:
        write_profile(item)
    except ProfileConflict as err:
        if err.user and not err.email:
            raise Conflict("Profile already exists", code="PROFILE_EXISTS") from None
        # only a race, or an e-mail whose account cannot be linked (its Users item is missing)
        raise Conflict("This e-mail already has an account: sign in with your password",
                       code="EMAIL_TAKEN") from None
    req.log.info("profile_completed", userId=item["userId"], role=role)
    return 201, {"user": public_user(item)}


# --------------------------------------------------------------------- /me
@router.route("GET /v1/me", allow_no_profile=True)
def get_me(req):
    if not req.has_profile:
        jwt = req.jwt
        raise Forbidden("Complete your profile", code="PROFILE_REQUIRED", details={
            "email": jwt.get("email") or "", "firstName": jwt.get("given_name") or "",
            "lastName": jwt.get("family_name") or ""})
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
