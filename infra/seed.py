"""Idempotent demo data (fixed random seed). User ids are Cognito subs, so they change at every deployment.

  python infra/seed.py             # create the Cognito users, then write to DynamoDB
  python infra/seed.py --dry-run   # fake subs, no AWS call at all: only prints the counts
  python infra/seed.py --demo      # no bulk users or offers: only the administrator, two named
                                   # responsables and the reference data (then scripts/demo_seed.py)

200 students, 40 companies, 30 teachers, 2 responsables, 1 admin, 120 offers,
100 generated archived subjects plus 3 fixed subjects for the similar-subject demo, and the top 5
recommendations of every student. 3 institutions, each with the structured convention template version 1
(Appendix A of docs/schema.md, Reference CONV_TEMPLATE "{etab}#v1") and its SETTINGS item
{deadline, deadlineEnabled, templateVersion = 1}. No convention is seeded: they are created through the API.
Every user has gsiAll = "ALL" (partition key of the Users.allByCreatedAt index) and authProvider PASSWORD.
Every demo person is first created in Amazon Cognito (confirmed, verified e-mail, permanent password, no
e-mail sent) through lambdas/common/cognito.py; the returned `sub` is the userId of the Users item and
the value of every attribute that points to that user (Offers.companyId, Reference EMAIL.userId).
Offers, archived subjects and every other item that is not a user keep deterministic ids.
Offers carry companyName (copied from the seeded company) and workMode (ONSITE, HYBRID, REMOTE in
turn). Some users carry a bio and links; a few students also have a skills list as always. No CV file
and no cv* attribute is seeded (a CV is uploaded through the API: Users.cvUploadedAt decides).
Institut C (ETAB3) has no responsable and its department GENIE has no specialty, so the admin
warnings can be tested: run_config_health opens INSTITUTION_WITHOUT_RESPONSABLE#ETAB3 and
DEPARTMENT_WITHOUT_SPECIALTY#ETAB3#GENIE.
All demo accounts share the password below (demo data only; it is never stored by our tables).
"""
import argparse
import json
import os
import pathlib
import random
import sys
import threading
import time
import uuid
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas"))
sys.path.insert(0, str(ROOT))  # algos/

import config as C  # noqa: E402
from common import cognito  # noqa: E402
from common.validate import normalize  # noqa: E402
from algos.recommend import top_offers  # noqa: E402

PASSWORD = "Test1234!"
COGNITO_WORKERS = 4        # small bounded concurrency: Cognito throttles the admin APIs
COGNITO_RETRIES = 6        # attempts per call on TooManyRequests (exponential backoff)
PROGRESS_EVERY = 25
NS = uuid.UUID("6f1c2f4e-0c1d-4a53-9a70-3f4f3c1b2a11")
CREATED = "2026-09-01T00:00:00Z"

ETABS = {"ETAB1": "Institut A", "ETAB2": "Institut B"}  # with users, responsable, specialties
EMPTY_ETABS = {"ETAB3": "Institut C"}  # no responsable, no user: raises the admin warnings
DEPARTMENTS = {"INFO": "Informatique", "TELECOM": "Télécommunications"}
EMPTY_DEPARTMENTS = {"ETAB3": {"GENIE": "Génie civil"}}  # no specialty
SPECIALTIES = ["Génie logiciel", "Réseaux", "Data science", "Systèmes embarqués"]
GOUVERNORATS = ["Tunis", "Sousse", "Sfax", "Monastir", "Nabeul", "Gabès", "Gafsa", "Bizerte"]
WORK_MODES = ["ONSITE", "HYBRID", "REMOTE"]
BIOS = [
    "Étudiant en dernière année, passionné par le développement logiciel et le cloud.",
    "À la recherche d'un stage de fin d'études en data ou en DevOps.",
    "Curieux et rigoureux, j'aime les projets d'équipe et les défis techniques.",
    "Intéressé par l'IoT et les systèmes embarqués, avec une première expérience en projet de groupe.",
]
SKILLS = ["python", "java", "aws", "docker", "react", "sql", "spring", "linux", "kubernetes",
          "django", "typescript", "git", "mongodb", "c++", "iot", "networking", "tensorflow",
          "pandas", "node", "angular"]
