# Mobile app (milestone 13)

`apps/mobile` is the field companion to the web app: the same API, accounts, roles, sites and
records, in an Expo / React Native app for Android and iOS. There is no separate mobile backend.
The only server-side addition is push device registration and a push delivery channel.

## What it does

| Area | Screens | API used |
|---|---|---|
| Sign-in | `login` | `POST /auth/login` (`issue_token: true`), `GET /auth/me`, `POST /auth/logout` |
| Dashboard | `(tabs)/index` | `/operations/summary`, `/dashboard/overview`, `/machines`, `/analytics/operations` |
| Machines | `(tabs)/machines`, `machines/[id]` | `/machines`, `/machines/{id}`, `/readings`, `/health`, `/anomalies`, `/operations/machines/{id}/timeline`, WebSocket `/ws/live` |
| Alerts & incidents | `(tabs)/alerts`, `alerts/[id]`, `incidents/[id]` | `/alerts` (+ `acknowledge`, `resolve`, `incident`), `/incidents` (+ `status`, `notes`, `assign`) |
| Maintenance | `(tabs)/maintenance`, `work-orders/[id]` | `/work-orders` (+ `status`, `notes`, `assign`) |
| AI Copilot | `(tabs)/copilot` | `/copilot/status`, `/copilot/conversations` (+ `messages`, `retry`) |
| Inbox | `notifications` | `/notifications`, `/read`, `/read-all` |
| Account | `settings` | `/auth/me`, `/health`, push status |
| Push | (background) | `POST /notifications/devices`, `POST /notifications/devices/unregister` |

Every screen shows real API data. There are no placeholder or demo screens.

### Authentication and permissions
- **Tokens.** The app signs in with `issue_token: true` and receives an opaque session token
  (the same session type as the web cookie, 12 h by default). It is sent as
  `Authorization: Bearer`, never as a cookie.
- **Token storage.** The token lives in the iOS Keychain or the Android Keystore through
  `expo-secure-store`, readable only after first unlock and never moved to another device.
- **Expiry.** Sessions cannot be refreshed. When the expiry passes, or any request returns 401,
  the app clears the token and the offline cache and returns to sign-in with the reason.
- **Permissions.** Controls are shown or hidden with the same `can()` rules as the web app
  (`lib/permissions.ts`). The API still enforces every permission. A 403 shows the server's
  reason, and a record on another site reads as "not found".

### Live data
The app uses the existing `/ws/live` WebSocket with the Bearer token in the handshake.
- **Reconnects.** It reconnects with exponential backoff (1 → 30 s, ±20 %), after 45 s of
  silence, when the app returns to the foreground and when the network comes back.
- **Revoked sessions.** A policy close (1008) re-checks `/auth/me`, so a revoked session signs
  the user out.
- **Status in the UI.** The header shows whether live data is on. Each list shows when its data
  was fetched.
- **Events that cause a refetch.** Alerts and notifications events. Human alert, incident and
  work-order changes send no live event (an API limitation from M7), so those lists refresh on
  pull, on open and on notifications.

### Offline and poor networks
- **Requests.** Every request has a timeout (15 s; Copilot answers 90 s).
- **Read-only cache.** Lists and detail records are cached per user in AsyncStorage for up to
  7 days. When the network fails they are shown with an "Offline — showing data from …" or
  "Could not refresh" banner. The cache is cleared on sign-out.
- **Never cached.** Copilot conversations and tokens are never cached. A 403 or 404 deletes the
  cached copy of that record, so data from a site the user lost access to is not shown.
- **Writes.** Writes are never queued offline: the action fails with a message, and the user
  can retry.
- **Offline start.** A start without a network opens with the last profile, marked as not
  verified, until the server confirms the session.

### Copilot
It is the same Copilot as the web app, with the same backend, tools, permissions, rate limits
and grounded mode.
- **Context.** Machine, alert, incident and work-order screens open it with that record as
  context and suggested questions.
- **Answers.** Answers list their sources. Sources the app has a screen for are links.
- **Failures.** A failed answer can be retried (`/retry`). A 429 says to wait, and offline the
  composer is disabled.
- **Charts.** Charts in answers are summarised in text. The full chart is on the machine
  screen or in the web app.

### Push notifications
Push is an addition to the in-app inbox: the inbox stays the record, and a push only prompts
the user to open the app.

- **What is pushed:**
  - critical alerts;
  - an incident opened, or assigned to you;
  - a work order assigned to you;
  - maintenance due or overdue.

  Status changes stay in the inbox only.
