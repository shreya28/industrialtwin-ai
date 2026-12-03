"""The caller's organization (milestone 8). Organizations are created with the
``create_admin`` script; there is no public sign-up."""

from fastapi import APIRouter

from app.api.access import AccessDep
from app.api.deps import SessionDep
from app.auth.permissions import Permission
from app.models import Organization
from app.operations.audit import audit
from app.schemas.auth import OrganizationOut, OrganizationUpdate

router = APIRouter(prefix="/organization", tags=["organization"])


@router.get("", response_model=OrganizationOut)
async def get_organization(access: AccessDep) -> Organization:
    return access.organization


@router.patch("", response_model=OrganizationOut)
async def update_organization(
    body: OrganizationUpdate, session: SessionDep, access: AccessDep
) -> Organization:
    access.require(Permission.ORG_MANAGE)
    org = await session.get(Organization, access.organization.id)
    assert org is not None
    changes = {k: (getattr(org, k), v) for k, v in body.changes().items() if getattr(org, k) != v}
    for field, (_, value) in changes.items():
        setattr(org, field, value)
    if changes:
        audit(
            session,
            action="organization.updated",
            entity_type="organization",
            entity_id=org.id,
            actor_id=access.user.id,
            organization_id=org.id,
            fields=changes,
        )
    await session.commit()
    await session.refresh(org)
    return org
