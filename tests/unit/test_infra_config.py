"""infra/config.py, infra/deploy.py (tables, indexes, bucket CORS) and infra/seed.py against docs/schema.md."""
import importlib
import json
import re

from boto3.dynamodb.conditions import Key

from support import C, ROOT, boto3, handler_module, read_item, stack, table_of  # noqa: F401

SCHEMA = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")
HEADING = re.compile(r"^### 4\.(\d+(?:\.\d+)?) (\w+)\s*$", re.M)
KEY_LINE = re.compile(r"\*\*Key:\*\* PK `([^`]+)` \((\w)[^)]*\)(?:, SK `([^`]+)` \((\w)[^)]*\))?")
GSI_ROW = re.compile(r"^\|\s*`(\w+)`[^|]*\|\s*PK `(\w+)`(?: \(= `\w+`\))?(?:, SK `(\w+)`)?\s*\|", re.M)


def schema_sections():
    marks = list(HEADING.finditer(SCHEMA))
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(SCHEMA)
        yield mark.group(2), SCHEMA[mark.end():end]


def test_tables_and_indexes_match_schema_md():
    seen = set()
    for name, text in schema_sections():
        if name not in C.TABLES:
            continue
        seen.add(name)
        spec = C.TABLES[name]
        key = KEY_LINE.search(text)
        assert key, name
        assert spec["hash"] == (key.group(1), key.group(2)), name
        if key.group(3):
            if "#" not in key.group(3):  # composite sort keys are named sk in config.py
                assert spec["range"] == (key.group(3), key.group(4)), name
            else:
                assert spec["range"] is not None, name
        else:
            assert spec["range"] is None, name
        documented = {m.group(1): (m.group(2), m.group(3)) for m in GSI_ROW.finditer(text)}
        proposed = set(C.PROPOSED_GSIS.get(name, ()))  # not in schema.md yet, see config.py
        actual = {g["name"]: (g["hash"][0], g["range"][0] if g["range"] else None)
                  for g in spec["gsis"] if g["name"] not in proposed}
        assert actual == documented, name
        assert proposed <= {g["name"] for g in spec["gsis"]}, name
    assert seen == set(C.TABLES)


def test_reports_have_the_four_indexes_and_conventions_project_include():
    assert [g["name"] for g in C.TABLES["Reports"]["gsis"]] == [
        "pendingForCompany", "pendingForTeacher", "byCompany", "byTeacher"]
    for gsi in C.TABLES["Conventions"]["gsis"]:
        assert gsi["include"], gsi["name"]
        assert "templateSnapshot" not in gsi["include"] and "values" not in gsi["include"]
    assert all(not g["include"] for name, spec in C.TABLES.items() if name != "Conventions"
               for g in spec["gsis"])
    outbox = C.TABLES["NotificationOutbox"]
    assert outbox["hash"] == ("eventId", "S")
    assert [(g["name"], g["hash"][0], g["range"][0]) for g in outbox["gsis"]] == [
        ("pendingByStatus", "status", "dispatchAt"),
    ]


def test_deploy_creates_every_index_with_the_documented_projection(stack):
    ddb = boto3.client("dynamodb")
    reports = ddb.describe_table(TableName=C.table_name("Reports"))["Table"]
    assert {g["IndexName"] for g in reports["GlobalSecondaryIndexes"]} == {
        "pendingForCompany", "pendingForTeacher", "byCompany", "byTeacher"}
    conventions = ddb.describe_table(TableName=C.table_name("Conventions"))["Table"]
    for gsi in conventions["GlobalSecondaryIndexes"]:
        assert gsi["Projection"]["ProjectionType"] == "INCLUDE", gsi["IndexName"]
        extra = set(gsi["Projection"]["NonKeyAttributes"])
        keys = {k["AttributeName"] for k in gsi["KeySchema"]} | {"conventionId"}
        assert not extra & keys  # DynamoDB projects the keys itself
        assert "documentHash" in extra or "documentHash" in keys
        assert not extra & {"templateSnapshot", "values"}
    users = ddb.describe_table(TableName=C.table_name("Users"))["Table"]
    assert {g["IndexName"] for g in users["GlobalSecondaryIndexes"]} == {
        "byEtabRole", "internsByLastJournal", "noInternshipByEtab", "byRole", "allByCreatedAt"}
    assert all(g["Projection"]["ProjectionType"] == "ALL" for g in users["GlobalSecondaryIndexes"])


