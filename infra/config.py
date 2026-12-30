"""Single source of truth for infra names. Keys and indexes mirror docs/schema.md."""
import os
import pathlib

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent

REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
PREFIX = "pfe-connect"
RUNTIME = "python3.12"
LAMBDA_ROLE = "LabRole"
LAMBDA_TIMEOUT = 15
LAMBDA_MEMORY = 256
DOMAIN_NOTIFICATION_QUEUE_NAME = f"{PREFIX}-domain-notifications"
DOMAIN_NOTIFICATION_DLQ_NAME = f"{DOMAIN_NOTIFICATION_QUEUE_NAME}-dlq"
DOMAIN_NOTIFICATION_ALARM_PREFIX = f"{PREFIX}-domain-notifications"
API_NAME = f"{PREFIX}-api"
BUCKETS = ["reports", "conventions", "frontend"]
# report-ingest: S3 trigger of the reports bucket (the prefix is common/report_store.UPLOAD_PREFIX).
REPORT_INGEST_LAMBDA = "report-ingest"
REPORT_INGEST_TIMEOUT = 60  # reads, hashes and copies up to 20 MB
REPORT_UPLOAD_PREFIX = "uploads/"
REPORT_TRIGGER_ID = f"{PREFIX}-report-uploads"
REPORT_PERMISSION_ID = "s3-report-uploads"
NOTIFICATION_ALARMS = tuple(f"{DOMAIN_NOTIFICATION_ALARM_PREFIX}-{suffix}" for suffix in (
    "queue-visible", "dlq-visible", "worker-failures", "outbox-dispatch-failures"))
# ------------------------------------------------------------------------------ Monitoring
# CloudWatch (deploy.py --only monitoring). The queue and DLQ alarms are NOTIFICATION_ALARMS above:
# they are shown on the dashboard, never duplicated.
DASHBOARD_NAME = PREFIX
MONITORING_ALARM_PREFIX = f"{PREFIX}-monitoring"
API_5XX_ALARM = f"{MONITORING_ALARM_PREFIX}-api-5xx"
LAMBDA_ERRORS_ALARM = f"{MONITORING_ALARM_PREFIX}-lambda-errors"
DYNAMODB_THROTTLES_ALARM = f"{MONITORING_ALARM_PREFIX}-dynamodb-throttles"
MONITORING_ALARMS = (API_5XX_ALARM, LAMBDA_ERRORS_ALARM, DYNAMODB_THROTTLES_ALARM)
MONITORING_PERIOD = 300
# Tables with DynamoDB TTL on the attribute `ttl` (Reference: PENDING_SIGNUP records only).
TTL_TABLES = ("Notifications", "Reference")

# ------------------------------------------------------------------------------------ PDF
# reportlab and Pillow are the ONE exception to "boto3 and the standard library only". They are
# NOT in every Lambda: only the Lambdas of PDF_LAMBDAS get them, from a layer (default) or vendored
# into their own zip.
#   True : vendor the packages into the conventions zip (use it when the Learner Lab denies
#          lambda:PublishLayerVersion; deploy.py says so when that happens).
PDF_BUNDLE_INSTEAD_OF_LAYER = False
PDF_LAMBDAS = ("conventions",)
PDF_LAYER_NAME = f"{PREFIX}-pdf"
PDF_LAYER_REQUIREMENTS = ROOT / "infra" / "layer" / "requirements-layer.txt"
PDF_LAMBDA_MEMORY = 512
DEFAULT_PUBLIC_APP_URL = "http://localhost:5173"
# S3 lifecycle: the previews of the documents bucket are cached by hash and expire after a day.
PREVIEWS_PREFIX = "previews/"
PREVIEWS_EXPIRATION_DAYS = 1
# Stage throttling of the public routes (API Gateway RouteSettings: shared by every container).
# The four public auth routes call Cognito (and cost an e-mail each): a small burst and rate, per
# route (docs/schema.md section 14, suggested 2 requests per second, burst 5).
AUTH_THROTTLE = {"burst": 5, "rate": 2}
THROTTLED_ROUTES = {
    "GET /v1/verify/{id}": {"burst": 20, "rate": 10},
    **{f"POST /v1/auth/{name}": dict(AUTH_THROTTLE)
       for name in ("signup", "confirm", "resend-code", "login")},
}

