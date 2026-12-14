"""The single home of the shared test helpers, constants and fixtures.

`stack` creates the tables and buckets with the REAL infra/deploy.py inside moto's mock_aws, so the
indexes and CORS rules under test are the ones that get deployed; `ddb` (low-level client) and
`calls` (Query recorder) are built on it. conftest.py only puts lambdas/ on sys.path: every test
module imports what it needs explicitly, fixtures included:
`from support import stack, invoke, call, token_for, ddb, calls`.
"""
import importlib
import importlib.util
import json
import os
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
for _entry in (str(ROOT / "lambdas"), str(ROOT / "infra")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_SESSION_TOKEN", "testing")
os.environ.setdefault("JWT_SECRET", "test-secret")  # module-level tokens are signed at import

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

import config as C  # noqa: E402  (infra/config.py)
from common import auth as authlib  # noqa: E402
from common import db  # noqa: E402

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
_MODULES = {}


def load_handler(module_name, directory):
    """Import lambdas/<directory>/handler.py as a fresh module (every Lambda has a handler.py)."""
    spec = importlib.util.spec_from_file_location(
        module_name, ROOT / "lambdas" / directory / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def handler_module(name):
    """Cached load_handler for tests that only need the module once."""
    if name not in _MODULES:
        _MODULES[name] = load_handler(f"support_{name}_handler", name)
    return _MODULES[name]


@pytest.fixture
def stack(monkeypatch, tmp_path):
    """Every table and index of infra/config.py plus the buckets, all created by infra/deploy.py."""
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.setenv("ALLOWED_ORIGIN", "*")
    monkeypatch.delenv("CV_BUCKET", raising=False)
    monkeypatch.delenv("RECOMMENDER_FUNCTION", raising=False)
    for logical in C.TABLES:
        monkeypatch.setenv(f"TABLE_{logical.upper()}", C.table_name(logical))
    with mock_aws():
        db._resource = None
        db._client = None
        deploy = importlib.import_module("deploy")
        monkeypatch.setattr(deploy, "OUTPUTS", tmp_path / "outputs.json")
        deploy.ensure_tables()
        deploy.ensure_buckets()
        bucket = C.bucket_name("conventions", deploy.ACCOUNT)
        monkeypatch.setenv("BUCKET_CONVENTIONS", bucket)
        yield {"deploy": deploy, "bucket": bucket, "s3": boto3.client("s3")}
        db._resource = None
        db._client = None


@pytest.fixture
def ddb(stack):
    """Low-level DynamoDB client on the tables created by `stack` (import both in the test module)."""
    return boto3.client("dynamodb")


@pytest.fixture
def calls(monkeypatch):
    """Every DynamoDB Query made during the test, as (table name, index name or None)."""
    import botocore.client
    recorded = []
    real = botocore.client.BaseClient._make_api_call

    def spy(self, operation_name, api_params):
        if operation_name == "Query":
            recorded.append((api_params["TableName"], api_params.get("IndexName")))
        return real(self, operation_name, api_params)

    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", spy)
    return recorded


# ------------------------------------------------------------------ requests
def token_for(user_id, role, etab=None):
    claims = {"sub": user_id, "role": role}
    if etab:
        claims["etab"] = etab
    return authlib.sign_token(claims)


def call(module, route_key, body=None, token=None, query=None, path=None, ip=None):
    """Call a handler like API Gateway does. Returns (status, json or None for an empty body)."""
    event = {
        "routeKey": route_key,
        "headers": {"authorization": f"Bearer {token}"} if token else {},
        "pathParameters": path,
        "queryStringParameters": query or None,
        "requestContext": {"requestId": "r1", "http": {"sourceIp": ip}},
        "body": json.dumps(body) if body is not None else None,
    }
    res = module.handler(event, None)
    raw = res.get("body") or ""
    return res["statusCode"], (json.loads(raw) if raw else None)


def invoke(module, route_key, user=None, body=None, path=None, query=None):
    """`call` for a (userId, role) tuple instead of a token."""
    token = token_for(*user) if user else None
    return call(module, route_key, body, token, query, path or {})


# ---------------------------------------------------------------------- data
def table_of(logical):
    return db.table(logical)


def store_user(user_id, role, **attrs):
    item = {"userId": user_id, "email": f"{user_id}@pfe.test", "passwordHash": "pbkdf2_sha256$1$00$00",
            "role": role, "firstName": "First", "lastName": "Last",
            "createdAt": "2026-09-01T00:00:00Z", "gsiAll": "ALL", **attrs}
    table_of("users").put_item(Item=item)
    return item


def store_student(user_id, **attrs):
    base = {"etab": "ETAB1", "department": "INFO", "specialty": "genie-logiciel",
            "skills": {"python", "aws"}, "gouvernorat": "Tunis", "activeCount": 0,
            "sansStageEtab": "ETAB1", "firstName": "Sara", "lastName": "Ben Ali"}
    base.update(attrs)
    return store_user(user_id, "ETU", **base)


def store_offer(offer_id, company_id, **attrs):
    created = attrs.pop("createdAt", "2026-09-10T10:00:00Z")
    gouv = attrs.pop("gouvernorat", "Tunis")
    item = {"offerId": offer_id, "companyId": company_id, "title": f"Offer {offer_id}",
            "description": "desc", "skills": {"python"}, "keywords": {"python"},
            "gouvernorat": gouv, "durationWeeks": 12, "status": "OPEN", "similar": [],
            "gouvernoratCreatedAt": f"{gouv}#{created}", "createdAt": created, **attrs}
    table_of("offers").put_item(Item=item)
    return item


def store_application(student_id, offer_id, company_id, status="PENDING", **attrs):
    item = {"studentId": student_id, "offerId": offer_id, "companyId": company_id, "status": status,
            "createdAt": "2026-09-11T10:00:00Z", "updatedAt": "2026-09-11T10:00:00Z", **attrs}
    table_of("applications").put_item(Item=item)
    return item


def read_item(logical, **key):
    return table_of(logical).get_item(Key=key, ConsistentRead=True).get("Item")


def put_cv_object(stack, user_id, body=PDF_BYTES, content_type="application/pdf"):
    stack["s3"].put_object(Bucket=stack["bucket"], Key=f"cvs/{user_id}/cv.pdf", Body=body,
                           ContentType=content_type)


def cv_object_exists(stack, user_id):
    listing = stack["s3"].list_objects_v2(Bucket=stack["bucket"], Prefix=f"cvs/{user_id}/")
    return listing.get("KeyCount", 0) > 0


def walk_keys(value):
    """Every dict key found anywhere in a JSON-like value."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from walk_keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from walk_keys(inner)


# ------------------------------------------------------------------ conventions
def store_convention_reference(etab="ETAB1", institution="Institut A"):
    """Reference data a convention needs: institution, department and specialty NAMES (AUTO values),
    SETTINGS and the seed template as version 1 (Appendix A of docs/schema.md)."""
    seed = importlib.import_module("seed")
    ref = table_of("reference")
    for item in (
            {"type": "ETAB", "id": etab, "name": institution},
            {"type": "DEPARTMENT", "id": f"{etab}#INFO", "name": "Informatique"},
            {"type": "SPECIALTY", "id": f"{etab}#INFO#genie-logiciel", "name": "Génie logiciel"},
            {"type": "SETTINGS", "id": etab, "deadline": "2027-02-15", "deadlineEnabled": True,
             "templateVersion": 1},
            {"type": "CONV_TEMPLATE", "id": f"{etab}#v1", "version": 1,
             "structure": seed.default_template(), "createdAt": "2026-09-01T00:00:00Z"}):
        ref.put_item(Item=item)


def open_convention(student_id="stu-1", company_id="comp-1", offer_id="off-1", etab="ETAB1",
                    company_name="Entreprise 1", reference=True):
    """A real convention: student, company, offer, an ACCEPTED application, then the `confirm` action
    of the applications handler. Returns the stored Conventions item."""
    if reference:
        store_convention_reference(etab)
    store_student(student_id, etab=etab, email="sara@pfe.test", activeCount=1)
    store_user(company_id, "ENT", companyName=company_name, firstName="Karim", lastName="Mansour",
               email="contact@entreprise.test")
    store_offer(offer_id, company_id, title="Plateforme cloud", companyName=company_name,
                workMode="HYBRID")
    store_application(student_id, offer_id, company_id, "ACCEPTED", studentName="Sara Ben Ali",
                      companyName=company_name, offerTitle="Plateforme cloud")
    status, body = invoke(handler_module("applications"),
                          "PATCH /v1/applications/{offerId}/{studentId}", (student_id, "ETU", etab),
                          {"action": "confirm"}, {"offerId": offer_id, "studentId": student_id})
    assert status == 200, body
    user = read_item("users", userId=student_id)
    return read_item("conventions", conventionId=user["conventionId"])


# ------------------------------------------------------------ convention flow and PDF helpers
STUDENT = ("stu-1", "ETU", "ETAB1")
COMPANY = ("comp-1", "ENT")
RESP = ("resp-1", "RESP", "ETAB1")
STUDENT_VALUES = {"student_level": "SENTINEL-niveau", "student_birth_date": "2002-05-04",
                  "student_birth_place": "SENTINEL-lieu", "student_phone": "+216 20 123 456",
                  "student_address": "SENTINEL-adresse", "student_cin": "SENTINEL-cin-0123"}
COMPANY_VALUES = {"company_address": "SENTINEL-rue", "company_phone": "71 123 456",
                  "company_email": "rh@acme.tn", "company_representative": "SENTINEL-dg",
                  "company_representative_title": "DG", "supervisor_name": "SENTINEL-tuteur",
                  "supervisor_title": "CTO", "supervisor_email": "cto@acme.tn",
                  "supervisor_phone": "71 123 457", "start_date": "2027-02-01",
                  "end_date": "2027-06-01", "subject_objective": "SENTINEL-objectif",
                  "subject_environment": "Environnement"}


def conventions_call(route_key, user, body=None, convention_id=None):
    return invoke(handler_module("conventions"), route_key, user, body,
                  {"id": convention_id} if convention_id else None)


def sign_as(user, convention_id):
    status, body = conventions_call("POST /v1/conventions/{id}/sign", user, None, convention_id)
    assert status == 200, body
    return body


def fill_convention(convention_id, student=None, company=None):
    for user, values in ((STUDENT, student or STUDENT_VALUES), (COMPANY, company or COMPANY_VALUES)):
        status, body = conventions_call("PUT /v1/conventions/{id}/fields", user,
                                        {"values": values}, convention_id)
        assert status == 200, body


def new_filled_convention():
    """A real convention (confirm action) with every required field filled and a responsable."""
    conv = open_convention()
    store_user(RESP[0], "RESP", etab="ETAB1")
    fill_convention(conv["conventionId"])
    return conv["conventionId"]


def approved_convention():
    """Filled, then signed by the student, the company and the responsable: APPROVED."""
    convention_id = new_filled_convention()
    for user in (STUDENT, COMPANY, RESP):
        sign_as(user, convention_id)
    return convention_id


_PDF_STRING = re.compile(rb"\(((?:\\.|[^\\)])*)\)")


def pdf_text(data):
    """The strings shown by an UNCOMPRESSED PDF (render_convention_pdf(..., compress=False)), one per
    line, decoded from the WinAnsi bytes. The text of the content streams, in drawing order."""
    out = []
    for raw in _PDF_STRING.findall(data):
        raw = re.sub(
            rb"\\([0-7]{1,3}|.)",
            lambda m: bytes([int(m.group(1), 8)]) if m.group(1)[:1].isdigit() else m.group(1), raw)
        out.append(raw.decode("cp1252", errors="replace"))
    return "\n".join(out)
