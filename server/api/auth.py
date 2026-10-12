"""Authentication and security gate module.

Provides password-protected authentication, cryptographically signed
session tokens, and FastAPI request guard middleware.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Header, Request, status
from pydantic import BaseModel

from server.core.config import APP_PASSWORD, TOKEN_EXPIRY_HOURS, TOKEN_SECRET

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


class LoginRequest(BaseModel):
    password: str


class LoginResponse(BaseModel):
    token: str
    expires_at: int
    authenticated: bool


class AuthStatusResponse(BaseModel):
    authenticated: bool
    requires_auth: bool


def _constant_time_compare(val1: str, val2: str) -> bool:
    """Compare two strings in constant time to prevent timing attacks."""
    return hmac.compare_digest(val1.encode("utf-8"), val2.encode("utf-8"))


def create_signed_token() -> tuple[str, int]:
    """Generate an HMAC-SHA256 signed session token with an expiration timestamp."""
    expires_at = int(time.time()) + (TOKEN_EXPIRY_HOURS * 3600)
    payload = json.dumps({"exp": expires_at, "auth": True})
    b64_payload = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("utf-8")
    
    signature = hmac.new(
        TOKEN_SECRET.encode("utf-8"),
        b64_payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    
    token = f"{b64_payload}.{signature}"
    return token, expires_at


def verify_signed_token(token: str) -> bool:
    """Validate token structure, expiration, and cryptographic signature."""
    try:
        parts = token.split(".")
        if len(parts) != 2:
            return False
        b64_payload, signature = parts
        
        expected_sig = hmac.new(
            TOKEN_SECRET.encode("utf-8"),
            b64_payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        
        if not hmac.compare_digest(expected_sig, signature):
            return False
        
        payload_bytes = base64.urlsafe_b64decode(b64_payload.encode("utf-8"))
        payload = json.loads(payload_bytes.decode("utf-8"))
        
        if payload.get("exp", 0) < time.time():
            return False
            
        return payload.get("auth") is True
    except Exception:
        return False


def require_auth(
    request: Request,
    authorization: Optional[str] = Header(None),
) -> bool:
    """FastAPI route dependency ensuring request is authorized."""
    # Check Authorization header (Bearer token)
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    
    # Fallback to cookie
    if not token:
        token = request.cookies.get("crewai_session")
        
    if not token or not verify_signed_token(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please enter master password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return True


@router.post("/login", response_model=LoginResponse)
async def login(req: LoginRequest):
    """Verify master password and issue secure session token."""
    if not _constant_time_compare(req.password, APP_PASSWORD):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid master password",
        )
    token, expires_at = create_signed_token()
    return LoginResponse(token=token, expires_at=expires_at, authenticated=True)


@router.get("/status", response_model=AuthStatusResponse)
async def check_status(
    request: Request,
    authorization: Optional[str] = Header(None),
):
    """Check if the current client session is authenticated."""
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    if not token:
        token = request.cookies.get("crewai_session")
        
    is_authenticated = bool(token and verify_signed_token(token))
    return AuthStatusResponse(
        authenticated=is_authenticated,
        requires_auth=True,
    )
