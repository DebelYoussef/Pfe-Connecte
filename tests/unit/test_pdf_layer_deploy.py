"""infra: PDF layer (build, hash, publish, bundle fallback), lifecycle, throttling, teardown.

No real AWS: fake clients for Lambda and API Gateway, moto for S3 and EventBridge.
"""
import importlib
import io
import zipfile

import boto3
import pytest
from botocore.exceptions import ClientError

import build_layer
from support import C, ROOT, stack  # noqa: F401

HASH = build_layer.requirements_hash()


def client_error(code, message="nope", operation="Op"):
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


# ---------------------------------------------------------------- requirements hash
def test_the_requirements_are_pinned():
    lines = [l.strip() for l in (ROOT / "infra/layer/requirements-layer.txt").read_text().splitlines()
             if l.strip() and not l.startswith("#")]
    assert len(lines) == 2 and all("==" in l for l in lines)
    assert {l.split("==")[0] for l in lines} == {"reportlab", "pillow"}
    text = (ROOT / "requirements.txt").read_text().splitlines()
    assert text.index("# tests only; Lambda gets them from the layer") < text.index(lines[0])
    assert set(lines) <= set(text)  # same pins as the layer


def test_the_hash_ignores_comments_order_and_case_but_not_the_pins(tmp_path):
    base = tmp_path / "a.txt"
    base.write_text("reportlab==5.0.1\npillow==12.2.0\n")
    same = tmp_path / "b.txt"
    same.write_text("# note\n\nPillow==12.2.0   # why\nreportlab==5.0.1\n")
    other = tmp_path / "c.txt"
    other.write_text("reportlab==5.0.2\npillow==12.2.0\n")
    assert (build_layer.requirements_hash(base) == build_layer.requirements_hash(same)
            != build_layer.requirements_hash(other))


def test_pip_flags_are_the_ones_of_the_lambda_runtime(tmp_path):
    command = build_layer.pip_command(tmp_path / "python")
    for part in ("--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version",
                 "3.12", "--only-binary=:all:", "--upgrade", "--target"):
        assert part in command
    assert command[command.index("--target") + 1].endswith("python")


def test_prune_removes_tests_caches_and_docs_and_the_zip_has_a_python_folder(tmp_path):
    target = tmp_path / "python"
    for rel in ("reportlab/__init__.py", "reportlab/fonts/Vera.ttf", "reportlab/tests/t.py",
                "reportlab/__pycache__/x.pyc", "PIL/__init__.py", "PIL/_imaging.so",
                "pillow-1.dist-info/RECORD", "pillow.libs/libjpeg.so", "reportlab/docs/a.pdf"):
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        (target / rel).write_bytes(b"x" * 10)
    freed = build_layer.prune(target)
    left = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    assert left == ["PIL/__init__.py", "PIL/_imaging.so", "pillow.libs/libjpeg.so",
                    "reportlab/__init__.py"]
    assert freed >= 50
    names = zipfile.ZipFile(build_layer.zip_directory(target, tmp_path / "l.zip")).namelist()
    assert names and all(n.startswith("python/") for n in names)
    assert "python/reportlab/__init__.py" in names


# --------------------------------------------------------------------- layer publish
class FakeLayerLambda:
    def __init__(self, versions=(), deny=False):
        self.versions, self.deny, self.published = list(versions), deny, []

    def get_paginator(self, name):
        assert name == "list_layer_versions"
        outer = self

        class Paginator:
            def paginate(self, LayerName):
                assert LayerName == C.PDF_LAYER_NAME == "pfe-connect-pdf"
                return [{"LayerVersions": outer.versions}]
        return Paginator()

    def publish_layer_version(self, **kwargs):
        if self.deny:
            raise client_error("AccessDeniedException", "not authorized", "PublishLayerVersion")
        self.published.append(kwargs)
        number = len(self.versions) + 1
        return {"Version": number, "LayerVersionArn": f"arn:layer:{C.PDF_LAYER_NAME}:{number}"}


@pytest.fixture
def deploy(stack, monkeypatch):
    module = stack["deploy"]
    monkeypatch.setattr(module, "cognito_environment", lambda: {
        "COGNITO_USER_POOL_ID": "pool", "COGNITO_CLIENT_ID": "client",
        "HOSTED_UI_DOMAIN": "", "GOOGLE_ENABLED": "false"})
    return module


@pytest.fixture
def fake_build(monkeypatch, tmp_path):
    built = []
    path = tmp_path / "layer.zip"
    path.write_bytes(b"PK-layer")

    def build():
        built.append(1)
        return path
    monkeypatch.setattr(build_layer, "build_layer", build)
    return built


