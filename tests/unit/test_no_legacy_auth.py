"""The home-made HS256 authentication is gone: no trace of it in the code."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
FORBIDDEN = ("JWT_SECRET", "sign_token", "verify_token", "pass" + "wordHash", "hash_password",
             "check_password", "secrets.json", "pbkdf2")


def code_files():
    for folder in ("lambdas", "infra", "tests", "scripts"):
        for path in (ROOT / folder).rglob("*"):
            if path.suffix in (".py", ".json", ".yaml", ".yml", ".sh", ".txt") and path.is_file() \
                    and "__pycache__" not in path.parts and "layer" not in path.parts \
                    and path.name != pathlib.Path(__file__).name:
                yield path


def test_no_legacy_authentication_remains():
    hits = [f"{p.relative_to(ROOT)}: {word}" for p in code_files() for word in FORBIDDEN
            if word.lower() in p.read_text(errors="ignore").lower()]
    assert hits == []


def test_no_authorization_header_parsing_in_the_lambdas():
    hits = [str(p.relative_to(ROOT)) for p in (ROOT / "lambdas").rglob("*.py")
            if '"authorization"' in p.read_text().lower() and "get(" in p.read_text().lower()
            or "bearer" in p.read_text().lower()]
    assert hits == []
