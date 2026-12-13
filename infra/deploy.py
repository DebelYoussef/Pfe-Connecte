"""Idempotent deploy. Safe to run twice.

  python infra/deploy.py                  # everything
  python infra/deploy.py --only tables    # tables | buckets | lambdas | schedule | api
  python infra/deploy.py --no-schedule    # everything except the optional EventBridge rule
"""
import argparse
import io
import json
import os
import pathlib
import secrets
import zipfile

import boto3
from botocore.exceptions import BotoCoreError, ClientError

import build_layer
import config as C

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUTPUTS = ROOT / "infra" / "outputs.json"
SECRETS = ROOT / "infra" / "secrets.json"

ACCOUNT = boto3.client("sts", region_name=C.REGION).get_caller_identity()["Account"]


def aws(service):
    return boto3.client(service, region_name=C.REGION)


def load_outputs():
    return json.loads(OUTPUTS.read_text()) if OUTPUTS.exists() else {}


def save_outputs(**values):
    data = load_outputs()
    data.update(values)
    OUTPUTS.write_text(json.dumps(data, indent=2))


def jwt_secret():
    if SECRETS.exists():
        return json.loads(SECRETS.read_text())["jwtSecret"]
    value = secrets.token_hex(32)
    SECRETS.write_text(json.dumps({"jwtSecret": value}))
    return value


# ---------------------------------------------------------------- tables
def projection(gsi, table_keys):
    """ALL, or INCLUDE (schema.md 4.4: the Conventions indexes). Table and index keys are projected
    by DynamoDB itself, so they are left out of NonKeyAttributes."""
    if not gsi.get("include"):
        return {"ProjectionType": "ALL"}
    keys = table_keys | {gsi["hash"][0], gsi["range"][0] if gsi["range"] else None}
    return {"ProjectionType": "INCLUDE",
            "NonKeyAttributes": [a for a in gsi["include"] if a not in keys]}


def ensure_tables():
    print("Tables")
    ddb = aws("dynamodb")
    existing = set()
    for page in ddb.get_paginator("list_tables").paginate():
        existing.update(page["TableNames"])
    created = []
    for logical, spec in C.TABLES.items():
        name = C.table_name(logical)
        if name in existing:
            print(f"  = {name} (exists; index changes need teardown)")
            continue
        attrs = {}

        def key_schema(h, r):
            attrs[h[0]] = h[1]
            schema = [{"AttributeName": h[0], "KeyType": "HASH"}]
            if r:
                attrs[r[0]] = r[1]
                schema.append({"AttributeName": r[0], "KeyType": "RANGE"})
            return schema

        kwargs = {"TableName": name, "BillingMode": "PAY_PER_REQUEST",
                  "KeySchema": key_schema(spec["hash"], spec["range"])}
        if spec["gsis"]:
            table_keys = {spec["hash"][0], spec["range"][0] if spec["range"] else None}
            kwargs["GlobalSecondaryIndexes"] = [{
                "IndexName": g["name"],
                "KeySchema": key_schema(g["hash"], g["range"]),
                "Projection": projection(g, table_keys),
            } for g in spec["gsis"]]
        kwargs["AttributeDefinitions"] = [
            {"AttributeName": n, "AttributeType": t} for n, t in attrs.items()]
        ddb.create_table(**kwargs)
        created.append(name)
        print(f"  + {name}")
    waiter = ddb.get_waiter("table_exists")
    for logical in C.TABLES:
        waiter.wait(TableName=C.table_name(logical))
    # TTL on notifications (optional attribute "ttl")
    try:
        ddb.update_time_to_live(TableName=C.table_name("Notifications"),
                                TimeToLiveSpecification={"Enabled": True, "AttributeName": "ttl"})
    except ClientError as err:
        print(f"  ! TTL not set: {err.response['Error']['Message']}")