def test_the_layer_is_published_when_none_exists(deploy, fake_build):
    lam = FakeLayerLambda()
    arn = deploy.ensure_pdf_layer(lam)
    assert arn == "arn:layer:pfe-connect-pdf:1" and fake_build == [1]
    call = lam.published[0]
    assert call["LayerName"] == "pfe-connect-pdf"
    assert call["Content"] == {"ZipFile": b"PK-layer"}
    assert call["CompatibleRuntimes"] == ["python3.12"]
    assert deploy.layer_hash_of(call["Description"]) == HASH   # the hash lives in the description


def test_the_layer_is_not_published_again_when_the_requirements_hash_is_unchanged(deploy, fake_build):
    lam = FakeLayerLambda([{"Version": 3, "LayerVersionArn": "arn:layer:3",
                            "Description": f"reportlab and pillow requirements-sha256:{HASH}"},
                           {"Version": 2, "LayerVersionArn": "arn:layer:2", "Description": "old"}])
    assert deploy.ensure_pdf_layer(lam) == "arn:layer:3"
    assert lam.published == [] and fake_build == []


def test_the_layer_is_published_again_when_the_hash_changed(deploy, fake_build):
    lam = FakeLayerLambda([{"Version": 1, "LayerVersionArn": "arn:layer:1",
                            "Description": "x requirements-sha256:" + "0" * 64}])
    assert deploy.ensure_pdf_layer(lam) == "arn:layer:pfe-connect-pdf:2"
    assert len(lam.published) == 1 and fake_build == [1]


def test_only_the_newest_version_counts_after_a_rollback(deploy):
    old = {"Version": 1, "Description": f"requirements-sha256:{HASH}"}
    new = {"Version": 2, "Description": "requirements-sha256:" + "f" * 64}
    assert deploy.current_layer_version([old, new], HASH) is None
    assert deploy.current_layer_version([old], HASH) == old
    assert deploy.layer_hash_of(None) is None and deploy.layer_hash_of("no hash here") is None


def test_denied_publishing_explains_how_to_switch_to_the_bundle(deploy, fake_build):
    with pytest.raises(SystemExit) as stop:
        deploy.ensure_pdf_layer(FakeLayerLambda(deny=True))
    message = str(stop.value)
    assert "PDF_BUNDLE_INSTEAD_OF_LAYER = True" in message and "infra/config.py" in message
    assert "not authorized" in message


def test_another_error_is_not_swallowed(deploy, fake_build):
    class Broken(FakeLayerLambda):
        def publish_layer_version(self, **kwargs):
            raise client_error("TooManyRequestsException")
    with pytest.raises(ClientError):
        deploy.ensure_pdf_layer(Broken())


# ------------------------------------------------------------- lambdas: layer or bundle
class FakeLambda(FakeLayerLambda):
    class exceptions:
        class ResourceNotFoundException(Exception):
            pass

    def __init__(self, existing=()):
        super().__init__()
        self.existing, self.created, self.updated = set(existing), {}, {}

    def get_function(self, FunctionName):
        if FunctionName not in self.existing:
            raise self.exceptions.ResourceNotFoundException()

    def create_function(self, **kwargs):
        self.created[kwargs["FunctionName"]] = kwargs

    def update_function_code(self, FunctionName, ZipFile):
        self.updated[FunctionName] = {"ZipFile": ZipFile}

    def update_function_configuration(self, FunctionName, **kwargs):
        self.updated[FunctionName].update(kwargs)

    def get_waiter(self, name):
        return type("W", (), {"wait": lambda self, **kw: None})()


def run_ensure_lambdas(deploy, monkeypatch, lam, **env):
    monkeypatch.setattr(deploy, "aws", lambda service: lam)
    monkeypatch.setattr(
        deploy, "ensure_domain_notification_queue",
        lambda: ("https://sqs.example.test/queue", "arn:aws:sqs:us-east-1:123:queue"),
    )
    monkeypatch.setattr(deploy, "ensure_domain_notification_event_source", lambda *args: None)
    monkeypatch.setattr(deploy, "ensure_domain_notification_alarms", lambda: None)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    deploy.ensure_lambdas()


def test_the_layer_arn_is_attached_to_the_conventions_lambda_only_with_512_mb(
        deploy, fake_build, monkeypatch):
    lam = FakeLambda()
    run_ensure_lambdas(deploy, monkeypatch, lam, PUBLIC_APP_URL="https://demo.example.test/")
    conv = lam.created["pfe-connect-conventions"]
    assert conv["Layers"] == ["arn:layer:pfe-connect-pdf:1"] and conv["MemorySize"] == 512
    assert conv["Environment"]["Variables"]["PUBLIC_APP_URL"] == "https://demo.example.test"
    for name, spec in lam.created.items():
        if name != "pfe-connect-conventions":
            assert spec["Layers"] == [] and spec["MemorySize"] == 256, name
    assert len(lam.published) == 1
    for spec in lam.created.values():  # nobody but the vendored build carries reportlab
        names = zipfile.ZipFile(io.BytesIO(spec["Code"]["ZipFile"])).namelist()
        assert not [n for n in names if n.startswith(("reportlab", "PIL"))]