DOMAINS = ["Application web", "Pipeline de données", "Plateforme cloud", "Système embarqué",
           "Outil de supervision réseau", "Application mobile", "Moteur de recommandation",
           "Chatbot"]
SECTORS = ["de santé", "bancaire", "e-commerce", "logistique", "éducation", "agricole",
           "touristique", "industriel"]
# Fixed archived subjects: publish an offer with a similar title or description (for instance
# "Chatbot de support client") and `similar` lists them.
DEMO_SUBJECTS = [
    (2024, "Chatbot de support client",
     "Assistant conversationnel basé sur le traitement du langage naturel pour répondre aux clients",
     ["chatbot", "nlp", "python"]),
    (2023, "Plateforme e-commerce avec paiement en ligne",
     "Boutique en ligne avec panier, paiement et suivi des commandes", ["django", "python", "sql"]),
    (2025, "Supervision réseau avec alertes",
     "Tableau de bord de supervision des équipements réseau et des alertes",
     ["networking", "linux", "supervision"]),
]


def _field(key, label, type_, source, required=False, sensitive=False, **extra):
    """One template field, written the way Appendix A of docs/schema.md writes it."""
    return {"key": key, "label": label, "type": type_, "source": source, "required": required,
            "sensitive": sensitive, **extra}


def default_template():
    """Appendix A of docs/schema.md: the structured template, version 1, for every institution.

    It is the exact body of PUT /v1/templates/convention (ConventionTemplateInput): 5 required STUDENT
    and 13 required COMPANY fields. The 12 articles, the header lines, the footer metadata and the
    institution's STATIC values are placeholders that the team and each responsable replace (no legal
    text is invented here). A fresh structure at every call: nobody shares a mutable object.
    """
    return {
        "header": {"lines": [
            "République Tunisienne",
            "Ministère de l'Enseignement Supérieur et de la Recherche Scientifique",
            "[Nom de l'établissement]",
        ]},
        "title": "Convention de stage",
        "sections": [
        {"id": "etab_origine", "title": "Établissement d'origine", "fields": [
            _field("orig_name", "Établissement", "text", "STATIC",
                   value="[Nom de l'établissement]"),
            _field("orig_address", "Adresse", "text", "STATIC",
                   value="(à renseigner par le responsable)"),
            _field("orig_phone", "Téléphone", "phone", "STATIC",
                   value="(à renseigner par le responsable)"),
            _field("orig_email", "E-mail", "email", "STATIC", value="stages@etablissement.example"),
            _field("orig_representative", "Représenté par", "text", "STATIC",
                   value="(à renseigner par le responsable)"),
            _field("orig_representative_title", "En qualité de", "text", "STATIC",
                   value="(à renseigner par le responsable)"),
        ]},
        {"id": "etab_accueil", "title": "Établissement d'accueil", "fields": [
            _field("company_name", "Raison sociale", "text", "AUTO", binding="company.name"),
            _field("company_address", "Adresse", "text", "COMPANY",
                   required=True, placeholder="Rue, ville, code postal"),
            _field("company_phone", "Téléphone", "phone", "COMPANY", required=True),
            _field("company_email", "E-mail", "email", "COMPANY", required=True),
            _field("company_representative", "Représenté par", "text", "COMPANY", required=True),
            _field("company_representative_title", "En qualité de", "text", "COMPANY",
                   required=True),
        ]},
        {"id": "eleve", "title": "L'élève stagiaire", "fields": [
            _field("student_full_name", "Nom et prénom", "text", "AUTO",
                   binding="student.fullName"),
            _field("student_email", "E-mail", "email", "AUTO", binding="student.email"),
            _field("student_department", "Département", "text", "AUTO",
                   binding="student.department"),
            _field("student_specialty", "Spécialité", "text", "AUTO", binding="student.specialty"),
            _field("student_level", "Niveau d'études", "text", "STUDENT",
                   required=True, placeholder="Ex. 3e année"),
            _field("student_birth_date", "Date de naissance", "date", "STUDENT", required=True),
            _field("student_birth_place", "Lieu de naissance", "text", "STUDENT", required=True),
            _field("student_phone", "Téléphone", "phone", "STUDENT", required=True),
            _field("student_address", "Adresse", "text", "STUDENT", required=True),
            _field("student_cin", "N° de la CIN", "text", "STUDENT",
                   sensitive=True, helpText="Facultatif si vous fournissez un passeport"),
            _field("student_passport", "N° du passeport", "text", "STUDENT",
                   sensitive=True, helpText="Facultatif si vous fournissez une CIN"),
        ]},
        {"id": "encadrant", "title": "Réservé à l'encadrant en entreprise", "fields": [
            _field("supervisor_name", "Nom et prénom", "text", "COMPANY", required=True),
            _field("supervisor_title", "Fonction", "text", "COMPANY", required=True),
            _field("supervisor_email", "E-mail", "email", "COMPANY", required=True),
            _field("supervisor_phone", "Téléphone", "phone", "COMPANY", required=True),
        ]},
        {"id": "periode", "title": "Période du stage", "fields": [
            _field("start_date", "Date de début", "date", "COMPANY", required=True),
            _field("end_date", "Date de fin", "date", "COMPANY", required=True),
            _field("duration_weeks", "Durée (semaines)", "number", "AUTO",
                   binding="offer.durationWeeks"),
        ]},
        {"id": "sujet", "title": "Sujet", "fields": [
            _field("subject_title", "Titre du sujet", "text", "AUTO", binding="offer.title"),
            _field("subject_objective", "Objectif du stage", "textarea", "COMPANY", required=True),
            _field("subject_environment", "Environnement de travail", "textarea", "COMPANY",
                   required=True),
        ]},
        ],
        "articles": [
            {"id": f"art{n}", "title": f"Article {n} — [titre à remplacer]",
             "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"}
            for n in range(1, 13)
        ],
        "signatories": [
            {"role": "ETU", "label": "L'élève stagiaire",
             "hint": "Signature de l'élève"},
            {"role": "ENT", "label": "L'entreprise d'accueil",
             "hint": "Signature et cachet de l'entreprise"},
            {"role": "RESP", "label": "Le responsable de l'établissement",
             "hint": "Signature et cachet de l'établissement"},
        ],
        "footer": {
            "code": "FO-PFE-01",
            "revision": "00",
            "edition": "2026",
        },
    }


