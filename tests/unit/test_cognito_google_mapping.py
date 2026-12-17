"""The Google identity provider maps email_verified; the app client never gets write access to it."""
import boto3

import config as C
from support import stack  # noqa: F401


def test_google_mapping_has_email_verified():
    assert C.GOOGLE_ATTRIBUTES["email_verified"] == "email_verified"


def test_existing_provider_is_updated_with_the_new_mapping(stack):
    deploy = stack["deploy"]
    idp = boto3.client("cognito-idp")
    pool_id = idp.create_user_pool(PoolName="p")["UserPool"]["Id"]
    idp.create_identity_provider(
        UserPoolId=pool_id, ProviderName="Google", ProviderType="Google",
        ProviderDetails={"client_id": "old", "client_secret": "old", "authorize_scopes": "openid"},
        AttributeMapping={"email": "email"})
    creds = {"client_id": "gid", "client_secret": "gsecret"}
    assert deploy.ensure_google_provider(idp, pool_id, creds) is True
    assert deploy.ensure_google_provider(idp, pool_id, creds) is True  # idempotent
    provider = idp.describe_identity_provider(UserPoolId=pool_id, ProviderName="Google")["IdentityProvider"]
    assert provider["AttributeMapping"] == C.GOOGLE_ATTRIBUTES
    assert provider["ProviderDetails"]["client_id"] == "gid"
    assert len(idp.list_identity_providers(UserPoolId=pool_id, MaxResults=60)["Providers"]) == 1


def test_app_client_has_no_write_attributes(stack):
    settings = stack["deploy"].app_client_settings(True)
    assert "WriteAttributes" not in settings and "ReadAttributes" not in settings
