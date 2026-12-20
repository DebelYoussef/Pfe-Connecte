"""verify Lambda: GET /v1/verify/{id}, the PUBLIC check behind the QR code of a final convention.

Answers 200 in every case with the same shape, so nobody can tell an unknown id from a convention
that is not approved (no 400, no 404: ids cannot be enumerated):

    { verified: false, message }                                   anything that is not a valid approval
    { verified: true, message, shortRef, approvedAt, etab }        etab = the institution NAME

and NOTHING else: no name, no field value, no hash. Integrity: the hash of the stored snapshot and
values is recomputed with the shared library and compared with finalSha256; a mismatch answers
verified=false and logs an ERROR (somebody changed the stored document after the approval).

Contradiction with docs/schema.md 4.4 and 5: the contract says this Lambda never loads `values` or
`templateSnapshot`. The integrity check needs both, so they are read here, used to compute a hash and
dropped: they never reach the response nor the logs.

Abuse protection: see _rate_limit. It is a best-effort guard, the hard limit is the route throttling
that infra/deploy.py sets on the API stage.
"""
import time

from common import convention_doc
from common.db import table
from common.errors import TooManyRequests
from common.response import Router
from common.users import plain

router = Router()

OK_MESSAGE = "Convention vérifiée et validée"
NOT_OK_MESSAGE = "Convention non vérifiée : aucune convention approuvée ne correspond à ce code."
ALTERED_MESSAGE = "Le document ne correspond plus à la version signée"
_UUID_LEN = 36

RATE_LIMIT = 20         # requests per source IP and per window, per execution environment
RATE_WINDOW = 60        # seconds (fixed window)
MAX_TRACKED_IPS = 5000  # memory bound
_hits = {}              # ip -> [window_start, count]


def _now():
    return time.monotonic()


def _rate_limit(req):
    """Fixed-window counter per source IP kept in this module (requestContext.http.sourceIp, set by
    API Gateway). LIMITS: the counter lives in ONE Lambda execution environment, so the effective
    limit is up to RATE_LIMIT x the number of warm environments and it restarts at every cold start;
    people behind one NAT share a budget; an attacker rotating IPs is not stopped. It only caps what
    one client can do against one warm container. The shared limit is the stage throttling."""
    http = (req.event.get("requestContext") or {}).get("http") or {}
    ip = http.get("sourceIp") or "unknown"
    now = _now()
    entry = _hits.get(ip)
    if entry is None or now - entry[0] >= RATE_WINDOW:
        if len(_hits) >= MAX_TRACKED_IPS:
            for key in [k for k, v in _hits.items() if now - v[0] >= RATE_WINDOW]:
                del _hits[key]
            if len(_hits) >= MAX_TRACKED_IPS:
                _hits.clear()
        entry = _hits[ip] = [now, 0]
    entry[1] += 1
    if entry[1] > RATE_LIMIT:
        retry = max(1, int(RATE_WINDOW - (now - entry[0])))
        raise TooManyRequests("Too many requests", details={"retryAfterSeconds": retry})


def _valid_id(value):
    if not isinstance(value, str) or len(value) != _UUID_LEN:
        return False
    parts = value.split("-")
    return ([len(p) for p in parts] == [8, 4, 4, 4, 12]
            and all(c in "0123456789abcdefABCDEF" for c in value.replace("-", "")))


def _no():
    return {"verified": False, "message": NOT_OK_MESSAGE}


@router.route("GET /v1/verify/{id}", public=True)
def verify(req):
    _rate_limit(req)
    convention_id = req.path_params.get("id")
    if not _valid_id(convention_id):
        return _no()
    item = table("conventions").get_item(Key={"conventionId": convention_id},
                                         ConsistentRead=True).get("Item")
    if not item or item.get("state") != "APPROVED":
        return _no()
    try:
        recomputed = convention_doc.hash_convention(plain(item["templateSnapshot"]),
                                                    plain(item.get("values") or {}))
    except Exception as err:
        req.log.error("verify_hash_failed", conventionId=convention_id, error=type(err).__name__)
        recomputed = None
    if recomputed is None or recomputed != item.get("finalSha256"):
        req.log.error("verify_hash_mismatch", conventionId=convention_id)
        return {"verified": False, "message": ALTERED_MESSAGE}
    etab = table("reference").get_item(Key={"type": "ETAB", "id": item.get("etab")}).get("Item") or {}
    return {"verified": True, "message": OK_MESSAGE, "shortRef": item.get("shortRef"),
            "approvedAt": item.get("approvedAt"), "etab": etab.get("name") or item.get("etab")}


handler = router.handle
