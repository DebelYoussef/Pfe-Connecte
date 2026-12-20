"""DynamoDB side of the recommender and of the similar-subject warning.

The scoring itself is pure and lives in algos/ (recommend.py, similar.py). Reads use keys and
indexes of docs/schema.md only (never a Scan): Offers.openByRegion, Applications by studentId,
Recommendations by studentId, SubjectsArchive by year.
"""
import datetime
from decimal import Decimal

from boto3.dynamodb.types import TypeSerializer

from algos.recommend import TOP_K, top_offers
from algos.similar import find_similar

from .db import batch_get, client, now_iso, table, table_name

PAGE = 50
MAX_CANDIDATES = 300  # newest open offers considered by the recommender
ARCHIVE_YEARS = 5     # the five complete years before the current one


# ------------------------------------------------------------- recommender
def _open_offers(max_items=MAX_CANDIDATES):
    """Newest open offers, through the openByRegion index (PK status = OPEN)."""
    items, start = [], None
    while len(items) < max_items:
        kwargs = {"IndexName": "openByRegion", "KeyConditionExpression": "#s = :s",
                  "ExpressionAttributeNames": {"#s": "status"},
                  "ExpressionAttributeValues": {":s": "OPEN"},
                  "ScanIndexForward": False, "Limit": PAGE}
        if start:
            kwargs["ExclusiveStartKey"] = start
        res = table("offers").query(**kwargs)
        items.extend(res.get("Items", []))
        start = res.get("LastEvaluatedKey")
        if not start:
            break
    return items[:max_items]


def _applied_offer_ids(student_id):
    """Offers the student already applied to (Applications PK studentId)."""
    ids, start = [], None
    while True:
        kwargs = {"KeyConditionExpression": "#s = :s",
                  "ExpressionAttributeNames": {"#s": "studentId"},
                  "ExpressionAttributeValues": {":s": student_id},
                  "ProjectionExpression": "offerId"}
        if start:
            kwargs["ExclusiveStartKey"] = start
        res = table("applications").query(**kwargs)
        ids.extend(i["offerId"] for i in res.get("Items", []))
        start = res.get("LastEvaluatedKey")
        if not start:
            return ids


def _replace_recommendations(student_id, ranked, computed_at):
    """Put the new ranks and delete the unused ones (up to 5) in ONE transaction."""
    ser = TypeSerializer()
    name = table_name("recommendations")
    actions = []
    for rec in ranked:
        item = {"studentId": student_id, "rank": rec["rank"],
                "offerId": rec["offerId"], "score": Decimal(str(rec["score"])),
                "computedAt": computed_at}
        actions.append({"Put": {"TableName": name,
                                "Item": {k: ser.serialize(v) for k, v in item.items()}}})
    for rank in range(len(ranked) + 1, TOP_K + 1):
        actions.append({"Delete": {"TableName": name, "Key": {
            "studentId": {"S": student_id}, "rank": {"N": str(rank)}}}})
    client().transact_write_items(TransactItems=actions)


def recompute_recommendations(student_id):
    """Recompute and store the top 5 of one student. Returns the stored list.

    Raises on an AWS error: the caller (recommender Lambda, asynchronous) decides what to do.
    """
    student = table("users").get_item(Key={"userId": student_id}, ConsistentRead=True).get("Item")
    if not student or student.get("role") != "ETU":
        return None
    ranked = top_offers(student, _open_offers(), TOP_K, exclude=_applied_offer_ids(student_id))
    _replace_recommendations(student_id, ranked, now_iso())
    return ranked


def stored_recommendations(student_id, format_offer):
    """Stored top 5 ordered by rank, each with its offer. An offer that is deleted or no longer
    OPEN is left out. `format_offer` is the offers Lambda's public_offer."""
    res = table("recommendations").query(
        KeyConditionExpression="#s = :s",
        ExpressionAttributeNames={"#s": "studentId"},
        ExpressionAttributeValues={":s": student_id},
        ScanIndexForward=True, ConsistentRead=True)
    rows = res.get("Items", [])
    offers = {o["offerId"]: o for o in batch_get(
        "offers", [{"offerId": r["offerId"]} for r in rows], consistent=False)} if rows else {}
    items = []
    for row in rows:
        offer = offers.get(row["offerId"])
        if not offer or offer.get("status") != "OPEN":
            continue
        rec = {"rank": int(row["rank"]), "offerId": row["offerId"],
               "score": float(row["score"]), "offer": format_offer(offer)}
        if "computedAt" in row:
            rec["computedAt"] = row["computedAt"]
        items.append(rec)
    return {"items": items, "nextCursor": None}


# ---------------------------------------------------------- similar subjects
def _archive_years(today=None):
    year = (today or datetime.date.today()).year
    return range(year - ARCHIVE_YEARS, year)


def _archived_subjects(years):
    for year in years:
        start = None
        while True:
            kwargs = {"KeyConditionExpression": "#y = :y",
                      "ExpressionAttributeNames": {"#y": "year"},
                      "ExpressionAttributeValues": {":y": year}}
            if start:
                kwargs["ExclusiveStartKey"] = start
            res = table("subjectsarchive").query(**kwargs)
            yield from res.get("Items", [])
            start = res.get("LastEvaluatedKey")
            if not start:
                break


def similar_subjects(offer, log=None):
    """The `similar` list of a new offer: [{"subjectId", "score"}] (score as Decimal for DynamoDB).

    A warning only: any failure (missing table, throttling...) gives an empty list and the offer
    is published anyway.
    """
    try:
        subjects = list(_archived_subjects(_archive_years()))  # read errors surface here
        found = find_similar(offer, subjects)
        return [{"subjectId": f["subjectId"], "score": Decimal(str(f["score"]))} for f in found]
    except Exception as exc:
        if log:
            log.warn("similar_subjects_failed", error=str(exc))
        return []
