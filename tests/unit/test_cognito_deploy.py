"""infra: Cognito resources, JWT authorizer, public routes, callback URLs. moto, no real AWS."""
import json

import boto3
import pytest

from support import C, stack  # noqa: F401

EXPECTED_PUBLIC = {
    "GET /v1/health", "GET /v1/auth/config", "POST /v1/auth/signup", "POST /v1/auth/confirm",
    "POST /v1/auth/resend-code", "POST /v1/auth/login", "GET /v1/verify/{id}"}


class FakeGateway:
    """The slice of API Gateway v2 that deploy.ensure_api uses (moto cannot list authorizers)."""

    class exceptions:
        class NotFoundException(Exception):
            pass

    def __init__(self):
        self.apis, self.authorizers, self.route_list, self.integration_list = [], [], [], []
        self.stage, self.n = None, 0

    def _id(self, prefix):
        self.n += 1
        return f"{prefix}{self.n}"

    def get_apis(self):
        return {"Items": self.apis}

    def create_api(self, **kw):
        api = {"ApiId": self._id("api"), **kw}
        self.apis.append(api)
        return api

    def update_api(self, ApiId, **kw):
        self.apis[0].update(kw)

    def get_authorizers(self, ApiId, **kw):
        return {"Items": self.authorizers}

    def create_authorizer(self, ApiId, **kw):
        item = {"AuthorizerId": self._id("auth"), **kw}
        self.authorizers.append(item)
        return item

    def update_authorizer(self, ApiId, AuthorizerId, **kw):
        next(a for a in self.authorizers if a["AuthorizerId"] == AuthorizerId).update(kw)

    def get_routes(self, ApiId, **kw):
        return {"Items": self.route_list}

    def create_route(self, ApiId, **kw):
        item = {"RouteId": self._id("route"), **kw}
        self.route_list.append(item)
        return item

    def update_route(self, ApiId, RouteId, **kw):
        next(r for r in self.route_list if r["RouteId"] == RouteId).update(kw)

    def get_integrations(self, ApiId, **kw):
        return {"Items": self.integration_list}

    def create_integration(self, ApiId, **kw):
        item = {"IntegrationId": self._id("int"), **kw}
        self.integration_list.append(item)
        return item

    def get_stage(self, ApiId, StageName):
        if not self.stage:
            raise self.exceptions.NotFoundException()
        return self.stage

    def create_stage(self, ApiId, StageName, **kw):
        self.stage = {"StageName": StageName}

    def update_stage(self, ApiId, StageName, **kw):
        self.stage.update(kw)


@pytest.fixture
def deploy(stack, monkeypatch, tmp_path):
    module = stack["deploy"]
    module._cognito.clear()
    monkeypatch.setattr(C, "GOOGLE_FILE", tmp_path / "google.json")
    monkeypatch.delenv("PUBLIC_APP_URL", raising=False)
    real = module.aws

    class Lam:  # the Lambda service is not part of this test
        class exceptions:
            class ResourceConflictException(Exception):
                pass

        def add_permission(self, **kwargs):
            pass
    gateway = FakeGateway()
    module.fake_gateway = gateway
    monkeypatch.setattr(module, "aws", lambda s: {"lambda": Lam(), "apigatewayv2": gateway}.get(s) or real(s))
    yield module
    module._cognito.clear()


def google_file(deploy):
    C.GOOGLE_FILE.write_text(json.dumps({"client_id": "gid", "client_secret": "gsecret"}))


# ------------------------------------------------------------------ public route list
def test_public_routes_come_from_openapi():
    assert EXPECTED_PUBLIC <= C.PUBLIC_ROUTES
    assert {"GET /v1/me", "POST /v1/auth/complete-profile", "POST /v1/admin/users"}.isdisjoint(
        C.PUBLIC_ROUTES)
    assert C.PUBLIC_ROUTES == C.public_routes_from_openapi()
    assert any(r.startswith("GET /v1/reference") for r in C.PUBLIC_ROUTES)


def test_public_auth_routes_are_throttled():
    for name in ("signup", "confirm", "resend-code", "login"):
        assert C.THROTTLED_ROUTES[f"POST /v1/auth/{name}"] == {"burst": 5, "rate": 2}
    assert "GET /v1/verify/{id}" in C.THROTTLED_ROUTES


def test_hosted_ui_prefix_avoids_reserved_words():
    prefix = C.hosted_ui_prefix("123456789012")
    assert prefix == "pfe-connect-123456789012"
    assert not any(w in prefix for w in ("aws", "amazon", "cognito"))
    assert C.google_redirect_uri("123456789012").endswith(
        f"{prefix}.auth.{C.REGION}.amazoncognito.com/oauth2/idpresponse")


