"""Sign in and out, the current user, invitations and password changes (milestone 8).

Browsers get an httpOnly, SameSite=Lax session cookie; scripts may ask for the token and
send it as ``Authorization: Bearer``. No email is sent anywhere: invitation links are shown
once to the person who creates them.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from sqlalchemy import func, select

from app.api.access import Access, AccessDep, load_sites
from app.api.deps import SessionDep
from app.auth.permissions import ORG_WIDE, ROLE_LABEL, ROLE_PERMISSIONS, ROLE_RANK, Permission
from app.auth.service import (
    clear_session_cookie,
    login_throttle,
    me_out,
    pending_invitation,
    revoke_sessions,
    set_session_cookie,
    start_session,
)
from app.core.config import get_settings
from app.core.security import hash_password, password_problem, verify_password
from app.models import AuthSession, Organization, User
from app.operations.audit import audit
from app.schemas.auth import (
    AcceptInvitation,
    InvitationPreview,
    LoginRequest,
    LoginResult,
    MeOut,
    PasswordChange,
    PermissionInfo,
    RoleInfo,
    RolesOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])

BAD_CREDENTIALS = "Email or password is incorrect"


async def _signed_in(
    session: SessionDep,
    response: Response,
    user: User,
    user_agent: str | None,
    *,
    issue_token: bool,
) -> LoginResult:
    token, expires = await start_session(session, user, user_agent)
    await session.commit()
    await session.refresh(user)
    org = await session.get(Organization, user.organization_id)
    assert org is not None
    access = Access(
        user=user,
        organization=org,
        sites=await load_sites(session, user),
        is_platform_org=org.slug == get_settings().platform_org_slug,
    )
    set_session_cookie(response, token, expires)
    return LoginResult(
        **me_out(access).model_dump(), token=token if issue_token else None, expires_at=expires
    )


@router.post("/login", response_model=LoginResult)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    user_agent: Annotated[str | None, Header()] = None,
) -> LoginResult:
    client_ip = request.client.host if request.client else None
    login_throttle.check(body.email, client_ip)
    user = await session.scalar(select(User).where(func.lower(User.email) == body.email))
    ok = verify_password(body.password, user.password_hash if user else None)
    if user is None or not ok or not user.active:
        login_throttle.failed(body.email, client_ip)
        if user is not None:
            audit(
                session,
                action="auth.sign_in_failed",
                entity_type="user",
                entity_id=user.id,
                actor_id=None,
                organization_id=user.organization_id,
                reason="deactivated" if ok else "wrong password",
            )
            await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, BAD_CREDENTIALS)
    login_throttle.succeeded(body.email)
    audit(
        session,
        action="auth.signed_in",
        entity_type="user",
        entity_id=user.id,
        actor_id=user.id,
        organization_id=user.organization_id,
    )
    return await _signed_in(session, response, user, user_agent, issue_token=body.issue_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(access: AccessDep, session: SessionDep) -> Response:
    if access.session_id is not None:
        auth = await session.get(AuthSession, access.session_id)
        if auth is not None and auth.revoked_at is None:
            auth.revoked_at = datetime.now(UTC)
            await session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response)
    return response


@router.get("/me", response_model=MeOut)
async def me(access: AccessDep) -> MeOut:
    return me_out(access)


@router.get("/roles", response_model=RolesOut)
async def roles(_: AccessDep) -> RolesOut:
    """The role and permission table, so the web app can explain who may do what."""
    return RolesOut(
        roles=[
            RoleInfo(
                role=role,
                label=ROLE_LABEL[role],
                rank=ROLE_RANK[role],
                permissions=sorted(ROLE_PERMISSIONS[role], key=lambda p: p.value),
            )
            for role in sorted(ROLE_RANK, key=lambda r: -ROLE_RANK[r])
        ],
        permissions=[
            PermissionInfo(permission=p, organization_wide=p in ORG_WIDE) for p in Permission
        ],
    )


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(body: PasswordChange, access: AccessDep, session: SessionDep) -> Response:
    user = access.user
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect")
    if problem := password_problem(body.new_password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user.password_hash = hash_password(body.new_password)
    await revoke_sessions(session, user.id, except_id=access.session_id)
    audit(
        session,
        action="auth.password_changed",
        entity_type="user",
        entity_id=user.id,
        actor_id=user.id,
        organization_id=user.organization_id,
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/invitations/{token}", response_model=InvitationPreview)
async def preview_invitation(token: str, session: SessionDep) -> InvitationPreview:
    invitation = await pending_invitation(session, token)
    if invitation is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "This invitation link is invalid, used or expired"
        )
    user = await session.get(User, invitation.user_id)
    org = await session.get(Organization, invitation.organization_id)
    assert user is not None and org is not None
    return InvitationPreview(
        email=user.email,
        name=user.name,
        organization=org.name,
        role=user.role,
        role_label=ROLE_LABEL[user.role],
        expires_at=invitation.expires_at,
    )


@router.post("/invitations/accept", response_model=LoginResult)
async def accept_invitation(
    body: AcceptInvitation,
    response: Response,
    session: SessionDep,
    user_agent: Annotated[str | None, Header()] = None,
) -> LoginResult:
    invitation = await pending_invitation(session, body.token)
    if invitation is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "This invitation link is invalid, used or expired"
        )
    user = await session.get(User, invitation.user_id)
    if user is None or not user.active:
        raise HTTPException(status.HTTP_409_CONFLICT, "This account has been deactivated")
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user.password_hash = hash_password(body.password)
    if body.name:
        user.name = body.name
    invitation.accepted_at = datetime.now(UTC)
    await revoke_sessions(session, user.id)
    audit(
        session,
        action="user.invitation_accepted",
        entity_type="user",
        entity_id=user.id,
        actor_id=user.id,
        organization_id=user.organization_id,
    )
    return await _signed_in(session, response, user, user_agent, issue_token=body.issue_token)
