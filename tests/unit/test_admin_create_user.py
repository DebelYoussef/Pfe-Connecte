"""POST /v1/admin/users: the Cognito account first, then Users + EMAIL in one transaction."""
import json

import pytest

from common import cognito, users as users_mod
from support import call, fake_cognito, load_handler, stack, table_of, token_for  # noqa: F401

admin = load_handler("admin_handler_create", "admin")
ROUTE = "POST /v1/admin/users"
BODY = {"email": "New.Resp@Example.tn", "password": "Demo1234!", "role": "RESP", "etab": "ETAB1"}


@pytest.fixture
def world(stack, fake_cognito):
    table_of("reference").put_item(Item={"type": "ETAB", "id": "ETAB1", "name": "Uni"})
    return fake_cognito


def create(body=BODY):
    return call(admin, ROUTE, body, token_for("adm-1", "ADM"))


def test_cognito_user_is_created_then_the_items(world):
    status, user = create()
    account = world.users["new.resp@example.tn"]
    assert status == 201 and user["userId"] == account["sub"]
    assert account["status"] == "CONFIRMED" and account["verified"] and world.emails_sent == []
    assert [c[0] for c in world.calls] == ["admin_create_confirmed_user"]
    stored = table_of("users").get_item(Key={"userId": account["sub"]})["Item"]
    assert stored["authProvider"] == "PASSWORD" and stored["email"] == "new.resp@example.tn"
    ref = table_of("reference").get_item(Key={"type": "EMAIL", "id": "new.resp@example.tn"})["Item"]
    assert ref["userId"] == account["sub"]


def test_no_password_is_stored_anywhere(world):
    create()
    for name in ("users", "reference"):
        assert "Demo1234!" not in json.dumps(table_of(name).scan()["Items"], default=str)


def test_dynamodb_failure_deletes_the_cognito_user(world, monkeypatch):
    def boom(item, pending_email=None):
        raise RuntimeError("dynamodb down")
    monkeypatch.setattr(users_mod, "write_profile", boom)
    status, _ = create()
    assert status == 500 and "new.resp@example.tn" not in world.users
    assert ("admin_delete_user", "new.resp@example.tn") in world.calls


def test_email_conflict_in_dynamodb_is_409_and_compensates(world):
    table_of("reference").put_item(Item={"type": "EMAIL", "id": "new.resp@example.tn", "userId": "x"})
    status, body = create()
    assert status == 409 and body["error"]["code"] == "EMAIL_TAKEN"
    assert world.users == {}


def test_cognito_user_exists_is_email_taken(world):
    world.add_user("new.resp@example.tn")
    status, body = create()
    assert status == 409 and body["error"]["code"] == "EMAIL_TAKEN"
    assert [u["userId"] for u in table_of("users").scan()["Items"]] == ["adm-1"]
    assert world.users["new.resp@example.tn"]["status"] == "CONFIRMED"  # not deleted


def test_cognito_upstream_failure_is_502(world):
    world.fail["admin_create_confirmed_user"] = cognito.Upstream("x")
    status, body = create()
    assert status == 502 and body["error"]["code"] == "UPSTREAM_ERROR"
    assert [u["userId"] for u in table_of("users").scan()["Items"]] == ["adm-1"]


def test_only_admins_create_users(world):
    assert call(admin, ROUTE, BODY, token_for("s1", "ETU"))[0] == 403
