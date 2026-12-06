"""DynamoDB reads shared by `applications` (Confirm) and `conventions` (template, later operations).

The pure document logic lives in convention_doc.py; this module only reads Reference.
"""
from .db import table
from .users import plain


def current_template(etab):
    """The institution's current template as {etab, version, createdAt, header, title, sections,
    articles, signatories, footer} (the shape of ConventionTemplate and of a convention's
    templateSnapshot), or None when it has none.

    Reference GetItem SETTINGS -> templateVersion -> Reference GetItem CONV_TEMPLATE `{etab}#v{n}`
    (schema 4.12). The current version is never found by sorting ids (v10 sorts before v2).
    """
    if not etab:
        return None
    ref = table("reference")
    settings = ref.get_item(Key={"type": "SETTINGS", "id": etab}, ConsistentRead=True).get("Item")
    if not settings or settings.get("templateVersion") is None:
        return None
    version = int(settings["templateVersion"])
    item = ref.get_item(Key={"type": "CONV_TEMPLATE", "id": f"{etab}#v{version}"},
                        ConsistentRead=True).get("Item")
    if not item or not item.get("structure"):
        return None
    return {"etab": etab, "version": int(item.get("version", version)),
            "createdAt": item.get("createdAt", ""), **plain(item["structure"])}
