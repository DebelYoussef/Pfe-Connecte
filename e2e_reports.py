#!/usr/bin/env python3
"""End-to-end check of the reports domain on the deployed API, with the seeded demo accounts.

  python e2e_reports.py [API_URL] [STUDENT_NUMBER]     (default: infra/outputs.json, etu36)

Builds what is missing (application, convention, signatures, supervisor), then tests the reports.
Safe to run again. It writes demo data: offers applied to, a convention, report versions.
"""
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
import uuid

PASSWORD = "Test1234!"
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
VALUES = {"date": "2027-02-01", "email": "rh@example.tn", "phone": "71 123 456", "number": "1"}
BY_KEY = {"student_birth_date": "2002-05-04", "end_date": "2027-06-01",
          "student_phone": "+216 20 123 456"}
API = ""


def http(method, url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def api(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    status, raw = http(method, API + path, data, headers)
    return status, json.loads(raw or b"{}")


def ok(result, *expected):
    status, body = result
    if status not in (expected or (200, 201)):
        sys.exit(f"ECHEC: HTTP {status} {json.dumps(body, ensure_ascii=False)}")
    return body


def check(condition, label):
    print(("  OK    " if condition else "  ECHEC ") + label)
    if not condition:
        sys.exit(1)


def login(name):
    for _ in range(5):
        status, body = api("POST", "/v1/auth/login",
                           body={"email": f"{name}@pfe.test", "password": PASSWORD})
        if status != 429:
            break
        time.sleep(2)
    if status != 200:
        sys.exit(f"Connexion impossible pour {name}: HTTP {status} {body}\n"
                 "Les comptes de démonstration existent-ils ? python infra/seed.py")
    time.sleep(0.6)  # the login route is throttled
    return body["token"]


def items(path, token):
    found, cursor = [], None
    while True:
        sep = "&" if "?" in path else "?"
        page = ok(api("GET", path + (f"{sep}cursor={cursor}" if cursor else ""), token))
        found += page["items"]
        cursor = page.get("nextCursor")
        if not cursor:
            return found


def create_convention(student, me):
    applications = items("/v1/students/me/applications", student)
    usable = [a for a in applications
              if a["status"] in ("PENDING", "VIEWED", "IN_PROGRESS", "ACCEPTED")]
    if usable:
        application = usable[0]
    else:
        applied = {a["offerId"] for a in applications}
        offer = next((o for o in ok(api("GET", "/v1/offers?limit=100", student))["items"]
                      if o["offerId"] not in applied and o["status"] == "OPEN"
                      and o.get("companyName", "").startswith("Entreprise ")), None)
        if not offer:
            sys.exit("Aucune offre de démonstration disponible")
        ok(api("POST", f"/v1/offers/{offer['offerId']}/applications", student))
        application = {**offer, "status": "PENDING"}
    path = f"/v1/applications/{application['offerId']}/{me['userId']}"
    if application["status"] != "ACCEPTED":
        company = login("ent" + application["companyName"].split()[-1])
        ok(api("PATCH", path, company, {"action": "accept"}))
    ok(api("PATCH", path, student, {"action": "confirm"}))


def approve(convention_id, student):
    convention = ok(api("GET", f"/v1/conventions/{convention_id}", student))
    convention = convention.get("convention", convention)
    if convention["state"] == "APPROVED":
        return convention
    company = login("ent" + convention["companyName"].split()[-1])
    resp = next(t for t in (login(f"resp{n}") for n in (1, 2, 3))
                if ok(api("GET", "/v1/me", t)).get("etab") == convention["etab"])
    path = f"/v1/conventions/{convention_id}"
    if convention["state"] in ("SUBMITTED", "DRAFT"):
        for source, token in (("STUDENT", student), ("COMPANY", company)):
            values = {f["key"]: BY_KEY.get(f["key"], VALUES.get(f["type"], "Test"))
                      for section in convention["templateSnapshot"]["sections"]
                      for f in section["fields"] if f["source"] == source and f.get("required")}
            ok(api("PUT", path + "/fields", token, {"values": values}))
    if convention["state"] == "DRAFT":
        ok(api("POST", path + "/submit", resp))
    signers = [student, company, resp]
    done = {"SUBMITTED": 0, "DRAFT": 0, "SIGNED_STUDENT": 1, "SIGNED_COMPANY": 2}
    for token in signers[done[convention["state"]]:]:
        ok(api("POST", path + "/sign", token))
    return convention


def supervisor(student, me, etab):
    """(teacher token, teacher id) of the student's supervisor, assigning one when needed."""
    current = ok(api("GET", "/v1/students/me/supervision", student))["supervision"]
    supervised = current and current["status"] in ("ACCEPTED", "ASSIGNED")
    for n in range(1, 31):
        token = login(f"ens{n}")
        teacher = ok(api("GET", "/v1/me", token))
        if supervised and teacher["userId"] == current["teacherId"]:
            return token, teacher["userId"]
        if not supervised and teacher.get("etab") == etab:
            break
    else:
        sys.exit("Encadrant introuvable parmi ens1..ens30")
    if current and current["status"] == "REQUESTED":
        sys.exit("Une demande d'encadrement est en attente: choisissez un autre étudiant")
    if current and current["status"] == "DECLINED":
        ok(api("POST", "/v1/supervision/request", student, {"teacherId": teacher["userId"]}))
        ok(api("POST", f"/v1/supervision/{me['userId']}/respond", token,
               {"decision": "ACCEPTED"}))
    else:
        resp = next(t for t in (login(f"resp{k}") for k in (1, 2, 3))
                    if ok(api("GET", "/v1/me", t)).get("etab") == etab)
        ok(api("POST", f"/v1/supervision/{me['userId']}/assign", resp,
               {"teacherId": teacher["userId"]}))
    return token, teacher["userId"]


def s3_upload(post, data):
    boundary = uuid.uuid4().hex
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in post["fields"].items())
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
             f'filename="rapport.pdf"\r\nContent-Type: application/pdf\r\n\r\n').encode()
    body += data + f"\r\n--{boundary}--\r\n".encode()
    return http("POST", post["url"], body,
                {"Content-Type": f"multipart/form-data; boundary={boundary}"})


