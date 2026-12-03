"""Helpers for the tests that need the whole stack (profile, CV, candidate profile, infra).

`stack` creates the tables and buckets with the REAL infra/deploy.py inside moto's mock_aws, so the
indexes and CORS rules under test are the ones that get deployed. Test modules import what they
need explicitly: `from support import stack, invoke, store_user`.
"""
import importlib
import importlib.util
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
for _entry in (str(ROOT / "lambdas"), str(ROOT / "infra")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

import config as C  # noqa: E402  (infra/config.py)
from common import auth as authlib  # noqa: E402
from common import db  # noqa: E402

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
_MODULES = {}


def handler_module(name):
    """lambdas/<name>/handler.py under a unique module name (every Lambda has a handler.py)."""
    if name not in _MODULES:
        spec = importlib.util.spec_from_file_location(
            f"support_{name}_handler", ROOT / "lambdas" / name / "handler.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _MODULES[name] = module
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


# ------------------------------------------------------------------ requests
def bearer(user_id, role, etab=None):
    claims = {"sub": user_id, "role": role}
    if etab:
        claims["etab"] = etab
    return authlib.sign_token(claims)


def invoke(module, route_key, user=None, body=None, path=None, query=None):
    """Call a handler like API Gateway does. user = (userId, role). Returns (status, json)."""
    headers = {}
    if user:
        headers["authorization"] = f"Bearer {bearer(*user)}"
    event = {
        "routeKey": route_key,
        "headers": headers,
        "pathParameters": path or {},
        "queryStringParameters": query or None,
        "requestContext": {"requestId": "req-1"},
        "body": json.dumps(body) if body is not None else None,
    }
    res = module.handler(event, None)
    raw = res.get("body") or ""
    return res["statusCode"], (json.loads(raw) if raw else None)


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