# --------------------------------------------------------------------- callback URLs
def test_callback_urls_https_and_http():
    local = (["http://localhost:5173/auth/callback"], ["http://localhost:5173/login"])
    assert C.app_urls("http://localhost:5173")[:2] == local and C.app_urls("http://localhost:5173")[2] == []
    callbacks, logouts, warnings = C.app_urls("https://demo.example.com/")
    assert callbacks == [local[0][0], "https://demo.example.com/auth/callback"]
    assert logouts == [local[1][0], "https://demo.example.com/login"] and warnings == []
    callbacks, logouts, warnings = C.app_urls("http://192.168.1.20:5173")
    assert (callbacks, logouts) == local
    assert len(warnings) == 1 and "192.168.1.20" in warnings[0] and "http" in warnings[0]


# --------------------------------------------------------------------------- cognito
def pool_and_client(idp):
    pools = [p for p in idp.list_user_pools(MaxResults=60)["UserPools"] if p["Name"] == C.COGNITO_POOL_NAME]
    clients = idp.list_user_pool_clients(UserPoolId=pools[0]["Id"], MaxResults=60)["UserPoolClients"]
    return pools, clients


def test_ensure_cognito_creates_and_is_idempotent(deploy):
    first = deploy.ensure_cognito()
    second = deploy.ensure_cognito()
    idp = boto3.client("cognito-idp")
    pools, clients = pool_and_client(idp)
    assert len(pools) == 1 and len(clients) == 1 and first["poolId"] == second["poolId"] == pools[0]["Id"]
    assert first["clientId"] == second["clientId"]

    pool = idp.describe_user_pool(UserPoolId=pools[0]["Id"])["UserPool"]
    policy = pool["Policies"]["PasswordPolicy"]
    assert policy["MinimumLength"] == 8 and not any(
        policy[k] for k in ("RequireUppercase", "RequireLowercase", "RequireNumbers", "RequireSymbols"))
    assert pool["MfaConfiguration"] == "OFF" and pool["UsernameAttributes"] == ["email"]
    assert pool["AutoVerifiedAttributes"] == ["email"]
    assert not [a for a in pool["SchemaAttributes"] if a["Name"].startswith("custom:")]
    assert pool["Domain"] == C.hosted_ui_prefix(deploy.ACCOUNT)

    client = idp.describe_user_pool_client(UserPoolId=pool["Id"], ClientId=first["clientId"])["UserPoolClient"]
    assert "ClientSecret" not in client
    assert sorted(client["ExplicitAuthFlows"]) == ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_PASSWORD_AUTH"]
    assert client["PreventUserExistenceErrors"] == "ENABLED" and client["AllowedOAuthFlows"] == ["code"]
    assert sorted(client["AllowedOAuthScopes"]) == ["email", "openid", "profile"]
    assert client["AllowedOAuthFlowsUserPoolClient"] is True
    assert (client["IdTokenValidity"], client["AccessTokenValidity"], client["RefreshTokenValidity"]) == (60, 60, 30)
    assert client["SupportedIdentityProviders"] == ["COGNITO"]
    assert client["CallbackURLs"] == ["http://localhost:5173/auth/callback"]
    assert first["googleEnabled"] is False
    assert idp.list_identity_providers(UserPoolId=pool["Id"], MaxResults=60)["Providers"] == []


def test_google_provider_only_when_the_file_exists(deploy):
    deploy.ensure_cognito()
    idp = boto3.client("cognito-idp")
    pool_id = pool_and_client(idp)[0][0]["Id"]
    assert idp.list_identity_providers(UserPoolId=pool_id, MaxResults=60)["Providers"] == []

    google_file(deploy)
    state = deploy.ensure_cognito()
    assert state["googleEnabled"] is True
    provider = idp.describe_identity_provider(UserPoolId=pool_id, ProviderName="Google")["IdentityProvider"]
    assert provider["ProviderType"] == "Google"
    assert provider["AttributeMapping"] == C.GOOGLE_ATTRIBUTES
    assert provider["ProviderDetails"]["authorize_scopes"] == "openid email profile"
    client = idp.describe_user_pool_client(UserPoolId=pool_id, ClientId=state["clientId"])["UserPoolClient"]
    assert client["SupportedIdentityProviders"] == ["COGNITO", "Google"]
    deploy.ensure_cognito()  # idempotent with Google
    assert len(idp.list_identity_providers(UserPoolId=pool_id, MaxResults=60)["Providers"]) == 1


def test_client_drift_is_fixed_and_https_url_is_registered(deploy, monkeypatch):
    deploy.ensure_cognito()
    monkeypatch.setenv("PUBLIC_APP_URL", "https://demo.example.com")
    state = deploy.ensure_cognito()
    idp = boto3.client("cognito-idp")
    pool_id = pool_and_client(idp)[0][0]["Id"]
    client = idp.describe_user_pool_client(UserPoolId=pool_id, ClientId=state["clientId"])["UserPoolClient"]
    assert "https://demo.example.com/auth/callback" in client["CallbackURLs"]
    assert "https://demo.example.com/login" in client["LogoutURLs"]


