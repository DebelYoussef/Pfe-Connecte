"""recommender Lambda: recomputes the top 5 offers of one student. No API route.

Invoked asynchronously by the auth Lambda after PUT /v1/me (RECOMMENDER_FUNCTION), payload
{"studentId": "<userId>"}. Can be run by hand:

    aws lambda invoke --function-name pfe-connect-recommender --cli-binary-format raw-in-base64-out \
        --payload '{"studentId": "<userId>"}' out.json
"""
from common.log import get_logger
from common.matching import recompute_recommendations


def handler(event, context):
    log = get_logger(getattr(context, "aws_request_id", "local"), function="recommender")
    student_id = event.get("studentId") if isinstance(event, dict) else None
    if not isinstance(student_id, str) or not student_id:
        log.warn("recommender_bad_event")
        return {"updated": False, "reason": "studentId missing"}
    try:
        ranked = recompute_recommendations(student_id)
    except Exception as exc:
        # raised again: an asynchronous invocation is retried, the recomputation is idempotent
        log.error("recommender_failed", error=str(exc))
        raise
    if ranked is None:
        log.info("recommender_skipped", reason="not a student")
        return {"updated": False, "reason": "not a student"}
    log.info("recommender_done", count=len(ranked))
    return {"updated": True, "count": len(ranked)}