# --------------------------------------------------------------- buckets
def ensure_buckets():
    print("Buckets")
    s3 = aws("s3")
    names = {}
    for logical in C.BUCKETS:
        name = C.bucket_name(logical, ACCOUNT)
        names[logical] = name
        try:
            s3.head_bucket(Bucket=name)
            print(f"  = {name}")
        except ClientError as err:
            if err.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                raise
            if C.REGION == "us-east-1":
                s3.create_bucket(Bucket=name)
            else:
                s3.create_bucket(Bucket=name, CreateBucketConfiguration={
                    "LocationConstraint": C.REGION})
            print(f"  + {name}")
        s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True,
            "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    # browser uploads of reports with presigned PUT URLs
    s3.put_bucket_cors(Bucket=names["reports"], CORSConfiguration={"CORSRules": [{
        "AllowedMethods": ["PUT", "GET"], "AllowedOrigins": ["*"],
        "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000}]})
    # documents bucket (schema.md 12.1, 12.5): student CVs under cvs/ are uploaded with a presigned
    # POST and read inline in the app with a presigned GET
    s3.put_bucket_cors(Bucket=names["conventions"], CORSConfiguration={"CORSRules": [{
        "AllowedMethods": ["POST", "GET"], "AllowedOrigins": ["*"],
        "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000}]})
    ensure_previews_lifecycle(s3, names["conventions"])
    save_outputs(buckets=names, account=ACCOUNT, region=C.REGION)


LIFECYCLE_RULE_ID = "expire-previews"


def ensure_previews_lifecycle(s3, bucket):
    """Expire the previews/ prefix of the documents bucket after a day. Idempotent: the rule is
    replaced by its ID and every other rule of the bucket is kept. Denied (Learner Lab) or any other
    failure: logged, the deploy continues (previews then simply stay)."""
    rule = {"ID": LIFECYCLE_RULE_ID, "Filter": {"Prefix": C.PREVIEWS_PREFIX}, "Status": "Enabled",
            "Expiration": {"Days": C.PREVIEWS_EXPIRATION_DAYS}}
    try:
        try:
            current = s3.get_bucket_lifecycle_configuration(Bucket=bucket).get("Rules", [])
        except ClientError as err:
            if err.response["Error"]["Code"] != "NoSuchLifecycleConfiguration":
                raise
            current = []
        rules = [r for r in current if r.get("ID") != LIFECYCLE_RULE_ID] + [rule]
        s3.put_bucket_lifecycle_configuration(Bucket=bucket,
                                              LifecycleConfiguration={"Rules": rules})
        print(f"  = lifecycle: {C.PREVIEWS_PREFIX} expires after {C.PREVIEWS_EXPIRATION_DAYS} day")
    except (ClientError, BotoCoreError) as err:
        code = err.response["Error"]["Code"] if isinstance(err, ClientError) else type(err).__name__
        print(f"  ! lifecycle rule for {C.PREVIEWS_PREFIX} not set ({code}); deploy continues. "
              f"Previews will stay in the bucket until they are deleted by hand.")


# --------------------------------------------------------------- lambdas
_vendor_dir = None


def vendor_dir():
    """The pip-installed packages (reportlab, Pillow), built once per run."""
    global _vendor_dir
    if _vendor_dir is None:
        _vendor_dir = build_layer.install()
    return _vendor_dir


def build_zip(lambda_dir, vendor=None):
    """Zip of a Lambda: its handler, common/ and algos/. `vendor` (a directory of installed
    packages) is added at the root of the zip: the bundle variant of the PDF layer."""
    sources = [(ROOT / "lambdas" / lambda_dir, ""), (ROOT / "lambdas" / "common", "common")]
    if (ROOT / "algos").exists():
        sources.append((ROOT / "algos", "algos"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for base, prefix in sources:
            for path in sorted(base.rglob("*.py")):
                rel = path.relative_to(base).as_posix()
                zf.write(path, f"{prefix}/{rel}" if prefix else rel)
        if vendor:
            for path in sorted(pathlib.Path(vendor).rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(vendor).as_posix())
    return buf.getvalue()


def lambda_env(lambda_dir=None):
    env = {"JWT_SECRET": jwt_secret(), "ALLOWED_ORIGIN": "*",
           # the admin Lambda invokes it asynchronously after a change (schema.md 4.9.1)
           "CONFIG_HEALTH_FUNCTION": C.function_name("config_health")}
    for logical in C.TABLES:
        env[f"TABLE_{logical.upper()}"] = C.table_name(logical)
    for logical in C.BUCKETS:
        env[f"BUCKET_{logical.upper()}"] = C.bucket_name(logical, ACCOUNT)
    if lambda_dir in C.PDF_LAMBDAS:  # the base URL of the QR code of the final PDF
        env["PUBLIC_APP_URL"] = C.public_app_url()
    return {"Variables": env}


# ------------------------------------------------------------------ PDF layer
LAYER_HASH_TAG = "requirements-sha256:"


def layer_hash_of(description):
    """The requirements hash stored in the description of a layer version, or None."""
    for word in (description or "").split():
        if word.startswith(LAYER_HASH_TAG):
            return word[len(LAYER_HASH_TAG):]
    return None


def current_layer_version(versions, requirements_hash):
    """The newest version whose description carries `requirements_hash`, or None (publish needed).
    Only the newest version counts: after a rollback of the requirements the layer is republished."""
    newest = max(versions, key=lambda v: v["Version"], default=None)
    if newest and layer_hash_of(newest.get("Description")) == requirements_hash:
        return newest
    return None


def is_denied(err):
    code = err.response["Error"]["Code"] if isinstance(err, ClientError) else ""
    return "denied" in code.lower() or code in ("UnauthorizedOperation", "AuthorizationError")


def layer_denied_message(err):
    detail = err.response["Error"]["Message"]
    return (f"The Learner Lab refused to publish the PDF layer ({detail}).\n"
            "  Switch to the bundled variant: in infra/config.py set\n"
            "      PDF_BUNDLE_INSTEAD_OF_LAYER = True\n"
            "  then run `python infra/deploy.py --only lambdas` again: reportlab and Pillow are then\n"
            "  vendored into the conventions zip (about 9 MB zipped) and no layer is needed.")


def ensure_pdf_layer(lam=None):
    """ARN of the PDF layer version to attach, published ONLY when the requirements hash changed (the
    hash lives in the description of the version). Exits with a clear message when publishing is
    denied (the conventions Lambda cannot work without its packages)."""
    lam = lam or aws("lambda")
    wanted = build_layer.requirements_hash()
    try:
        versions = []
        for page in lam.get_paginator("list_layer_versions").paginate(LayerName=C.PDF_LAYER_NAME):
            versions += page.get("LayerVersions", [])
        found = current_layer_version(versions, wanted)
        if found:
            print(f"  = layer {C.PDF_LAYER_NAME} v{found['Version']} (requirements unchanged)")
            return found["LayerVersionArn"]
        built = build_layer.build_layer()
        res = lam.publish_layer_version(
            LayerName=C.PDF_LAYER_NAME,
            Description=f"reportlab and pillow {LAYER_HASH_TAG}{wanted}",
            Content={"ZipFile": built.read_bytes()}, CompatibleRuntimes=[C.RUNTIME],
            CompatibleArchitectures=["x86_64"])
    except ClientError as err:
        if is_denied(err):
            raise SystemExit(layer_denied_message(err))
        raise
    print(f"  + layer {C.PDF_LAYER_NAME} v{res['Version']} ({built.stat().st_size} bytes)")
    return res["LayerVersionArn"]


def ensure_lambdas():
    print("Lambdas")
    lam = aws("lambda")
    role_arn = f"arn:aws:iam::{ACCOUNT}:role/{C.LAMBDA_ROLE}"
    needs_pdf = any(d in C.PDF_LAMBDAS for d in C.FUNCTIONS)
    bundle = needs_pdf and C.PDF_BUNDLE_INSTEAD_OF_LAYER
    layer_arn = ensure_pdf_layer(lam) if needs_pdf and not bundle else None
    for lambda_dir in C.FUNCTIONS:  # API Lambdas and the ones without routes
        fn = C.function_name(lambda_dir)
        pdf = lambda_dir in C.PDF_LAMBDAS
        code = build_zip(lambda_dir, vendor_dir() if pdf and bundle else None)
        layers = [layer_arn] if pdf and layer_arn else []
        try:
            lam.get_function(FunctionName=fn)
            exists = True
        except lam.exceptions.ResourceNotFoundException:
            exists = False
        if not exists:
            lam.create_function(
                FunctionName=fn, Runtime=C.RUNTIME, Role=role_arn, Handler="handler.handler",
                Code={"ZipFile": code}, Timeout=C.lambda_timeout(lambda_dir),
                MemorySize=C.lambda_memory(lambda_dir), Layers=layers,
                Environment=lambda_env(lambda_dir))
            lam.get_waiter("function_active_v2").wait(FunctionName=fn)
            print(f"  + {fn} ({len(code)} bytes)")
        else:
            lam.update_function_code(FunctionName=fn, ZipFile=code)
            lam.get_waiter("function_updated_v2").wait(FunctionName=fn)
            lam.update_function_configuration(
                FunctionName=fn, Role=role_arn, Timeout=C.lambda_timeout(lambda_dir),
                MemorySize=C.lambda_memory(lambda_dir), Layers=layers,
                Environment=lambda_env(lambda_dir))
            lam.get_waiter("function_updated_v2").wait(FunctionName=fn)
            print(f"  ~ {fn} ({len(code)} bytes)")


# ------------------------------------------------------------------- api
def _all(fn, key, **kwargs):
    items, token = [], None
    while True:
        page = fn(**kwargs, **({"NextToken": token} if token else {}))
        items += page[key]
        token = page.get("NextToken")
        if not token:
            return items


def ensure_api():
    print("API Gateway (HTTP API)")
    route_lambdas = {}
    for lambda_dir, spec in C.LAMBDAS.items():
        for route_key in spec["routes"]:
            route_lambdas.setdefault(route_key, []).append(lambda_dir)
    duplicates = {route_key: lambdas for route_key, lambdas in route_lambdas.items()
                  if len(lambdas) > 1}
    if duplicates:
        details = "; ".join(
            f"{route_key}: {', '.join(lambdas)}"
            for route_key, lambdas in sorted(duplicates.items()))
        raise ValueError(f"Duplicate API route keys in Lambda configuration: {details}")

    gw, lam = aws("apigatewayv2"), aws("lambda")
    api = next((a for a in _all(gw.get_apis, "Items") if a["Name"] == C.API_NAME), None)
    if not api:
        api = gw.create_api(Name=C.API_NAME, ProtocolType="HTTP", CorsConfiguration={
            "AllowOrigins": ["*"], "AllowMethods": ["*"], "AllowHeaders": ["*"]})
        print(f"  + {C.API_NAME}")
    api_id = api["ApiId"]
    routes = {r["RouteKey"] for r in _all(gw.get_routes, "Items", ApiId=api_id)}
    integrations = {i["IntegrationUri"]: i["IntegrationId"]
                    for i in _all(gw.get_integrations, "Items", ApiId=api_id)}
    for lambda_dir, spec in C.LAMBDAS.items():
        fn = C.function_name(lambda_dir)
        fn_arn = f"arn:aws:lambda:{C.REGION}:{ACCOUNT}:function:{fn}"
        integration_id = integrations.get(fn_arn) or gw.create_integration(
            ApiId=api_id, IntegrationType="AWS_PROXY", IntegrationUri=fn_arn,
            PayloadFormatVersion="2.0")["IntegrationId"]
        for route_key in spec["routes"]:
            if route_key not in routes:
                gw.create_route(ApiId=api_id, RouteKey=route_key,
                                Target=f"integrations/{integration_id}")
                routes.add(route_key)
                print(f"  + {route_key} -> {fn}")
        try:
            lam.add_permission(
                FunctionName=fn, StatementId=f"apigw-{api_id}",
                Action="lambda:InvokeFunction", Principal="apigateway.amazonaws.com",
                SourceArn=f"arn:aws:execute-api:{C.REGION}:{ACCOUNT}:{api_id}/*/*")
        except lam.exceptions.ResourceConflictException:
            pass
    try:
        gw.get_stage(ApiId=api_id, StageName="$default")
    except gw.exceptions.NotFoundException:
        gw.create_stage(ApiId=api_id, StageName="$default", AutoDeploy=True)
    ensure_route_throttling(gw, api_id)
    url = f"https://{api_id}.execute-api.{C.REGION}.amazonaws.com"
    save_outputs(apiId=api_id, apiUrl=url)
    print(f"  API URL: {url}")


def ensure_route_throttling(gw, api_id):
    """Route-level throttling of the public routes on the $default stage (shared by every Lambda
    container, unlike the in-memory counter). The route settings already on the stage are kept.
    Denied or failed: a clear message, the deploy continues."""
    try:
        stage = gw.get_stage(ApiId=api_id, StageName="$default")
        settings = dict(stage.get("RouteSettings") or {})
        for route_key, limit in C.THROTTLED_ROUTES.items():
            settings[route_key] = {**settings.get(route_key, {}),
                                   "ThrottlingBurstLimit": limit["burst"],
                                   "ThrottlingRateLimit": float(limit["rate"])}
        gw.update_stage(ApiId=api_id, StageName="$default", RouteSettings=settings)
        for route_key, limit in C.THROTTLED_ROUTES.items():
            print(f"  = throttle {route_key}: burst {limit['burst']}, {limit['rate']}/s")
    except (ClientError, BotoCoreError) as err:
        reason = (f"{err.response['Error']['Code']}: {err.response['Error']['Message']}"
                  if isinstance(err, ClientError) else str(err))
        print(f"  ! route throttling not set ({reason}); deploy continues.\n"
              "    The verify Lambda still has its own per-container counter (429).")


# -------------------------------------------------------------- schedule
MANUAL_HINT = ('    The check can still be run by hand:\n'
               '      aws lambda invoke --function-name {fn} out.json')


def _has_permission(lam, fn, statement_id):
    try:
        policy = json.loads(lam.get_policy(FunctionName=fn)["Policy"])
    except lam.exceptions.ResourceNotFoundException:  # no resource policy yet
        return False
    return any(st.get("Sid") == statement_id for st in policy.get("Statement", []))


def ensure_schedule():
    """OPTIONAL: one EventBridge rule per scheduled Lambda (daily config_health).

    Idempotent (put_rule and put_targets overwrite, the permission conflict is ignored). It never
    fails the deploy: the Learner Lab may deny events:* or lambda:AddPermission.
    """
    print("Schedule (optional)")
    events, lam = aws("events"), aws("lambda")
    for lambda_dir, spec in C.SCHEDULED_LAMBDAS.items():
        fn = C.function_name(lambda_dir)
        rule = spec["rule"]
        try:
            fn_arn = lam.get_function(FunctionName=fn)["Configuration"]["FunctionArn"]
            rule_arn = events.put_rule(
                Name=rule, ScheduleExpression=spec["schedule"], State="ENABLED",
                Description=f"Daily run of {fn}")["RuleArn"]
            statement_id = f"events-{rule}"
            if not _has_permission(lam, fn, statement_id):
                try:
                    lam.add_permission(
                        FunctionName=fn, StatementId=statement_id,
                        Action="lambda:InvokeFunction", Principal="events.amazonaws.com",
                        SourceArn=rule_arn)
                except lam.exceptions.ResourceConflictException:
                    pass
            events.put_targets(Rule=rule, Targets=[{"Id": "1", "Arn": fn_arn}])
            print(f"  = {rule} ({spec['schedule']}) -> {fn}")
        except (ClientError, BotoCoreError) as err:
            if isinstance(err, ClientError):
                code = err.response["Error"]["Code"]
                reason = f"{code}: {err.response['Error']['Message']}"
                denied = "denied" in code.lower() or code in ("UnauthorizedOperation",
                                                              "AuthorizationError")
            else:
                reason, denied = str(err), False
            head = "denied by the Learner Lab" if denied else "failed"
            print(f"  ! schedule for {fn} {head} ({reason}); deploy continues.")
            print(MANUAL_HINT.format(fn=fn))


def public_url_warning():
    url = C.public_app_url()
    text = (f"WARNING: the QR code of the final PDF points to {url}/verify/<conventionId>. "
            "For the demo it must be a URL a PHONE can reach (a public host or a tunnel), "
            "not localhost: set PUBLIC_APP_URL on this machine and run `python infra/deploy.py "
            "--only lambdas` again.")
    if not os.environ.get("PUBLIC_APP_URL"):
        text += f" PUBLIC_APP_URL is not set: the default {C.DEFAULT_PUBLIC_APP_URL} is used."
    return text


# ------------------------------------------------------------------ main
STEPS = {"tables": ensure_tables, "buckets": ensure_buckets, "lambdas": ensure_lambdas,
         "schedule": ensure_schedule, "api": ensure_api}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=list(STEPS))
    parser.add_argument("--no-schedule", action="store_true",
                        help="skip the optional EventBridge rule")
    args = parser.parse_args()
    print(f"Account {ACCOUNT}, region {C.REGION}")
    for step_name, step in STEPS.items():
        if args.only and args.only != step_name:
            continue
        if step_name == "schedule" and args.no_schedule and not args.only:
            continue
        step()
    # Phase 3: SNS topic, EventBridge rules, S3 event notification go here.
    print("Done. Outputs in infra/outputs.json")
    print(public_url_warning())