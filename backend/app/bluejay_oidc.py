"""Optional OIDC code flow for identities explicitly linked during HR provisioning."""

import base64
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlmodel import Session

from app.api.auth import LoginResponse, _user_read
from app.bluejay_governance import DirectoryIdentity
from app.db.database import get_session
from app.db.models import User
from app.security.auth import create_access_token
from app.security.encryption import decrypt_secret, encrypt_secret

router = APIRouter(prefix="/api/bluejay/sso")
cookie = "__Host-bluejay-login"


def config():
    return {
        k: os.getenv("BLUEJAY_OIDC_" + k.upper(), "")
        for k in ("issuer", "client_id", "client_secret", "redirect_uri")
    }


def discovery(cfg):
    issuer = cfg["issuer"]
    if not all(cfg.values()) or not all(
        v.startswith("https://") for v in (issuer, cfg["redirect_uri"])
    ):
        raise HTTPException(503, "需要 HTTPS OIDC 配置")
    try:
        data = (
            httpx.get(issuer.rstrip("/") + "/.well-known/openid-configuration", timeout=8)
            .raise_for_status()
            .json()
        )
        if data["issuer"] != issuer or any(
            urlsplit(data[k]).scheme != "https"
            for k in ("authorization_endpoint", "token_endpoint", "jwks_uri")
        ):
            raise ValueError()
        return data
    except (ValueError, KeyError, httpx.HTTPError):
        raise HTTPException(503, "无法确认身份提供方") from None


@router.get("/enabled")
def enabled():
    return {"enabled": all(config().values())}


@router.get("/start")
def start():
    cfg = config()
    metadata = discovery(cfg)
    state, nonce, verifier = [secrets.token_urlsafe(40) for _ in range(3)]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    query = urlencode(
        dict(
            response_type="code",
            client_id=cfg["client_id"],
            redirect_uri=cfg["redirect_uri"],
            scope="openid",
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    )
    result = RedirectResponse(metadata["authorization_endpoint"] + "?" + query)
    result.set_cookie(
        cookie,
        encrypt_secret("|".join([state, nonce, verifier, str(int(time.time()))])),
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=300,
    )
    return result


class Callback(BaseModel):
    state: str
    code: str


@router.post("/complete")
def complete(
    body: Callback, request: Request, response: Response, db: Session = Depends(get_session)
):
    cfg = config()
    try:
        state, nonce, verifier, created = decrypt_secret(request.cookies.get(cookie, "")).split("|")
        if (
            not secrets.compare_digest(state, body.state)
            or not 0 <= time.time() - int(created) <= 300
        ):
            raise ValueError()
        metadata = discovery(cfg)
        tokens = (
            httpx.post(
                metadata["token_endpoint"],
                auth=(cfg["client_id"], cfg["client_secret"]),
                data=dict(
                    code=body.code,
                    code_verifier=verifier,
                    grant_type="authorization_code",
                    redirect_uri=cfg["redirect_uri"],
                ),
                timeout=10,
            )
            .raise_for_status()
            .json()
        )
        token = tokens["id_token"]
        kid = jwt.get_unverified_header(token)["kid"]
        keys = httpx.get(metadata["jwks_uri"], timeout=8).raise_for_status().json()["keys"]
        key = next(
            k
            for k in keys
            if k.get("kid") == kid and k.get("use", "sig") == "sig" and k.get("kty") == "RSA"
        )
        claims = jwt.decode(
            token,
            jwt.PyJWK.from_dict(key).key,
            algorithms=["RS256"],
            issuer=cfg["issuer"],
            audience=cfg["client_id"],
            options={"require": ["sub", "exp", "iat", "iss", "aud", "nonce"]},
        )
        if claims["nonce"] != nonce or claims.get("azp", cfg["client_id"]) != cfg["client_id"]:
            raise ValueError()
        if isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and "azp" not in claims:
            raise ValueError()
    except (KeyError, ValueError, StopIteration, TypeError, httpx.HTTPError, jwt.PyJWTError):
        raise HTTPException(401, "企业登录校验失败") from None
    tenant = os.getenv("BLUEJAY_TENANT", "tenant_demo")
    link = db.get(DirectoryIdentity, (tenant, claims["sub"], cfg["issuer"]))
    user = db.get(User, link.user_id) if link else None
    if not user or user.tenant_id != tenant:
        raise HTTPException(403, "未绑定企业身份")
    response.delete_cookie(cookie, secure=True, httponly=True)
    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(token=create_access_token(user), user=_user_read(user))
