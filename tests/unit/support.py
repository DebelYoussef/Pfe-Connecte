"""The single home of the shared test helpers, constants and fixtures.

`stack` creates the tables and buckets with the REAL infra/deploy.py inside moto's mock_aws, so the
indexes and CORS rules under test are the ones that get deployed; `ddb` (low-level client) and
`calls` (Query recorder) are built on it. conftest.py only puts lambdas/ on sys.path: every test
module imports what it needs explicitly, fixtures included:
`from support import stack, invoke, call, token_for, ddb, calls`.
"""
import base64
import importlib
import importlib.util
import json
import os
import pathlib
import re
import sys
import uuid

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

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

import config as C  # noqa: E402  (infra/config.py)
from common import auth as authlib  # noqa: E402
from common import cognito, db  # noqa: E402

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
    monkeypatch.setenv("ALLOWED_ORIGIN", "*")
    monkeypatch.delenv("CV_BUCKET", raising=False)
    monkeypatch.delenv("RECOMMENDER_FUNCTION", raising=False)
    monkeypatch.delenv("SNS_NOTIFICATION_TOPIC_ARN", raising=False)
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


# ------------------------------------------------------------------ identity
@pytest.fixture(autouse=True)
def clean_profile_cache():
    """The Users lookup is cached per container (about 60 s): never across tests. Autouse, enabled
    for the whole suite by the one-line import in conftest.py."""
    authlib.clear_profile_cache()
    yield
    authlib.clear_profile_cache()


class Token:
    """What API Gateway's JWT authorizer hands to the Lambda: the claims of a Cognito ID token.
    `role` and `etab` are NOT claims: they describe the Users item that `call` makes sure exists."""

    def __init__(self, sub, role=None, etab=None, email=None, given_name="First",
                 family_name="Last", email_verified="true", extra=None):
        self.sub, self.role, self.etab = sub, role, etab
        self.email = email if email is not None else f"{sub}@pfe.test"
        self.claims = {"sub": sub, "email": self.email, "email_verified": email_verified,
                       "given_name": given_name, "family_name": family_name,
                       "token_use": "id", "aud": "client-id", **(extra or {})}
        for key in [k for k, v in self.claims.items() if v is None]:
            del self.claims[key]  # an absent claim


def token_for(user_id, role=None, etab=None, **claims):
    return Token(user_id, role, etab, **claims)


def claims_event(token):
    """requestContext.authorizer.jwt.claims, as API Gateway HTTP APIs write it."""
    if token is None:
        return {}
    return {"authorizer": {"jwt": {"claims": dict(token.claims), "scopes": None}}}


def ensure_profile(token):
    """The Users item behind a token, when the test did not create it. Returns True when it wrote one."""
    if token is None or token.role is None:
        return False
    users = db.table("users")
    if users.get_item(Key={"userId": token.sub}).get("Item"):
        return False
    item = {"userId": token.sub, "email": token.email, "role": token.role, "firstName": "First",
            "lastName": "Last", "createdAt": "2026-09-01T00:00:00Z", "gsiAll": "ALL",
            "authProvider": "PASSWORD"}
    if token.etab:
        item["etab"] = token.etab
    users.put_item(Item=item)
    return True


def call(module, route_key, body=None, token=None, query=None, path=None, ip=None, profile=True):
    """Call a handler like API Gateway does. Returns (status, json or None for an empty body).

    `token` is a Token (see token_for). With profile=True the matching Users item is created when the
    test did not store it; profile=False leaves the table alone (PROFILE_REQUIRED tests)."""
    if profile:
        ensure_profile(token)
    event = {
        "routeKey": route_key,
        "headers": {"authorization": "Bearer <validated by API Gateway>"} if token else {},
        "pathParameters": path,
        "queryStringParameters": query or None,
        "requestContext": {"requestId": "r1", "http": {"sourceIp": ip}, **claims_event(token)},
        "body": json.dumps(body) if body is not None else None,
    }
    res = module.handler(event, None)
    raw = res.get("body") or ""
    return res["statusCode"], (json.loads(raw) if raw else None)


def invoke(module, route_key, user=None, body=None, path=None, query=None):
    """`call` for a (userId, role[, etab]) tuple instead of a token."""
    token = token_for(*user) if user else None
    return call(module, route_key, body, token, query, path or {})


