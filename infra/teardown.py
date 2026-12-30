"""Delete everything deploy.py created. Order: API (its JWT authorizer goes with it), Schedules,
event source Mappings, Lambdas, Layers, Monitoring (dashboard
and its alarms), Alarms, Log groups, Queues, Cognito (hosted UI domain, then
the user pool with its client, identity providers and users), tables, buckets (their CORS, lifecycle
and S3 notification go with them).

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


GONE = ("ResourceNotFoundException", "NotFoundException", "NoSuchEntity", "ResourceNotFound",
        "QueueDoesNotExist", "AWS.SimpleQueueService.NonExistentQueue")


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


def delete_event_source_mappings():
    """The SQS -> worker mapping (it survives the deletion of its function)."""
    lam = aws("lambda")
    fn = C.function_name("domain_notification_worker")
    try:
        mappings, marker = [], None
        while True:
            page = lam.list_event_source_mappings(
                FunctionName=fn, **({"Marker": marker} if marker else {}))
            mappings += page.get("EventSourceMappings", [])
            marker = page.get("NextMarker")
            if not marker:
                break
        for mapping in mappings:
            lam.delete_event_source_mapping(UUID=mapping["UUID"])
            print(f"  - event source mapping {mapping['UUID']}")
    except ClientError as err:
        if not _gone_or_denied(err, f"event source mappings of {fn}"):
            raise


def delete_alarms():
    try:
        aws("cloudwatch").delete_alarms(AlarmNames=list(C.NOTIFICATION_ALARMS))
        print(f"  - {len(C.NOTIFICATION_ALARMS)} alarms")
    except ClientError as err:
        if not _gone_or_denied(err, "alarms"):
            raise


def delete_monitoring():
    """The dashboard and the alarms of `deploy.py --only monitoring`, one call each so that a missing
    one does not keep the others."""
    cloudwatch = aws("cloudwatch")
    steps = [(f"dashboard {C.DASHBOARD_NAME}", lambda: cloudwatch.delete_dashboards(
        DashboardNames=[C.DASHBOARD_NAME]))]
    steps += [(f"alarm {name}", lambda name=name: cloudwatch.delete_alarms(AlarmNames=[name]))
              for name in C.MONITORING_ALARMS]
    for what, step in steps:
        try:
            step()
            print(f"  - {what}")
        except ClientError as err:
            if err.response["Error"]["Code"] != "DashboardNotFoundError" \
                    and not _gone_or_denied(err, what):
                raise


def delete_log_groups():
    """The log group of every Lambda (metric filters go with their group)."""
    logs = aws("logs")
    for lambda_dir in sorted(set(C.FUNCTIONS) | set(C.ALL_SCHEDULED)):
        name = f"/aws/lambda/{C.function_name(lambda_dir)}"
        try:
            logs.delete_log_group(logGroupName=name)
            print(f"  - {name}")
        except ClientError as err:
            if not _gone_or_denied(err, name):
                raise


def delete_queues():
    """Main queue first, then its DLQ. AWS refuses to recreate a queue name for 60 seconds."""
    sqs = aws("sqs")
    for name in (C.DOMAIN_NOTIFICATION_QUEUE_NAME, C.DOMAIN_NOTIFICATION_DLQ_NAME):
        try:
            sqs.delete_queue(QueueUrl=sqs.get_queue_url(QueueName=name)["QueueUrl"])
            print(f"  - queue {name}")
        except ClientError as err:
            if not _gone_or_denied(err, f"queue {name}"):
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


def delete_cognito():
    """The hosted UI domain, then every user pool named C.COGNITO_POOL_NAME (its app client and
    identity providers go with it). Idempotent: whatever is already gone is skipped, a denied call is
    reported and skipped."""
    idp = aws("cognito-idp")
    try:
        pools, token = [], None
        while True:
            page = idp.list_user_pools(MaxResults=60, **({"NextToken": token} if token else {}))
            pools += [p for p in page.get("UserPools", []) if p["Name"] == C.COGNITO_POOL_NAME]
            token = page.get("NextToken")
            if not token:
                break
    except ClientError as err:
        if not _gone_or_denied(err, "list user pools"):
            raise
        return
    for pool in pools:
        pool_id = pool["Id"]
        try:
            domain = idp.describe_user_pool(UserPoolId=pool_id)["UserPool"].get("Domain")
        except ClientError as err:
            if not _gone_or_denied(err, f"user pool {pool_id}"):
                raise
            continue
        domains = {domain, C.hosted_ui_prefix(ACCOUNT)} - {None}
        for name in sorted(domains):
            try:
                idp.delete_user_pool_domain(Domain=name, UserPoolId=pool_id)
                print(f"  - hosted UI domain {name}")
            except ClientError as err:
                # a domain that does not belong to this pool answers InvalidParameterException
                if err.response["Error"]["Code"] != "InvalidParameterException" \
                        and not _gone_or_denied(err, f"domain {name}"):
                    raise
        try:
            idp.delete_user_pool(UserPoolId=pool_id)
            print(f"  - user pool {pool_id}")
        except ClientError as err:
            if not _gone_or_denied(err, f"user pool {pool_id}"):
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
                        ("Mappings", delete_event_source_mappings),
                        ("Lambdas", delete_lambdas), ("Layers", delete_layers),
                        ("Monitoring", delete_monitoring), ("Alarms", delete_alarms), ("Log groups", delete_log_groups),
                        ("Queues", delete_queues),
                        ("Cognito", delete_cognito), ("Tables", delete_tables), ("Buckets", delete_buckets)):
        print(label)
        step()
    (ROOT / "infra" / "outputs.json").unlink(missing_ok=True)
    print("Done")