def test_an_existing_lambda_gets_the_layer_and_the_memory_on_update(deploy, fake_build, monkeypatch):
    lam = FakeLambda(existing={"pfe-connect-conventions", "pfe-connect-verify"})
    run_ensure_lambdas(deploy, monkeypatch, lam)
    assert lam.updated["pfe-connect-conventions"]["Layers"] == ["arn:layer:pfe-connect-pdf:1"]
    assert lam.updated["pfe-connect-conventions"]["MemorySize"] == 512
    assert lam.updated["pfe-connect-verify"]["Layers"] == []


def test_public_app_url_defaults_to_localhost_and_the_deploy_warns(deploy, monkeypatch):
    monkeypatch.delenv("PUBLIC_APP_URL", raising=False)
    assert deploy.lambda_env("conventions")["Variables"]["PUBLIC_APP_URL"] == "http://localhost:5173"
    assert deploy.lambda_env("offers")["Variables"]["PUBLIC_APP_URL"] == "http://localhost:5173"
    warning = deploy.public_url_warning()
    assert "PHONE" in warning and "http://localhost:5173/verify/" in warning
    monkeypatch.setenv("PUBLIC_APP_URL", "https://abc.ngrok.test")
    assert "https://abc.ngrok.test/verify/" in deploy.public_url_warning()


def test_the_bundle_flag_vendors_the_packages_instead_of_publishing_a_layer(
        deploy, fake_build, monkeypatch, tmp_path):
    vendor = tmp_path / "python"
    (vendor / "reportlab").mkdir(parents=True)
    (vendor / "reportlab" / "__init__.py").write_text("")
    (vendor / "PIL").mkdir()
    (vendor / "PIL" / "_imaging.so").write_bytes(b"\x7fELF")
    monkeypatch.setattr(C, "PDF_BUNDLE_INSTEAD_OF_LAYER", True)
    monkeypatch.setattr(deploy, "vendor_dir", lambda: vendor)
    lam = FakeLambda()
    run_ensure_lambdas(deploy, monkeypatch, lam)
    assert lam.published == [] and fake_build == []
    names = zipfile.ZipFile(io.BytesIO(lam.created["pfe-connect-conventions"]["Code"]["ZipFile"])).namelist()
    assert {"reportlab/__init__.py", "PIL/_imaging.so", "handler.py", "common/convention_pdf.py"} <= set(names)
    assert lam.created["pfe-connect-conventions"]["Layers"] == []
    assert lam.created["pfe-connect-conventions"]["MemorySize"] == 512
    other = zipfile.ZipFile(io.BytesIO(lam.created["pfe-connect-offers"]["Code"]["ZipFile"])).namelist()
    assert "reportlab/__init__.py" not in other


def test_the_flag_is_off_by_default():
    assert C.PDF_BUNDLE_INSTEAD_OF_LAYER is False
    assert "PDF_BUNDLE_INSTEAD_OF_LAYER = False" in (ROOT / "infra/config.py").read_text()


def test_the_verify_lambda_is_deployed_with_its_public_route():
    assert C.LAMBDAS["verify"]["routes"] == ["GET /v1/verify/{id}"]
    assert "verify" in C.FUNCTIONS
    assert len(C.LAMBDAS["conventions"]["routes"]) == 13


# ------------------------------------------------------------------------ lifecycle
def lifecycle(stack):
    return stack["s3"].get_bucket_lifecycle_configuration(Bucket=stack["bucket"])["Rules"]


def test_previews_expire_after_one_day_and_the_rule_is_idempotent(stack):
    assert [r for r in lifecycle(stack)] == [
        {"ID": "expire-previews", "Filter": {"Prefix": "previews/"}, "Status": "Enabled",
         "Expiration": {"Days": 1}}]
    stack["deploy"].ensure_buckets()
    stack["deploy"].ensure_buckets()
    assert len(lifecycle(stack)) == 1


def test_the_lifecycle_rule_keeps_the_other_rules_of_the_bucket(stack):
    other = {"ID": "mine", "Filter": {"Prefix": "tmp/"}, "Status": "Enabled", "Expiration": {"Days": 9}}
    stack["s3"].put_bucket_lifecycle_configuration(
        Bucket=stack["bucket"], LifecycleConfiguration={"Rules": [other]})
    stack["deploy"].ensure_buckets()
    assert {r["ID"] for r in lifecycle(stack)} == {"mine", "expire-previews"}


