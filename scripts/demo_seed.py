#!/usr/bin/env python3
"""Fill the platform with a believable demo, through the public API. All content is fictional.

    python infra/seed.py --demo
    python scripts/demo_seed.py

Creates 3 company accounts with 3 offers each, 4 teachers and 10 students (admin API), completes their
profiles and CVs, then walks their applications through the workflow. Standard library only; the API
URL comes from infra/outputs.json. Safe to run again: every step reads the current state first and
only does what is missing; what went further during a demo is left as is. Stops at the first
unexpected error. Tokens stay in memory and are never printed.
"""
import datetime
import json
import pathlib
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid

OUTPUTS = pathlib.Path(__file__).resolve().parent.parent / "infra" / "outputs.json"
PASSWORD = "Test1234!"  # shared password of the demo accounts (same as infra/seed.py)
ADMIN, RESP = "admin1@pfe.test", "hichem.benamor@pfe.test"  # seeded by infra/seed.py --demo
DOMAIN = "pfe.test"

LOGIN_SPACING = 0.6      # auth routes: burst 5, 2 requests per second
MAX_ATTEMPTS = 7         # on 429 only
INGEST_TIMEOUT = 180
INGEST_POLL = 3
NOTIFICATION_TIMEOUT = 150  # supervision, journal and report notifications are asynchronous

SUPERVISED = ("ACCEPTED", "ASSIGNED")


def mail(first, last):
    """amira.bensalah@pfe.test: no accents, no spaces."""
    plain = unicodedata.normalize("NFKD", f"{first}.{last}").encode("ascii", "ignore").decode()
    return f"{plain.replace(' ', '').lower()}@{DOMAIN}"


def person(first, last, **extra):
    return {"firstName": first, "lastName": last, "email": mail(first, last), **extra}


def company(name, first, last):
    """Real company name, fictional account: invented contact, no logo, no link."""
    return person(first, last, companyName=name, links={},
                  bio="Compte de démonstration. Contact, offres et données fictifs.")


def teacher(first, last, expertise, bio):
    return person(first, last, expertise=expertise, bio=bio, links={
        "linkedin": f"https://www.linkedin.com/in/{first}-{last}-demo-pfe".lower()})


def student(first, last, department, specialty, gouvernorat, skills, bio):
    handle = f"{first}-{last}-demo-pfe".lower().replace(" ", "")
    return person(first, last, department=department, specialty=specialty,
                  gouvernorat=gouvernorat, skills=skills, bio=bio, links={
                      "linkedin": f"https://www.linkedin.com/in/{handle}",
                      "github": f"https://github.com/{handle}"})


COMPANIES = {
    "actia": company("Actia", "Amira", "Zouari"),
    "sagemcom": company("Sagemcom", "Fares", "Belhadj"),
    "telnet": company("Telnet", "Hela", "Ayadi"),
}
TEACHERS = {
    "karim": teacher("Karim", "Bouazizi", ["aws", "docker", "linux"],
                     "Maître assistant, spécialiste du cloud et de l'administration système."),
    "olfa": teacher("Olfa", "Ksontini", ["java", "react", "sql"],
                    "Enseignante en génie logiciel, encadre des projets web et mobiles."),
    "walid": teacher("Walid", "Hamdi", ["python", "tensorflow", "pandas"],
                     "Enseignant-chercheur en apprentissage automatique."),
    "amel": teacher("Amel", "Rekik", ["iot", "networking", "c++"],
                    "Enseignante en réseaux et systèmes embarqués."),
}
STUDENTS = {
    "yassine": student("Yassine", "Trabelsi", "INFO", "genie-logiciel", "Tunis",
                       ["react", "node", "sql"], "Passionné de développement web."),
    "mariem": student("Mariem", "Gharbi", "INFO", "data-science", "Sousse",
                      ["python", "pandas", "sql"], "Je veux transformer les données en décisions."),
    "ahmed": student("Ahmed", "Jebali", "INFO", None, "Sfax",
                     ["aws", "docker", "linux"], "Attiré par l'automatisation et le cloud."),
    "nour": student("Nour", "Haddad", "INFO", "genie-logiciel", "Tunis",
                    ["typescript", "react", "git"], "J'aime concevoir des applications utiles."),
    "skander": student("Skander", "Mejri", "TELECOM", "reseaux", "Bizerte",
                       ["networking", "linux", "python"], "Intéressé par la supervision réseau."),
    "ines": student("Ines", "Karray", "INFO", "data-science", "Sfax",
                    ["python", "tensorflow", "sql"], "Curieuse de tout ce qui touche à l'IA."),
    "aziz": student("Aziz", "Ben Salah", "TELECOM", "systemes-embarques", "Monastir",
                    ["c++", "iot", "linux"], "Bricoleur d'objets connectés depuis le lycée."),
    "rania": student("Rania", "Sfar", "INFO", "genie-logiciel", "Nabeul",
                     ["java", "spring", "sql"], "Développeuse back-end en devenir."),
    "mehdi": student("Mehdi", "Chtourou", "TELECOM", "reseaux", "Gabès",
                     ["networking", "docker", "git"], "Je prépare une carrière dans les réseaux."),
    "salma": student("Salma", "Dridi", "INFO", "genie-logiciel", "Tunis",
                     ["react", "django", "python"], "Orientée produit et expérience utilisateur."),
}
PEOPLE = {**COMPANIES, **TEACHERS, **STUDENTS}

