"""No Lambda uses the token sub as a user id: identity is resolved once, in common/auth.py, and every
Lambda reads req.user_id."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
LAMBDAS = ROOT / "lambdas"
IDENTITY_LAYER = {LAMBDAS / "common" / "auth.py", LAMBDAS / "common" / "response.py"}
# the sub of a token (jwt, claims, token...) read as a key, req.sub, or the claims helper itself
PATTERNS = (
    re.compile(r"\b(req|request|self)\.sub\b"),
    re.compile(r"(jwt|claims|token)\w*\s*(\[\s*[\"']sub[\"']\s*\]|\.get\(\s*[\"']sub[\"'])", re.I),
    re.compile(r"\bjwt_claims\b"),
    re.compile(r"\breq\.jwt\b.*sub"),
)


def test_no_lambda_reads_the_token_sub_as_a_user_id():
    hits = []
    for path in sorted(LAMBDAS.rglob("*.py")):
        if path in IDENTITY_LAYER or "__pycache__" in path.parts:
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if any(p.search(line) for p in PATTERNS):
                hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert hits == []
