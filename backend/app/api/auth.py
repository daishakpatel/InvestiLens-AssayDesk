"""Auth endpoints (spec §24.2, §26.1): registration, login, token rotation, logout, account.

Access tokens are returned in the body; the rotating refresh token is set in an httpOnly, Secure,
SameSite=Strict cookie scoped to this path (AUTH-002, ADR-0005). Email-verification and
password-reset are single-use-token flows (AUTH-003). Their links are emailed by a background
task once the token has committed (ADR-0077), so a reset request answers alike, and as fast,
whether or not the account exists.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.auth import demo, service
from app.auth.service import IssuedTokens
from app.config import Settings, get_settings
from app.db import get_db
from app.models import User
from app.notifications.sender import get_email_backend
from app.schemas.auth import (
    AuthMessage,
    EmailVerifyConfirm,
    LoginRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    RegisterRequest,
    TokenResponse,
    UserProfile,
)
from app.utils.logging import get_logger, log_event

router = APIRouter(prefix="/auth", tags=["Auth"])

_DB = Depends(get_db, scope="function")
_CURRENT_USER = Depends(get_current_user)
logger = get_logger(__name__)

_VERIFY_EMAIL = ("Confirm your email for Assay Desk", "Confirm this address", "/verify-email")
_RESET_EMAIL = ("Reset your Assay Desk password", "Choose a new password", "/reset-password")


def _email_link(to: str, raw: str, kind: tuple[str, str, str]) -> None:
    """Email a single-use link. Runs after the response; a failure is logged, and the user can
    ask again (the page says so), since saying more could reveal whether an account exists."""
    settings = get_settings()
    subject, action, path = kind
    body = (
        f"{action}:\n\n{settings.app_url.rstrip('/')}{path}?token={raw}\n\n"
        f"The link works once and expires in {settings.email_token_ttl_hours} hours. "
        "If you didn't ask for this, you can ignore this email."
    )
    try:
        get_email_backend(settings).send(to=to, subject=subject, body=body)
    except Exception as exc:  # the token stays valid; a new request sends a new link
        log_event(logger, logging.ERROR, "auth.email.failed", path=path, error=type(exc).__name__)


def _profile(user: User) -> UserProfile:
    return UserProfile(
        id=str(user.id),
        email=user.email,
        role=user.role,
        email_verified=user.email_verified_at is not None,
    )


def _set_refresh_cookie(response: Response, issued: IssuedTokens, settings: Settings) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=issued.refresh_raw,
        max_age=settings.refresh_token_ttl_days * 86400,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite="strict",
        path=settings.refresh_cookie_path,
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(key=settings.refresh_cookie_name, path=settings.refresh_cookie_path)


def _token_response(issued: IssuedTokens) -> TokenResponse:
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in)


@router.post("/register", status_code=201, response_model=UserProfile)
def register(body: RegisterRequest, tasks: BackgroundTasks, db: Session = _DB) -> UserProfile:
    if get_settings().demo_mode:  # NFR-ME-007: the public demo has one shared sandbox account
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled in the demo.")
    user = service.register(db, email=body.email, password=body.password)
    raw = service.request_email_verification(db, user)
    db.commit()
    tasks.add_task(_email_link, user.email, raw, _VERIFY_EMAIL)
    return _profile(user)


@router.post("/login", response_model=TokenResponse)
def login(
    body: LoginRequest, request: Request, response: Response, db: Session = _DB
) -> TokenResponse:
    _, issued = service.login(
        db,
        email=body.email,
        password=body.password,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    db.commit()
    _set_refresh_cookie(response, issued, get_settings())
    return _token_response(issued)


@router.post("/demo", response_model=TokenResponse)
def demo_login(request: Request, response: Response, db: Session = _DB) -> TokenResponse:
    """Sign in as the shared demo user (demo mode only; NFR-ME-007, ADR-0050)."""
    settings = get_settings()
    if not settings.demo_mode:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    issued = demo.demo_login(
        db,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    db.commit()
    _set_refresh_cookie(response, issued, settings)
    return _token_response(issued)


@router.post("/refresh", response_model=TokenResponse)
def refresh(request: Request, response: Response, db: Session = _DB) -> TokenResponse:
    settings = get_settings()
    raw = request.cookies.get(settings.refresh_cookie_name)
    try:
        _, issued = service.refresh(
            db,
            raw_refresh=raw,
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    except service.InvalidToken:
        # Rejecting a reused token revokes its family. That write has to outlive the 401, and
        # committing it here also releases its row locks before the response goes out.
        db.commit()
        raise
    db.commit()
    _set_refresh_cookie(response, issued, settings)
    return _token_response(issued)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = _DB) -> None:
    settings = get_settings()
    service.logout(db, raw_refresh=request.cookies.get(settings.refresh_cookie_name))
    db.commit()
    _clear_refresh_cookie(response, settings)


@router.get("/me", response_model=UserProfile)
def me(user: User = _CURRENT_USER) -> UserProfile:
    return _profile(user)


@router.delete("/me", status_code=204)
def delete_me(response: Response, db: Session = _DB, user: User = _CURRENT_USER) -> None:
    """Account + data deletion (LGL-007): soft-delete now, hard-delete via the retention job."""
    service.delete_account(db, user)
    db.commit()
    _clear_refresh_cookie(response, get_settings())


@router.post("/verify-email/request", status_code=202, response_model=AuthMessage)
def request_email_verification(
    tasks: BackgroundTasks, db: Session = _DB, user: User = _CURRENT_USER
) -> AuthMessage:
    if user.email_verified_at is not None:
        return AuthMessage(detail="this email is already verified")
    raw = service.request_email_verification(db, user)
    db.commit()
    tasks.add_task(_email_link, user.email, raw, _VERIFY_EMAIL)
    return AuthMessage(detail="verification email sent")


@router.post("/verify-email/confirm", response_model=UserProfile)
def confirm_email_verification(body: EmailVerifyConfirm, db: Session = _DB) -> UserProfile:
    user = service.confirm_email_verification(db, raw=body.token)
    db.commit()
    return _profile(user)


@router.post("/password-reset/request", status_code=202, response_model=AuthMessage)
def request_password_reset(
    body: PasswordResetRequest, tasks: BackgroundTasks, db: Session = _DB
) -> AuthMessage:
    # Neutral response whether the account exists or its requests are used up (no enumeration).
    try:
        raw = service.request_password_reset(db, email=body.email)
    except service.AccountLocked:
        raw = None
    db.commit()
    if raw is not None:
        tasks.add_task(_email_link, str(body.email), raw, _RESET_EMAIL)
    return AuthMessage(detail="if that account exists, a reset email has been sent")


@router.post("/password-reset/confirm", status_code=204)
def confirm_password_reset(body: PasswordResetConfirm, db: Session = _DB) -> None:
    service.confirm_password_reset(db, raw=body.token, new_password=body.new_password)
    db.commit()