def uid(kind, i):
    """Deterministic id of an item that is not a user (offers, archived subjects)."""
    return str(uuid.uuid5(NS, f"{kind}-{i}"))


# --demo: realistic names for what stays visible in the platform (keys and ids do not change)
DEMO_PEOPLE = {"admin1": ("Sonia", "Mansouri"), "resp1": ("Hichem", "Ben Amor"),
               "resp2": ("Leïla", "Chaabane")}
DEMO_EMAILS = {"admin1": "admin1@pfe.test", "resp1": "hichem.benamor@pfe.test",
               "resp2": "leila.chaabane@pfe.test"}
DEMO_ETABS = {"ETAB1": "Institut Supérieur du Numérique de Tunis",
              "ETAB2": "Institut des Technologies Avancées du Sahel",
              "ETAB3": "École d'Ingénieurs du Cap Bon"}


def people(demo=False):
    """(seed key, e-mail) of every demo user, in creation order. The key is `<kind><n>`: admin1,
    resp1, ens3, ent1, etu36..."""
    kinds = (("admin", 1), ("resp", len(ETABS)), ("ens", 30), ("ent", 40), ("etu", 200))
    if demo:
        return list(DEMO_EMAILS.items())
    return [(f"{kind}{i}", f"{kind}{i}@pfe.test") for kind, count in kinds
            for i in range(1, count + 1)]


def fake_subs():
    """Stand-ins for the Cognito subs (dry run and tests): a stable UUID per seed key."""
    return {key: str(uuid.uuid5(NS, f"fake-sub-{key}")) for key, _ in people()}


