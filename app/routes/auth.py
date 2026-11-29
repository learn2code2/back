"""Login with Auth0 (Regular Web Application) and an optional demo login.

The browser only talks to the front's origin: Vite proxies `/api/*` to this app (without
the `/api` prefix), so the session cookie and the Auth0 callback live on the front's origin.
"""

from functools import lru_cache
from typing import Any, Literal
from urllib.parse import urlencode

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlmodel import select

from app.config import get_settings
from app.deps import CurrentUser, SessionDep
from app.models import User

router = APIRouter(tags=["auth"])


class UserOut(BaseModel):
    id: str
    name: str
    email: str | None
    role: str | None
    locale: str
    avatar: dict[str, Any] | None


class RoleIn(BaseModel):
    role: Literal["teacher", "student"]


class DemoLoginIn(BaseModel):
    user_id: str


def user_out(user: User) -> UserOut:
    return UserOut.model_validate(user, from_attributes=True)


@lru_cache
def auth0_client() -> Any:
    settings = get_settings()
    if not (settings.auth0_domain and settings.auth0_client_id and settings.auth0_client_secret):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "auth0_not_configured")
    oauth = OAuth()
    oauth.register(
        "auth0",
        client_id=settings.auth0_client_id,
        client_secret=settings.auth0_client_secret,
        server_metadata_url=f"https://{settings.auth0_domain}/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile email"},
    )
    return oauth.auth0


def front_url(path: str = "/") -> str:
    return get_settings().front_origin.rstrip("/") + path


@router.get("/auth/login")
async def login(request: Request, signup: bool = False) -> RedirectResponse:
    extra = {"screen_hint": "signup"} if signup else {}
    return await auth0_client().authorize_redirect(
        request, front_url("/api/auth/callback"), **extra
    )


@router.get("/auth/callback")
async def callback(request: Request, session: SessionDep) -> RedirectResponse:
    try:
        token = await auth0_client().authorize_access_token(request)
    except OAuthError:
        return RedirectResponse(front_url("/login?error=auth_failed"))
    info = token.get("userinfo") or {}
    subject = info.get("sub")
    if not subject:
        return RedirectResponse(front_url("/login?error=auth_failed"))

    user = session.exec(
        select(User).where(User.oauth_provider == "auth0", User.oauth_subject == subject)
    ).first()
    if user is None:
        user = User(
            name=info.get("name") or info.get("nickname") or info.get("email") or "User",
            email=info.get("email"),
            oauth_provider="auth0",
            oauth_subject=subject,
        )
        session.add(user)
        session.commit()
        session.refresh(user)

    request.session.clear()
    request.session["user_id"] = user.id
    return RedirectResponse(front_url("/role" if user.role is None else "/home"))


@router.get("/auth/logout")
def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    settings = get_settings()
    if not settings.auth0_domain:
        return RedirectResponse(front_url())
    query = urlencode({"returnTo": front_url(), "client_id": settings.auth0_client_id})
    return RedirectResponse(f"https://{settings.auth0_domain}/v2/logout?{query}")


@router.get("/auth/me")
def me(user: CurrentUser) -> UserOut:
    return user_out(user)


@router.post("/auth/role")
def choose_role(body: RoleIn, user: CurrentUser, session: SessionDep) -> UserOut:
    if user.role is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "role_already_set")
    user.role = body.role
    session.add(user)
    session.commit()
    session.refresh(user)
    return user_out(user)


def require_demo_login() -> None:
    if not get_settings().demo_login:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "demo_login_disabled")


@router.get("/users")
def demo_users(session: SessionDep) -> list[UserOut]:
    """Seed users (no Auth0 account) for the demo selector."""
    require_demo_login()
    users = session.exec(select(User).where(User.oauth_provider.is_(None)).order_by(User.name))
    return [user_out(u) for u in users]


@router.post("/auth/demo")
def demo_login(body: DemoLoginIn, request: Request, session: SessionDep) -> UserOut:
    require_demo_login()
    user = session.get(User, body.user_id)
    if user is None or user.oauth_provider is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user_not_found")
    request.session.clear()
    request.session["user_id"] = user.id
    return user_out(user)
