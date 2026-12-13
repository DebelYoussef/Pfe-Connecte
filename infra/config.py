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
API_NAME = f"{PREFIX}-api"
BUCKETS = ["reports", "conventions", "frontend"]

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
THROTTLED_ROUTES = {"GET /v1/verify/{id}": {"burst": 20, "rate": 10}}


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

# Lambdas with NO API route (no x-lambda in openapi.yaml, so routes_from_openapi never finds them):
# triggered by EventBridge and/or invoked by another Lambda. They are packaged and deployed like
# the others (ensure_lambdas) but get no API Gateway integration (ensure_api only reads LAMBDAS).
#   schedule  EventBridge schedule expression of the OPTIONAL daily rule (deploy.py --only schedule)
#   timeout   seconds, overrides LAMBDA_TIMEOUT
_SCHEDULED = {
    "config_health": {"schedule": "rate(1 day)", "rule": f"{PREFIX}-config-health-daily",
                      "timeout": 60},
}
SCHEDULED_LAMBDAS = {name: spec for name, spec in _SCHEDULED.items()
                     if (ROOT / "lambdas" / name / "handler.py").is_file()}

# Every Lambda to package and deploy: with routes first, then the scheduled ones.
FUNCTIONS = sorted(LAMBDAS) + sorted(set(SCHEDULED_LAMBDAS) - set(LAMBDAS))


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
    return SCHEDULED_LAMBDAS.get(lambda_dir, {}).get("timeout", LAMBDA_TIMEOUT)