def test_documents_bucket_cors_allows_post_and_get(stack):
    rules = stack["s3"].get_bucket_cors(Bucket=stack["bucket"])["CORSRules"]
    assert {"POST", "GET"} <= set(rules[0]["AllowedMethods"])


def test_lambda_env_configures_queue_without_enabling_sns(monkeypatch, stack):
    deploy = stack["deploy"]
    monkeypatch.setattr(deploy, "cognito_environment", lambda: {})
    monkeypatch.setenv("SNS_NOTIFICATION_TOPIC_ARN", "arn:aws:sns:us-east-1:123:emails")
    worker_env = deploy.lambda_env(
        "domain_notification_worker", "https://sqs.us-east-1.amazonaws.com/123/queue"
    )["Variables"]
    assert "SNS_NOTIFICATION_TOPIC_ARN" not in worker_env
    assert "SNS_EMAIL_SUBSCRIPTIONS_ISOLATED" not in worker_env
    assert "SNS_NOTIFICATION_TOPIC_ARN" not in deploy.lambda_env(
        "supervision", "https://sqs.us-east-1.amazonaws.com/123/queue"
    )["Variables"]
    dispatcher_env = deploy.lambda_env(
        "notification_outbox_dispatcher",
        "https://sqs.us-east-1.amazonaws.com/123/queue",
    )["Variables"]
    assert dispatcher_env["DOMAIN_NOTIFICATION_QUEUE_URL"].endswith("/queue")


def test_deploy_creates_domain_notification_queue_and_dlq(stack):
    deploy = stack["deploy"]
    queue_url, queue_arn = deploy.ensure_domain_notification_queue()
    assert deploy.ensure_domain_notification_queue() == (queue_url, queue_arn)
    sqs = boto3.client("sqs")
    queue_attrs = sqs.get_queue_attributes(
        QueueUrl=queue_url,
        AttributeNames=["QueueArn", "VisibilityTimeout", "RedrivePolicy"],
    )["Attributes"]
    assert queue_attrs["QueueArn"] == queue_arn
    assert queue_attrs["VisibilityTimeout"] == "90"
    redrive = json.loads(queue_attrs["RedrivePolicy"])
    assert redrive["maxReceiveCount"] == 5
    assert redrive["deadLetterTargetArn"].endswith(C.DOMAIN_NOTIFICATION_DLQ_NAME)


def test_outbox_dispatcher_runs_on_a_minute_schedule():
    assert C.SCHEDULED_LAMBDAS["notification_outbox_dispatcher"]["schedule"] == (
        "rate(1 minute)")
    assert C.SCHEDULED_LAMBDAS["notification_outbox_dispatcher"]["timeout"] == 30


def test_deploy_creates_partial_batch_sqs_event_source_mapping(stack):
    class FakeLambda:
        def __init__(self):
            self.created = []

        def list_event_source_mappings(self, **kwargs):
            assert kwargs["FunctionName"] == C.function_name("domain_notification_worker")
            return {"EventSourceMappings": []}

        def create_event_source_mapping(self, **kwargs):
            self.created.append(kwargs)

    lam = FakeLambda()
    stack["deploy"].ensure_domain_notification_event_source(
        lam, "arn:aws:sqs:us-east-1:123456789012:domain-notifications")

    assert lam.created == [{
        "FunctionName": C.function_name("domain_notification_worker"),
        "EventSourceArn": "arn:aws:sqs:us-east-1:123456789012:domain-notifications",
        "Enabled": True,
        "BatchSize": 10,
        "FunctionResponseTypes": ["ReportBatchItemFailures"],
    }]


