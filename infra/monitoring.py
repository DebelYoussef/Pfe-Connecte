"""CloudWatch dashboard and alarm definitions (no AWS call here: deploy.py sends them).

Every list comes from config.py. DynamoDB publishes ThrottledRequests and SystemErrors per
(TableName, Operation) only, so the dashboard uses SEARCH expressions for them.
"""
import json

import config as C


def _widget(title, metrics, x, y, stat="Sum", width=12):
    return {"type": "metric", "x": x, "y": y, "width": width, "height": 6, "properties": {
        "title": title, "region": C.REGION, "view": "timeSeries", "stat": stat,
        "period": C.MONITORING_PERIOD, "metrics": metrics}}


def _table_search(metric):
    tables = " OR ".join(f'TableName="{C.table_name(t)}"' for t in C.TABLES)
    expression = (f"SEARCH('{{AWS/DynamoDB,TableName,Operation}} MetricName=\"{metric}\" "
                  f"({tables})', 'Sum', {C.MONITORING_PERIOD})")
    return [[{"expression": expression, "id": metric[0].lower() + metric[1:]}]]


def alarm_arns(account):
    return [f"arn:aws:cloudwatch:{C.REGION}:{account}:alarm:{name}"
            for name in C.MONITORING_ALARMS + C.NOTIFICATION_ALARMS]


def dashboard_body(account, api_id=None):
    """The dashboard. Without an api_id (API not deployed or not readable) the API row is left out."""
    widgets = [{"type": "alarm", "x": 0, "y": 0, "width": 24, "height": 3,
                "properties": {"title": "Alarms", "alarms": alarm_arns(account)}}]
    y = 3
    if api_id:
        def api(metric):
            return [["AWS/ApiGateway", metric, "ApiId", api_id]]
        widgets += [
            _widget("API requests", api("Count"), 0, y, width=6),
            _widget("API 4xx", api("4xx"), 6, y, width=6),
            _widget("API 5xx", api("5xx"), 12, y, width=6),
            _widget("API latency p95 (ms)", api("Latency"), 18, y, stat="p95", width=6),
        ]
        y += 6
    lambda_widgets = (("Lambda invocations", "Invocations", "Sum"),
                      ("Lambda errors", "Errors", "Sum"),
                      ("Lambda duration p95 (ms)", "Duration", "p95"),
                      ("Lambda throttles", "Throttles", "Sum"))
    for i, (title, metric, stat) in enumerate(lambda_widgets):
        metrics = [["AWS/Lambda", metric, "FunctionName", C.function_name(name), {"label": name}]
                   for name in C.FUNCTIONS]
        widgets.append(_widget(title, metrics, 12 * (i % 2), y + 6 * (i // 2), stat=stat))
    y += 12
    widgets += [
        _widget("DynamoDB throttled requests", _table_search("ThrottledRequests"), 0, y),
        _widget("DynamoDB system errors", _table_search("SystemErrors"), 12, y),
    ]
    y += 6
    for i, (title, queue) in enumerate((
            ("Notification queue depth", C.DOMAIN_NOTIFICATION_QUEUE_NAME),
            ("Notification DLQ depth", C.DOMAIN_NOTIFICATION_DLQ_NAME))):
        widgets.append(_widget(title, [["AWS/SQS", "ApproximateNumberOfMessagesVisible",
                                        "QueueName", queue]], 12 * i, y, stat="Maximum"))
    return json.dumps({"widgets": widgets})


def listed_metrics(body):
    """Metrics written out in the dashboard (SEARCH results come on top): free up to 50."""
    return sum(1 for widget in json.loads(body)["widgets"]
               for row in widget["properties"].get("metrics", [])
               if not isinstance(row[0], dict))


def alarms(api_id=None):
    """put_metric_alarm arguments of the alarms. No actions."""
    common = {"ActionsEnabled": False, "ComparisonOperator": "GreaterThanThreshold",
              "Threshold": 0, "EvaluationPeriods": 1, "TreatMissingData": "notBreaching"}
    simple = {**common, "Statistic": "Sum", "Period": C.MONITORING_PERIOD}
    result = []
    if api_id:
        result.append({**simple, "AlarmName": C.API_5XX_ALARM,
                       "AlarmDescription": "The HTTP API returned at least one 5xx.",
                       "Namespace": "AWS/ApiGateway", "MetricName": "5xx",
                       "Dimensions": [{"Name": "ApiId", "Value": api_id}]})
    # No dimension: the account/region aggregate, one alarm metric instead of one per function.
    result.append({**simple, "AlarmName": C.LAMBDA_ERRORS_ALARM,
                   "AlarmDescription": "At least one Lambda error in this account and region.",
                   "Namespace": "AWS/Lambda", "MetricName": "Errors", "Dimensions": []})
    # Metrics Insights: the only single alarm that covers every (table, operation).
    result.append({**common, "AlarmName": C.DYNAMODB_THROTTLES_ALARM,
                   "AlarmDescription": "DynamoDB throttled at least one request (any table).",
                   "Metrics": [{
                       "Id": "throttles", "ReturnData": True, "Period": C.MONITORING_PERIOD,
                       "Expression": 'SELECT SUM(ThrottledRequests) FROM '
                                     'SCHEMA("AWS/DynamoDB", TableName, Operation)'}]})
    return result
