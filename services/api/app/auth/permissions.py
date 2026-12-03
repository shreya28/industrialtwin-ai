"""Roles and permissions (milestone 8): the single source of truth.

A user's role says *what* they may do; their site memberships say *where*. Organization
admins act on every site of their organization. Permissions marked organization-wide do not
take a site. The web app reads this table through ``GET /auth/me`` and never decides access
on its own; every API route enforces it.
"""

from enum import StrEnum

from app.models.operations import UserRole


class Permission(StrEnum):
    # Organization-wide
    ORG_MANAGE = "org.manage"  # organization settings; create, archive and delete sites
    USERS_MANAGE_ALL = "users.manage_all"  # invite and manage anyone in the organization
    PLATFORM_CONTROL = "platform.control"  # simulator, model registry, forced evaluations
    # Milestone 11: connectors, API keys and webhooks belong to the organization.
    INTEGRATIONS_MANAGE = "integrations.manage"
    # Per site
    SITE_VIEW = "site.view"
    SITE_EDIT = "site.edit"  # name, location, timezone
    MACHINES_CONFIGURE = "machines.configure"  # machines, sensors and their limits
    ALERTS_RESPOND = "alerts.respond"  # acknowledge / resolve
    INCIDENTS_CREATE = "incidents.create"
    INCIDENTS_MANAGE = "incidents.manage"  # status, severity, linking alerts
    INCIDENTS_ASSIGN = "incidents.assign"  # assign to anyone (otherwise only to yourself)
    NOTES_ADD = "notes.add"
    WORK_ORDERS_MANAGE = "work_orders.manage"  # create, edit, change status
    WORK_ORDERS_ASSIGN = "work_orders.assign"  # assign to anyone (otherwise only to yourself)
    USERS_INVITE = "users.invite"  # invite and manage lower roles on your own sites
    AUDIT_READ = "audit.read"
    SIMULATIONS_RUN = "simulations.run"  # what-if, optimisation, RL episodes, saved runs
    RECOMMENDATIONS_MANAGE = "recommendations.manage"  # accept / reject / complete, generate
    INTEGRATIONS_VIEW = "integrations.view"  # integration health for your sites


ORG_WIDE: frozenset[Permission] = frozenset(
    {
        Permission.ORG_MANAGE,
        Permission.USERS_MANAGE_ALL,
        Permission.PLATFORM_CONTROL,
        Permission.INTEGRATIONS_MANAGE,
    }
)

_P = Permission
ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.ORG_ADMIN: frozenset(Permission),
    UserRole.SITE_MANAGER: frozenset(
        {
            _P.SITE_VIEW,
            _P.SITE_EDIT,
            _P.MACHINES_CONFIGURE,
            _P.ALERTS_RESPOND,
            _P.INCIDENTS_CREATE,
            _P.INCIDENTS_MANAGE,
            _P.INCIDENTS_ASSIGN,
            _P.NOTES_ADD,
            _P.WORK_ORDERS_MANAGE,
            _P.WORK_ORDERS_ASSIGN,
            _P.USERS_INVITE,
            _P.AUDIT_READ,
            _P.SIMULATIONS_RUN,
            _P.RECOMMENDATIONS_MANAGE,
            _P.INTEGRATIONS_VIEW,
        }
    ),
    UserRole.MAINTENANCE_ENGINEER: frozenset(
        {
            _P.SITE_VIEW,
            _P.ALERTS_RESPOND,
            _P.INCIDENTS_CREATE,
            _P.INCIDENTS_MANAGE,
            _P.NOTES_ADD,
            _P.WORK_ORDERS_MANAGE,
            _P.SIMULATIONS_RUN,
            _P.RECOMMENDATIONS_MANAGE,
        }
    ),
    UserRole.OPERATOR: frozenset(
        {_P.SITE_VIEW, _P.ALERTS_RESPOND, _P.INCIDENTS_CREATE, _P.NOTES_ADD}
    ),
    UserRole.VIEWER: frozenset({_P.SITE_VIEW}),
}

# Higher rank = more privilege. You may only grant or manage roles strictly below your own
# (organization admins may manage every role, including other admins).
ROLE_RANK: dict[UserRole, int] = {
    UserRole.VIEWER: 0,
    UserRole.OPERATOR: 1,
    UserRole.MAINTENANCE_ENGINEER: 2,
    UserRole.SITE_MANAGER: 3,
    UserRole.ORG_ADMIN: 4,
}

ROLE_LABEL: dict[UserRole, str] = {
    UserRole.ORG_ADMIN: "Organization admin",
    UserRole.SITE_MANAGER: "Site manager",
    UserRole.MAINTENANCE_ENGINEER: "Maintenance engineer",
    UserRole.OPERATOR: "Operator",
    UserRole.VIEWER: "Viewer",
}

# Roles that can be given incidents and work orders.
ASSIGNABLE_ROLES: frozenset[UserRole] = frozenset(
    {UserRole.ORG_ADMIN, UserRole.SITE_MANAGER, UserRole.MAINTENANCE_ENGINEER, UserRole.OPERATOR}
)


def has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def can_grant(granter: UserRole, role: UserRole) -> bool:
    """Whether someone with ``granter`` may give (or manage someone with) ``role``."""
    if granter is UserRole.ORG_ADMIN:
        return True
    if not has_permission(granter, Permission.USERS_INVITE):
        return False
    return ROLE_RANK[role] < ROLE_RANK[granter]
