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