# ------------------------------------------------------------------------------ Cognito
# docs/schema.md section 14. Everything else (password policy, flows, token validity) is in deploy.py.
COGNITO_POOL_NAME = f"{PREFIX}-users"
COGNITO_CLIENT_NAME = f"{PREFIX}-web"
AUTHORIZER_NAME = f"{PREFIX}-cognito"
# The wildcard "*" of Access-Control-Allow-Headers does NOT cover Authorization in browsers: list it.
CORS_ALLOW_HEADERS = ["Content-Type", "Authorization"]
LOCAL_APP_URL = "http://localhost:5173"
CALLBACK_PATH = "/auth/callback"
SIGNOUT_PATH = "/login"
GOOGLE_PROVIDER = "Google"
GOOGLE_FILE = ROOT / "infra" / "google.json"   # {"client_id": "...", "client_secret": "..."}, gitignored
GOOGLE_SCOPES = "openid email profile"
# email_verified is mapped so that a federated ID token carries it. The app client is NEVER given write
# access to email_verified (no WriteAttributes on it): only this provider mapping can set it.
GOOGLE_ATTRIBUTES = {"email": "email", "email_verified": "email_verified", "given_name": "given_name",
                     "family_name": "family_name", "username": "sub"}


def hosted_ui_prefix(account):
    """pfe-connect-{accountId}. Cognito refuses a domain prefix containing aws, amazon or cognito."""
    prefix = f"{PREFIX}-{account}"
    if any(word in prefix.lower() for word in ("aws", "amazon", "cognito")):
        raise ValueError(f"Invalid hosted UI domain prefix: {prefix}")
    return prefix


def hosted_ui_host(account, region=None):
    return f"{hosted_ui_prefix(account)}.auth.{region or REGION}.amazoncognito.com"


def google_redirect_uri(account, region=None):
    """The URI to register as an authorized redirect URI of the Google OAuth client."""
    return f"https://{hosted_ui_host(account, region)}/oauth2/idpresponse"


def google_credentials(path=None):
    """{"client_id", "client_secret"} of infra/google.json, or None when there is no usable file."""
    import json
    path = pathlib.Path(path or GOOGLE_FILE)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return None
    if isinstance(data, dict) and data.get("client_id") and data.get("client_secret"):
        return {"client_id": data["client_id"], "client_secret": data["client_secret"]}
    return None


def app_urls(app_url=None):
    """(callback URLs, sign-out URLs, warnings) of the Cognito app client.

    localhost:5173 is always there. {PUBLIC_APP_URL} is added ONLY when it starts with https: Cognito
    refuses http for anything but http://localhost.
    """
    app_url = (public_app_url() if app_url is None else app_url).rstrip("/")
    callbacks = [f"{LOCAL_APP_URL}{CALLBACK_PATH}"]
    logouts = [f"{LOCAL_APP_URL}{SIGNOUT_PATH}"]
    warnings = []
    if app_url.lower().startswith("https://"):
        callbacks.append(f"{app_url}{CALLBACK_PATH}")
        logouts.append(f"{app_url}{SIGNOUT_PATH}")
    elif app_url != LOCAL_APP_URL:
        warnings.append(
            f"PUBLIC_APP_URL is {app_url}: Cognito accepts http only for http://localhost, so it is NOT "
            f"registered as a callback or sign-out URL. Google and hosted UI sign-in will not work "
            f"from that address (password login still does). Use an https URL (a tunnel, a public "
            f"host) for a phone or another computer.")
    return callbacks, logouts, warnings


def public_app_url():
    """PUBLIC_APP_URL of the machine that runs deploy.py: the base of the QR code of a final PDF."""
    return (os.environ.get("PUBLIC_APP_URL") or DEFAULT_PUBLIC_APP_URL).rstrip("/")


