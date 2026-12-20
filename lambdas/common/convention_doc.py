"""Structured convention document: AUTO values, hashed document, validation, completion, hash.

Pure functions, standard library only, no AWS. Shared by `applications` (Confirm) and `conventions`
(fields, template, and the later sign / correct / resubmit operations). The canonical serialization
is the one of docs/schema.md section 11: a Python backend and a JavaScript frontend must produce the
same 64 hex characters for the same document.
"""
import datetime
import hashlib
import json
import re
import unicodedata
from decimal import Decimal

from .enums import (AUTO_BINDING, SIGNATORY_ROLE, TEMPLATE_FIELD_SOURCE, TEMPLATE_FIELD_TYPE)

# --------------------------------------------------------------------------- limits (schema 9, point 30)
MAX_VALUE_LENGTH = 2000       # a party value (PUT /fields)
MAX_STATIC_LENGTH = 5000      # a STATIC value in the template
MAX_ARTICLE_LENGTH = 20000
MAX_TEMPLATE_BYTES = 100 * 1024
MAX_TEMPLATE_FIELDS = 80
MAX_VALUES_BYTES = 100 * 1024

# Trim set of schema 11.2: neither str.strip() nor trim() as is (they differ on U+0085, U+001C..1F).
WS = ("\t\n\u000b\u000c\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008"
      "\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff")