def test_outputs_and_final_summary(deploy, capsys):
    deploy.ensure_cognito()
    out = json.loads(deploy.OUTPUTS.read_text())["cognito"]
    assert out["userPoolId"] and out["clientId"] and out["hostedUiDomain"].endswith(".amazoncognito.com")
    assert out["googleRedirectUri"] == C.google_redirect_uri(deploy.ACCOUNT)
    text = deploy.cognito_summary()
    assert C.google_redirect_uri(deploy.ACCOUNT) in text and "Google sign-in: disabled" in text


def test_summary_warns_about_plain_http(deploy, monkeypatch):
    monkeypatch.setenv("PUBLIC_APP_URL", "http://192.168.1.20:5173")
    deploy.ensure_cognito()
    assert "WARNING" in deploy.cognito_summary() and "192.168.1.20" in deploy.cognito_summary()


def test_lambda_env_has_the_cognito_variables_and_no_secret(deploy):
    state = deploy.ensure_cognito()
    env = deploy.lambda_env("offers")["Variables"]
    assert env["COGNITO_USER_POOL_ID"] == state["poolId"] and env["COGNITO_CLIENT_ID"] == state["clientId"]
    assert env["HOSTED_UI_DOMAIN"].startswith(C.hosted_ui_prefix(deploy.ACCOUNT))
    assert env["GOOGLE_ENABLED"] == "false" and env["PUBLIC_APP_URL"].startswith("http")
    assert not [k for k in env if "SECRET" in k]


def test_ttl_is_enabled_on_reference_and_notifications(deploy):
    ddb = boto3.client("dynamodb")
    for name in ("Reference", "Notifications"):
        ttl = ddb.describe_time_to_live(TableName=C.table_name(name))["TimeToLiveDescription"]
        assert ttl["TimeToLiveStatus"] in ("ENABLED", "ENABLING") and ttl["AttributeName"] == "ttl"
    deploy.ensure_tables()  # idempotent


# -------------------------------------------------------------------------- authorizer
def routes(gw):
    api = gw.get_apis()["Items"][0]
    return api, gw.get_routes(ApiId=api["ApiId"])["Items"]


def test_authorizer_is_on_every_route_but_the_public_ones(deploy):
    state = deploy.ensure_cognito()
    deploy.ensure_api()
    gw = deploy.fake_gateway
    api, items = routes(gw)
    (authorizer,) = gw.get_authorizers(ApiId=api["ApiId"])["Items"]
    assert authorizer["AuthorizerType"] == "JWT"
    assert authorizer["IdentitySource"] == ["$request.header.Authorization"]
    assert authorizer["JwtConfiguration"] == {
        "Audience": [state["clientId"]],
        "Issuer": f"https://cognito-idp.{C.REGION}.amazonaws.com/{state['poolId']}"}
    wanted = {k for spec in C.LAMBDAS.values() for k in spec["routes"]}
    assert {r["RouteKey"] for r in items} == wanted
    for route in items:
        if route["RouteKey"] in C.PUBLIC_ROUTES:
            assert route["AuthorizationType"] == "NONE" and not route.get("AuthorizerId"), route["RouteKey"]
        else:
            assert route["AuthorizationType"] == "JWT", route["RouteKey"]
            assert route["AuthorizerId"] == authorizer["AuthorizerId"]
    assert api["CorsConfiguration"]["AllowHeaders"] == ["Content-Type", "Authorization"]


def test_deploy_api_is_idempotent_and_repairs_existing_routes(deploy):
    deploy.ensure_cognito()
    deploy.ensure_api()
    gw = deploy.fake_gateway
    api, items = routes(gw)
    protected = next(r for r in items if r["RouteKey"] == "GET /v1/me")
    gw.update_route(ApiId=api["ApiId"], RouteId=protected["RouteId"], AuthorizationType="NONE")
    gw.authorizers[0]["JwtConfiguration"]["Audience"] = ["stale"]
    deploy.ensure_api()
    api, again = routes(gw)
    assert len(again) == len(items) and len(gw.get_authorizers(ApiId=api["ApiId"])["Items"]) == 1
    me = next(r for r in again if r["RouteKey"] == "GET /v1/me")
    assert me["AuthorizationType"] == "JWT"
    assert gw.authorizers[0]["JwtConfiguration"]["Audience"] != ["stale"]
    assert len(gw.apis) == 1 and len(gw.integration_list) == len(C.LAMBDAS)


def test_duplicate_route_protection_is_kept(deploy, monkeypatch):
    lambdas = {"a": {"routes": ["GET /x"]}, "b": {"routes": ["GET /x"]}}
    monkeypatch.setattr(C, "LAMBDAS", lambdas)
    with pytest.raises(ValueError, match="Duplicate API route keys"):
        deploy.ensure_api()


def test_teardown_deletes_domain_then_pool_and_is_idempotent(deploy):
    import teardown
    deploy.ensure_cognito()
    teardown.delete_cognito()
    idp = boto3.client("cognito-idp")
    assert idp.list_user_pools(MaxResults=60)["UserPools"] == []
    teardown.delete_cognito()  # nothing left: no error
