"""Delete everything deploy.py created. Order: API, Schedules, Lambdas, Layers, tables, buckets.

  python infra/teardown.py --yes
"""
import argparse
import pathlib

import boto3
from botocore.exceptions import ClientError

import config as C

ROOT = pathlib.Path(__file__).resolve().parent.parent
ACCOUNT = boto3.client("sts", region_name=C.REGION).get_caller_identity()["Account"]


def aws(service):
    return boto3.client(service, region_name=C.REGION)


def delete_api():
    gw = aws("apigatewayv2")
    token = None
    while True:
        page = gw.get_apis(**({"NextToken": token} if token else {}))
        for api in page["Items"]:
            if api["Name"] == C.API_NAME:
                gw.delete_api(ApiId=api["ApiId"])
                print(f"  - api {api['ApiId']}")
        token = page.get("NextToken")
        if not token:
            return


GONE = ("ResourceNotFoundException", "NotFoundException", "NoSuchEntity")


def _gone_or_denied(err, what):
    """True when the resource is already gone; a denied call (the Learner Lab may refuse events:*,
    which deploy.py tolerates too) is reported and skipped. Anything else is a real error."""
    code = err.response["Error"]["Code"]
    if code in GONE:
        return True
    if "denied" in code.lower() or code in ("UnauthorizedOperation", "AuthorizationError"):
        print(f"  ! {what}: denied ({code}), skipped")
        return True
    return False


def delete_schedules():
    """The EventBridge rule of every scheduled Lambda with its targets and the permission that lets
    the rule invoke the function. Idempotent: whatever is already gone is skipped."""
    ev, lam = aws("events"), aws("lambda")
    for lambda_dir, spec in C.ALL_SCHEDULED.items():
        rule, fn = spec["rule"], C.function_name(lambda_dir)
        steps = (
            (f"permission events-{rule}", lambda: lam.remove_permission(
                FunctionName=fn, StatementId=f"events-{rule}")),
            (f"targets of {rule}", lambda: ev.remove_targets(
                Rule=rule, Ids=[t["Id"] for t in ev.list_targets_by_rule(Rule=rule)["Targets"]])
             if ev.list_targets_by_rule(Rule=rule)["Targets"] else None),
            (f"rule {rule}", lambda: ev.delete_rule(Name=rule)),
        )
        for what, step in steps:
            try:
                step()
                print(f"  - {what}")
            except ClientError as err:
                if not _gone_or_denied(err, what):
                    raise


def delete_lambdas():
    """Every Lambda of deploy.py, the scheduled ones (config_health) included."""
    lam = aws("lambda")
    for lambda_dir in sorted(set(C.FUNCTIONS) | set(C.ALL_SCHEDULED)):
        fn = C.function_name(lambda_dir)
        try:
            lam.delete_function(FunctionName=fn)
            print(f"  - {fn}")
        except ClientError as err:
            if not _gone_or_denied(err, fn):
                raise


def delete_layers():
    """Every version of the PDF layer (a layer disappears with its last version)."""
    lam = aws("lambda")
    try:
        versions = []
        for page in lam.get_paginator("list_layer_versions").paginate(LayerName=C.PDF_LAYER_NAME):
            versions += page.get("LayerVersions", [])
        for version in versions:
            lam.delete_layer_version(LayerName=C.PDF_LAYER_NAME, VersionNumber=version["Version"])
            print(f"  - layer {C.PDF_LAYER_NAME} v{version['Version']}")
    except ClientError as err:
        if not _gone_or_denied(err, f"layer {C.PDF_LAYER_NAME}"):
            raise


def delete_tables():
    ddb = aws("dynamodb")
    for logical in C.TABLES:
        name = C.table_name(logical)
        try:
            ddb.delete_table(TableName=name)
            print(f"  - {name}")
        except ddb.exceptions.ResourceNotFoundException:
            pass
    for logical in C.TABLES:
        ddb.get_waiter("table_not_exists").wait(TableName=C.table_name(logical))


def delete_buckets():
    s3 = boto3.resource("s3", region_name=C.REGION)
    for logical in C.BUCKETS:
        name = C.bucket_name(logical, ACCOUNT)
        try:
            bucket = s3.Bucket(name)
            bucket.objects.all().delete()
            bucket.delete()
            print(f"  - {name}")
        except ClientError as err:
            if err.response["Error"]["Code"] != "NoSuchBucket":
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    if not args.yes and input(f"Delete ALL pfe-connect resources in {ACCOUNT}? [y/N] ").lower() != "y":
        raise SystemExit("Aborted")
    # Phase 3: delete the SNS topic here.
    for label, step in (("API", delete_api), ("Schedules", delete_schedules),
                        ("Lambdas", delete_lambdas), ("Layers", delete_layers),
                        ("Tables", delete_tables), ("Buckets", delete_buckets)):
        print(label)
        step()
    (ROOT / "infra" / "outputs.json").unlink(missing_ok=True)
    print("Done")