def test_deploy_configures_sqs_and_worker_failure_alarms(stack, monkeypatch):
    class FakeLogs:
        def __init__(self):
            self.created_groups = []
            self.metric_filters = []

        def create_log_group(self, **kwargs):
            self.created_groups.append(kwargs)

        def put_metric_filter(self, **kwargs):
            self.metric_filters.append(kwargs)

    class FakeCloudWatch:
        def __init__(self):
            self.alarms = []

        def put_metric_alarm(self, **kwargs):
            self.alarms.append(kwargs)

    logs = FakeLogs()
    cloudwatch = FakeCloudWatch()
    monkeypatch.setattr(
        stack["deploy"], "aws",
        lambda service: {"logs": logs, "cloudwatch": cloudwatch}[service],
    )

    stack["deploy"].ensure_domain_notification_alarms()

    assert {item["logGroupName"] for item in logs.created_groups} == {
        "/aws/lambda/pfe-connect-domain_notification_worker",
        "/aws/lambda/pfe-connect-notification_outbox_dispatcher",
    }
    assert logs.metric_filters[0]["filterPattern"] == (
        '{ $.event = "domain_notification_failed" }')
    assert {
        item["filterPattern"] for item in logs.metric_filters
    } == {
        '{ $.event = "domain_notification_failed" }',
        '{ $.event = "notification_outbox_dispatch_failed" }',
    }
    assert {
        alarm["AlarmName"]: alarm
        for alarm in cloudwatch.alarms
    }.keys() == {
        f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-queue-visible",
        f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-dlq-visible",
        f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-worker-failures",
        f"{C.DOMAIN_NOTIFICATION_ALARM_PREFIX}-outbox-dispatch-failures",
    }
    assert all(not alarm["ActionsEnabled"] for alarm in cloudwatch.alarms)


def test_interns_by_last_journal_queries_legacy_and_iso_values(stack):
    users = table_of("users")
    for user_id, value in (
        ("prior", "2026-12-06T23:59:59Z"),
        ("legacy", "2026-12-07"),
        ("new-before", "2026-12-07T00:00:00Z"),
        ("cutoff", "2026-12-07T12:00:00Z"),
        ("new-after", "2026-12-07T12:00:01Z"),
    ):
        users.put_item(Item={
            "userId": user_id, "stageEtab": "ETAB1", "lastJournal": value,
            "role": "ETU", "email": f"{user_id}@pfe.test",
        })

    result = users.query(
        IndexName="internsByLastJournal",
        KeyConditionExpression=Key("stageEtab").eq("ETAB1")
        & Key("lastJournal").lt("2026-12-07T12:00:00Z"),
        ProjectionExpression="userId,lastJournal",
    )

    assert {item["userId"] for item in result["Items"]} == {
        "prior", "legacy", "new-before",
    }


# ---------------------------------------------------------------------- seed


def seed_module():
    return importlib.import_module("seed")


def test_seed_sets_work_mode_company_name_bio_and_links():
    items, accounts = seed_module().build()
    users = {u["userId"]: u for u in items["Users"]}
    offers = items["Offers"]
    assert {o["workMode"] for o in offers} == {"ONSITE", "HYBRID", "REMOTE"}
    for offer in offers:
        assert offer["companyName"] == users[offer["companyId"]]["companyName"]
    students = [u for u in items["Users"] if u["role"] == "ETU"]
    with_bio = [u for u in students if u.get("bio")]
    assert 5 <= len(with_bio) < len(students)
    auth_handler = handler_module("auth")
    for user in items["Users"]:
        assert len(user.get("bio", "")) <= 500
        for key, url in (user.get("links") or {}).items():
            assert auth_handler._clean_link(key, url) == url, (user["email"], key)
    assert any(len(u["skills"]) >= 3 for u in with_bio)
    assert accounts["ETU"] == "etu1@pfe.test"