def latest(student):
    found = ok(api("GET", "/v1/students/me/reports?limit=1", student))["items"]
    return found[0] if found else None


def submit(student):
    before = (latest(student) or {}).get("version", 0)
    post = ok(api("POST", "/v1/students/me/report-upload-url", student, {"title": "Test e2e"}))
    status, raw = s3_upload(post, PDF)
    check(status == 204, f"upload S3 ({status}) {raw[:300].decode(errors='replace')}")
    for _ in range(30):
        time.sleep(2)
        report = latest(student)
        if report and report["version"] > before:
            return report
    sys.exit("ECHEC: aucune version créée après 60 s\n"
             "aws logs tail /aws/lambda/pfe-connect-report-ingest --since 10m")


def main():
    global API
    args = sys.argv[1:]
    url = args.pop(0) if args and args[0].startswith("http") else None
    API = (url or json.loads(pathlib.Path("infra/outputs.json").read_text())["apiUrl"]).rstrip("/")
    name = f"etu{args[0] if args else 36}"

    print(f"Préparation ({name})")
    student = login(name)
    me = ok(api("GET", "/v1/me", student))
    if not me.get("conventionId"):
        create_convention(student, me)
        me = ok(api("GET", "/v1/me", student))
    convention = approve(me["conventionId"], student)
    teacher, _ = supervisor(student, me, convention["etab"])
    company = login("ent" + convention["companyName"].split()[-1])

    print("Rapports")
    report = submit(student)
    base = f"/v1/reports/{me['userId']}/{report['version']}"
    check(report["status"] == "UNDER_REVIEW" and report.get("title") == "Test e2e",
          f"version {report['version']} UNDER_REVIEW avec titre")
    for token, who in ((company, "entreprise"), (teacher, "encadrant")):
        check(any(r["studentId"] == me["userId"] and r["version"] == report["version"]
                  for r in items("/v1/reports", token)), f"dans la liste en attente ({who})")
    status, _ = api("POST", base + "/review", company, {"decision": "CHANGES_REQUESTED"})
    check(status == 400, f"commentaire obligatoire ({status})")
    status, _ = api("POST", base + "/review", student, {"decision": "APPROVED"})
    check(status == 403, f"étudiant refusé ({status})")
    body = ok(api("POST", base + "/review", company, {"decision": "APPROVED"}))
    check(body["status"] == "UNDER_REVIEW", "une seule approbation: toujours UNDER_REVIEW")
    status, _ = api("POST", base + "/review", company, {"decision": "APPROVED"})
    check(status == 409, f"double décision ({status})")
    body = ok(api("POST", base + "/review", teacher, {"decision": "APPROVED"}))
    check(body["status"] == "VALIDATED", "deux approbations: VALIDATED")
    link = ok(api("GET", base + "/pdf-url", student))["url"]
    status, data = http("GET", link)
    check(status == 200 and data == PDF, f"téléchargement identique ({status})")

    print("Notifications (jusqu'à 3 minutes)")
    wanted, ref = {"REPORT_REVIEWED", "REPORT_VALIDATED"}, f"{me['userId']}#{report['version']}"
    seen = set()
    for _ in range(18):
        page = ok(api("GET", "/v1/notifications?limit=50", student))["items"]
        seen = {n["type"] for n in page if n.get("refId") == ref}
        if wanted <= seen:
            break
        time.sleep(10)
    check(wanted <= seen, f"reçues par l'étudiant: {sorted(seen)}")
    print("Tout est OK.")


if __name__ == "__main__":
    main()