# ------------------------------------------------------------------ fake Cognito
class FakeCognito:
    """In-memory Cognito with the interface of common.cognito.CognitoAdapter.

    Users: email -> {"sub", "password", "status", "verified", "code"}. Failure injection:
    `fail["sign_up"] = cognito.TooManyRequests()` raises that exception once on the next call of that
    operation (`fail_always` keeps it). `calls` records (operation, email) in order.
    """

    CODE = "123456"

    def __init__(self):
        self.users, self.calls, self.fail, self.fail_always = {}, [], {}, set()
        self.emails_sent = []
        self.wrong_attempts = {}
        self.lock_after = None  # number of wrong passwords before the account is locked

    def _enter(self, operation, email=None):
        self.calls.append((operation, email))
        error = self.fail.get(operation)
        if error is not None:
            if operation not in self.fail_always:
                del self.fail[operation]
            raise error

    def add_user(self, email, password="Test1234!", status="CONFIRMED", sub=None):
        sub = sub or str(uuid.uuid4())
        self.users[email] = {"sub": sub, "password": password, "status": status,
                             "verified": status == "CONFIRMED", "code": self.CODE}
        return sub

    # ------------------------------------------------------------- adapter interface
    def sign_up(self, email, password):
        self._enter("sign_up", email)
        if email in self.users:
            raise cognito.UserExists(email)
        if len(password) < 8:
            raise cognito.InvalidPassword("too short")
        self.add_user(email, password, status="UNCONFIRMED")
        self.emails_sent.append((email, self.CODE))
        return {"destination": cognito.mask_email(email), "medium": "EMAIL"}

    def confirm_sign_up(self, email, code):
        self._enter("confirm_sign_up", email)
        user = self.users.get(email)
        if not user:
            raise cognito.UserNotFound(email)
        if user["status"] == "CONFIRMED":
            raise cognito.AlreadyConfirmed(email)
        if code == "000000":
            raise cognito.CodeExpired()
        if code != user["code"]:
            raise cognito.CodeMismatch()
        user["status"], user["verified"] = "CONFIRMED", True

    def resend_code(self, email):
        self._enter("resend_code", email)
        user = self.users.get(email)
        if not user:
            raise cognito.UserNotFound(email)
        if user["status"] == "CONFIRMED":
            raise cognito.Upstream("already confirmed")
        self.emails_sent.append((email, user["code"]))

    def initiate_password_auth(self, email, password):
        self._enter("initiate_password_auth", email)
        user = self.users.get(email)
        if not user:
            raise cognito.UserNotFound(email)
        if self.lock_after is not None and self.wrong_attempts.get(email, 0) >= self.lock_after:
            raise cognito.AttemptsExceeded()
        if user["password"] != password:
            self.wrong_attempts[email] = self.wrong_attempts.get(email, 0) + 1
            raise cognito.BadCredentials()
        if user["status"] == "UNCONFIRMED":
            raise cognito.UserNotConfirmed(email)
        if user["status"] != "CONFIRMED":
            raise cognito.BadCredentials()  # a challenge such as NEW_PASSWORD_REQUIRED
        return {"id_token": make_id_token(user["sub"], email), "expires_in": 3600}

    def admin_get_user(self, email):
        self._enter("admin_get_user", email)
        user = self.users.get(email)
        if not user:
            return None
        return {"sub": user["sub"], "status": user["status"], "email": email,
                "email_verified": user["verified"]}

    def admin_delete_user(self, email):
        self._enter("admin_delete_user", email)
        self.users.pop(email, None)

    def admin_create_confirmed_user(self, email, password):
        self._enter("admin_create_confirmed_user", email)
        if email in self.users:
            raise cognito.UserExists(email)
        return self.add_user(email, password)


def make_id_token(sub, email):
    """An unsigned stand-in for the ID token Cognito returns (the code only reads its payload)."""
    def part(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part({'sub': sub, 'email': email, 'token_use': 'id'})}.sig"


@pytest.fixture
def fake_cognito(monkeypatch):
    """A FakeCognito installed as the adapter backend, with the environment the Lambdas read."""
    fake = FakeCognito()
    previous = cognito.use_backend(fake)
    monkeypatch.setenv("COGNITO_USER_POOL_ID", "us-east-1_TEST")
    monkeypatch.setenv("COGNITO_CLIENT_ID", "client-id")
    yield fake
    cognito.use_backend(previous)


# ---------------------------------------------------------------------- data
def table_of(logical):
    return db.table(logical)


def store_user(user_id, role, **attrs):
    item = {"userId": user_id, "email": f"{user_id}@pfe.test", "authProvider": "PASSWORD",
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