- **Lock screen.** The visible text is generic ("Critical alert", "Open IndustrialTwin AI to
  view the details."). Machine names, sites and readings are never in the payload. Android
  channels use private lock-screen visibility.
- **Data payload.** Only `notification_id`, `kind`, `entity_type` and `entity_id`. A tap opens
  the record, or the inbox, after sign-in if the session had ended.
- **Device lifecycle.**
  - The device registers after each verified sign-in, and unregisters on sign-out.
  - A token that moves to another account is reassigned.
  - Tokens the provider reports as `DeviceNotRegistered` are disabled.
  - Tokens are never logged and are masked in API responses.

## Setup

```bash
cd apps/mobile
npm install
cp ../../.env.example ../../.env   # if not done already
npx expo start                      # dev server; press i / a, or scan with a dev build
```

| Variable (app) | Purpose |
|---|---|
| `EXPO_PUBLIC_API_URL` | API base URL, without `/api/v1`. Default `http://localhost:8000`. On a phone, use an address the phone can reach, such as `http://192.168.1.20:8000`, and add the dev server origin to `CORS_ORIGINS` for the web preview. In production it must be `https://`. |
| `EXPO_PUBLIC_EAS_PROJECT_ID` | EAS project id for push tokens. You can instead set `expo.extra.eas.projectId` (written by `eas init`). Without it, Settings shows push as "not configured". |

`EXPO_PUBLIC_*` values are compiled into the app. Never put a secret in them.

| Variable (API) | Purpose |
|---|---|
| `NOTIFICATION_CHANNELS` | `in_app` (default) or `in_app,push` |
| `EXPO_ACCESS_TOKEN` | Needed only if "enhanced push security" is enabled for the Expo project |
| `PUSH_TIMEOUT_S` | Timeout for each request to the push service (default 10) |
| `PUSH_EXPO_URL` | Push service endpoint. The default is Expo's; override it only for testing |

### Enabling real push delivery
1. `npx eas-cli@latest init` links the app to an EAS project and writes the project id.
2. Android (FCM V1):
   - create a Firebase project;
   - generate a service-account key (Settings → Service accounts);
   - upload it with `eas credentials` (Android → Google Service Account → FCM V1);
   - add `google-services.json` and set `expo.android.googleServicesFile`.

   Keep the service-account JSON out of git.
3. iOS (APNs) needs a paid Apple Developer account. Let `eas build` create the push key when it
   asks, or run `eas credentials`.
4. Build a development or production app with `eas build`. Remote push does not work in Expo
   Go on Android (since SDK 53) or on simulators.
5. On the API, set `NOTIFICATION_CHANNELS=in_app,push` and restart. Run migration `0012` first:
   `alembic upgrade head`, or the `api-init` container.
6. Sign in on the phone and allow notifications. Settings should show "On" with a masked token.

### Builds
- **App identifiers.** `app.json` uses the placeholder `com.example.industrialtwin` for the iOS
  bundle id and the Android package. Change both to an identifier you own before any store
  build.
- **Native folders.** `ios/` and `android/` are generated by `expo prebuild` or EAS
  (Continuous Native Generation) and are not committed.

```bash
npx expo export --platform ios       # JS bundle check (also run in CI)
npx expo export --platform android
npx eas-cli@latest build --profile development --platform android   # needs an Expo account
```

## Tests

```bash
npm run lint
npm run typecheck   # generates typed routes, so every in-app link is type-checked
npm test            # Jest (jest-expo) + React Native Testing Library
```

The tests cover:
- the API client: Bearer header, no cookies, timeout, offline, 401 sign-out versus 403;
- the session lifecycle: sign-in, secure storage, restore, offline restore, expiry, revocation,
  sign-out and cache wipe;
- the permission helpers and status transitions;
- the live feed: connect, dispatch, backoff reconnect, silence, the 1008 re-check;
- caching: stale copies, and dropping copies on 403/404;
- push: registration, denial, not configured, unregister, tap routing;
- the Copilot helpers, and the list and chart helpers;
- the detail screens: role-gated actions, required resolution or completion notes, server
  refusals.

Native modules (secure store, notifications, NetInfo, AsyncStorage) and `fetch` are replaced
with in-memory fakes. Nothing calls a real server or push provider.

## Limitations (as of this milestone)
- **Not checked on a device.** No Android or iOS device, simulator or emulator build was run
  here: there is no Xcode or Android SDK on the build machine. What was verified:
  - TypeScript, lint and unit/integration tests;
  - JS bundles for both platforms (`expo export`);
  - the generated native projects (`expo prebuild` into a temporary folder): the Android
    manifest has `POST_NOTIFICATIONS` and the default notification channel, and the iOS
    project has the `aps-environment` entitlement.
- **Push not tested end to end.** Push delivery was not tested with a real device or with
  APNs/FCM. It needs an EAS project and credentials. The server side was tested against a fake
  Expo endpoint, and the app side with mocked notification modules.
- **Web preview.** The web build is a development preview only. A browser WebSocket cannot
  send the Bearer header, so live updates are off there, and push is unsupported.
- **Copilot charts.** Charts in Copilot answers are not drawn on mobile.
- **No session refresh.** Users sign in again after the session TTL (12 h by default).
- **Scheduling.** A work order is scheduled with preset times (tomorrow, in two days, in a
  week, 09:00 local). There is no date picker.
- **Dependency versions.** `expo-doctor` reports newer patch or minor releases of `expo`,
  `expo-router` and `@expo/ui` than the versions pinned before this milestone.
