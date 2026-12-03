"""Organizations, site access, sign-in sessions, invitations and a tamper-proof audit log
(milestone 8).

Existing data is kept:

* one organization, slug ``default``, is created and owns every existing site and user;
* milestone 7 roles map to the new ones (manager -> site_manager, engineer and technician
  -> maintenance_engineer, operator -> operator), and those users get access to every
  existing site so nobody loses what they could see. They have no password yet, so they
  cannot sign in until an admin issues them an invitation link;
* existing audit rows are attributed to the default organization and, where the entity is
  a machine's alert, incident or work order, to that machine's site.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_ROLES = ("org_admin", "site_manager", "maintenance_engineer", "operator", "viewer")
OLD_ROLES = ("operator", "technician", "engineer", "manager")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# Fills site_id / organization_id from the entity when the writer did not supply them.
AUDIT_SCOPE_FN = """
CREATE FUNCTION audit_log_fill_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.site_id IS NULL THEN
    NEW.site_id := CASE NEW.entity_type
      WHEN 'site' THEN NEW.entity_id
      WHEN 'asset' THEN (SELECT site_id FROM assets WHERE id = NEW.entity_id)
      WHEN 'sensor' THEN (SELECT a.site_id FROM sensors s JOIN assets a ON a.id = s.asset_id
                          WHERE s.id = NEW.entity_id)
      WHEN 'alert' THEN (SELECT a.site_id FROM alerts x JOIN assets a ON a.id = x.asset_id
                         WHERE x.id = NEW.entity_id)
      WHEN 'incident' THEN (SELECT a.site_id FROM incidents x JOIN assets a ON a.id = x.asset_id
                            WHERE x.id = NEW.entity_id)
      WHEN 'work_order' THEN (SELECT a.site_id FROM work_orders x
                              JOIN assets a ON a.id = x.asset_id WHERE x.id = NEW.entity_id)
      ELSE NULL
    END;
  END IF;
  IF NEW.organization_id IS NULL THEN
    IF NEW.site_id IS NOT NULL THEN
      NEW.organization_id := (SELECT organization_id FROM sites WHERE id = NEW.site_id);
    ELSIF NEW.entity_type = 'user' THEN
      NEW.organization_id := (SELECT organization_id FROM users WHERE id = NEW.entity_id);
    ELSIF NEW.actor_id IS NOT NULL THEN
      NEW.organization_id := (SELECT organization_id FROM users WHERE id = NEW.actor_id);
    END IF;
  END IF;
  RETURN NEW;
END $$;
"""

AUDIT_IMMUTABLE_FN = """
CREATE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only (% refused)', TG_OP
    USING ERRCODE = 'insufficient_privilege';