def _t(hash_key, range_key=None, hash_type="S", range_type="S", gsis=()):
    return {"hash": (hash_key, hash_type),
            "range": (range_key, range_type) if range_key else None,
            "gsis": list(gsis)}


def _g(name, hash_key, range_key=None, include=None):
    """include=None: projection ALL. include=[...]: projection INCLUDE with those attributes."""
    return {"name": name, "hash": (hash_key, "S"),
            "range": (range_key, "S") if range_key else None,
            "include": list(include) if include else None}


# schema.md 4.4: the Conventions indexes project a summary (never templateSnapshot or values: a field
# update must not rewrite the 30 KB snapshot into the indexes). The keys of the table and of the index
# are projected automatically. DynamoDB allows at most 20 non-key attributes per index (100 per table,
# moto does not check it: test_infra_config does).
# The list of 4.4 leaves out companyId, templateVersion and signatures, which openapi.yaml marks as
# required in listConventions: they are projected here. To stay within 20, frozenHash, frozenAt and
# finalSha256 (optional in the API) are NOT projected: list items do not carry them, getConvention does.
CONVENTION_SUMMARY = (
    "studentId", "companyId", "offerId", "etab", "studentName", "companyName", "offerTitle", "state",
    "templateVersion", "completion", "documentHash", "signatures", "shortRef", "currentActorId",
    "stepSince", "rejectionReason", "approvedAt", "createdAt",
)
# Indexes that docs/schema.md does not document yet (proposed, see the report). test_infra_config
# accepts exactly these on top of the documented ones.
PROPOSED_GSIS = {"Conventions": ("byEtab",)}


TABLES = {
    "Users": _t("userId", gsis=[
        _g("byEtabRole", "etab", "role"),
        _g("internsByLastJournal", "stageEtab", "lastJournal"),
        _g("noInternshipByEtab", "sansStageEtab"),
        _g("byRole", "role", "createdAt"),
        _g("allByCreatedAt", "gsiAll", "createdAt"),
    ]),
    "Offers": _t("offerId", gsis=[
        _g("byCompany", "companyId", "createdAt"),
        _g("openByRegion", "status", "gouvernoratCreatedAt"),
    ]),
    "Applications": _t("studentId", "offerId", gsis=[
        _g("byOffer", "offerId", "studentId"),
    ]),
    "Conventions": _t("conventionId", gsis=[
        _g("byCompany", "companyId", include=CONVENTION_SUMMARY),
        _g("pendingByActor", "currentActorId", "stepSince", include=CONVENTION_SUMMARY),
        _g("stuckByEtab", "etab", "stepSince", include=CONVENTION_SUMMARY),
        _g("noSupervisor", "noSupervisorEtab", "approvedAt", include=CONVENTION_SUMMARY),
        # PROPOSED: every convention of an institution, whatever its state (the responsable's
        # "all conventions" list). The contract has no access path for it: pendingByActor holds only
        # DRAFT and SIGNED_COMPANY, stuckByEtab only the non-approved ones, noSupervisor only the
        # approved ones without supervisor.
        _g("byEtab", "etab", "createdAt", include=CONVENTION_SUMMARY),
    ]),
    # sk = "<timestamp>#<type>"
    "ConventionEvents": _t("conventionId", "sk"),
    "Supervisions": _t("studentId", gsis=[
        _g("byTeacher", "teacherId", "status"),
    ]),
    "Journals": _t("studentId", "week"),
    "Reports": _t("studentId", "version", range_type="N", gsis=[
        _g("pendingForCompany", "pendingCompanyId", "submittedAt"),
        _g("pendingForTeacher", "pendingTeacherId", "submittedAt"),
        _g("byCompany", "companyId", "submittedAt"),  # scope=all, latest version per student
        _g("byTeacher", "teacherId", "submittedAt"),
    ]),
    # sk = "<createdAt>#<id>"
    "Notifications": _t("userId", "sk"),
    "NotificationOutbox": _t("eventId", gsis=[
        _g("pendingByStatus", "status", "dispatchAt"),
    ]),
    "Recommendations": _t("studentId", "rank", range_type="N"),
    "SubjectsArchive": _t("year", "subjectId", hash_type="N"),
    "Reference": _t("type", "id"),
}