# key: (company, title, description, gouvernorat, weeks, work mode, skills, final status)
OFFERS = {
    "suivi": ("actia", "Portail client de suivi des livraisons",
              "Développer le portail web permettant aux clients de suivre leurs colis en temps réel.",
              "Tunis", 16, "HYBRID", ["react", "node", "sql"], "OPEN"),
    "devops": ("actia", "Chaîne de déploiement continu sur AWS",
               "Automatiser les tests et les mises en production des services de l'équipe.",
               "Tunis", 20, "ONSITE", ["aws", "docker", "linux"], "OPEN"),
    "mobile": ("actia", "Application mobile des livreurs",
               "Concevoir l'application des tournées : itinéraire, preuve de livraison, mode hors ligne.",
               "Ariana", 16, "HYBRID", ["typescript", "react", "git"], "FILLED"),
    "ventes": ("sagemcom", "Tableau de bord de prévision des ventes",
               "Construire un pipeline de données et un tableau de bord de prévision pour la grande distribution.",
               "Sousse", 16, "HYBRID", ["python", "pandas", "sql"], "OPEN"),
    "anomalies": ("sagemcom", "Détection d'anomalies sur les journaux réseau",
                  "Repérer les comportements anormaux à partir des journaux des équipements.",
                  "Sousse", 20, "REMOTE", ["python", "networking", "linux"], "FILLED"),
    "docs": ("sagemcom", "Classification automatique de documents",
             "Classer les courriers entrants d'un client du secteur des assurances.",
             "Tunis", 12, "REMOTE", ["python", "tensorflow"], "CLOSED"),
    "serre": ("telnet", "Station de mesure pour serres agricoles",
              "Prototyper une station qui relève température et humidité et alerte l'agriculteur.",
              "Monastir", 16, "ONSITE", ["iot", "c++", "python"], "OPEN"),
    "passerelle": ("telnet", "Passerelle IoT pour atelier industriel",
                   "Développer la passerelle qui remonte les mesures des machines vers le cloud.",
                   "Monastir", 20, "ONSITE", ["c++", "iot", "linux"], "FILLED"),
    "maintenance": ("telnet", "Application de suivi de maintenance",
                    "Planifier les interventions et historiser les pannes du parc installé.",
                    "Sfax", 12, "HYBRID", ["java", "spring", "sql"], "CLOSED"),
}
# Applications sent before the company opens its list. "yassine" applies afterwards (stays pending).
APPLICATIONS = (
    ("mariem", "suivi"), ("mariem", "ventes"), ("skander", "suivi"), ("skander", "anomalies"),
    ("rania", "suivi"), ("rania", "maintenance"), ("ahmed", "mobile"), ("nour", "devops"),
    ("mehdi", "devops"), ("mehdi", "serre"), ("salma", "devops"), ("salma", "ventes"),
    ("ines", "serre"), ("aziz", "passerelle"),
)
CONFIRMED = {"mariem": "ventes", "ahmed": "mobile", "nour": "devops", "skander": "anomalies",
             "ines": "serre", "aziz": "passerelle"}