END $$;
"""


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("slug", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
        sa.UniqueConstraint("slug", name=op.f("uq_organizations_slug")),
    )
    op.execute("INSERT INTO organizations (slug, name) VALUES ('default', 'Default organization')")
    default_org = "(SELECT id FROM organizations WHERE slug = 'default')"

    # Sites belong to an organization and can be archived.
    op.add_column("sites", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.add_column("sites", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(f"UPDATE sites SET organization_id = {default_org}")  # noqa: S608 (constants)
    op.alter_column("sites", "organization_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_sites_organization_id_organizations"),
        "sites",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_sites_organization_id"), "sites", ["organization_id"])

    # Users become accounts in one organization, with the new roles.
    op.add_column("users", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.add_column("users", sa.Column("password_hash", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(f"UPDATE users SET organization_id = {default_org}")  # noqa: S608 (constants)
    op.alter_column("users", "organization_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_users_organization_id_organizations"),
        "users",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_users_organization_id"), "users", ["organization_id"])
    op.drop_constraint(op.f("ck_users_user_role"), "users", type_="check")
    op.execute(
        "UPDATE users SET role = CASE role "
        "WHEN 'manager' THEN 'site_manager' "
        "WHEN 'engineer' THEN 'maintenance_engineer' "
        "WHEN 'technician' THEN 'maintenance_engineer' "
        "ELSE role END"
    )
    op.create_check_constraint("user_role", "users", f"role IN ({_in(NEW_ROLES)})")

    op.create_table(
        "site_memberships",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_site_memberships_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["site_id"],
            ["sites.id"],
            name=op.f("fk_site_memberships_site_id_sites"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "site_id", name=op.f("pk_site_memberships")),
    )
    op.create_index(op.f("ix_site_memberships_site_id"), "site_memberships", ["site_id"])
    # Milestone 7 users could see every machine: keep that for the sites that exist now.
    op.execute(
        "INSERT INTO site_memberships (user_id, site_id) "
        "SELECT u.id, s.id FROM users u CROSS JOIN sites s"
    )

    op.create_table(
        "auth_sessions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(length=200), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_sessions_token_hash")),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])

    op.create_table(
        "invitations",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                *NEW_ROLES,
                name="invitation_role",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("invited_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_invitations_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_invitations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_id"],
            ["users.id"],
            name=op.f("fk_invitations_invited_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_invitations_token_hash")),
    )
    op.create_index("ix_invitations_user_id", "invitations", ["user_id"])

    # Audit log: scoped to organization and site, and append-only.
    op.add_column("audit_log", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.add_column("audit_log", sa.Column("site_id", sa.Uuid(), nullable=True))
    for table in ("alerts", "incidents", "work_orders"):  # constant names, no input
        entity = table.rstrip("s")
        op.execute(
            f"UPDATE audit_log l SET site_id = a.site_id FROM {table} x "  # noqa: S608
            f"JOIN assets a ON a.id = x.asset_id "
            f"WHERE l.entity_type = '{entity}' AND l.entity_id = x.id"
        )
    op.execute(f"UPDATE audit_log SET organization_id = {default_org}")  # noqa: S608
    op.create_index("ix_audit_log_organization_id_at", "audit_log", ["organization_id", "at"])
    op.create_index("ix_audit_log_site_id_at", "audit_log", ["site_id", "at"])
    op.execute(AUDIT_SCOPE_FN)
    op.execute(AUDIT_IMMUTABLE_FN)
    op.execute(
        "CREATE TRIGGER audit_log_fill_scope BEFORE INSERT ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_fill_scope()"
    )
    op.execute(
        "CREATE TRIGGER audit_log_immutable BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION audit_log_immutable()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_log_immutable ON audit_log")
    op.execute("DROP TRIGGER audit_log_fill_scope ON audit_log")
    op.execute("DROP FUNCTION audit_log_immutable()")
    op.execute("DROP FUNCTION audit_log_fill_scope()")
    op.drop_index("ix_audit_log_site_id_at", table_name="audit_log")
    op.drop_index("ix_audit_log_organization_id_at", table_name="audit_log")
    op.drop_column("audit_log", "site_id")
    op.drop_column("audit_log", "organization_id")

    op.drop_index("ix_invitations_user_id", table_name="invitations")
    op.drop_table("invitations")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index(op.f("ix_site_memberships_site_id"), table_name="site_memberships")
    op.drop_table("site_memberships")

    op.drop_constraint(op.f("ck_users_user_role"), "users", type_="check")
    op.execute(
        "UPDATE users SET role = CASE role "
        "WHEN 'org_admin' THEN 'manager' "
        "WHEN 'site_manager' THEN 'manager' "
        "WHEN 'maintenance_engineer' THEN 'engineer' "
        "WHEN 'viewer' THEN 'operator' "
        "ELSE role END"
    )
    op.create_check_constraint("user_role", "users", f"role IN ({_in(OLD_ROLES)})")
    op.drop_index(op.f("ix_users_organization_id"), table_name="users")
    op.drop_constraint(op.f("fk_users_organization_id_organizations"), "users", type_="foreignkey")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "password_hash")
    op.drop_column("users", "organization_id")

    op.drop_index(op.f("ix_sites_organization_id"), table_name="sites")
    op.drop_constraint(op.f("fk_sites_organization_id_organizations"), "sites", type_="foreignkey")
    op.drop_column("sites", "archived_at")
    op.drop_column("sites", "organization_id")
    op.drop_table("organizations")
