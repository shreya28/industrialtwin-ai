"""Milestone 8 API schemas: sign-in, the current user, organization, members, invitations."""

import uuid
from datetime import datetime
from typing import ClassVar, Literal

from pydantic import BaseModel, Field

from app.auth.permissions import Permission
from app.models.operations import UserRole
from app.schemas.common import Name, PatchModel
from app.schemas.operations import Email, Strict

UserStatus = Literal["invited", "active", "deactivated"]


class LoginRequest(Strict):
    email: Email
    password: str = Field(min_length=1, max_length=256)
    # API clients (scripts, tests) may ask for the token in the body; browsers use the
    # httpOnly cookie and should leave this false.
    issue_token: bool = False


class OrganizationOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str


class OrganizationUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"name"})
    name: Name | None = None


class SiteAccessOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    archived: bool


class MeUser(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: UserRole
    role_label: str


class MeOut(BaseModel):
    user: MeUser
    organization: OrganizationOut
    permissions: list[Permission] = Field(
        description="What the role allows; site permissions apply to the listed sites"
    )
    all_sites: bool = Field(description="Organization admins reach every site")
    sites: list[SiteAccessOut]
    is_platform_org: bool


class LoginResult(MeOut):
    token: str | None = None
    expires_at: datetime


class RoleInfo(BaseModel):
    role: UserRole
    label: str
    rank: int
    permissions: list[Permission]


class PermissionInfo(BaseModel):
    permission: Permission
    organization_wide: bool


class RolesOut(BaseModel):
    roles: list[RoleInfo]
    permissions: list[PermissionInfo]


class InvitationPreview(BaseModel):
    email: str
    name: str
    organization: str
    role: UserRole
    role_label: str
    expires_at: datetime


class AcceptInvitation(Strict):
    token: str = Field(min_length=16, max_length=128)
    name: Name | None = None
    password: str = Field(min_length=1, max_length=256)
    issue_token: bool = False  # as for LoginRequest


class PasswordChange(Strict):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class MemberRead(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: UserRole
    role_label: str
    status: UserStatus
    site_ids: list[uuid.UUID] = Field(
        description="Sites the user can reach, limited to the sites the caller can see"
    )
    all_sites: bool
    last_login_at: datetime | None
    created_at: datetime
    invitation_expires_at: datetime | None = None
    can_manage: bool = Field(description="Whether the caller may change this user")


class InviteRequest(Strict):
    name: Name
    email: Email
    role: UserRole
    site_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)


class InviteResult(BaseModel):
    user: MemberRead
    invitation_url: str = Field(description="Shown once. No email is sent; share it yourself.")
    expires_at: datetime


class MemberUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"name", "role", "active", "site_ids"})
    name: Name | None = None
    role: UserRole | None = None
    active: bool | None = None
    site_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)
