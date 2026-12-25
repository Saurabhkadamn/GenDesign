"""Credential envelopes compatible with the previous server; cookie sessions."""
import base64
import json
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException, Request, Response

from . import activity, db
from .config import settings

ACCESS = "forma_access"
REFRESH = "forma_refresh"
KEYSET_PREFIX = "forma-keyset:v1:"


def encrypt_secret(value: str, role: str) -> str:
    nonce = os.urandom(12)
    key = base64.b64decode(settings().encryption_key, validate=True)
    encoded = AESGCM(key).encrypt(nonce, value.encode(), f"forma:model:{role}:v1".encode())
    return ".".join(["v1", *(base64.b64encode(x).decode() for x in (nonce, encoded[-16:], encoded[:-16]))])


def decrypt_secret(value: str, role: str) -> str:
    version, nonce, tag, ciphertext = value.split(".")
    if version != "v1":
        raise ValueError("Unsupported credential envelope")
    key = base64.b64decode(settings().encryption_key, validate=True)
    def decode(encoded: str) -> bytes:
        return base64.b64decode(encoded, validate=True)
    return AESGCM(key).decrypt(decode(nonce), decode(ciphertext) + decode(tag), f"forma:model:{role}:v1".encode()).decode()


def encrypt_secret_set(values: list[str], role: str) -> str:
    """Encrypt an ordered provider-key set using the existing role-bound envelope."""
    return encrypt_secret(KEYSET_PREFIX + json.dumps(values, separators=(",", ":")), role)


def decrypt_secret_set(value: str, role: str) -> list[str]:
    """Read a key set while retaining compatibility with legacy single-key rows."""
    plaintext = decrypt_secret(value, role)
    if not plaintext.startswith(KEYSET_PREFIX):
        return [plaintext]
    values = json.loads(plaintext[len(KEYSET_PREFIX):])
    if (not isinstance(values, list) or not 1 <= len(values) <= 3
            or any(not isinstance(item, str) or not item for item in values)):
        raise ValueError("Invalid encrypted provider key set")
    return values


def set_session(response: Response, session: dict):
    cfg = settings()
    for name, value, age in [(ACCESS, session["access_token"], int(session.get("expires_in", 3600))),
                             (REFRESH, session["refresh_token"], 30 * 86400)]:
        response.set_cookie(name, value, httponly=True, secure=cfg.secure_cookies,
                            samesite="lax", max_age=age, path="/api")
    # Not a secret: it only tells the first page to open the app and not the website (apps/web/src/lib/member.ts).
    response.set_cookie("member", "1", secure=cfg.secure_cookies, samesite="lax", max_age=30 * 86400, path="/")


def clear_session(response: Response):
    for name in (ACCESS, REFRESH):
        response.delete_cookie(name, path="/api", secure=settings().secure_cookies, httponly=True, samesite="lax")


def same_origin(request: Request):
    origin = request.headers.get("origin", "").rstrip("/")
    # Explicit origins plus Vercel's verified deployment URL; do not trust forwarded host.
    allowed = set(settings().origins)
    if os.getenv("VERCEL_URL"):
        allowed.add(f"https://{os.environ['VERCEL_URL']}")
    if not origin or origin not in allowed:
        raise HTTPException(403, "Cross-origin request rejected.")


async def signed_in(request: Request, response: Response) -> tuple[dict, str]:
    """The person behind the cookies, with or without a workspace. Renews an expired session."""
    token = request.cookies.get(ACCESS)
    try:
        if not token:
            raise HTTPException(401)
        user = await db.auth("user", token=token)
    except HTTPException as exc:
        refresh = request.cookies.get(REFRESH)
        if exc.status_code != 401 or not refresh:
            raise HTTPException(401, "Sign in to continue.") from None
        session = await db.auth("token?grant_type=refresh_token", method="POST", body={"refresh_token": refresh})
        set_session(response, session)
        token = session["access_token"]
        user = session["user"]
    return user, token


async def require_profile(request: Request, response: Response, *, admin=False, allow_password=False):
    user, token = await signed_in(request, response)
    profile = await db.one("profiles", {"id": f"eq.{user['id']}"}, required=False)
    if not profile or not profile["active"]:
        raise HTTPException(403, "This account is not active. Contact your administrator.")
    if profile["must_change_password"] and not allow_password:
        raise HTTPException(403, "Change your temporary password before continuing.")
    if admin and profile["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    request.state.access_token = token
    activity.seen()
    return profile