def specialty_code(name):
    """Short specialty code stored in Users.specialty and in the last segment of the id."""
    return normalize(name).replace(" ", "-")


def demo_only(items, subs):
    """Reduce the full data set to --demo: admin and responsables, reference data, archived
    subjects. No bulk user, offer or recommendation."""
    changes = {subs[key]: {"firstName": first, "lastName": last, "email": DEMO_EMAILS[key]}
               for key, (first, last) in DEMO_PEOPLE.items()}
    items["Users"] = [{**u, **changes[u["userId"]]} for u in items["Users"]
                      if u["userId"] in changes]
    items["Offers"], items["Recommendations"] = [], []
    items["Reference"] = [
        {**r, "name": DEMO_ETABS[r["id"]]} if r["type"] == "ETAB" else r
        for r in items["Reference"] if r["type"] != "EMAIL"]
    items["Reference"] += [{"type": "EMAIL", "id": change["email"], "userId": user_id}
                           for user_id, change in changes.items()]
    return items


def build(subs=None, demo=False):
    """(items by table, accounts by role). `subs` maps a seed key (etu36, ent1, resp1...) to the
    Cognito sub of that person; without it the fake subs are used."""
    if demo:  # the full set is built first: the users left out only need placeholder ids
        subs = {**fake_subs(), **(subs or {})}
    subs = fake_subs() if subs is None else subs
    rng = random.Random(42)
    etab_ids = list(ETABS)
    items = {name: [] for name in C.TABLES}
    accounts = {}

    def user(kind, i, role, **extra):
        email = f"{kind}{i}@pfe.test"
        item = {"userId": subs[f"{kind}{i}"], "email": email, "authProvider": "PASSWORD",
                "role": role, "createdAt": CREATED, "gsiAll": "ALL", **extra}
        items["Users"].append(item)
        items["Reference"].append({"type": "EMAIL", "id": email, "userId": item["userId"]})
        accounts.setdefault(role, email)
        return item

    user("admin", 1, "ADM", firstName="Admin", lastName="Demo",
         bio="Administrateur de la plateforme PFE Connect.")
    for n, etab in enumerate(etab_ids, 1):
        user("resp", n, "RESP", etab=etab, firstName="Responsable", lastName=f"{n}",
             **({"bio": "Responsable des stages de l'établissement."} if n == 1 else {}))
    for i in range(1, 31):
        extra = {"bio": "Enseignant encadrant en génie logiciel.",
                 "links": {"linkedin": f"https://www.linkedin.com/in/enseignant-{i}"}} if i <= 2 else {}
        user("ens", i, "ENS", etab=etab_ids[i % 2], firstName="Enseignant", lastName=f"{i}",
             expertise=set(rng.sample(SKILLS, 3)), **extra)
    companies = [user("ent", i, "ENT", companyName=f"Entreprise {i}", lastName=f"{i}",
                      **({"bio": f"Entreprise {i}, acteur du numérique en Tunisie.",
                          "links": {"portfolio": f"https://entreprise{i}.example.com"}}
                         if i <= 3 else {}))
                 for i in range(1, 41)]
    for i in range(1, 201):
        etab = etab_ids[i % 2]
        extra = {}
        if i % 10 == 0:  # 20 students with a bio and links (no CV: uploaded through the API)
            extra["bio"] = BIOS[(i // 10) % len(BIOS)]
            extra["links"] = {"linkedin": f"https://www.linkedin.com/in/etudiant-{i}",
                              "github": f"https://github.com/etudiant-{i}"}
            if i % 20 == 0:
                extra["links"]["portfolio"] = f"https://etudiant{i}.example.com"
        user("etu", i, "ETU", etab=etab, firstName="Etudiant", lastName=f"{i}",
             department=rng.choice(list(DEPARTMENTS)),
             specialty=specialty_code(rng.choice(SPECIALTIES)),
             skills={normalize(s) for s in rng.sample(SKILLS, rng.randint(3, 5))},
             gouvernorat=rng.choice(GOUVERNORATS), activeCount=0, sansStageEtab=etab, **extra)

    for n in range(120):
        company = companies[n % 40]
        gouv = rng.choice(GOUVERNORATS)
        created = f"2026-09-{rng.randint(1, 28):02d}T{rng.randint(8, 18):02d}:00:00Z"
        skills = rng.sample(SKILLS, rng.randint(3, 5))
        items["Offers"].append({
            "offerId": uid("offer", n), "companyId": company["userId"],
            "title": f"{rng.choice(DOMAINS)} {rng.choice(SECTORS)}",
            "description": f"Stage de fin d'études autour de {', '.join(skills)}.",
            "keywords": set(skills[:3]), "skills": set(skills), "gouvernorat": gouv,
            "companyName": company["companyName"], "workMode": WORK_MODES[n % len(WORK_MODES)],
            "durationWeeks": rng.choice([12, 16, 20]), "status": "OPEN",
            "gouvernoratCreatedAt": f"{gouv}#{created}",
            "similar": [], "createdAt": created})

    for year in range(2021, 2026):
        for n in range(20):
            title = f"{rng.choice(DOMAINS)} {rng.choice(SECTORS)}"
            tokens = {normalize(w) for w in title.split()} | {rng.choice(SKILLS)}
            items["SubjectsArchive"].append({
                "year": year, "subjectId": uid("subject", f"{year}-{n}"),
                "title": title, "tokens": tokens, "keywords": tokens})

    for n, (year, title, description, keywords) in enumerate(DEMO_SUBJECTS, 1):
        words = {normalize(k) for k in keywords}
        items["SubjectsArchive"].append({
            "year": year, "subjectId": uid("subject", f"demo-{n}"), "title": title,
            "description": description, "tokens": words, "keywords": words})

    # top 5 of every student, as the recommender Lambda would store them after a profile update
    students = [u for u in items["Users"] if u["role"] == "ETU"]
    for student in students:
        for rec in top_offers(student, items["Offers"]):
            items["Recommendations"].append({
                "studentId": student["userId"], "rank": rec["rank"], "offerId": rec["offerId"],
                "score": Decimal(str(rec["score"])), "computedAt": CREATED})

    for etab, name in {**ETABS, **EMPTY_ETABS}.items():
        items["Reference"] += [
            {"type": "ETAB", "id": etab, "name": name},
            {"type": "CONV_TEMPLATE", "id": f"{etab}#v1", "version": 1,
             "structure": default_template(), "createdAt": CREATED},
            {"type": "SETTINGS", "id": etab, "deadline": "2027-02-15",
             "deadlineEnabled": True, "templateVersion": 1},
        ]
    # DEPARTMENT id = {etabId}#{deptId}; SPECIALTY id = {departmentId}#{specialtyCode} (schema 4.12)
    for etab in ETABS:
        for dept, dept_name in DEPARTMENTS.items():
            items["Reference"].append(
                {"type": "DEPARTMENT", "id": f"{etab}#{dept}", "name": dept_name})
            for spec in SPECIALTIES:
                items["Reference"].append(
                    {"type": "SPECIALTY", "id": f"{etab}#{dept}#{specialty_code(spec)}",
                     "name": spec})
    for etab, depts in EMPTY_DEPARTMENTS.items():
        for dept, dept_name in depts.items():
            items["Reference"].append(
                {"type": "DEPARTMENT", "id": f"{etab}#{dept}", "name": dept_name})
    return (demo_only(items, subs) if demo else items), accounts


# ------------------------------------------------------------------ Cognito users
def load_cognito_env(outputs=None):
    """COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID from the environment, else from infra/outputs.json
    (written by deploy.py)."""
    if os.environ.get("COGNITO_USER_POOL_ID") and os.environ.get("COGNITO_CLIENT_ID"):
        return
    path = outputs or ROOT / "infra" / "outputs.json"
    data = json.loads(path.read_text()).get("cognito", {}) if path.exists() else {}
    if not (data.get("userPoolId") and data.get("clientId")):
        raise SystemExit("No Cognito user pool: run `python infra/deploy.py` first.")
    os.environ.setdefault("COGNITO_USER_POOL_ID", data["userPoolId"])
    os.environ.setdefault("COGNITO_CLIENT_ID", data["clientId"])


def _with_backoff(fn, sleep, attempts=COGNITO_RETRIES):
    delay = 0.5
    for attempt in range(attempts):
        try:
            return fn()
        except cognito.TooManyRequests:
            if attempt == attempts - 1:
                raise
            sleep(delay)
            delay = min(delay * 2, 16)


def ensure_cognito_user(adapter, email, sleep=time.sleep):
    """The sub of the confirmed demo user: looked up when it exists, created otherwise. A user stuck
    in another state (an interrupted earlier run) is deleted and created again."""
    existing = _with_backoff(lambda: adapter.admin_get_user(email), sleep)
    if existing and existing["status"] == "CONFIRMED" and existing.get("sub"):
        return existing["sub"]
    if existing:
        _with_backoff(lambda: adapter.admin_delete_user(email), sleep)
    return _with_backoff(lambda: adapter.admin_create_confirmed_user(email, PASSWORD), sleep)


def create_cognito_users(adapter, accounts=None, sleep=time.sleep, workers=COGNITO_WORKERS,
                         log=print):
    """seed key -> sub for every demo person. Idempotent, bounded concurrency, backoff on throttling,
    progress every 25 users."""
    accounts = people() if accounts is None else accounts
    subs, done, lock = {}, [0], threading.Lock()

    def one(entry):
        key, email = entry
        sub = ensure_cognito_user(adapter, email, sleep)
        with lock:
            subs[key] = sub
            done[0] += 1
            if done[0] % PROGRESS_EVERY == 0 or done[0] == len(accounts):
                log(f"  Cognito users: {done[0]}/{len(accounts)}")
        return sub

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, accounts))
    return {key: subs[key] for key, _ in accounts}


