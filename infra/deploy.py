"""Idempotent deploy. Safe to run twice.

  python infra/deploy.py                  # everything
  python infra/deploy.py --only tables    # tables|buckets|cognito|lambdas|triggers|schedule|api|monitoring
  python infra/deploy.py --no-schedule    # skips all schedules; outbox notifications will not dispatch
"""
import argparse
import io
import json
import os
import pathlib
import zipfile

import boto3
from botocore.exceptions import BotoCoreError, ClientError

import build_layer
import config as C
import monitoring

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUTPUTS = ROOT / "infra" / "outputs.json"

ACCOUNT = boto3.client("sts", region_name=C.REGION).get_caller_identity()["Account"]


def aws(service):
    return boto3.client(service, region_name=C.REGION)


def load_outputs():
    return json.loads(OUTPUTS.read_text()) if OUTPUTS.exists() else {}


def save_outputs(**values):
    data = load_outputs()
    data.update(values)
    OUTPUTS.write_text(json.dumps(data, indent=2))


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
    # TTL on the optional attribute "ttl": Notifications, and Reference (PENDING_SIGNUP only)
    for logical in C.TTL_TABLES:
        ensure_ttl(ddb, C.table_name(logical))


def ensure_ttl(ddb, name):
    """DynamoDB TTL on the attribute `ttl`. Idempotent, never fails the deploy."""
    try:
        status = ddb.describe_time_to_live(TableName=name).get("TimeToLiveDescription", {})
        if status.get("TimeToLiveStatus") in ("ENABLED", "ENABLING") \
                and status.get("AttributeName") == "ttl":
            print(f"  = TTL on {name}.ttl")
            return
        ddb.update_time_to_live(TableName=name,
                                TimeToLiveSpecification={"Enabled": True, "AttributeName": "ttl"})
        print(f"  + TTL on {name}.ttl")
    except ClientError as err:
        print(f"  ! TTL not set on {name}: {err.response['Error']['Message']}")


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
    # browser uploads of reports with a presigned POST, downloads with a presigned GET
    s3.put_bucket_cors(Bucket=names["reports"], CORSConfiguration={"CORSRules": [{
        "AllowedMethods": ["POST", "GET", "HEAD"], "AllowedOrigins": ["*"],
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


# --------------------------------------------------------------- cognito
_cognito = {}  # filled by ensure_cognito / lookup_cognito: poolId, clientId, hostedUiHost, googleEnabled


def _paged(fn, key, **kwargs):
    """Every item of a Cognito list call (NextToken pagination)."""
    items, token = [], None
    while True:
        page = fn(**kwargs, **({"NextToken": token} if token else {}))
        items += page.get(key, [])
        token = page.get("NextToken")
        if not token:
            return items


def find_user_pools(idp):
    """Every user pool named C.COGNITO_POOL_NAME (Cognito allows duplicate names), oldest first."""
    pools = [p for p in _paged(idp.list_user_pools, "UserPools", MaxResults=60)
             if p["Name"] == C.COGNITO_POOL_NAME]
    return sorted(pools, key=lambda p: p.get("CreationDate") or 0)


def find_app_client(idp, pool_id):
    return next((c for c in _paged(idp.list_user_pool_clients, "UserPoolClients",
                                   UserPoolId=pool_id, MaxResults=60)
                 if c["ClientName"] == C.COGNITO_CLIENT_NAME), None)


def pool_settings():
    """Mutable settings of the user pool (docs/schema.md section 14). Used to create it and to
    detect drift: UpdateUserPool resets every setting it is not given, so all of them are sent."""
    return {
        "Policies": {"PasswordPolicy": {
            "MinimumLength": 8, "RequireUppercase": False, "RequireLowercase": False,
            "RequireNumbers": False, "RequireSymbols": False,
            "TemporaryPasswordValidityDays": 7}},
        "MfaConfiguration": "OFF",
        "AutoVerifiedAttributes": ["email"],
        "EmailConfiguration": {"EmailSendingAccount": "COGNITO_DEFAULT"},
        # no password recovery by e-mail: there is no reset-password feature (admin_only is the
        # closest setting Cognito offers to "off")
        "AccountRecoverySetting": {"RecoveryMechanisms": [{"Priority": 1, "Name": "admin_only"}]},
        "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": False},
        "VerificationMessageTemplate": {"DefaultEmailOption": "CONFIRM_WITH_CODE"},
    }


def pool_drift(pool):
    """True when the live user pool differs from pool_settings()."""
    want = pool_settings()
    policy = (pool.get("Policies") or {}).get("PasswordPolicy", {})
    return (
        any(policy.get(k) != v for k, v in want["Policies"]["PasswordPolicy"].items()
            if k != "TemporaryPasswordValidityDays")
        or pool.get("MfaConfiguration", "OFF") != "OFF"
        or sorted(pool.get("AutoVerifiedAttributes") or []) != ["email"]
        or (pool.get("EmailConfiguration") or {}).get("EmailSendingAccount") != "COGNITO_DEFAULT"
        or (pool.get("AccountRecoverySetting") or {}).get("RecoveryMechanisms")
        != want["AccountRecoverySetting"]["RecoveryMechanisms"])


def ensure_user_pool(idp):
    pools = find_user_pools(idp)
    if not pools:
        res = idp.create_user_pool(
            PoolName=C.COGNITO_POOL_NAME, UsernameAttributes=["email"],
            UsernameConfiguration={"CaseSensitive": False},
            Schema=[{"Name": "email", "Required": True, "Mutable": True}],  # standard attribute
            **pool_settings())
        print(f"  + user pool {C.COGNITO_POOL_NAME} ({res['UserPool']['Id']})")
        return res["UserPool"]["Id"]
    pool_id = pools[0]["Id"]
    if len(pools) > 1:
        print(f"  ! {len(pools)} user pools are named {C.COGNITO_POOL_NAME}: using the oldest "
              f"({pool_id}); teardown deletes all of them")
    live = idp.describe_user_pool(UserPoolId=pool_id)["UserPool"]
    if pool_drift(live):
        idp.update_user_pool(UserPoolId=pool_id, **pool_settings())
        print(f"  ~ user pool {pool_id} (settings drift fixed)")
    else:
        print(f"  = user pool {pool_id}")
    return pool_id


def ensure_hosted_domain(idp, pool_id):
    """The hosted UI domain. Returns its full host name, or None when it could not be created."""
    prefix = C.hosted_ui_prefix(ACCOUNT)
    host = C.hosted_ui_host(ACCOUNT)
    try:
        current = idp.describe_user_pool_domain(Domain=prefix).get("DomainDescription") or {}
        if current.get("UserPoolId") == pool_id:
            print(f"  = hosted UI domain {host}")
            return host
        if current.get("UserPoolId"):
            print(f"  ! domain prefix {prefix} belongs to another user pool ({current['UserPoolId']}): "
                  "no hosted UI (run teardown to remove the old pool)")
            return None
        idp.create_user_pool_domain(Domain=prefix, UserPoolId=pool_id)
        print(f"  + hosted UI domain {host}")
        return host
    except (ClientError, BotoCoreError) as err:
        reason = (f"{err.response['Error']['Code']}: {err.response['Error']['Message']}"
                  if isinstance(err, ClientError) else str(err))
        print(f"  ! hosted UI domain not created ({reason}); Google sign-in is unavailable, "
              "password login still works.")
        return None


def ensure_google_provider(idp, pool_id, credentials=None):
    """The Google identity provider, ONLY when infra/google.json exists. Returns True when it is
    configured. The provider is updated at every run (Cognito never returns the secret)."""
    credentials = credentials if credentials is not None else C.google_credentials()
    if not credentials:
        print(f"  - Google disabled (no {C.GOOGLE_FILE.name}: put client_id and client_secret in "
              f"infra/{C.GOOGLE_FILE.name} to enable it)")
        return False
    details = {"client_id": credentials["client_id"], "client_secret": credentials["client_secret"],
               "authorize_scopes": C.GOOGLE_SCOPES}
    try:
        try:
            idp.describe_identity_provider(UserPoolId=pool_id, ProviderName=C.GOOGLE_PROVIDER)
            idp.update_identity_provider(
                UserPoolId=pool_id, ProviderName=C.GOOGLE_PROVIDER, ProviderDetails=details,
                AttributeMapping=C.GOOGLE_ATTRIBUTES)
            print("  = Google identity provider (updated)")
        except idp.exceptions.ResourceNotFoundException:
            idp.create_identity_provider(
                UserPoolId=pool_id, ProviderName=C.GOOGLE_PROVIDER, ProviderType="Google",
                ProviderDetails=details, AttributeMapping=C.GOOGLE_ATTRIBUTES)
            print("  + Google identity provider")
        return True
    except (ClientError, BotoCoreError) as err:
        reason = (f"{err.response['Error']['Code']}: {err.response['Error']['Message']}"
                  if isinstance(err, ClientError) else str(err))
        print(f"  ! Google identity provider not created ({reason}); Google sign-in is disabled.")
        return False


def app_client_settings(google):
    callbacks, logouts, _ = C.app_urls()
    return {
        "ClientName": C.COGNITO_CLIENT_NAME,
        "ExplicitAuthFlows": ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
        "PreventUserExistenceErrors": "ENABLED",
        "AllowedOAuthFlows": ["code"],
        "AllowedOAuthScopes": ["openid", "email", "profile"],
        "AllowedOAuthFlowsUserPoolClient": True,
        "CallbackURLs": callbacks,
        "LogoutURLs": logouts,
        "SupportedIdentityProviders": ["COGNITO"] + ([C.GOOGLE_PROVIDER] if google else []),
        "IdTokenValidity": 60, "AccessTokenValidity": 60, "RefreshTokenValidity": 30,
        "TokenValidityUnits": {"IdToken": "minutes", "AccessToken": "minutes",
                               "RefreshToken": "days"},
        "EnableTokenRevocation": True,
    }


_LISTS = ("ExplicitAuthFlows", "AllowedOAuthFlows", "AllowedOAuthScopes", "CallbackURLs",
          "LogoutURLs", "SupportedIdentityProviders")


def client_drift(live, want):
    for key, value in want.items():
        current = live.get(key)
        if key in _LISTS:
            if sorted(current or []) != sorted(value):
                return True
        elif key == "TokenValidityUnits":
            if any((current or {}).get(k) != v for k, v in value.items()):
                return True
        elif current != value:
            return True
    return False


def ensure_app_client(idp, pool_id, google):
    want = app_client_settings(google)
    found = find_app_client(idp, pool_id)
    if not found:
        res = idp.create_user_pool_client(UserPoolId=pool_id, GenerateSecret=False, **want)
        client_id = res["UserPoolClient"]["ClientId"]
        print(f"  + app client {C.COGNITO_CLIENT_NAME} ({client_id})")
        return client_id
    client_id = found["ClientId"]
    live = idp.describe_user_pool_client(UserPoolId=pool_id, ClientId=client_id)["UserPoolClient"]
    if live.get("ClientSecret") or client_drift(live, want):
        idp.update_user_pool_client(UserPoolId=pool_id, ClientId=client_id, **want)
        print(f"  ~ app client {client_id} (settings drift fixed)")
    else:
        print(f"  = app client {client_id}")
    return client_id


def ensure_cognito():
    """User pool, hosted UI domain, Google provider (only with infra/google.json) and app client.
    Idempotent: every resource is found by name and updated when its settings drifted."""
    print("Cognito")
    idp = aws("cognito-idp")
    pool_id = ensure_user_pool(idp)
    host = ensure_hosted_domain(idp, pool_id)
    google = ensure_google_provider(idp, pool_id) if host else False
    if not host and C.google_credentials():
        print("  ! infra/google.json is ignored: Google needs the hosted UI domain")
    client_id = ensure_app_client(idp, pool_id, google)
    _cognito.update(poolId=pool_id, clientId=client_id, hostedUiHost=host, googleEnabled=google)
    save_outputs(cognito={
        "userPoolId": pool_id, "clientId": client_id, "hostedUiDomain": host,
        "googleEnabled": google,
        "googleRedirectUri": C.google_redirect_uri(ACCOUNT)})
    for warning in C.app_urls()[2]:
        print(f"  ! {warning}")
    return dict(_cognito)


def lookup_cognito():
    """Read-only: the pool and client ids of what ensure_cognito created (`--only lambdas` or `api`)."""
    if _cognito:
        return _cognito
    idp = aws("cognito-idp")
    pools = find_user_pools(idp)
    client = find_app_client(idp, pools[0]["Id"]) if pools else None
    if not pools or not client:
        raise SystemExit("Cognito user pool or app client not found: run `python infra/deploy.py "
                         "--only cognito` first.")
    pool_id = pools[0]["Id"]
    domain = idp.describe_user_pool_domain(Domain=C.hosted_ui_prefix(ACCOUNT)).get(
        "DomainDescription") or {}
    host = C.hosted_ui_host(ACCOUNT) if domain.get("UserPoolId") == pool_id else None
    google = False
    if host:
        try:
            idp.describe_identity_provider(UserPoolId=pool_id, ProviderName=C.GOOGLE_PROVIDER)
            google = True
        except idp.exceptions.ResourceNotFoundException:
            pass
    _cognito.update(poolId=pool_id, clientId=client["ClientId"], hostedUiHost=host,
                    googleEnabled=google)
    return _cognito


def cognito_environment():
    state = lookup_cognito()
    return {"COGNITO_USER_POOL_ID": state["poolId"], "COGNITO_CLIENT_ID": state["clientId"],
            "HOSTED_UI_DOMAIN": state["hostedUiHost"] or "",
            "GOOGLE_ENABLED": "true" if state["googleEnabled"] else "false"}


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


def lambda_env(lambda_dir=None, notification_queue_url=None):
    cognito_env = cognito_environment()
    env = {"ALLOWED_ORIGIN": "*",
           # the admin Lambda invokes it asynchronously after a change (schema.md 4.9.1)
           "CONFIG_HEALTH_FUNCTION": C.function_name("config_health"),
           # the base URL of the QR code of the final PDF and of the Google callback (schema.md 14)
           "PUBLIC_APP_URL": C.public_app_url(),
           **cognito_env,
           # the auth Lambda invokes it asynchronously after a student profile update
           "RECOMMENDER_FUNCTION": C.function_name("recommender")}
    if lambda_dir == "notification_outbox_dispatcher" and notification_queue_url:
        env["DOMAIN_NOTIFICATION_QUEUE_URL"] = notification_queue_url
    for logical in C.TABLES:
        env[f"TABLE_{logical.upper()}"] = C.table_name(logical)
    for logical in C.BUCKETS:
        env[f"BUCKET_{logical.upper()}"] = C.bucket_name(logical, ACCOUNT)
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


def _get_or_create_queue(sqs, queue_name, attributes):
    try:
        return sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]
    except ClientError as err:
        if err.response["Error"]["Code"] not in (
                "QueueDoesNotExist", "AWS.SimpleQueueService.NonExistentQueue"):
            raise
    return sqs.create_queue(QueueName=queue_name, Attributes=attributes)["QueueUrl"]


def ensure_domain_notification_queue():
    """Provision the worker queue and DLQ. IAM permissions remain on the external LabRole."""
    sqs = aws("sqs")
    dlq_url = _get_or_create_queue(
        sqs, C.DOMAIN_NOTIFICATION_DLQ_NAME, {"MessageRetentionPeriod": "1209600"})
    dlq_arn = sqs.get_queue_attributes(
        QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    queue_url = _get_or_create_queue(
        sqs, C.DOMAIN_NOTIFICATION_QUEUE_NAME,
        {"VisibilityTimeout": "90", "ReceiveMessageWaitTimeSeconds": "20"})
    queue_arn = sqs.get_queue_attributes(
        QueueUrl=queue_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sqs.set_queue_attributes(
        QueueUrl=dlq_url, Attributes={"MessageRetentionPeriod": "1209600"})
    sqs.set_queue_attributes(
        QueueUrl=queue_url,
        Attributes={
            "VisibilityTimeout": "90",
            "ReceiveMessageWaitTimeSeconds": "20",
            "RedrivePolicy": json.dumps({
                "deadLetterTargetArn": dlq_arn,
                "maxReceiveCount": 5,
            }),
        },
    )
    return queue_url, queue_arn


def ensure_domain_notification_event_source(lambda_client, queue_arn):
    function_name = C.function_name("domain_notification_worker")
    mappings = []
    marker = None
    while True:
        page = lambda_client.list_event_source_mappings(
            FunctionName=function_name,
            EventSourceArn=queue_arn,
            **({"Marker": marker} if marker else {}),
        )
        mappings.extend(page.get("EventSourceMappings", []))
        marker = page.get("NextMarker")
        if not marker:
            break
    if mappings:
        lambda_client.update_event_source_mapping(
            UUID=mappings[0]["UUID"],
            Enabled=True,
            BatchSize=10,
            FunctionResponseTypes=["ReportBatchItemFailures"],
        )
        print(f"  ~ SQS trigger {C.DOMAIN_NOTIFICATION_QUEUE_NAME} -> {function_name}")
        return
    lambda_client.create_event_source_mapping(
        FunctionName=function_name,
        EventSourceArn=queue_arn,
        Enabled=True,
        BatchSize=10,
        FunctionResponseTypes=["ReportBatchItemFailures"],
    )
    print(f"  + SQS trigger {C.DOMAIN_NOTIFICATION_QUEUE_NAME} -> {function_name}")


def ensure_domain_notification_alarms():
    """Create queue backlog, DLQ, worker failure, and outbox dispatch alarms without actions."""
    function_name = C.function_name("domain_notification_worker")
    dispatcher_name = C.function_name("notification_outbox_dispatcher")
    log_groups = {
        function_name: ("domain_notification_failed",
                        f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-worker-failures",
                        "WorkerProcessingFailure"),
        dispatcher_name: ("notification_outbox_dispatch_failed",
                          f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-outbox-dispatch-failures",
                          "OutboxDispatchFailure"),
    }
    logs = aws("logs")
    cloudwatch = aws("cloudwatch")
    try:
        for lambda_name, (event_name, filter_name, metric_name) in log_groups.items():
            log_group_name = f"/aws/lambda/{lambda_name}"
            try:
                logs.create_log_group(logGroupName=log_group_name)
            except ClientError as err:
                if err.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                    raise
            logs.put_metric_filter(
                logGroupName=log_group_name,
                filterName=filter_name,
                filterPattern=f'{{ $.event = "{event_name}" }}',
                metricTransformations=[{
                    "metricName": metric_name,
                    "metricNamespace": "PFEConnect/DomainNotifications",
                    "metricValue": "1",
                    "defaultValue": 0,
                }],
            )
        alarms = (
            {
                "AlarmName": f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-queue-visible",
                "AlarmDescription": "Notification messages remain visible in the main queue.",
                "Namespace": "AWS/SQS",
                "MetricName": "ApproximateNumberOfMessagesVisible",
                "Dimensions": [{"Name": "QueueName",
                                "Value": C.DOMAIN_NOTIFICATION_QUEUE_NAME}],
                "Statistic": "Maximum",
                "Period": 60,
                "EvaluationPeriods": 2,
            },
            {
                "AlarmName": f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-dlq-visible",
                "AlarmDescription": "One or more notification messages reached the DLQ.",
                "Namespace": "AWS/SQS",
                "MetricName": "ApproximateNumberOfMessagesVisible",
                "Dimensions": [{"Name": "QueueName",
                                "Value": C.DOMAIN_NOTIFICATION_DLQ_NAME}],
                "Statistic": "Maximum",
                "Period": 60,
                "EvaluationPeriods": 1,
            },
            {
                "AlarmName": f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-worker-failures",
                "AlarmDescription": "The notification worker returned one or more failed records.",
                "Namespace": "PFEConnect/DomainNotifications",
                "MetricName": "WorkerProcessingFailure",
                "Dimensions": [],
                "Statistic": "Sum",
                "Period": 60,
                "EvaluationPeriods": 1,
            },
            {
                "AlarmName": f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-outbox-dispatch-failures",
                "AlarmDescription": "The notification outbox dispatcher failed to enqueue an event.",
                "Namespace": "PFEConnect/DomainNotifications",
                "MetricName": "OutboxDispatchFailure",
                "Dimensions": [],
                "Statistic": "Sum",
                "Period": 60,
                "EvaluationPeriods": 1,
            },
        )
        for alarm in alarms:
            cloudwatch.put_metric_alarm(
                **alarm,
                ActionsEnabled=False,
                ComparisonOperator="GreaterThanThreshold",
                Threshold=0,
                TreatMissingData="notBreaching",
            )
        print("  + notification queue, DLQ, and worker failure alarms (no alarm actions)")
    except (ClientError, BotoCoreError) as err:
        if isinstance(err, ClientError) and is_denied(err):
            print(f"  ! notification alarms were denied by the Learner Lab ({err.response['Error']['Code']}); "
                  "queue processing continues without alarms.")
            return
        raise


def ensure_lambdas():
    print("Lambdas")
    lam = aws("lambda")
    queue_url, queue_arn = ensure_domain_notification_queue()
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
                Environment=lambda_env(lambda_dir, queue_url))
            lam.get_waiter("function_active_v2").wait(FunctionName=fn)
            print(f"  + {fn} ({len(code)} bytes)")
        else:
            lam.update_function_code(FunctionName=fn, ZipFile=code)
            lam.get_waiter("function_updated_v2").wait(FunctionName=fn)
            lam.update_function_configuration(
                FunctionName=fn, Role=role_arn, Timeout=C.lambda_timeout(lambda_dir),
                MemorySize=C.lambda_memory(lambda_dir), Layers=layers,
                Environment=lambda_env(lambda_dir, queue_url))
            lam.get_waiter("function_updated_v2").wait(FunctionName=fn)
            print(f"  ~ {fn} ({len(code)} bytes)")
    ensure_domain_notification_event_source(lam, queue_arn)
    ensure_domain_notification_alarms()
    print("  ! Verify LabRole has notification queue and outbox DynamoDB permissions.")


# -------------------------------------------------------------- triggers
def ensure_triggers():
    """S3 ObjectCreated on uploads/ of the reports bucket -> report-ingest. Idempotent: the
    permission is added once and our notification is replaced by its Id, others are kept."""
    print("Triggers")
    lam, s3 = aws("lambda"), aws("s3")
    fn = C.function_name(C.REPORT_INGEST_LAMBDA)
    bucket = C.bucket_name("reports", ACCOUNT)
    fn_arn = lam.get_function(FunctionName=fn)["Configuration"]["FunctionArn"]
    try:
        lam.add_permission(
            FunctionName=fn, StatementId=C.REPORT_PERMISSION_ID, Action="lambda:InvokeFunction",
            Principal="s3.amazonaws.com", SourceArn=f"arn:aws:s3:::{bucket}",
            SourceAccount=ACCOUNT)
    except lam.exceptions.ResourceConflictException:
        pass
    current = s3.get_bucket_notification_configuration(Bucket=bucket)
    config = {key: current[key] for key in (
        "TopicConfigurations", "QueueConfigurations", "LambdaFunctionConfigurations",
        "EventBridgeConfiguration") if key in current}
    config["LambdaFunctionConfigurations"] = [
        c for c in config.get("LambdaFunctionConfigurations", [])
        if c.get("Id") != C.REPORT_TRIGGER_ID
    ] + [{
        "Id": C.REPORT_TRIGGER_ID, "LambdaFunctionArn": fn_arn,
        "Events": ["s3:ObjectCreated:*"],
        "Filter": {"Key": {"FilterRules": [
            {"Name": "prefix", "Value": C.REPORT_UPLOAD_PREFIX}]}},
    }]
    s3.put_bucket_notification_configuration(Bucket=bucket, NotificationConfiguration=config)
    print(f"  = s3://{bucket}/{C.REPORT_UPLOAD_PREFIX} -> {fn}")


# ------------------------------------------------------------------- api
def _all(fn, key, **kwargs):
    items, token = [], None
    while True:
        page = fn(**kwargs, **({"NextToken": token} if token else {}))
        items += page[key]
        token = page.get("NextToken")
        if not token:
            return items


def ensure_authorizer(gw, api_id):
    """The JWT authorizer of the Cognito user pool: identity source the Authorization header, issuer
    the user pool, audience the app client (the ID token is the bearer token). Returns its id."""
    state = lookup_cognito()
    want = {
        "Name": C.AUTHORIZER_NAME, "AuthorizerType": "JWT",
        "IdentitySource": ["$request.header.Authorization"],
        "JwtConfiguration": {
            "Audience": [state["clientId"]],
            "Issuer": f"https://cognito-idp.{C.REGION}.amazonaws.com/{state['poolId']}"},
    }
    found = next((a for a in _all(gw.get_authorizers, "Items", ApiId=api_id)
                  if a["Name"] == C.AUTHORIZER_NAME), None)
    if not found:
        authorizer_id = gw.create_authorizer(ApiId=api_id, **want)["AuthorizerId"]
        print(f"  + authorizer {C.AUTHORIZER_NAME}")
        return authorizer_id
    jwt = found.get("JwtConfiguration") or {}
    if (found.get("AuthorizerType") != "JWT" or found.get("IdentitySource") != want["IdentitySource"]
            or jwt.get("Issuer") != want["JwtConfiguration"]["Issuer"]
            or sorted(jwt.get("Audience") or []) != want["JwtConfiguration"]["Audience"]):
        gw.update_authorizer(ApiId=api_id, AuthorizerId=found["AuthorizerId"], **want)
        print(f"  ~ authorizer {C.AUTHORIZER_NAME} (updated)")
    else:
        print(f"  = authorizer {C.AUTHORIZER_NAME}")
    return found["AuthorizerId"]


def ensure_route(gw, api_id, routes, route_key, integration_id, authorizer_id, fn):
    """Create the route, or update it so that it matches: the JWT authorizer on every route except
    C.PUBLIC_ROUTES. `routes` (route key -> route) is updated; a route is never created twice."""
    public = route_key in C.PUBLIC_ROUTES
    auth = {"AuthorizationType": "NONE"} if public else {
        "AuthorizationType": "JWT", "AuthorizerId": authorizer_id}
    target = f"integrations/{integration_id}"
    existing = routes.get(route_key)
    if existing is None:
        created = gw.create_route(ApiId=api_id, RouteKey=route_key, Target=target, **auth)
        routes[route_key] = created
        print(f"  + {route_key} -> {fn}" + ("" if public else " (JWT)"))
        return
    drift = (existing.get("AuthorizationType", "NONE") != auth["AuthorizationType"]
             or existing.get("Target") != target
             or (not public and existing.get("AuthorizerId") != authorizer_id))
    if drift:
        gw.update_route(ApiId=api_id, RouteId=existing["RouteId"], Target=target, **auth)
        existing.update(auth, Target=target)
        print(f"  ~ {route_key} -> {fn}" + ("" if public else " (JWT)"))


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
    cors = {"AllowOrigins": ["*"], "AllowMethods": ["*"], "AllowHeaders": C.CORS_ALLOW_HEADERS}
    api = next((a for a in _all(gw.get_apis, "Items") if a["Name"] == C.API_NAME), None)
    if not api:
        api = gw.create_api(Name=C.API_NAME, ProtocolType="HTTP", CorsConfiguration=cors)
        print(f"  + {C.API_NAME}")
    elif (api.get("CorsConfiguration") or {}).get("AllowHeaders") != cors["AllowHeaders"]:
        gw.update_api(ApiId=api["ApiId"], CorsConfiguration=cors)
        print("  ~ CORS: Authorization is now listed explicitly in AllowHeaders")
    api_id = api["ApiId"]
    authorizer_id = ensure_authorizer(gw, api_id)
    routes = {r["RouteKey"]: r for r in _all(gw.get_routes, "Items", ApiId=api_id)}
    integrations = {i["IntegrationUri"]: i["IntegrationId"]
                    for i in _all(gw.get_integrations, "Items", ApiId=api_id)}
    for lambda_dir, spec in C.LAMBDAS.items():
        fn = C.function_name(lambda_dir)
        fn_arn = f"arn:aws:lambda:{C.REGION}:{ACCOUNT}:function:{fn}"
        integration_id = integrations.get(fn_arn) or gw.create_integration(
            ApiId=api_id, IntegrationType="AWS_PROXY", IntegrationUri=fn_arn,
            PayloadFormatVersion="2.0")["IntegrationId"]
        for route_key in spec["routes"]:
            ensure_route(gw, api_id, routes, route_key, integration_id, authorizer_id, fn)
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
    """OPTIONAL: one EventBridge rule per scheduled Lambda.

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
                Description=f"Scheduled run of {fn}")["RuleArn"]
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


# ------------------------------------------------------------ monitoring
def _unless_denied(what, call):
    """Run one CloudWatch or API call. Denied: warn and return None. Other errors are raised."""
    try:
        return call()
    except ClientError as err:
        if not is_denied(err):
            raise
        print(f"  ! {what} denied ({err.response['Error']['Code']}); deploy continues.")
        return None


def find_api_id():
    gw = aws("apigatewayv2")
    return next((a["ApiId"] for a in _all(gw.get_apis, "Items") if a["Name"] == C.API_NAME), None)


def ensure_monitoring():
    """Dashboard and alarms. put_dashboard and put_metric_alarm overwrite by name: idempotent."""
    print("Monitoring")
    cloudwatch = aws("cloudwatch")
    api_id = _unless_denied("reading the API", find_api_id)
    if not api_id:
        print("  ! API not found: no API widgets or 5xx alarm. Run --only api, then monitoring.")
    body = monitoring.dashboard_body(ACCOUNT, api_id)
    if _unless_denied(f"dashboard {C.DASHBOARD_NAME}", lambda: cloudwatch.put_dashboard(
            DashboardName=C.DASHBOARD_NAME, DashboardBody=body)) is not None:
        count = monitoring.listed_metrics(body)
        print(f"  = dashboard {C.DASHBOARD_NAME} ({count} listed metrics)")
        if count > 50:
            print("  ! more than 50 metrics: outside the free tier, about $3 per month")
    for alarm in monitoring.alarms(api_id):
        name = alarm["AlarmName"]
        if _unless_denied(f"alarm {name}",
                          lambda: cloudwatch.put_metric_alarm(**alarm)) is not None:
            print(f"  = alarm {name} (no actions)")


def public_url_warning():
    url = C.public_app_url()
    text = (f"WARNING: the QR code of the final PDF points to {url}/verify/<conventionId>. "
            "For the demo it must be a URL a PHONE can reach (a public host or a tunnel), "
            "not localhost: set PUBLIC_APP_URL on this machine and run `python infra/deploy.py "
            "--only lambdas` again.")
    if not os.environ.get("PUBLIC_APP_URL"):
        text += f" PUBLIC_APP_URL is not set: the default {C.DEFAULT_PUBLIC_APP_URL} is used."
    return text


def cognito_summary():
    """Lines printed at the very end of a deploy: what to register in Google Cloud, whether Google is
    on, and the plain-http warning."""
    state = lookup_cognito()
    lines = ["", "Cognito",
             f"  User pool {state['poolId']}, app client {state['clientId']}",
             f"  Hosted UI: {state['hostedUiHost'] or 'none'}",
             "  Google OAuth redirect URI to register in Google Cloud (Authorized redirect URIs):",
             f"    {C.google_redirect_uri(ACCOUNT)}",
             f"  Google sign-in: {'ENABLED' if state['googleEnabled'] else 'disabled'}"
             + ("" if state["googleEnabled"] else f" (create infra/{C.GOOGLE_FILE.name} with "
                "client_id and client_secret, then deploy again)")]
    lines += [f"  WARNING: {w}" for w in C.app_urls()[2]]
    return "\n".join(lines)


# ------------------------------------------------------------------ main
STEPS = {"tables": ensure_tables, "buckets": ensure_buckets, "cognito": ensure_cognito,
         "lambdas": ensure_lambdas, "triggers": ensure_triggers, "schedule": ensure_schedule, "api": ensure_api,
         "monitoring": ensure_monitoring}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=list(STEPS))
    parser.add_argument("--no-schedule", action="store_true",
                        help="skip all EventBridge schedules (outbox notifications will not dispatch)")
    args = parser.parse_args()
    print(f"Account {ACCOUNT}, region {C.REGION}")
    if args.no_schedule and not args.only:
        print("WARNING: notification outbox dispatch will not run until its EventBridge schedule is enabled.")
    for step_name, step in STEPS.items():
        if args.only and args.only != step_name:
            continue
        if step_name == "schedule" and args.no_schedule and not args.only:
            continue
        step()
    print("Done. Outputs in infra/outputs.json")
    print(public_url_warning())
    if not args.only or args.only in ("cognito", "api"):
        print(cognito_summary())