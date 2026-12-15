# From a local build to a branch pilot

This checklist is not a record of an approved deployment.

| Area | Evidence to collect before go-live |
|---|---|
| Hosting and recovery | Private management hostname, HTTPS, separated DB/secrets, backup and successful restore, environment approval. |
| Identity | Approved list of roles and branch access, reviewer distinct from editor, removal of test access. |
| Menu | Officially approved files/photos and prices, two-device QR smoke, signed-out public view, price rollback procedure. |
| Sales | Compare one approved week against the authoritative source, reconcile distinct units, agree handling corrections and duplicate references. |
| Operations | One shift lifecycle with an authorized manager and test assignee, record exceptions, confirm alert/retention policy. |
| ERP | Read-only identity, test environment, source/canonical field mapping, incremental and duplicate rules, one signed-off reconciliation. Never write back from the pilot. |
| Governance | Keep operations data outside public GitHub. Confirm retention and permissions before enabling media or staff data. |
| Release | Check supported browsers, accessibility, audit review, recovery, branch sign-off and rollout plan. |

Issue creation and implementation are distinct. No task should be marked done without its acceptance evidence.
