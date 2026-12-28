"""infra/seed.py: Cognito users first, then every id that refers to a user is a sub."""
import subprocess
import site
import sys

import pytest

from common import cognito
from support import INFRA, FakeCognito, ROOT  # noqa: F401

import seed



def test_dry_run_needs_no_aws():
    out = subprocess.run([sys.executable, str(INFRA / "seed.py"), "--dry-run"], capture_output=True,
                         text=True, env={
                             "PATH": "/usr/bin:/bin",
                             "AWS_EC2_METADATA_DISABLED": "true",
                             "PYTHONUSERBASE": site.getuserbase(),
                         }, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "Users" in out.stdout and "273" in out.stdout and "Test1234!" in out.stdout
    assert "ids" in out.stdout and "change" in out.stdout


def test_people_keys_and_fake_subs():
    people = seed.people()
    keys = [k for k, _ in people]
    assert len(people) == 273 and len(set(keys)) == 273
    assert {"admin1", "resp1", "ent1", "etu36", "ens30"} <= set(keys)
    assert set(seed.fake_subs()) == set(keys) and len(set(seed.fake_subs().values())) == 273


def test_foreign_keys_use_the_subs_and_other_ids_stay_deterministic():
    subs = {k: f"sub-{k}" for k, _ in seed.people()}
    items, _ = seed.build(subs)
    assert {u["userId"] for u in items["Users"]} == set(subs.values())
    assert all("password" not in u and u["authProvider"] == "PASSWORD" for u in items["Users"])
    company_ids = {u["userId"] for u in items["Users"] if u["role"] == "ENT"}
    assert items["Offers"] and all(o["companyId"] in company_ids for o in items["Offers"])
    emails = [r for r in items["Reference"] if r["type"] == "EMAIL"]
    by_email = {u["email"]: u["userId"] for u in items["Users"]}
    assert len(emails) == 273 and all(r["userId"] == by_email[r["id"]] for r in emails)
    again, _ = seed.build({k: f"other-{k}" for k in subs})
    assert [o["offerId"] for o in again["Offers"]] == [o["offerId"] for o in items["Offers"]]


def test_cognito_users_are_created_once_and_looked_up_afterwards(capsys):
    fake = FakeCognito()
    accounts = seed.people()
    first = seed.create_cognito_users(fake, accounts, sleep=lambda s: None)
    created = [c for c in fake.calls if c[0] == "admin_create_confirmed_user"]
    assert len(created) == 273 and len(set(first.values())) == 273
    assert all(u["password"] == "Test1234!" and u["verified"] for u in fake.users.values())
    assert fake.emails_sent == []
    assert capsys.readouterr().out.count("Cognito users:") == 273 // 25 + 1  # every 25, and the end
    fake.calls.clear()
    second = seed.create_cognito_users(fake, accounts, sleep=lambda s: None)
    assert second == first and not [c for c in fake.calls if c[0] == "admin_create_confirmed_user"]


def test_throttling_is_retried_with_exponential_backoff():
    fake = FakeCognito()
    delays = []
    attempts = {"n": 0}
    real = fake.admin_create_confirmed_user

    def flaky(email, password):
        attempts["n"] += 1
        if attempts["n"] <= 3:
            raise cognito.TooManyRequests("x")
        return real(email, password)
    fake.admin_create_confirmed_user = flaky
    sub = seed.ensure_cognito_user(fake, "a@pfe.test", sleep=delays.append)
    assert sub == fake.users["a@pfe.test"]["sub"] and delays == [0.5, 1.0, 2.0]


def test_throttling_gives_up_after_the_retry_budget():
    fake = FakeCognito()
    fake.fail["admin_get_user"] = cognito.TooManyRequests("x")
    fake.fail_always.add("admin_get_user")
    with pytest.raises(cognito.TooManyRequests):
        seed.ensure_cognito_user(fake, "a@pfe.test", sleep=lambda s: None)


def test_a_user_stuck_in_another_state_is_recreated():
    fake = FakeCognito()
    fake.add_user("a@pfe.test", status="FORCE_CHANGE_PASSWORD")
    old = fake.users["a@pfe.test"]["sub"]
    sub = seed.ensure_cognito_user(fake, "a@pfe.test", sleep=lambda s: None)
    assert sub != old and fake.users["a@pfe.test"]["status"] == "CONFIRMED"
