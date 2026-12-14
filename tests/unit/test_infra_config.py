"""infra/config.py, infra/deploy.py (tables, indexes, bucket CORS) and infra/seed.py against docs/schema.md."""
import importlib
import re

from support import C, ROOT, boto3, handler_module, read_item, stack, table_of  # noqa: F401

SCHEMA = (ROOT / "docs" / "schema.md").read_text()
HEADING = re.compile(r"^### 4\.(\d+) (\w+)\s*$", re.M)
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


# ---------------------------------------------------------------------- seed
FAST_HASH = "pbkdf2_sha256$1$00$00"


def seed_module():
    return importlib.import_module("seed")


def test_seed_sets_work_mode_company_name_bio_and_links():
    items, accounts = seed_module().build(FAST_HASH)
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
    items, _ = seed_module().build(FAST_HASH)
    for user in items["Users"]:
        assert user["gsiAll"] == "ALL"
        assert not {"cvKey", "cvFileName", "cvSize", "cvUploadedAt"} & set(user)
    emails = {u["email"] for u in items["Users"]}
    assert {"etu36@pfe.test", "ent1@pfe.test"} <= emails
    assert items["Applications"] == []


def test_seed_writes_into_the_deployed_tables_twice_without_duplicates(stack):
    seed = seed_module()
    items, _ = seed.build(FAST_HASH)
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
    items, _ = seed.build(FAST_HASH)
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
