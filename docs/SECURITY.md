# Security review (milestone 12)

What was reviewed, what was found and fixed, and what is still open.

**Scope of this review.** This was an AI-assisted code review carried out during development:
- every API route module under `services/api/app/api/v1/routes/`;
- authentication and RBAC;
- the WebSocket, MQTT, integration and webhook paths;
- configuration and the deployment files.

It was combined with automated scanners and checked against the running staging stack. It is
**not** a third-party penetration test, and it does not replace one before handling real
customer data.

## 1. Controls in place

| Area | Control |
|---|---|
| Authentication | scrypt password hashes with per-user salt; session cookie `HttpOnly`, `SameSite=Lax`, `Secure` required outside development; login throttled per email **and** per client IP |
| Authorization | Organization → site → role RBAC on every route ([ROLES_AND_PERMISSIONS.md](ROLES_AND_PERMISSIONS.md)); every query scoped by organization; platform-only actions limited to admins of the platform organization |
| CSRF | `SameSite=Lax` cookie plus JSON-only write endpoints; CORS restricted to configured origins, methods and headers (wildcard refused outside development) |
| Injection | SQLAlchemy bound parameters throughout; no string-built SQL from request input. The Copilot's tools take typed arguments, not SQL. |
| XSS | React escaping; no `dangerouslySetInnerHTML` on user content; production CSP in the web app and a strict `default-src 'none'` CSP on API responses |
| SSRF | Webhook and connector targets resolved and refused if private, loopback or link-local (allowed only in development/test, or by an explicit setting); webhook connections pinned to the vetted IP, which defeats DNS rebinding |
| Secrets | Read from the environment only. Integrations reference a variable *name* restricted to their own organization's `ITW_SECRET_<ORG>_` prefix. API keys stored as hashes and shown once. Logs scrub secrets. |
| Request limits | 2 MB API body limit (413), 5 MB at the proxy; per-API-key rate limit, safe under concurrent requests |
| Headers | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, COOP, HSTS on HTTPS; `Server` header removed at the proxy |
| MQTT | Production broker: anonymous access off, password file, per-user ACLs; a device may publish only under its own site segment |
| Errors | Unhandled errors return a generic message with a request ID; no stack traces or exception text |
| Deployment | Only the proxy publishes ports; `/metrics`, `/readyz`, `/docs` and `/openapi.json` blocked at the proxy; containers run with `no-new-privileges`; the API refuses to start with unsafe production settings |
| Supply chain | CI runs `pip-audit` and `npm audit`, gitleaks over the full history, Trivy on the compose/Docker config and the built images, plus Dependabot |

## 2. Findings fixed in this milestone

| Severity | Finding | Fix |
|---|---|---|
| High | **Cross-tenant secret read.** An organization admin could set an integration's `secret_env` to any `ITW_SECRET_*` name, including another tenant's, and use the connection test to make the server use that secret. | Non-platform organizations may only reference `ITW_SECRET_<THEIR_SLUG>_*`. This is checked on save, on test and at connector start. The catalog shows each organization its prefix. |
| Medium | **Connector SSRF.** MQTT and OPC UA connectors could be pointed at internal hosts (database, Redis, cloud metadata). | Targets are resolved and vetted before every session, and refused if private unless `CONNECTOR_ALLOW_PRIVATE_TARGETS` is set. A TLS CA file must sit inside `INTEGRATIONS_CA_DIR`. |
| Medium | **Webhook DNS rebinding.** The URL was vetted, then resolved again at send time. | The request connects to the vetted IP, with the original `Host` header and TLS SNI. |
| Medium | **No request body limit.** | `MAX_REQUEST_BYTES` (default 2 MB) checked from `Content-Length` and while streaming; the proxy adds 5 MB. |
| Medium | **API-key rate-limit race.** Concurrent requests could all pass the count check. | A per-key transaction advisory lock, and the request row is reserved before handling. A test sends 8 concurrent requests and gets exactly 3 × 200 and 5 × 429. |
| Low | `recommendation_key` duplicate check looked across all organizations, so one tenant could block another's work order and learn that a key exists. | Scoped to the caller's organization. |
| Low | Login throttle was per email only, so password spraying across many emails was not slowed. | An additional per-client-IP failure limit (`LOGIN_MAX_FAILURES_PER_IP`), with bounded memory. |
| Low | Linking an alert to an incident did not check write access on the alert's site. | Requires `incidents.manage` and write access to that site. |

Regression tests for each fix are in `services/api/tests/test_production_readiness.py`.

## 3. Open items (accepted for now, documented)

| Item | Risk | Note |
|---|---|---|
| Email existence | Sign-up and invitation responses can reveal that an email is already registered | Emails are globally unique by design. The login throttle limits enumeration speed. |
| Twin / RL lookups by tag | Simulation endpoints look up a machine by its tag, and access is checked on the resolved asset | Low; worth moving to ID-based lookups |
| Model registry | Model metadata (names, versions, metrics) is visible to every signed-in tenant; changing it is platform-only | Contains no tenant data |
| Alert broadcast timing | Live alert pings are fanned out and then filtered per connection | Timing could hint that activity exists elsewhere; no content leaks |
| Invitation tokens in URLs | A token sits in the invite link | Mitigated by `Referrer-Policy: no-referrer`, route-template logging, expiry and single use |
| Last-admin race | Two simultaneous demotions could leave an organization with no admin | Needs a row lock; recovery is possible through the platform organization |
| `/api/v1/health` | Shows version and environment name | Low; can be trimmed if wanted |
| In-memory login throttle | Per process; resets on restart and is not shared between API replicas | Fine for the single-node deployment documented here; move it to Redis before scaling out |
| Web CSP | Allows `'unsafe-inline'` for scripts and styles (needed by Next.js without nonces) | Nonce-based CSP is a follow-up |
| Third-party test | No external penetration test has been done | Recommended before real customer data |

## 4. Reporting

Report security problems privately to the repository owner, not in a public issue.
