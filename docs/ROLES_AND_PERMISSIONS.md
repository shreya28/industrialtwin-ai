# Roles and permissions (milestone 8)

The single source of truth is
[`services/api/app/auth/permissions.py`](../services/api/app/auth/permissions.py). The web app
reads the caller's permissions from `GET /api/v1/auth/me` and the full table from
`GET /api/v1/auth/roles` (Settings → Roles & permissions). It only hides what a role can't
do. **Every API route enforces the same table on the server.**

## Model

- An **organization** owns **sites**. Machines, sensors, telemetry, predictions, anomalies,
  alerts, incidents, work orders, notifications and audit records all belong to one site,
  through the machine they concern.
- Each **user** belongs to exactly one organization and has one **role**. The role says *what*
  they may do.
- **Site memberships** say *where* they may do it. Organization admins reach every site of
  their organization and need no memberships.
- A user's status is **invited** (has a pending one-time link, no password yet), **active**,
  or **deactivated**. Deactivating someone ends all their sessions immediately. People are
  never deleted, so their history stays attributed.

## Roles

| Role | Typical person |
|---|---|
| Organization admin | Runs the organization: settings, sites, everyone's access |
| Site manager | Runs one or more sites: machines, people with lower roles, assignments |
| Maintenance engineer | Works incidents and maintenance, runs simulations |
| Operator | Watches the floor, responds to alerts, opens incidents, adds notes |
| Viewer | Read-only access to their sites |

## Permission matrix

✓ = granted. Permissions marked *org-wide* don't take a site. All others apply only on the
sites the user can reach.

| Permission | Meaning | Admin | Site mgr | Maint. eng. | Operator | Viewer |
|---|---|:-:|:-:|:-:|:-:|:-:|
| `org.manage` *(org-wide)* | Organization settings; create, archive, restore and delete sites | ✓ | | | | |
| `users.manage_all` *(org-wide)* | Invite and manage anyone in the organization, including other admins | ✓ | | | | |
| `platform.control` *(org-wide)* | Simulator control, model registry (promote/rollback), forced alert and prediction runs. **Only admins of the platform organization** (`PLATFORM_ORG_SLUG`, default `default`) | ✓ | | | | |
| `site.view` | Machines, telemetry, predictions, anomalies, alerts, incidents, work orders, fleet overview | ✓ | ✓ | ✓ | ✓ | ✓ |
| `site.edit` | Site name, location, timezone | ✓ | ✓ | | | |
| `machines.configure` | Add, edit and delete machines and sensors, and set their limits | ✓ | ✓ | | | |
| `alerts.respond` | Acknowledge and resolve alerts | ✓ | ✓ | ✓ | ✓ | |
| `incidents.create` | Open incidents (by hand or from an alert) | ✓ | ✓ | ✓ | ✓ | |
| `incidents.manage` | Change incident status, severity and details; link alerts | ✓ | ✓ | ✓ | | |
| `incidents.assign` | Assign incidents to someone else (without it, only to yourself) | ✓ | ✓ | | | |
| `notes.add` | Add notes to incidents and work orders | ✓ | ✓ | ✓ | ✓ | |
| `work_orders.manage` | Create and edit work orders, change their status | ✓ | ✓ | ✓ | | |
| `work_orders.assign` | Assign work orders to someone else (without it, only to yourself) | ✓ | ✓ | | | |
| `users.invite` | Invite and manage people with a **lower** role on **your own** sites | ✓ | ✓ | | | |
| `audit.read` | Read the audit log for your sites | ✓ | ✓ | | | |
| `simulations.run` | What-if simulations, optimisation, RL episodes, saved runs | ✓ | ✓ | ✓ | | |
| `recommendations.manage` | Accept, reject and complete analytics recommendations; regenerate them | ✓ | ✓ | ✓ | | |
| `integrations.manage` *(org-wide)* | Connectors, weather sources, API keys, webhooks: create, configure, test, retry, delete; integration metrics ([docs/INTEGRATIONS.md](INTEGRATIONS.md)) | ✓ | | | | |
| `integrations.view` | See the status of integrations on your sites | ✓ | ✓ | | | |

## Who may manage whom

- Organization admins may give any role, including admin, and manage anyone in their
  organization. The API refuses to deactivate or demote the **last active admin** (409).
- Site managers may invite, edit, deactivate and reactivate only people whose role is
  **below** theirs (engineer, operator, viewer), and only on sites they belong to: every site
  of the person they manage must be one of the manager's sites. They can't give access to a
  site they don't have.
- Nobody can change their own role, sites or active state.
- Invitation links are single use and expire after `INVITATION_TTL_HOURS` (default 72). They
  are shown once to the inviter, who passes them on. **No email is sent.** Reissuing a link
  invalidates the previous one.

## How the API answers

| Situation | Status |
|---|---|
| No session, or an expired, revoked or deactivated one | **401** |
| Signed in but the role lacks the permission | **403** |
| A record on a site you can't reach, or in another organization | **404**: indistinguishable from "does not exist", so nothing leaks |
| A `site_id` filter naming a site you can't reach | **404** |
| Creating something on a site you can't reach | **422**, the same answer as for a site that doesn't exist |
| A change on an **archived** site | **409**: archived sites are read-only, their history stays visible |
| A cookie-authenticated change from a foreign `Origin` | **403** (CSRF protection) |
| Too many failed sign-ins for one email | **429** for `LOGIN_LOCKOUT_S` |

Lists (machines, alerts, incidents, work orders, notifications, users, audit, fleet overview)
are always filtered to the caller's sites before paging, so totals never count hidden rows.

## Real-time stream (`/ws/live`)

- The socket needs a session (the `itw_session` cookie from the same origin as the web app,
  or an `Authorization: Bearer` header). Without one it closes with code **1008**.
- Every event is filtered per connection:
  - Readings, machine states, predictions and anomalies are sent only for machines on the
    caller's non-archived sites.
  - `alerts` and `notifications` are bare "refetch" signals. Notifications go only to the
    people whose inbox changed.
  - Simulator and drift events go only to the platform organization.
  - Unknown event types are dropped.
- The session is checked again every 15 seconds. Signing out, being deactivated or losing the
  session closes the socket (1008), and the web app returns to the sign-in page.

## Audit log

- Covers:
  - sign-ins and failed sign-ins;
  - invitations sent, reissued, revoked and accepted;
  - role, site-access, name and active changes;
  - organization and site changes;
  - machine and sensor configuration;
  - alert, incident and work-order changes.
- Each record has the actor (empty for system actions), action, resource type and id, site,
  organization, timestamp and the changed fields.
- **Append-only.** A database trigger rejects every `UPDATE` and `DELETE` on `audit_log`,
  whoever sends it. There is no API to change or remove records.
- Settings → Audit log searches, filters by action group, site and date range, and pages on
  the server.
