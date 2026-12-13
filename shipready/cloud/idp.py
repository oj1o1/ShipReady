"""A local stand-in for the company identity provider (Okta, Entra ID, Google).

It signs short-lived JWTs (RS256) that carry a user's email and groups. Apps and
the edge only ever need the public key, exactly as they would with real OIDC.
Swap this for your real IdP's JWKS endpoint in production.
"""

from __future__ import annotations

import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .. import config

ISSUER = "https://idp.local.shipready"

# Demo directory. A real deployment reads users and groups from the IdP.
USERS = {
    "priya@company.com": {"name": "Priya Sharma", "groups": ["finance"]},
    "arjun@company.com": {"name": "Arjun Mehta", "groups": ["finance", "finance-approvers"]},
    "rahul@company.com": {"name": "Rahul Verma", "groups": ["sales"]},
    "it-admin@company.com": {"name": "IT Admin", "groups": ["it"]},
    "test-runner@shipready": {"name": "shipready verifier", "groups": ["*"]},
}


def _paths(root: Path | None = None) -> tuple[Path, Path]:
    root = root or config.home()
    return root / "idp_private.pem", root / "idp_public.pem"


def ensure_keys(root: Path | None = None) -> Path:
    priv, pub = _paths(root)
    if not priv.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        priv.chmod(0o600)
        pub.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    return pub


def issue_token(email: str, ttl: int = 3600, root: Path | None = None) -> str:
    if email not in USERS:
        raise KeyError(f"Unknown user {email}")
    ensure_keys(root)
    priv, _ = _paths(root)
    now = int(time.time())
    claims = {
        "iss": ISSUER, "sub": email, "email": email, "name": USERS[email]["name"],
        "groups": USERS[email]["groups"], "iat": now, "exp": now + ttl,
    }
    return jwt.encode(claims, priv.read_bytes(), algorithm="RS256")


def verify_token(token: str, public_key_pem: bytes) -> dict:
    return jwt.decode(token, public_key_pem, algorithms=["RS256"], issuer=ISSUER)