def test_seed_writes_no_cv_attribute_and_every_user_has_gsi_all():
    items, _ = seed_module().build()
    for user in items["Users"]:
        assert user["gsiAll"] == "ALL"
        assert not {"cvKey", "cvFileName", "cvSize", "cvUploadedAt"} & set(user)
    emails = {u["email"] for u in items["Users"]}
    assert {"etu36@pfe.test", "ent1@pfe.test"} <= emails
    assert items["Applications"] == []


def test_seed_writes_into_the_deployed_tables_twice_without_duplicates(stack):
    seed = seed_module()
    items, _ = seed.build()
    ddb = boto3.resource("dynamodb")
    for _ in range(2):  # idempotent: same ids, put_item overwrites
        for table_name, rows in items.items():
            if rows:
                with ddb.Table(C.table_name(table_name)).batch_writer() as batch:
                    for row in rows:
                        batch.put_item(Item=row)
    users = table_of("users").query(IndexName="byRole",
                               KeyConditionExpression="#r = :r",
                               ExpressionAttributeNames={"#r": "role"},
                               ExpressionAttributeValues={":r": "ETU"}, Select="COUNT")
    assert users["Count"] == 200
    ref = read_item("reference", type="EMAIL", id="etu36@pfe.test")
    student = read_item("users", userId=ref["userId"])
    assert student["activeCount"] == 0 and "cvUploadedAt" not in student


def test_seed_writes_the_structured_template_and_settings_for_every_institution(stack):
    from common import convention_doc
    seed = seed_module()
    items, _ = seed.build()
    ref = items["Reference"]
    etabs = {r["id"] for r in ref if r["type"] == "ETAB"}
    assert etabs == {"ETAB1", "ETAB2", "ETAB3"}
    appendix = SCHEMA[SCHEMA.index("## Appendix A"):]
    expected = __import__("json").loads(re.search(r"```json\n(.*?)```", appendix, re.S).group(1))
    for etab in etabs:
        template = next(r for r in ref if r["type"] == "CONV_TEMPLATE" and r["id"] == f"{etab}#v1")
        assert template["version"] == 1 and template["createdAt"] and "text" not in template
        assert template["structure"] == expected  # Appendix A of schema.md, nothing else
        assert convention_doc.validate_template(template["structure"]) == {}
        settings = next(r for r in ref if r["type"] == "SETTINGS" and r["id"] == etab)
        assert settings["templateVersion"] == 1 and "deadline" in settings
        assert isinstance(settings["deadlineEnabled"], bool)
    assert [r for r in ref if r["type"] == "CONV_TEMPLATE"].__len__() == 3
    assert seed.default_template() is not seed.default_template()  # never a shared object
    assert items["Conventions"] == []


def test_proposed_index_and_enums_follow_the_contract():
    assert [g["name"] for g in C.TABLES["Conventions"]["gsis"]][-1] == "byEtab"
    for gsi in C.TABLES["Conventions"]["gsis"]:
        assert {"companyId", "templateVersion", "signatures"} <= set(gsi["include"]) | {
            gsi["hash"][0]}
    import yaml
    from common import enums
    spec = yaml.safe_load((ROOT / "docs" / "openapi.yaml").read_text())["components"]["schemas"]
    assert tuple(spec["AutoBinding"]["enum"]) == enums.AUTO_BINDING
    assert set(spec["TemplateFieldType"]["enum"]) == set(enums.TEMPLATE_FIELD_TYPE)
    assert tuple(spec["TemplateFieldSource"]["enum"]) == enums.TEMPLATE_FIELD_SOURCE
    assert tuple(spec["SignatoryRole"]["enum"]) == enums.SIGNATORY_ROLE
    assert tuple(spec["ConventionEventType"]["enum"]) == enums.CONVENTION_EVENT
    assert tuple(spec["ConventionPdfKind"]["enum"] if "ConventionPdfKind" in spec
                 else enums.CONVENTION_PDF_KIND) == enums.CONVENTION_PDF_KIND