TARGET_STATE = {"mariem": "SUBMITTED", "ahmed": "APPROVED", "nour": "APPROVED",
                "skander": "APPROVED", "ines": "SIGNED_COMPANY", "aziz": "APPROVED"}
# student: (teacher, accepted by the teacher)
SUPERVISION = {"ahmed": ("karim", False), "nour": ("olfa", True), "skander": ("walid", True)}


class DemoError(Exception):
    pass


def load_api_url():
    try:
        url = json.loads(OUTPUTS.read_text(encoding="utf-8"))["apiUrl"]
    except (OSError, ValueError, KeyError):
        raise DemoError(f"No apiUrl in {OUTPUTS}: run `python infra/deploy.py` first.")
    return url.rstrip("/")


class Api:
    def __init__(self, base):
        self.base = base
        self._sessions = {}
        self._last_login = 0.0

    def _send(self, request, label):
        """Body of a 2xx answer. Retries 429 only: a throttled request was not processed."""
        for attempt in range(MAX_ATTEMPTS):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return response.read()
            except urllib.error.HTTPError as err:
                if err.code == 429 and attempt < MAX_ATTEMPTS - 1:
                    retry_after = err.headers.get("Retry-After", "")
                    delay = int(retry_after) if retry_after.isdigit() else min(2 ** attempt, 30)
                    print(f"    429 on {label}, retry in {delay}s")
                    time.sleep(delay)
                    continue
                raise DemoError(f"{label} -> HTTP {err.code} {_error_text(err)}")
            except urllib.error.URLError as err:
                raise DemoError(f"{label} -> network error: {err.reason}")

    def call(self, method, path, who=None, body=None):
        headers = {"Content-Type": "application/json"}
        if who:
            headers["Authorization"] = f"Bearer {self.session(who)['token']}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, headers=headers,
                                         method=method)
        raw = self._send(request, f"{method} {path}" + (f" ({who})" if who else ""))
        return json.loads(raw) if raw else {}

    def session(self, who):
        """{token, user} of an account (PEOPLE key or e-mail), logged in once per run."""
        if who not in self._sessions:
            wait = LOGIN_SPACING - (time.monotonic() - self._last_login)
            if wait > 0:
                time.sleep(wait)
            self._last_login = time.monotonic()
            self._sessions[who] = self.call("POST", "/v1/auth/login",
                                            body={
                "email": PEOPLE[who]["email"] if who in PEOPLE else who, "password": PASSWORD})
        return self._sessions[who]

    def user(self, who):
        return self.session(who)["user"]

    def upload(self, post, content, file_name):
        """multipart/form-data POST to the presigned S3 form returned by the API."""
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in post["fields"].items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                         f"{value}\r\n".encode("utf-8"))
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                     f'filename="{file_name}"\r\nContent-Type: application/pdf\r\n\r\n'
                     .encode("utf-8"))
        parts += [content, f"\r\n--{boundary}--\r\n".encode("utf-8")]
        request = urllib.request.Request(
            post["url"], data=b"".join(parts), method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        self._send(request, "envoi du fichier vers S3")  # the URL itself is never printed


def _error_text(err):
    try:
        data = json.loads(err.read())
    except (ValueError, OSError):
        return ""
    error = data.get("error") or {}
    text = f"{error.get('code', '')} {error.get('message') or data.get('message', '')}".strip()
    return f"{text} {json.dumps(error['details'])}" if error.get("details") else text


def make_pdf(lines):
    """A one-page PDF, one text line per entry (WinAnsi, so French accents print)."""
    text = [line.replace("\\", "").replace("(", "\\(").replace(")", "\\)") for line in lines]
    stream = ("BT /F1 13 Tf 20 TL 60 780 Td " + " ".join(f"({t}) Tj T*" for t in text)
              + " ET").encode("cp1252", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1,
                                                                              xref)
    return bytes(out)


# ------------------------------------------------------------------ reference data and accounts
def ensure_specialty(api):
    """Creates one specialty and gives it to its student. It also re-runs the configuration check,
    which notifies the administrator of the open issues."""
    department = f"{api.user(RESP)['etab']}#INFO"
    query = urllib.parse.urlencode({"department": department, "limit": 100})
    items = api.call("GET", f"/v1/admin/specialties?{query}", ADMIN)["items"]
    found = next((item for item in items if item["name"] == "Cloud et DevOps"), None)
    if not found:
        found = api.call("POST", "/v1/admin/specialties", ADMIN,
                         {"department": department, "name": "Cloud et DevOps"})
    STUDENTS["ahmed"]["specialty"] = found["id"].rsplit("#", 1)[1]  # the code the API chose


def ensure_accounts(api):
    etab = api.user(RESP)["etab"]
    for key, data in PEOPLE.items():
        query = urllib.parse.urlencode({"email": data["email"]})
        if api.call("GET", f"/v1/admin/users?{query}", ADMIN)["items"]:
            continue
        body = {"email": data["email"], "password": PASSWORD, "firstName": data["firstName"],
                "lastName": data["lastName"]}
        if key in COMPANIES:
            body.update(role="ENT", companyName=data["companyName"])
        elif key in TEACHERS:
            body.update(role="ENS", etab=etab, expertise=data["expertise"])
        else:
            body.update(role="ETU", etab=etab, **{
                k: data[k] for k in ("department", "specialty", "gouvernorat", "skills")})
        api.call("POST", "/v1/admin/users", ADMIN, body)


def ensure_profiles(api):
    for who, bio in ((ADMIN, "Administration de la plateforme PFE Connect."),
                     (RESP, "Responsable des stages et des projets de fin d'études.")):
        if not api.user(who).get("bio"):
            api.call("PUT", "/v1/me", who, {"bio": bio})
    for key, data in PEOPLE.items():
        user = api.user(key)
        if not user.get("bio"):
            body = {"bio": data["bio"]}
            if data["links"]:
                body["links"] = data["links"]
            if key in STUDENTS:  # sending the skills also computes the recommendations
                body["skills"] = data["skills"]
            api.call("PUT", "/v1/me", key, body)
        if key in STUDENTS and not user.get("cv"):
            name = f"{data['firstName']} {data['lastName']}"
            content = make_pdf([
                name, data["email"], f"Gouvernorat : {data['gouvernorat']}", "", "Profil",
                data["bio"], "", "Compétences", ", ".join(data["skills"]), "", "Formation",
                "Cycle d'ingénieur, Institut Supérieur du Numérique de Tunis", "",
                "Langues", "Arabe, français, anglais"])
            post = api.call("POST", "/v1/me/cv-upload-url", key, {})
            file_name = f"CV {name}.pdf".replace(" ", "_")
            api.upload(post, content, file_name)
            api.call("POST", "/v1/me/cv/confirm", key, {"fileName": file_name})


# ------------------------------------------------------------------ convention template
ARTICLES = (
    ("Objet", "La présente convention fixe les conditions du stage de fin d'études effectué par l'élève stagiaire au sein de l'établissement d'accueil."),
    ("Objectif pédagogique", "Le stage permet à l'élève de mettre en pratique sa formation sur le sujet décrit dans la présente convention."),
    ("Durée", "Le stage se déroule aux dates indiquées. Toute prolongation nécessite l'accord écrit des trois signataires."),
    ("Encadrement", "L'établissement d'accueil désigne un encadrant. L'établissement d'origine désigne un enseignant superviseur."),
    ("Statut du stagiaire", "Pendant le stage, l'élève conserve son statut d'étudiant."),
    ("Discipline", "Le stagiaire respecte le règlement intérieur, les horaires et les règles de sécurité de l'établissement d'accueil."),
    ("Confidentialité", "Le stagiaire ne divulgue aucune information confidentielle obtenue pendant le stage."),
    ("Assurance", "La couverture du stagiaire contre les accidents est assurée selon la réglementation en vigueur."),
    ("Suivi", "Le stagiaire tient un journal hebdomadaire consulté par ses encadrants."),
    ("Rapport de stage", "Le stagiaire remet un rapport évalué par l'établissement d'accueil et par l'enseignant superviseur."),
    ("Interruption", "Toute interruption du stage est notifiée par écrit aux autres signataires."),
    ("Entrée en vigueur", "La convention prend effet après la signature des trois parties."),
)


def ensure_template(api):
    """Replace the placeholders of the seeded template, before any convention copies it."""
    template = api.call("GET", "/v1/templates/convention", RESP)
    if not any("[" in article["text"] for article in template["articles"]):
        return
    name = "Institut Supérieur du Numérique de Tunis"
    static = {
        "orig_name": name, "orig_address": "14 rue du Lac Biwa, Les Berges du Lac, 1053 Tunis",
        "orig_phone": "+216 71 000 100", "orig_email": f"stages@{DOMAIN}",
        "orig_representative": "M. Hichem Ben Amor",
        "orig_representative_title": "Responsable des stages",
    }
    body = {k: template[k] for k in
            ("header", "title", "sections", "articles", "signatories", "footer")}
    body["header"]["lines"][-1] = name
    for section in body["sections"]:
        for field in section["fields"]:
            if field["key"] in static:
                field["value"] = static[field["key"]]
    for number, (article, (title, text)) in enumerate(zip(body["articles"], ARTICLES), 1):
        article.update(title=f"Article {number} : {title}", text=text)
    api.call("PUT", "/v1/templates/convention", RESP, body)


# ------------------------------------------------------------------ offers and applications
def ensure_offers(api):
    """key -> offer. The final CLOSED / FILLED statuses are set after the applications."""
    mine = {key: api.call("GET", "/v1/offers?mine=true&limit=100", key)["items"]
            for key in COMPANIES}
    offers = {}
    for key, (owner, title, description, gouvernorat, weeks, mode, skills, _) in OFFERS.items():
        found = next((o for o in mine[owner] if o["title"] == title), None)
        offers[key] = found or api.call("POST", "/v1/offers", owner, {
            "title": title, "description": f"{description} Offre fictive de démonstration.", "gouvernorat": gouvernorat,
            "durationWeeks": weeks, "workMode": mode, "skills": skills, "keywords": skills})
    return offers


def application_of(api, who, offer):
    items = api.call("GET", "/v1/students/me/applications?limit=100", who)["items"]
    return next((a for a in items if a["offerId"] == offer["offerId"]), None)


def apply(api, who, offer):
    return application_of(api, who, offer) or api.call(
        "POST", f"/v1/offers/{offer['offerId']}/applications", who)


def act(api, who, offer, actor, action, sources):
    """Run the action when the application is in one of `sources`; return the status."""
    application = application_of(api, who, offer)
    if application["status"] not in sources:
        return application["status"]
    path = f"/v1/applications/{offer['offerId']}/{api.user(who)['userId']}"
    return api.call("PATCH", path, actor, {"action": action})["status"]


def ensure_applications(api, offers):
    for who, offer in APPLICATIONS:
        apply(api, who, offers[offer])
    # Opening the list marks every PENDING application of the offer as VIEWED.
    if not application_of(api, "yassine", offers["suivi"]):
        api.call("GET", f"/v1/offers/{offers['suivi']['offerId']}/applications", "actia")
    if application_of(api, "mehdi", offers["devops"])["status"] == "PENDING":
        api.call("GET", f"/v1/offers/{offers['devops']['offerId']}/applications", "actia")
    active = ("PENDING", "VIEWED", "IN_PROGRESS")
    act(api, "mariem", offers["suivi"], "actia", "reject", active)
    act(api, "rania", offers["maintenance"], "telnet", "reject", active)
    act(api, "mehdi", offers["devops"], "actia", "in_progress", ("VIEWED",))
    act(api, "salma", offers["devops"], "actia", "accept", active)
    apply(api, "yassine", offers["suivi"])
    for who, key in CONFIRMED.items():
        act(api, who, offers[key], OFFERS[key][0], "accept", active)
        status = act(api, who, offers[key], who, "confirm", ("ACCEPTED",))
        if status != "CONFIRMED":
            raise DemoError(f"Application of {who} is {status}, cannot continue.")


def ensure_offer_statuses(api, offers):
    for key, spec in OFFERS.items():
        if spec[-1] != "OPEN" and offers[key]["status"] == "OPEN":
            api.call("PATCH", f"/v1/offers/{offers[key]['offerId']}", spec[0],
                     {"status": spec[-1]})


# ------------------------------------------------------------------ conventions
def field_value(field, who, owner):
    data, boss = PEOPLE[who], COMPANIES[owner]
    index = list(STUDENTS).index(who) + 1
    contact = f"{boss['firstName']} {boss['lastName']}"
    known = {
        "student_level": "3e année du cycle d'ingénieur",
        "student_birth_date": f"2003-{index:02d}-14", "student_birth_place": data["gouvernorat"],
        "student_phone": f"+216 20 000 {100 + index}",
        "student_address": f"{index + 7} rue Ibn Khaldoun, {data['gouvernorat']}",
        "student_cin": f"{9000000 + index:08d}",
        "company_address": "5 rue des Exemples, 1000 Tunis (adresse fictive)",
        "company_phone": "+216 71 000 200", "company_email": boss["email"],
        "company_representative": contact,
        "company_representative_title": "Direction des ressources humaines",
        "supervisor_name": contact, "supervisor_title": "Chef de projet",
        "supervisor_email": boss["email"], "supervisor_phone": "+216 98 000 300",
        "start_date": "2027-02-01", "end_date": "2027-05-24",
        "subject_objective": "Concevoir, développer et mettre en service la solution décrite.",
        "subject_environment": "Équipe agile, gestion de versions Git, revues de code.",
    }
    by_type = {"email": boss["email"], "phone": "+216 70 000 000", "date": "2027-02-01",
               "number": "1"}
    return known.get(field["key"]) or by_type.get(field["type"], "À préciser")


def fill(api, convention_id, actor, source, who, owner, share=1.0):
    """Write the actor's missing fields on the convention of student `who`. share < 1: only the first part of the required ones."""
    detail = api.call("GET", f"/v1/conventions/{convention_id}", actor)
    if detail["state"] not in ("SUBMITTED", "DRAFT") or detail.get("frozenHash"):
        return
    fields = [f for s in detail["templateSnapshot"]["sections"] for f in s["fields"]
              if f["source"] == source and (f.get("required") or f["key"] == "student_cin")]
    if share < 1:
        fields = fields[:int(len(fields) * share)]
    values = {f["key"]: field_value(f, who, owner) for f in fields
              if not detail["values"].get(f["key"])}
    if values:
        api.call("PUT", f"/v1/conventions/{convention_id}/fields", actor, {"values": values})


def ensure_convention(api, who):
    """Bring the convention of `who` to TARGET_STATE. Returns (id, state)."""
    items = api.call("GET", "/v1/conventions", who)["items"]
    if not items:
        raise DemoError(f"No convention for {who}.")
    convention_id, state = items[0]["conventionId"], items[0]["state"]
    owner, target = OFFERS[CONFIRMED[who]][0], TARGET_STATE[who]
    if state == "SUBMITTED":  # "SUBMITTED" target: company part half done, nobody signs
        fill(api, convention_id, who, "STUDENT", who, owner)
        fill(api, convention_id, owner, "COMPANY", who, owner,
             share=0.5 if target == "SUBMITTED" else 1.0)
    order = ("SUBMITTED", "SIGNED_STUDENT", "SIGNED_COMPANY", "APPROVED")
    signers = {"SUBMITTED": who, "SIGNED_STUDENT": owner, "SIGNED_COMPANY": RESP}
    while state in order and order.index(state) < order.index(target):
        state = api.call("POST", f"/v1/conventions/{convention_id}/sign", signers[state])["state"]
    if state not in order:
        raise DemoError(f"Convention of {who} is {state} (rejected or reopened).")
    return convention_id, state


# ------------------------------------------------------------------ supervision, journals, report
def ensure_supervision(api, who):
    name, accept = SUPERVISION[who]
    teacher_id = api.user(name)["userId"]
    current = api.call("GET", "/v1/students/me/supervision", who)["supervision"]
    if not current or current["status"] == "DECLINED":
        current = api.call("POST", "/v1/supervision/request", who, {"teacherId": teacher_id})
    if current["teacherId"] != teacher_id:
        raise DemoError(f"{who} is linked to another teacher than {name}.")
    if accept and current["status"] not in SUPERVISED:
        api.call("POST", f"/v1/supervision/{current['studentId']}/respond", name,
                 {"decision": "ACCEPTED"})


def iso_week(weeks_ago):
    year, week, _ = (datetime.date.today() - datetime.timedelta(weeks=weeks_ago)).isocalendar()
    return f"{year}-W{week:02d}"


JOURNALS = {
    "nour": (
        "Prise en main de la base de code, installation de l'environnement et étude des besoins avec l'équipe.",
        "Mise en place du pipeline de tests automatiques.",
        "Déploiement automatique sur l'environnement de recette et rédaction de la procédure de retour arrière.",
    ),
    "skander": (
        "Collecte des journaux des équipements et analyse de leur format.",
        "Nettoyage des données et premier modèle de détection, évalué sur un mois d'historique.",
        "Intégration des alertes au tableau de bord et présentation des résultats à l'équipe.",
    ),
}
REVIEWS = {  # per entry, oldest first; None = left waiting for the company
    "nour": (("validate", "Très bon démarrage, continuez."),
             ("request-changes", "Précisez les tests ajoutés et les difficultés rencontrées."),
             None),
    "skander": (("validate", "Analyse claire."), ("validate", "Bons résultats."),
                ("validate", "Excellent travail.")),
}


def ensure_journals(api, who):
    student_id, owner = api.user(who)["userId"], OFFERS[CONFIRMED[who]][0]
    path = f"/v1/students/{student_id}/journals?limit=100"
    texts = JOURNALS[who]
    for index in range(len(api.call("GET", path, who)["items"]), len(texts)):
        api.call("PUT", f"/v1/journals/{iso_week(len(texts) - 1 - index)}", who,
                 {"content": texts[index]})
    journals = sorted(api.call("GET", path, who)["items"], key=lambda j: j["week"])
    for journal, review in zip(journals, REVIEWS[who]):
        # an entry with a history was resubmitted during a demo: leave it
        if review and journal["state"] == "SUBMITTED" and not journal["changeHistory"]:
            api.call("POST", f"/v1/journals/{student_id}/{journal['week']}/{review[0]}", owner,
                     {"comment": review[1]})


def latest_report(api, student):
    items = api.call("GET", "/v1/students/me/reports?limit=1", student)["items"]
    return items[0] if items else None


def ensure_report(api, student):
    report = latest_report(api, student)
    if report:
        return report
    offer = OFFERS[CONFIRMED[student]]
    title = f"Rapport de stage : {offer[1]}"
    post = api.call("POST", "/v1/students/me/report-upload-url", student, {"title": title})
    api.upload(post, make_pdf([
        title, f"{PEOPLE[student]['firstName']} {PEOPLE[student]['lastName']}",
        COMPANIES[offer[0]]["companyName"], "", "Résumé", offer[2], "",
        "Ce rapport présente le contexte, la conception, la réalisation et le bilan."]),
        "rapport.pdf")
    print("    attente du traitement du rapport...")
    deadline = time.monotonic() + INGEST_TIMEOUT
    while time.monotonic() < deadline:
        time.sleep(INGEST_POLL)
        report = latest_report(api, student)
        if report:
            return report
    raise DemoError(f"Report of {student} not ingested after {INGEST_TIMEOUT}s "
                    "(check the report-ingest logs).")


def ensure_validated(api, who, report):
    path = f"/v1/reports/{report['studentId']}/{report['version']}/review"
    reviewers = ((OFFERS[CONFIRMED[who]][0], "companyDecision", "Travail conforme aux attentes."),
                 (SUPERVISION[who][0], "teacherDecision", "Rapport bien structuré, validé."))
    for reviewer, decision, comment in reviewers:
        if report["status"] == "UNDER_REVIEW" and decision not in report:
            report = api.call("POST", path, reviewer, {"decision": "APPROVED", "comment": comment})
    if report["status"] != "VALIDATED":
        raise DemoError(f"Report of {who} is {report['status']}, not VALIDATED.")


# ------------------------------------------------------------------ summary
def unread_counts(api):
    accounts = (ADMIN, RESP, "actia", "karim", "nour", "ines")
    deadline = time.monotonic() + NOTIFICATION_TIMEOUT
    while True:
        counts = {who: sum(not n["read"] for n in api.call(
            "GET", "/v1/notifications?limit=50", who)["items"]) for who in accounts}
        if all(counts.values()) or time.monotonic() >= deadline:
            return counts
        time.sleep(5)


def print_table(rows):
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for n, row in enumerate(rows):
        print(" | ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
        if n == 0:
            print("-+-".join("-" * width for width in widths))


ROLES = {"ADM": "Administrateur", "RESP": "Responsable", "ENT": "Entreprise (contact)",
         "ENS": "Enseignant", "ETU": "Étudiant"}


def account_rows(api):
    """Every account of the platform, as the admin API lists them."""
    users, cursor = [], ""
    while True:
        page = api.call("GET", f"/v1/admin/users?limit=100{cursor}", ADMIN)
        users += page["items"]
        if not page.get("nextCursor"):
            break
        cursor = "&cursor=" + urllib.parse.quote(page["nextCursor"])
    order = list(ROLES)
    users.sort(key=lambda u: (order.index(u["role"]), u.get("lastName", ""), u["email"]))
    rows = [("Nom", "Rôle", "E-mail")]
    for user in users:
        role = ROLES[user["role"]]
        if user["role"] == "ENT":
            role = f"Contact {user['companyName']}"
        rows.append((f"{user.get('firstName', '')} {user.get('lastName', '')}".strip(), role,
                     user["email"]))
    return rows


def main():
    api = Api(load_api_url())
    print("Comptes...")
    ensure_specialty(api)
    ensure_accounts(api)
    print("Modèle de convention et offres...")
    ensure_template(api)
    offers = ensure_offers(api)
    print("Profils et CV...")
    ensure_profiles(api)
    print("Candidatures...")
    ensure_applications(api, offers)
    ensure_offer_statuses(api, offers)
    print("Conventions, supervision, journaux et rapports...")
    conventions = {who: ensure_convention(api, who) for who in CONFIRMED}
    for who in SUPERVISION:
        ensure_supervision(api, who)
    for who in JOURNALS:
        ensure_journals(api, who)
    ensure_report(api, "nour")
    ensure_validated(api, "skander", ensure_report(api, "skander"))

    stages = (
        ("Candidature en attente", "yassine", "actia"),
        ("Convention à signer", "mariem", "sagemcom"),
        ("Supervision demandée", "ahmed", "actia"),
        ("Journaux, rapport en évaluation", "nour", "actia"),
        ("Rapport validé", "skander", "sagemcom"),
        ("Convention à signer par le responsable", "ines", "telnet"),
        ("Sans encadrant", "aziz", "telnet"),
        ("Acceptée, à confirmer", "salma", "actia"),
    )
    rows = [("Étape", "Étudiant", "Entreprise", "Enseignant", "Vérification")]
    for label, who, owner in stages:
        url = "-"
        convention_id, state = conventions.get(who, (None, None))
        if state == "APPROVED":
            url = f"{api.base}/v1/verify/{convention_id}"
            if not api.call("GET", f"/v1/verify/{convention_id}").get("verified"):
                raise DemoError(f"Verification failed for {url}")
        name = SUPERVISION.get(who, (None,))[0]
        rows.append((label, PEOPLE[who]["email"], PEOPLE[owner]["email"],
                     PEOPLE[name]["email"] if name else "-", url))
    print()
    print_table(rows)

    print(f"\nComptes (mot de passe commun : {PASSWORD})")
    print_table(account_rows(api))

    print("\nNotifications non lues (50 dernières)")
    for who, count in unread_counts(api).items():
        print(f"  {PEOPLE[who]['email'] if who in PEOPLE else who} : {count}")


if __name__ == "__main__":
    try:
        main()
    except DemoError as error:
        sys.exit(f"ERREUR : {error}")