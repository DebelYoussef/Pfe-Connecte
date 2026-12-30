"""infra: CloudWatch dashboard and alarms (deploy.py --only monitoring) and their teardown."""
import importlib
import json

import pytest
from botocore.exceptions import ClientError

from support import C, boto3, stack  # noqa: F401


def make_api():
    return boto3.client("apigatewayv2").create_api(Name=C.API_NAME, ProtocolType="HTTP")["ApiId"]


def widgets():
    body = boto3.client("cloudwatch").get_dashboard(DashboardName=C.DASHBOARD_NAME)["DashboardBody"]
    return {w["properties"]["title"]: w["properties"] for w in json.loads(body)["widgets"]}


def alarm_names():
    return {a["AlarmName"] for a in boto3.client("cloudwatch").describe_alarms()["MetricAlarms"]}


def test_monitoring_is_a_deploy_step_after_the_api(stack):
    assert list(stack["deploy"].STEPS)[-2:] == ["api", "monitoring"]


def test_dashboard_covers_every_config_resource(stack):
    api_id = make_api()
    stack["deploy"].ensure_monitoring()
    found = widgets()
    for title, metric in (("API requests", "Count"), ("API 4xx", "4xx"), ("API 5xx", "5xx"),
                          ("API latency p95 (ms)", "Latency")):
        assert found[title]["metrics"] == [["AWS/ApiGateway", metric, "ApiId", api_id]]
    assert found["API latency p95 (ms)"]["stat"] == "p95"
    for title in ("Lambda invocations", "Lambda errors", "Lambda duration p95 (ms)",
                  "Lambda throttles"):
        assert [m[3] for m in found[title]["metrics"]] == [
            C.function_name(name) for name in C.FUNCTIONS]
    assert found["Lambda duration p95 (ms)"]["stat"] == "p95"
    for title in ("DynamoDB throttled requests", "DynamoDB system errors"):
        expression = found[title]["metrics"][0][0]["expression"]
        assert all(f'"{C.table_name(t)}"' in expression for t in C.TABLES)
        assert len(expression) <= 1024  # CloudWatch limit of a search expression
    assert found["Notification DLQ depth"]["metrics"][0][3] == C.DOMAIN_NOTIFICATION_DLQ_NAME
    assert found["Notification queue depth"]["metrics"][0][3] == C.DOMAIN_NOTIFICATION_QUEUE_NAME
    assert len(found["Alarms"]["alarms"]) == len(C.MONITORING_ALARMS + C.NOTIFICATION_ALARMS)


def test_alarms_are_idempotent_have_no_actions_and_do_not_duplicate(stack):
    make_api()
    stack["deploy"].ensure_domain_notification_alarms()
    for _ in range(2):
        stack["deploy"].ensure_monitoring()
    alarms = boto3.client("cloudwatch").describe_alarms()["MetricAlarms"]
    assert sorted(a["AlarmName"] for a in alarms) == sorted(
        C.MONITORING_ALARMS + C.NOTIFICATION_ALARMS)
    for alarm in alarms:
        assert not alarm["ActionsEnabled"] and not alarm.get("AlarmActions")


def test_without_an_api_the_rest_is_still_created(stack, capsys):
    stack["deploy"].ensure_monitoring()
    assert "API requests" not in widgets()
    assert alarm_names() == set(C.MONITORING_ALARMS) - {C.API_5XX_ALARM}
    assert "API not found" in capsys.readouterr().out


def denied(operation):
    return ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, operation)


def test_a_denied_call_warns_and_continues(stack, monkeypatch, capsys):
    deploy, tried = stack["deploy"], []

    class Denied:
        def put_dashboard(self, **kwargs):
            raise denied("PutDashboard")

        def put_metric_alarm(self, **kwargs):
            tried.append(kwargs["AlarmName"])
            raise denied("PutMetricAlarm")

    real = deploy.aws
    monkeypatch.setattr(deploy, "aws", lambda s: Denied() if s == "cloudwatch" else real(s))
    deploy.ensure_monitoring()
    assert len(tried) == 2  # every alarm is attempted (no API here)
    assert capsys.readouterr().out.count("denied") == 3


def test_an_unexpected_error_is_not_swallowed(stack, monkeypatch):
    deploy = stack["deploy"]

    class Broken:
        def put_dashboard(self, **kwargs):
            raise ClientError({"Error": {"Code": "InvalidParameterInput", "Message": "bad"}}, "x")

    real = deploy.aws
    monkeypatch.setattr(deploy, "aws", lambda s: Broken() if s == "cloudwatch" else real(s))
    with pytest.raises(ClientError):
        deploy.ensure_monitoring()


def test_teardown_removes_monitoring_and_can_run_twice(stack):
    teardown = importlib.import_module("teardown")
    make_api()
    stack["deploy"].ensure_monitoring()
    for _ in range(2):
        teardown.delete_monitoring()
    assert not alarm_names()
    assert not boto3.client("cloudwatch").list_dashboards()["DashboardEntries"]
