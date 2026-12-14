"""The notification enums of lambdas/common/enums.py against docs/schema.md and create_notification."""
import re

import pytest

from common import enums
from common.notify import create_notification
from support import ROOT, stack, table_of  # noqa: F401


def schema_values(label):
    """The backticked values of the first sentence of the enum row `label` in docs/schema.md."""
    schema = (ROOT / "docs" / "schema.md").read_text(encoding="utf-8")
    row = next(line for line in schema.splitlines() if line.startswith(f"| {label} |"))
    cell = row.split("|")[2].split(". ")[0]
    return tuple(re.findall(r"`([A-Za-z_]+)`", cell))


def test_ref_types_match_the_contract():
    assert schema_values("NotificationRefType") == enums.NOTIFICATION_REF_TYPE


def test_levels_match_the_contract():
    assert schema_values("NotificationLevel") == enums.NOTIFICATION_LEVEL


def test_create_notification_accepts_every_type_and_ref_type_of_the_contract(stack):
    for index, type_ in enumerate(enums.NOTIFICATION_TYPE):
        ref_type = enums.NOTIFICATION_REF_TYPE[index % len(enums.NOTIFICATION_REF_TYPE)]
        assert create_notification("user-1", type_, "Titre", "Texte", ref_type, "ref-1")["type"] == type_
    for ref_type in enums.NOTIFICATION_REF_TYPE:
        assert create_notification("user-2", "APPLICATION_RECEIVED", "Titre", "Texte", ref_type,
                                   "ref-1")["refType"] == ref_type
    assert table_of("notifications").query(
        KeyConditionExpression="userId = :u",
        ExpressionAttributeValues={":u": "user-1"})["Count"] == len(enums.NOTIFICATION_TYPE)


@pytest.mark.parametrize("kwargs", [{"type": "NOPE"}, {"ref_type": "NOPE"}, {"level": "NOPE"}])
def test_create_notification_still_rejects_unknown_values(stack, kwargs):
    args = {"type": "APPLICATION_RECEIVED", "ref_type": "APPLICATION", "level": "INFO", **kwargs}
    with pytest.raises(ValueError):
        create_notification("user-1", args["type"], "T", "B", args["ref_type"], "r", args["level"])