def routes_from_openapi():
    spec = yaml.safe_load((ROOT / "docs" / "openapi.yaml").read_text())
    lambdas = {}
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            name = op.get("x-lambda") if isinstance(op, dict) else None
            if method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE") and name:
                if (ROOT / "lambdas" / name / "handler.py").is_file():
                    lambdas.setdefault(name, {"routes": []})["routes"].append(
                        f"{method.upper()} {path}")
    return lambdas


# Lambdas served by API routes, discovered from x-lambda in docs/openapi.yaml.
LAMBDAS = routes_from_openapi()


def public_routes_from_openapi():
    """Route keys ("POST /v1/auth/login") of the operations declared `security: []` in
    docs/openapi.yaml: the ONLY routes without the JWT authorizer."""
    spec = yaml.safe_load((ROOT / "docs" / "openapi.yaml").read_text())
    public = set()
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            if (method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE") and isinstance(op, dict)
                    and op.get("security") == []):
                public.add(f"{method.upper()} {path}")
    return public


# Routes WITHOUT the Cognito JWT authorizer: health, login, signup, confirm, resend-code, auth config,
# verify and the three reference lists. Every other route of LAMBDAS gets it (deploy.ensure_api).
PUBLIC_ROUTES = frozenset(public_routes_from_openapi())

# Lambdas with NO API route (no x-lambda in openapi.yaml, so routes_from_openapi never finds them):
# triggered by EventBridge and/or invoked by another Lambda. They are packaged and deployed like
# the others (ensure_lambdas) but get no API Gateway integration (ensure_api only reads LAMBDAS).
#   schedule  EventBridge schedule expression of the OPTIONAL daily rule (deploy.py --only schedule)
#   timeout   seconds, overrides LAMBDA_TIMEOUT
_SCHEDULED = {
    "config_health": {"schedule": "rate(1 day)", "rule": f"{PREFIX}-config-health-daily",
                      "timeout": 60},
    "notification_outbox_dispatcher": {
        "schedule": "rate(1 minute)",
        "rule": f"{PREFIX}-notification-outbox-dispatch",
        "timeout": 30,
    },
}
SCHEDULED_LAMBDAS = {name: spec for name, spec in _SCHEDULED.items()
                     if (ROOT / "lambdas" / name / "handler.py").is_file()}

# Lambdas with no API route or schedule: triggered by events or invoked by another Lambda.
_EVENT_ONLY = ["recommender", "domain_notification_worker", "report-ingest"]
EVENT_LAMBDAS = [n for n in _EVENT_ONLY if (ROOT / "lambdas" / n / "handler.py").is_file()]

# Every Lambda to package and deploy: with routes first, then the scheduled and event ones.
FUNCTIONS = (sorted(LAMBDAS) + sorted(set(SCHEDULED_LAMBDAS) - set(LAMBDAS))
             + sorted(set(EVENT_LAMBDAS) - set(LAMBDAS) - set(SCHEDULED_LAMBDAS)))


def table_name(logical):
    return f"{PREFIX}-{logical}"


def bucket_name(logical, account):
    return f"{PREFIX}-{account}-{logical}"


def function_name(lambda_dir):
    return f"{PREFIX}-{lambda_dir}"


# Every scheduled Lambda and rule that deploy.py may have created, even when the code was removed.
ALL_SCHEDULED = dict(_SCHEDULED)


def lambda_memory(lambda_dir):
    return PDF_LAMBDA_MEMORY if lambda_dir in PDF_LAMBDAS else LAMBDA_MEMORY


def lambda_timeout(lambda_dir):
    if lambda_dir == REPORT_INGEST_LAMBDA:
        return REPORT_INGEST_TIMEOUT
    return SCHEDULED_LAMBDAS.get(lambda_dir, {}).get("timeout", LAMBDA_TIMEOUT)