def print_accounts(accounts, demo=False):
    print(f"\nDemo accounts (password: {PASSWORD})")
    if demo:
        for key, email in people(demo=True):
            print(f"  {key:6} {email}")
        print("\nNext: python scripts/demo_seed.py")
        return
    for role, email in accounts.items():
        print(f"  {role:5} {email}")
    print("  also: etu36@pfe.test, ent1@pfe.test, resp1@pfe.test, admin1@pfe.test")
    print("\nNOTE: user ids are Cognito subs, so they change at every deployment (teardown, deploy, "
          "seed again gives new ids).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="fake subs, no AWS call: only print the counts")
    parser.add_argument("--demo", action="store_true",
                        help="no bulk users or offers (for scripts/demo_seed.py)")
    args = parser.parse_args()
    if args.dry_run:
        subs = fake_subs()
    else:
        load_cognito_env()
        print("Creating the Cognito users (confirmed, no e-mail sent)")
        subs = create_cognito_users(cognito.CognitoAdapter(),
                                    accounts=people(args.demo) if args.demo else None)
    items, accounts = build(subs, demo=args.demo)
    for table_name, rows in items.items():
        if rows:
            print(f"{table_name:16} {len(rows)}")
    if not args.dry_run:
        import boto3
        ddb = boto3.resource("dynamodb", region_name=C.REGION)
        for table_name, rows in items.items():
            if rows:
                with ddb.Table(C.table_name(table_name)).batch_writer() as batch:
                    for row in rows:
                        batch.put_item(Item=row)
        print("Seeded.")
    print("\nAdmin warnings to expect after run_config_health (2 issues, 1 notification each per admin):")
    print("  INSTITUTION_WITHOUT_RESPONSABLE#ETAB3")
    print("  DEPARTMENT_WITHOUT_SPECIALTY#ETAB3#GENIE")
    print("\nREMINDER: the Users table gained 2 GSIs (byRole, allByCreatedAt) and gsiAll, Reports gained "
          "byCompany and byTeacher, and the four Conventions indexes now project INCLUDE: "
          "existing tables need teardown, deploy, seed.")
    print_accounts(accounts, demo=args.demo)