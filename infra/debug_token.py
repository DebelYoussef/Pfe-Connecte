"""Print the claims of a Cognito ID token that matter for account linking.

Usage: python infra/debug_token.py <id_token>

The payload is decoded WITHOUT verifying the signature: this is a debugging aid for a token you already
hold, never something to trust. Only these claims are printed (nothing else from the token).
"""
import base64
import json
import sys

CLAIMS = ("sub", "email", "email_verified", "cognito:username", "identities", "token_use", "iss",
          "aud", "exp")


def decode_payload(token):
    parts = token.strip().split(".")
    if len(parts) < 2:
        raise ValueError("not a JWT (expected header.payload.signature)")
    payload = parts[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def main(argv):
    if len(argv) != 2:
        print("usage: python infra/debug_token.py <id_token>", file=sys.stderr)
        return 2
    try:
        payload = decode_payload(argv[1])
    except Exception as exc:
        print(f"cannot decode the token: {exc}", file=sys.stderr)
        return 1
    for name in CLAIMS:
        print(f"{name}: {json.dumps(payload[name]) if name in payload else '(absent)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
