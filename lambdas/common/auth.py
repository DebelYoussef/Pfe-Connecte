"""Identity of the caller.

API Gateway's JWT authorizer validates the Cognito ID token BEFORE the Lambda runs and puts its claims
in event.requestContext.authorizer.jwt.claims. This module never parses a token and never checks a
signature. The role and the institution are not token claims: they come from a Users item.

Which Users item? The one of the caller's account, resolved in this order (userId is always the `sub`
of the FIRST, native account of the person, because every foreign key uses it):
  1. Users item whose key is the token `sub`;
  2. Reference item ALIAS with id = the token `sub` (attribute userId), then the Users item of that userId;
  3. when the token e-mail is verified (is_email_verified) and the Reference EMAIL item of that e-mail
     points to an existing Users item: the ALIAS item is created (conditional put) and that Users item
     is the answer. An unverified e-mail never links.
Otherwise there is no profile (403 PROFILE_REQUIRED). The result is read with GetItem and cached about
60 seconds per container under the token `sub` (a role change made by an admin can therefore take up
to a minute to apply; a miss is never cached).
"""
import json
import re
import time

from botocore.exceptions import ClientError

from .db import now_iso, table
from .errors import Forbidden, Unauthorized

PROFILE_TTL_SECONDS = 60
_profiles = {}  # token sub -> (expires at, {"userId", "email", "role", "etab"})
_GO_MAP = re.compile(r"map\[([^\]]*)\]")


def _now():
    return time.time()


def clear_profile_cache():
    _profiles.clear()


def jwt_claims(event):
    """The claims put by the API Gateway JWT authorizer. 401 (our own format) when there are none,
    i.e. the call did not go through the authorizer."""
    context = (event.get("requestContext") or {}).get("authorizer") or {}
    claims = (context.get("jwt") or {}).get("claims") or {}
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise Unauthorized("Missing or invalid token")
    return claims


# ------------------------------------------------------------------ e-mail verification
def _identities(raw):
    """The `identities` claim as a list of dicts. Cognito signs it into the ID token of federated users
    (a JSON array); the HTTP API authorizer hands it over as a JSON string, as a list, or, for an array
    of objects, in Go's text form `[map[providerName:Google providerType:Google ...]]`."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except ValueError:
            entries = []
            for body in _GO_MAP.findall(text):
                entry = {}
                for token in body.split():
                    key, sep, value = token.partition(":")
                    if sep:
                        entry[key] = value
                entries.append(entry)
            return entries
    if isinstance(raw, dict):
        raw = [raw]
    if isinstance(raw, list):
        return [e for e in raw if isinstance(e, dict)]
    return []


def is_email_verified(claims):
    """True when the token's e-mail is verified: `email_verified` is true or "true", OR the signed
    `identities` claim holds a Google identity (providerName and providerType "Google"): Google only
    hands out verified addresses and Cognito, not the client, writes that claim."""
    if str(claims.get("email_verified", "")).strip().lower() == "true":
        return True
    return any(e.get("providerName") == "Google" and e.get("providerType") == "Google"
               for e in _identities(claims.get("identities")))


def identity_provider(claims):
    """GOOGLE (the providerName of the first identity, upper case) or COGNITO for a native account."""
    for entry in _identities(claims.get("identities")):
        name = str(entry.get("providerName") or "").strip()
        if name:
            return name.upper()
    return "COGNITO"


# ------------------------------------------------------------------ identity resolution
def _read_profile(user_id):
    """{"userId", "email", "role", "etab"} of the Users item `user_id`, or None."""
    if not user_id:
        return None
    item = table("users").get_item(Key={"userId": user_id}, ConsistentRead=True).get("Item")
    if not item:
        return None
    return {"userId": item["userId"], "email": item.get("email"), "role": item.get("role"),
            "etab": item.get("etab")}


def _get_alias(sub):
    return table("reference").get_item(Key={"type": "ALIAS", "id": sub}, ConsistentRead=True).get("Item")


def _resolve_by_alias_or_email(jwt, log):
    sub = jwt["sub"]
    alias = _get_alias(sub)
    if alias:  # an alias whose Users item is gone is a missing profile: no new link
        return _read_profile(alias.get("userId"))
    if not is_email_verified(jwt):
        return None
    email = (jwt.get("email") or "").strip().lower()
    if not email:
        return None
    owner = table("reference").get_item(Key={"type": "EMAIL", "id": email},
                                        ConsistentRead=True).get("Item")
    if not owner or owner.get("id") != email:
        return None
    target = _read_profile(owner.get("userId"))
    if target is None or target["userId"] == sub:
        return None
    try:
        table("reference").put_item(
            Item={"type": "ALIAS", "id": sub, "userId": target["userId"], "email": email,
                  "provider": identity_provider(jwt), "createdAt": now_iso()},
            ConditionExpression="attribute_not_exists(#t)",
            ExpressionAttributeNames={"#t": "type"})
    except ClientError as err:
        if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        alias = _get_alias(sub)  # another request linked it first: use its answer
        return _read_profile(alias.get("userId")) if alias else None
    if log:
        log.info("account_linked", userId=target["userId"], sub=sub)
    return target


def resolve_profile(jwt, log=None):
    """The profile ({"userId", "email", "role", "etab"}) of the caller, or None when nothing resolves."""
    sub = jwt["sub"]
    cached = _profiles.get(sub)
    if cached and cached[0] > _now():
        return cached[1]
    _profiles.pop(sub, None)
    profile = _read_profile(sub) or _resolve_by_alias_or_email(jwt, log)
    if profile is None:
        return None
    _profiles[sub] = (_now() + PROFILE_TTL_SECONDS, profile)
    return profile


def build_claims(jwt, profile):
    """{sub, email, role, etab}. With a profile, `sub` is the RESOLVED userId (the native one) and role
    and etab come from its Users item; the token `sub` is only kept when there is no profile yet."""
    profile = profile or {}
    return {"sub": profile.get("userId") or jwt["sub"],
            "email": jwt.get("email") or profile.get("email"),
            "role": profile.get("role"), "etab": profile.get("etab")}


def check_role(claims, roles):
    if roles and claims.get("role") not in roles:
        raise Forbidden("Role not allowed")
