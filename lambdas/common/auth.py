"""Identity of the caller.

API Gateway's JWT authorizer validates the Cognito ID token BEFORE the Lambda runs and puts its claims
in event.requestContext.authorizer.jwt.claims. This module never parses a token and never checks a
signature. The role and the institution are not token claims: they come from the Users item whose key
is the token `sub`, read with GetItem and cached about 60 seconds per container (a role change made
by an admin can therefore take up to a minute to apply; a missing profile is never cached).
"""
import time

from .db import table
from .errors import Forbidden, Unauthorized

PROFILE_TTL_SECONDS = 60
_profiles = {}  # sub -> (expires at, {"email", "role", "etab"})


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


def load_profile(sub):
    """{"email", "role", "etab"} of the Users item of `sub`, or None. Only hits are cached."""
    cached = _profiles.get(sub)
    if cached and cached[0] > _now():
        return cached[1]
    item = table("users").get_item(Key={"userId": sub}, ConsistentRead=True).get("Item")
    if not item:
        _profiles.pop(sub, None)
        return None
    profile = {"email": item.get("email"), "role": item.get("role"), "etab": item.get("etab")}
    _profiles[sub] = (_now() + PROFILE_TTL_SECONDS, profile)
    return profile


def build_claims(jwt, profile):
    """{sub, email, role, etab}: identity from the token, role and etab from Users (None if no profile)."""
    profile = profile or {}
    return {"sub": jwt["sub"], "email": jwt.get("email") or profile.get("email"),
            "role": profile.get("role"), "etab": profile.get("etab")}


def check_role(claims, roles):
    if roles and claims.get("role") not in roles:
        raise Forbidden("Role not allowed")
