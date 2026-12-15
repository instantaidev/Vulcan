"""/api/auth/* endpoints. Thin: parse the request, call a service, shape the response."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from .. import config, data_source
from . import account, network
from .container import Container, current_container
from .deps import COOKIE_NAME, client_ip, persona_for, user_and_session
from .services.common import AuthError, DataSourceUnavailable, normalise_email

router = APIRouter(prefix="/api/auth", tags=["auth"])

STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)
    loginAs: str | None = Field(default=None, max_length=20)  # legacy: ignored, the audience comes from the persona
    remember: bool = False
    dataSource: str | None = Field(default=None, max_length=20)


class EmailIn(BaseModel):
    email: str = Field(max_length=320)


class VerifyIn(BaseModel):
    email: str = Field(max_length=320)
    code: str = Field(max_length=32)


class ResetIn(BaseModel):
    resetToken: str = Field(max_length=256)
    newPassword: str = Field(max_length=1024)
    confirmPassword: str = Field(max_length=1024)


def _container() -> Container:
    c = current_container()
    return c


def _require_local(c: Container) -> None:
    if c.settings.auth_mode != "local":
        raise HTTPException(404, "Login is not enabled in demo mode.")


def _ip(request: Request, c: Container) -> str | None:
    return client_ip(request, c.settings.trust_proxy_headers)


def _generic_reset_body(c: Container) -> dict:
    return {"ok": True, "resendSeconds": c.settings.otp_resend_seconds, "delivery": c.channel.describe()}


@router.get("/config")
def auth_config():
    c = _container()
    s = c.settings
    audiences = sorted({p.audience for p in c.personas.all().values()})
    return {"authMode": s.auth_mode, "audiences": audiences, "adminContact": s.admin_contact_email,
            "otpChannel": "email" if c.channel.name == "console" else c.channel.name, "otpDelivery": c.channel.describe(),
            "otpLength": s.otp_length, "resendSeconds": s.otp_resend_seconds,
            "passwordMinLength": s.password_min_length, "rememberMeEnabled": True,
            "dataSources": data_source.enabled_sources(), "defaultDataSource": config.DEFAULT_DATA_SOURCE}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    c = _container()
    _require_local(c)
    if not c.personas.available:  # roles cannot be read: refuse rather than guess
        raise HTTPException(503, "Sign-in is unavailable. Please try again in a few minutes.")
    if body.dataSource is None:
        chosen = config.DEFAULT_DATA_SOURCE
        known = c.store.users.get_by_email(normalise_email(body.email))
        if known is not None and known.source == "directory" and data_source.usable("bigquery"):
            chosen = "bigquery"  # department members work on the warehouse data unless they pick another source
    elif data_source.usable(body.dataSource.strip().lower()):
        chosen = body.dataSource.strip().lower()
    else:
        raise DataSourceUnavailable()  # before any credential check: nothing is created
    result = c.login.login(body.email, body.password, body.remember, ip=_ip(request, c),
                           user_agent=request.headers.get("user-agent"), data_source=chosen)
    ok, caller = network.allowed(request, result.user, c)
    if not ok:  # employees sign in only from the office networks; checked after the password, no cookie is sent
        c.auditor.record("login_network_denied", "fail", user_id=result.user.id, ip=caller)
        raise network.NetworkNotAllowed(extra={"ip": caller})
    response.set_cookie(COOKIE_NAME, result.token, httponly=True, samesite="lax", path="/",
                        secure=c.settings.secure_cookie, max_age=c.sessions.cookie_max_age(body.remember))
    return {**persona_for(result.user, c).profile(), **account.extras(result.user, c.settings.app_name), "dataSource": chosen}


@router.post("/logout", status_code=204)
def logout(request: Request):
    c = _container()
    token = request.cookies.get(COOKIE_NAME)
    session = c.sessions.peek(token)
    c.sessions.revoke(token)
    if session:
        c.auditor.record("logout", user_id=session.user_id, ip=_ip(request, c))
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=c.settings.secure_cookie)
    return response


@router.post("/logout-all", status_code=204)
def logout_all(request: Request):
    """Log out everywhere: raise the user's session_version, so every cookie issued before now stops working."""
    c = _container()
    _require_local(c)
    user, _ = user_and_session(request, c)
    c.sessions.revoke_all_for_user(user.id)
    c.auditor.record("logout_all", user_id=user.id, ip=_ip(request, c))
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=c.settings.secure_cookie)
    return response


