# ADI Smart Management

A locally runnable pilot for branch menus, catalogue approvals, sales KPIs, and shift operations. This repository contains application code and synthetic test fixtures only. **It is not a live branch deployment.**

## Local setup (Python 3.12)

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
export ADI_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
flask --app adi init-db
flask --app adi add-branch demo "Demo Store"
flask --app adi add-user manager1 --role manager --branch demo
flask --app adi add-user manager2 --role manager --branch demo
flask --app adi run --host 127.0.0.1
```

Choose separate passwords when prompted. Open http://127.0.0.1:5000. Use distinct editor and reviewer accounts for catalogue publishing. No preloaded users, default passwords, or real data. To run a local WSGI smoke test, use `waitress-serve --listen=127.0.0.1:8080 --call adi:create_app`.

| Screen | Pilot behavior |
|---|---|
| `/catalogue` | Draft, approve, publish, archive and restore prior versions as drafts; atomic catalogue CSV import |
| `/menu/demo` | Public published snapshots only; category filter, search, Arabic product names when supplied |
| `/kpi` | Branch sales CSV import/export, weekly targets, separate units, prior Mon–Thu baseline, shift/employee-code contribution |
| `/operations` | Branch handover records, assignment, acknowledgement, close, search and overdue flags; generic operations record types |

The catalogue shows a QR download only after `ADI_PUBLIC_BASE_URL` is configured. Its generated link uses that configured base, not a request's host header. Do not print until the final URL is HTTPS, publicly accessible, and tested on phones.

## Verification and deployment boundaries

```sh
python -m pip check
python -m pytest -q
```

The factory enforces authenticated roles, branch scope and CSRF on writes. Passwords are hashed, cookies are HttpOnly/SameSite, and actions are logged. For deployment: a separate private environment with HTTPS, stable secret storage, `ADI_COOKIE_SECURE=1`, private persistent storage, backup/restore testing, and organizational access review are required. The local rate limiter directly sees the trusted remote IP; in a proxy deployment, configure the infrastructure deliberately and test login throttling. Only authorized reviewers should have shell/DB access.

CSV formats are shown by each importer. Import only authorized data into a private environment. Do not commit real prices, sales, users, or customer data. The sales import is manual/read-only with respect to ERP. It does not connect to, write to, or imply approval from a live Business Central tenant.

Pending for production: ERP mapping and access, real branch reconciliation, final menu/QR and brand review, narrower checklist/scheduling/inventory workflows, media and notification delivery, multilingual completion, backups/restore, staff pilot, and rollout. See [pilot checklist](docs/pilot-checklist.md).

## Standalone app: no Business Central connection

The application does not need a Business Central account, credentials, or API. Add branches locally, manage items and shifts in the app, and upload sales by CSV. Records stay in the SQLite database on the device or server running the application. Connecting several phones to one server shares that database; installing just the icon on a phone does not copy it.

- **One operator:** replace the two manager-creation commands above with `flask --app adi add-user owner --role admin`, then set `ADI_SINGLE_OWNER=1` before starting the app. Only an administrator can self-approve and self-publish in this explicit mode; both actions are audited. Keep the default two-person review if staff share the system.
- **On your computer:** run the local setup above or start Waitress on loopback. Keep a stable random secret in the environment of your chosen host. It is not an App Store download.
- **On iPhone:** run the app on a privately hosted HTTPS URL (root path of its own hostname), open that URL in Safari and choose **Share → Add to Home Screen → Open as Web App** if offered. Sign in when prompted. The `/install` screen also lists these steps. The icon opens in standalone mode. You still need a connection to the app server. The app never caches operations pages in its service worker and does not queue offline edits.
- **Backup:** choose a new private pathname and run `flask --app adi backup-db /your/private/location/adi-backup.sqlite3`. This does not overwrite an existing file. Store it privately. To validate a backup for recovery, point a separate test instance's `ADI_DATABASE` to a copy; do not overwrite a running database.

Use an HTTPS reverse proxy and `ADI_COOKIE_SECURE=1` for phones. The management module still requires staff sign-in; if the app is supposed to be owner-only, restrict the entire hostname (including the public-menu routes) at the network or proxy level. Avoid public port forwarding or committing the database.