def test_a_denied_lifecycle_rule_is_logged_and_the_deploy_continues(stack, capsys):
    class Denied:
        def get_bucket_lifecycle_configuration(self, **kwargs):
            raise client_error("AccessDenied")

    stack["deploy"].ensure_previews_lifecycle(Denied(), "bucket")
    out = capsys.readouterr().out
    assert "lifecycle rule for previews/ not set" in out and "AccessDenied" in out


# ------------------------------------------------------------------------ throttling
class FakeGateway:
    def __init__(self, settings=None, deny=False):
        self.settings, self.deny, self.updates = settings or {}, deny, []

    def get_stage(self, ApiId, StageName):
        return {"RouteSettings": self.settings}

    def update_stage(self, **kwargs):
        if self.deny:
            raise client_error("AccessDeniedException", "no stage update")
        self.updates.append(kwargs)


def test_the_verify_route_is_throttled_on_the_stage_and_other_settings_are_kept(deploy):
    gw = FakeGateway({"GET /v1/offers": {"ThrottlingBurstLimit": 5}})
    deploy.ensure_route_throttling(gw, "api1")
    update = gw.updates[0]
    assert update["ApiId"] == "api1" and update["StageName"] == "$default"
    assert update["RouteSettings"]["GET /v1/verify/{id}"] == {
        "ThrottlingBurstLimit": 20, "ThrottlingRateLimit": 10.0}
    assert update["RouteSettings"]["GET /v1/offers"] == {"ThrottlingBurstLimit": 5}


def test_a_denied_throttling_prints_a_message_and_continues(deploy, capsys):
    deploy.ensure_route_throttling(FakeGateway(deny=True), "api1")
    out = capsys.readouterr().out
    assert "route throttling not set" in out and "no stage update" in out and "429" in out


# ------------------------------------------------------------------------- teardown
@pytest.fixture
def teardown(stack):
    return importlib.import_module("teardown")


def test_teardown_removes_the_rule_its_targets_and_the_permission_and_can_run_twice(
        stack, teardown, capsys):
    spec = C.ALL_SCHEDULED["config_health"]
    ev = boto3.client("events")
    ev.put_rule(Name=spec["rule"], ScheduleExpression="rate(1 day)")
    ev.put_targets(Rule=spec["rule"], Targets=[{"Id": "1", "Arn": "arn:aws:lambda:us-east-1:1:function:f"}])
    teardown.delete_schedules()
    out = capsys.readouterr().out
    assert f"- rule {spec['rule']}" in out and f"targets of {spec['rule']}" in out
    assert ev.list_rules(NamePrefix=spec["rule"])["Rules"] == []
    teardown.delete_schedules()  # everything is gone already: no failure


def test_teardown_deletes_the_scheduled_lambda_and_is_idempotent(stack, teardown, monkeypatch):
    deleted = []

    class Lam:
        def delete_function(self, FunctionName):
            deleted.append(FunctionName)
            if FunctionName == "pfe-connect-offers":
                raise client_error("ResourceNotFoundException")

    monkeypatch.setattr(teardown, "aws", lambda service: Lam())
    teardown.delete_lambdas()
    assert "pfe-connect-config_health" in deleted and "pfe-connect-verify" in deleted
    assert len(deleted) == len(set(deleted))


def test_teardown_deletes_every_layer_version_and_tolerates_a_missing_layer(teardown, monkeypatch):
    class Lam(FakeLayerLambda):
        def __init__(self, versions):
            super().__init__(versions)
            self.deleted = []

        def delete_layer_version(self, LayerName, VersionNumber):
            self.deleted.append((LayerName, VersionNumber))

    lam = Lam([{"Version": 3}, {"Version": 2}, {"Version": 1}])
    monkeypatch.setattr(teardown, "aws", lambda service: lam)
    teardown.delete_layers()
    assert lam.deleted == [("pfe-connect-pdf", 3), ("pfe-connect-pdf", 2), ("pfe-connect-pdf", 1)]

    class Gone(FakeLayerLambda):
        def get_paginator(self, name):
            raise client_error("ResourceNotFoundException")
    monkeypatch.setattr(teardown, "aws", lambda service: Gone())
    teardown.delete_layers()


def test_teardown_skips_a_denied_call_instead_of_failing(teardown, monkeypatch, capsys):
    class Denied(FakeLayerLambda):
        def get_paginator(self, name):
            raise client_error("AccessDeniedException")
    monkeypatch.setattr(teardown, "aws", lambda service: Denied())
    teardown.delete_layers()
    assert "denied" in capsys.readouterr().out


def test_teardown_order_puts_the_layers_after_the_lambdas():
    source = (ROOT / "infra/teardown.py").read_text()
    order = [source.index(name) for name in ('("Schedules"', '("Lambdas"', '("Layers"', '("Tables"')]
    assert order == sorted(order)