_SURROGATE = re.compile("[\ud800-\udfff]")
_KEY = re.compile(r"^[A-Za-z0-9_]+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EMAIL = re.compile(r"^[^\s@]+@[^\s@.]+(\.[^\s@.]+)+$")
_PHONE = re.compile(r"^\+?[0-9 .\-()]+$")
_NUMBER = re.compile(r"^-?\d+([.,]\d+)?$")
_CONTROL = re.compile("[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]")

TEMPLATE_KEYS = ("header", "title", "sections", "articles", "signatories", "footer")


# ------------------------------------------------------------------------------------ strings
def norm(value):
    """Schema 11.2: NFC, line endings to \\n, trim of the explicit set. None reads as ''."""
    text = unicodedata.normalize("NFC", "" if value is None else value)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip(WS)


def has_lone_surrogate(value):
    """True when a str holds a UTF-16 surrogate code point (a lone one: a pair is one code point)."""
    return bool(_SURROGATE.search(value))


def _plain(value):
    """Decimal (DynamoDB numbers) to int, recursively, so the JSON is the one of the contract."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _canon(value):
    if value is None:  # a missing string is "" (schema 11.1); build_document never produces None
        return ""
    if isinstance(value, str):
        return norm(value)
    if isinstance(value, list):
        return [_canon(v) for v in value]
    if isinstance(value, dict):
        return {k: _canon(v) for k, v in value.items()}
    return value  # int (templateVersion) and bool are the only non-string values


def canonicalize(document):
    """The canonical string that is hashed (schema 11.3): sorted keys at every level, no whitespace,
    raw non-ASCII, every string normalized, array order preserved."""
    return json.dumps(_canon(_plain(document)), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def document_hash(document):
    """SHA-256 of the UTF-8 bytes of canonicalize(document), 64 lowercase hex characters."""
    return hashlib.sha256(canonicalize(document).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------- AUTO values
def _text(value):
    return "" if value is None else str(value)


def _number_text(value):
    value = _plain(value)
    if value is None or value == "":
        return ""
    if isinstance(value, float) and value == int(value):
        value = int(value)
    return str(value)


def _full_name(user):
    return " ".join(p for p in (_text(user.get("firstName")).strip(),
                                _text(user.get("lastName")).strip()) if p)


def resolve_auto(binding, ctx):
    """Display value (a string) of one AutoBinding, resolved once at confirmation (schema 9, point 27).

    ctx = {"student": Users item, "company": Users item, "offer": Offers item,
           "institutionName": str, "departmentName": str, "specialtyName": str}
    department, specialty and institution are the NAMES read from Reference (the caller falls back to
    the short code when the reference item is missing); offer.workMode is the enum code, ONSITE for a
    legacy offer without it. A missing source gives "".
    """
    student, company, offer = ctx.get("student") or {}, ctx.get("company") or {}, ctx.get("offer") or {}
    if binding == "student.fullName":
        value = _full_name(student)
    elif binding == "student.firstName":
        value = student.get("firstName")
    elif binding == "student.lastName":
        value = student.get("lastName")
    elif binding == "student.email":
        value = student.get("email")
    elif binding == "student.specialty":
        value = ctx.get("specialtyName") or student.get("specialty")
    elif binding == "student.department":
        value = ctx.get("departmentName") or student.get("department")
    elif binding == "student.gouvernorat":
        value = student.get("gouvernorat")
    elif binding == "institution.name":
        value = ctx.get("institutionName")
    elif binding == "company.name":
        value = company.get("companyName") or offer.get("companyName")
    elif binding == "company.contactName":
        value = _full_name(company)
    elif binding == "company.email":
        value = company.get("email")
    elif binding == "offer.title":
        value = offer.get("title")
    elif binding == "offer.durationWeeks":
        return norm(_number_text(offer.get("durationWeeks")))
    elif binding == "offer.gouvernorat":
        value = offer.get("gouvernorat")
    elif binding == "offer.workMode":
        value = offer.get("workMode") or "ONSITE"
    else:
        raise ValueError(f"Unknown AUTO binding: {binding}")
    return norm(_text(value))


def resolve_auto_values(snapshot, ctx):
    """{key: value} of every AUTO field of the snapshot. Empty values are left out (a missing key
    means empty), so the `values` map of a new convention holds no party key and no empty string."""
    out = {}
    for field in iter_fields(snapshot):
        if field.get("source") == "AUTO":
            value = resolve_auto(field.get("binding"), ctx)
            if value:
                out[field["key"]] = value
    return out


# ------------------------------------------------------------------------------ the document
def iter_fields(snapshot):
    for section in snapshot.get("sections") or []:
        for field in section.get("fields") or []:
            yield field


def build_document(snapshot, values):
    """The object that is hashed (schema 11.1), from a templateSnapshot and the `values` map.

    `value` is the snapshot value for STATIC and values[key] for AUTO, STUDENT and COMPANY; every
    missing string is "". binding, required, sensitive, placeholder, helpText and the snapshot's
    etab, version and createdAt are not part of the document (the version is `templateVersion`).
    """
    values = values or {}
    snapshot = _plain(snapshot)
    header = snapshot.get("header") or {}
    sections = []
    for section in snapshot.get("sections") or []:
        fields = []
        for field in section.get("fields") or []:
            source = field.get("source")
            value = field.get("value") if source == "STATIC" else values.get(field.get("key"))
            fields.append({"key": field.get("key", ""), "label": field.get("label", ""),
                           "type": field.get("type", ""), "source": source or "",
                           "value": "" if value is None else value})
        sections.append({"id": section.get("id", ""), "title": section.get("title", ""),
                         "fields": fields})
    footer = snapshot.get("footer") or {}
    return {
        "templateVersion": int(snapshot.get("version", 0)),
        "header": {"lines": list(header.get("lines") or []), "logoKey": header.get("logoKey") or ""},
        "title": snapshot.get("title", ""),
        "sections": sections,
        "articles": [{"id": a.get("id", ""), "title": a.get("title", ""), "text": a.get("text", "")}
                     for a in snapshot.get("articles") or []],
        "signatories": [{"role": s.get("role", ""), "label": s.get("label", ""),
                         "hint": s.get("hint") or ""} for s in snapshot.get("signatories") or []],
        "footer": {"code": footer.get("code", ""), "revision": footer.get("revision", ""),
                   "edition": footer.get("edition", "")},
    }


def hash_convention(snapshot, values):
    """documentHash of a convention: build_document then document_hash."""
    return document_hash(build_document(snapshot, values))


# -------------------------------------------------------------------------------- completion
def compute_completion(snapshot, values):
    """{student: {done, total}, company: {done, total}, complete}: REQUIRED STUDENT and COMPANY
    fields only. done = non-empty value. complete = both parties are done."""
    values = values or {}
    counts = {"STUDENT": [0, 0], "COMPANY": [0, 0]}
    for field in iter_fields(snapshot):
        source = field.get("source")
        if source in counts and field.get("required"):
            counts[source][1] += 1
            if norm(values.get(field.get("key"))) != "":
                counts[source][0] += 1
    out = {"student": {"done": counts["STUDENT"][0], "total": counts["STUDENT"][1]},
           "company": {"done": counts["COMPANY"][0], "total": counts["COMPANY"][1]}}
    out["complete"] = (out["student"]["done"] == out["student"]["total"]
                       and out["company"]["done"] == out["company"]["total"])
    return out


def missing_required(snapshot, values, sources=("STUDENT", "COMPANY")):
    """Labels (never values) of the required fields of the given sources that are still empty."""
    values = values or {}
    return [field.get("label", field.get("key"))
            for field in iter_fields(snapshot)
            if field.get("source") in sources and field.get("required")
            and norm(values.get(field.get("key"))) == ""]


# ------------------------------------------------------------------------------ field values
def validate_field(field, value):
    """French error message for `value` against the type of `field`, or None when it is valid.

    The empty string is always valid (it clears the value; a required field only matters for
    completion). Lone surrogates and values over 2000 characters are refused for every type.
    """
    if not isinstance(value, str):
        return "La valeur doit être une chaîne de caractères"
    if has_lone_surrogate(value):
        return "Caractère non valide dans la valeur"
    text = norm(value)
    if text == "":
        return None
    if len(text) > MAX_VALUE_LENGTH:
        return f"Valeur trop longue ({MAX_VALUE_LENGTH} caractères maximum)"
    ftype = field.get("type")
    if ftype == "textarea":
        if _CONTROL.search(text):
            return "La valeur contient des caractères non autorisés"
        return None
    if "\n" in text or _CONTROL.search(text):
        return "Cette valeur ne doit pas contenir de retour à la ligne"
    if ftype == "text":
        return None
    if ftype == "email":
        return None if len(text) <= 254 and _EMAIL.match(text) else "Adresse e-mail invalide"
    if ftype == "phone":
        digits = re.sub(r"\D", "", text)
        ok = _PHONE.match(text) and 8 <= len(digits) <= 15
        return None if ok else "Numéro de téléphone invalide"
    if ftype == "date":
        if not _DATE.match(text):
            return "Date invalide (AAAA-MM-JJ)"
        try:
            datetime.date(int(text[:4]), int(text[5:7]), int(text[8:10]))
        except ValueError:
            return "Date invalide (AAAA-MM-JJ)"
        return None
    if ftype == "number":
        return None if len(text) <= 30 and _NUMBER.match(text) else "Nombre invalide"
    return "Type de champ inconnu"


# --------------------------------------------------------------------------------- template
def _is_str(value):
    return isinstance(value, str)


def _check_text(errors, path, value, label, max_len=None, required=True):
    """A string field: type, lone surrogate, non-empty after trim when required, max length (None:
    the contract sets none, only the 100 KB limit of the whole template applies)."""
    if not _is_str(value):
        errors[path] = f"{label}: texte attendu"
        return False
    if has_lone_surrogate(value):
        errors[path] = f"{label}: caractère non valide"
        return False
    if required and norm(value) == "":
        errors[path] = f"{label} obligatoire"
        return False
    if max_len is not None and len(value) > max_len:
        errors[path] = f"{label}: {max_len} caractères maximum"
        return False
    return True


def _check_unknown(errors, path, obj, allowed):
    for key in obj:
        if key not in allowed:
            errors[f"{path}.{key}" if path else key] = "Champ inconnu"


def validate_template(template):
    """Rules of PUT /v1/templates/convention. Returns {path: French message}, empty when valid.

    Paths look like `title`, `sections.1.fields.3.label`, `articles.0.title`, `signatories`.
    Checks: unknown properties, title, header, footer, sections (at least one, at least one field each),
    field key (pattern, unique in the whole template), label, type, source, STATIC value (mandatory,
    forbidden elsewhere), AUTO binding (valid, forbidden elsewhere), at least one STUDENT and one COMPANY
    field, unique section and article ids, articles with a title, signatories exactly ETU, ENT, RESP in
    that order, 80 fields and 100 KB at most, no lone surrogate.
    """
    errors = {}
    if not isinstance(template, dict):
        return {"template": "Objet attendu"}
    _check_unknown(errors, "", template, TEMPLATE_KEYS)
    for key in TEMPLATE_KEYS:
        if key not in template:
            errors[key] = "Champ obligatoire"

    if "title" in template:
        _check_text(errors, "title", template["title"], "Titre")

    header = template.get("header")
    if "header" in template:
        if not isinstance(header, dict):
            errors["header"] = "Objet attendu"
        else:
            _check_unknown(errors, "header", header, ("lines", "logoKey"))
            lines = header.get("lines")
            if not isinstance(lines, list):
                errors["header.lines"] = "Liste attendue"
            else:
                for i, line in enumerate(lines):
                    _check_text(errors, f"header.lines.{i}", line, "Ligne d'en-tête",
                                required=False)
            if "logoKey" in header:
                _check_text(errors, "header.logoKey", header["logoKey"], "Clé du logo",
                            required=False)

    footer = template.get("footer")
    if "footer" in template:
        if not isinstance(footer, dict):
            errors["footer"] = "Objet attendu"
        else:
            _check_unknown(errors, "footer", footer, ("code", "revision", "edition"))
            for key in ("code", "revision", "edition"):
                if key not in footer:
                    errors[f"footer.{key}"] = "Champ obligatoire"
                else:
                    _check_text(errors, f"footer.{key}", footer[key], "Pied de page",
                                required=False)

    _validate_sections(errors, template.get("sections"), "sections" in template)
    _validate_articles(errors, template.get("articles"), "articles" in template)
    _validate_signatories(errors, template.get("signatories"), "signatories" in template)

    if not errors:
        size = len(json.dumps(template, ensure_ascii=False).encode("utf-8"))
        if size > MAX_TEMPLATE_BYTES:
            errors["template"] = f"Modèle trop volumineux ({MAX_TEMPLATE_BYTES // 1024} Ko maximum)"
    return errors


def _validate_sections(errors, sections, present):
    if not present:
        return
    if not isinstance(sections, list) or not sections:
        errors["sections"] = "Au moins une section est obligatoire"
        return
    seen_ids, seen_keys, total, sources = set(), set(), 0, set()
    for i, section in enumerate(sections):
        base = f"sections.{i}"
        if not isinstance(section, dict):
            errors[base] = "Objet attendu"
            continue
        _check_unknown(errors, base, section, ("id", "title", "fields"))
        if _check_text(errors, f"{base}.id", section.get("id"), "Identifiant de section", 64):
            if section["id"] in seen_ids:
                errors[f"{base}.id"] = "Identifiant de section en double"
            seen_ids.add(section["id"])
        _check_text(errors, f"{base}.title", section.get("title"), "Titre de section")
        fields = section.get("fields")
        if not isinstance(fields, list) or not fields:
            errors[f"{base}.fields"] = "Au moins un champ est obligatoire dans la section"
            continue
        for j, field in enumerate(fields):
            total += 1
            source = _validate_field_definition(errors, f"{base}.fields.{j}", field, seen_keys)
            if source:
                sources.add(source)
    if total > MAX_TEMPLATE_FIELDS:
        errors["template"] = f"Trop de champs ({MAX_TEMPLATE_FIELDS} maximum)"
    if not {"STUDENT", "COMPANY"} <= sources:
        errors["sections"] = ("Le modèle doit contenir au moins un champ STUDENT "
                              "et un champ COMPANY")


def _validate_field_definition(errors, base, field, seen_keys):
    """Validates one field; returns its source when the source itself is valid."""
    if not isinstance(field, dict):
        errors[base] = "Objet attendu"
        return None
    _check_unknown(errors, base, field, ("key", "label", "type", "source", "value", "binding",
                                         "required", "sensitive", "placeholder", "helpText"))
    key = field.get("key")
    if not _is_str(key) or not _KEY.match(key) or not 1 <= len(key) <= 64:
        errors[f"{base}.key"] = "Clé invalide (lettres, chiffres et _, 64 caractères maximum)"
    elif key in seen_keys:
        errors[f"{base}.key"] = "Clé en double"
    else:
        seen_keys.add(key)
    _check_text(errors, f"{base}.label", field.get("label"), "Libellé", 200)
    if field.get("type") not in TEMPLATE_FIELD_TYPE:
        errors[f"{base}.type"] = f"Type invalide ({', '.join(TEMPLATE_FIELD_TYPE)})"
    source = field.get("source")
    if source not in TEMPLATE_FIELD_SOURCE:
        errors[f"{base}.source"] = f"Source invalide ({', '.join(TEMPLATE_FIELD_SOURCE)})"
        source = None
    if source == "STATIC":
        _check_text(errors, f"{base}.value", field.get("value"), "Valeur", MAX_STATIC_LENGTH)
    elif "value" in field:
        errors[f"{base}.value"] = "Une valeur n'est autorisée que pour un champ STATIC"
    if source == "AUTO":
        if field.get("binding") not in AUTO_BINDING:
            errors[f"{base}.binding"] = "Liaison AUTO invalide"
    elif "binding" in field:
        errors[f"{base}.binding"] = "Une liaison n'est autorisée que pour un champ AUTO"
    for flag in ("required", "sensitive"):
        if flag in field and not isinstance(field[flag], bool):
            errors[f"{base}.{flag}"] = "Booléen attendu"
    for name, limit in (("placeholder", 200), ("helpText", 500)):
        if name in field:
            _check_text(errors, f"{base}.{name}", field[name], name, limit, required=False)
    return source


def _validate_articles(errors, articles, present):
    if not present:
        return
    if not isinstance(articles, list):
        errors["articles"] = "Liste attendue"
        return
    seen = set()
    for i, article in enumerate(articles):
        base = f"articles.{i}"
        if not isinstance(article, dict):
            errors[base] = "Objet attendu"
            continue
        _check_unknown(errors, base, article, ("id", "title", "text"))
        if _check_text(errors, f"{base}.id", article.get("id"), "Identifiant d'article", 64):
            if article["id"] in seen:
                errors[f"{base}.id"] = "Identifiant d'article en double"
            seen.add(article["id"])
        if not _is_str(article.get("title")) or norm(article.get("title")) == "":
            errors[f"{base}.title"] = "Titre d'article obligatoire"
        else:
            _check_text(errors, f"{base}.title", article["title"], "Titre d'article")
        if "text" not in article:
            errors[f"{base}.text"] = "Texte obligatoire"
        else:
            _check_text(errors, f"{base}.text", article["text"], "Texte d'article",
                        MAX_ARTICLE_LENGTH, required=False)


def _validate_signatories(errors, signatories, present):
    if not present:
        return
    if not isinstance(signatories, list) or len(signatories) != len(SIGNATORY_ROLE):
        errors["signatories"] = "Trois signataires attendus : ETU, ENT, RESP (dans cet ordre)"
        return
    for i, signatory in enumerate(signatories):
        base = f"signatories.{i}"
        if not isinstance(signatory, dict):
            errors[base] = "Objet attendu"
            continue
        _check_unknown(errors, base, signatory, ("role", "label", "hint"))
        if signatory.get("role") != SIGNATORY_ROLE[i]:
            errors[f"{base}.role"] = (
                "Trois signataires attendus : ETU, ENT, RESP (dans cet ordre)")
        _check_text(errors, f"{base}.label", signatory.get("label"), "Libellé")
        if "hint" in signatory:
            _check_text(errors, f"{base}.hint", signatory["hint"], "Indication",
                        required=False)


# ------------------------------------------------------------------------ correction (PUT /{id})
def validate_static_value(value):
    """French message when `value` is not an acceptable STATIC value (a non-empty string of at most
    5000 characters, no lone surrogate: same rule as the template), else None."""
    errors = {}
    _check_text(errors, "value", value, "Valeur", MAX_STATIC_LENGTH)
    return errors.get("value")


def validate_articles(articles):
    """Rules of the articles of a template, for the correction of a convention: {path: message}."""
    errors = {}
    _validate_articles(errors, articles, True)
    return errors