@router.get("/session")
def session(request: Request):
    c = _container()
    _require_local(c)
    user, sess = user_and_session(request, c)
    return {**persona_for(user, c).profile(), **account.extras(user, c.settings.app_name),
            "dataSource": data_source.resolve(sess.data_source)}


@router.post("/password/forgot", status_code=202)
def forgot(body: EmailIn, request: Request):
    c = _container()
    _require_local(c)
    c.reset.forgot(body.email, ip=_ip(request, c))
    return _generic_reset_body(c)


@router.post("/password/otp/resend", status_code=202)
def resend(body: EmailIn, request: Request):
    c = _container()
    _require_local(c)
    c.reset.resend(body.email, ip=_ip(request, c))
    return _generic_reset_body(c)


@router.post("/password/otp/verify")
def verify(body: VerifyIn, request: Request):
    c = _container()
    _require_local(c)
    return {"resetToken": c.reset.verify(body.email, body.code, ip=_ip(request, c))}


@router.post("/password/reset")
def reset(body: ResetIn, request: Request):
    c = _container()
    _require_local(c)
    c.reset.reset(body.resetToken, body.newPassword, body.confirmPassword, ip=_ip(request, c))
    return {"ok": True}


# ------------------------------------------------------------------------------ CSRF and error shapes
class CsrfMiddleware(BaseHTTPMiddleware):
    """State-changing requests need X-Requested-With: fetch, a JSON body type, and a matching Origin (design D4).
    Only enforced when AUTH_MODE=local: demo mode has no cookies to forge."""

    async def dispatch(self, request: Request, call_next):
        if request.method in STATE_CHANGING and request.url.path.startswith("/api/"):
            c = current_container()
            if c.settings.auth_mode == "local":
                problem = self._problem(request, c)
                if problem:
                    return JSONResponse({"code": "csrf", "message": problem}, status_code=403)
        return await call_next(request)

    @staticmethod
    def _problem(request: Request, c: Container) -> str | None:
        origin = request.headers.get("origin")
        if origin is not None and origin.rstrip("/") not in c.settings.frontend_origins:
            return "Request origin not allowed."
        if request.headers.get("x-requested-with", "").lower() != "fetch":
            return "Missing X-Requested-With header."
        has_body = request.headers.get("content-length", "0") not in ("", "0") or \
            "transfer-encoding" in request.headers
        if has_body and not request.headers.get("content-type", "").lower().startswith("application/json"):
            return "Content-Type must be application/json."
        return None


class RenewCookieMiddleware(BaseHTTPMiddleware):
    """Send the session cookie again when `resolve` re-issued it (a new `last`), with the cookie's original lifetime."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        renewed = getattr(request.state, "renewed_session", None)
        if renewed:
            c = current_container()
            token, remember = renewed
            response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", path="/", secure=c.settings.secure_cookie,
                                max_age=c.sessions.cookie_max_age(remember))
        return response


async def _auth_error_handler(request: Request, exc: AuthError) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return JSONResponse(exc.body(), status_code=exc.status, headers=headers)


def install(app: FastAPI) -> None:
    """Mount the auth endpoints, the CSRF check and the error shapes on an app."""
    app.add_exception_handler(AuthError, _auth_error_handler)
    app.add_middleware(CsrfMiddleware)
    app.add_middleware(RenewCookieMiddleware)
    app.include_router(router)
