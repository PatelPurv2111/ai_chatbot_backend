# Company integration checklist (deferred)

This document lists work that cannot be completed locally because it needs approved
company systems, accounts, policies, or data. The application can continue using
development fixtures until this access is available.

Do not paste passwords, client secrets, access tokens, private URLs, or production
data into source code, Git, chat, or this document. Store real secrets only in the
approved secret manager or local `.env` file, which is ignored by Git.

## Phase 0 — Confirm the company setup

- Confirm the real ticket platform (for example, Freshservice) and its data owner.
- Obtain a sandbox URL, API documentation, and a least-privilege read-only test account.
- Obtain sanitized sample tickets, comments, status names, priority names, and categories.
- Confirm the identity provider (for example, Microsoft Entra ID, Okta, or Keycloak).
- Confirm the official user roles and which roles may view each customer and site.
- Confirm where customer and site access comes from: token claims, an identity API, or an internal database.
- Confirm knowledge-document owners, classifications, retention rules, and hardware/environment ownership.

## Phase 4 — Connect real login and MFA

- Create or receive the backend API application registration from the identity team.
- Receive the OIDC issuer URL and backend API audience/client ID.
- Confirm the role claim and customer/site access claim names in the access token.
- Configure company MFA and login rules in the identity provider.
- Add the approved issuer and audience to the local/production secret configuration.
- Test login, logout, expired-token handling, role restrictions, and customer/site isolation with test users.
- Decide the permanent audit-log retention period and audit-log owner.

## Phase 5 — Connect the real ticket system

- Add the approved ticket-platform base URL and read-only API credential to the secure environment configuration.
- Replace the local development ticket provider with the real provider adapter.
- Map real ticket fields to the application fields: ID, subject, status, priority, customer, site, requester, description, and comments.
- Confirm how the ticket platform identifies customers and sites; enforce the matching backend access policy.
- Test search, filtering, pagination, ticket details, and comments using sanitized sandbox data.
- Set the approved timeout, retry, rate-limit, and error-message behavior for the ticket platform.
- Confirm every ticket search and detail view creates an audit record.
- Verify no ticket create, update, assignment, note, or delete permission is enabled in Phase 5.

## Phase 6 — Load the organisation's knowledge documents

- Receive the approved PDFs and confirm they have a text layer (scanned PDFs need OCR, which is not enabled).
- For every PDF, confirm its customer, site, classification (public, internal, restricted) and owner.
- Confirm which roles may read restricted documents; update `RESTRICTED_READ_ROLES` in `app/core/roles.py`.
- Delete the `sample-*.pdf` files, add the real PDFs under `knowledge_base/`, replace the rows in `knowledge_base/manifest.csv`, then run `python -m app.rag.ingestion import knowledge_base`.
- Re-check `KNOWLEDGE_MIN_SIMILARITY` (0.42, measured on the samples) with real questions.
- Decide document retention and who may run imports in production.

## Phase 11 — Enable controlled ticket writes

Keep `TICKET_WRITES_ENABLED=false` in production until every point below is agreed.

- Confirm which roles may request a ticket change, and which may approve someone
  else's; update `TICKET_DRAFT_ROLES`, `TICKET_APPROVER_ROLES` and
  `SECURITY_TICKET_APPROVER_ROLES` in `app/core/roles.py`.
- Confirm the real status and priority names, and which transitions are allowed;
  update `STATUSES` and `PRIORITIES` in `app/domain/changes/policy.py`.
- Confirm whether a comment written by this service must be a public reply or a
  private work note, and which account it is written as.
- Obtain a write-scoped API credential, separate from the read-only one.
- Implement `TicketWriter` (`app/domain/tickets/provider.py`) in the Freshservice
  adapter: it must refuse with `TicketChangedElsewhere` when the ticket has moved
  on since the draft, rather than overwriting it.
- Confirm whether the platform supports its own idempotency key, and pass the
  change ID through if so.
- Agree the approval window (`TICKET_CHANGE_APPROVAL_HOURS`, 72 by default) and
  who is accountable for changes this service applies.
- Test in the sandbox: the second-person rule, a resent draft, a ticket changed in
  the platform between draft and approval, and a failed write.

## Local work already complete

- Development-only users, roles, customers, sites, and tickets are available for safe local testing.
- Ticket search, filters, details, comments, access filtering, and dashboard visualization work locally.
- PostgreSQL, Redis, Qdrant, migrations, health checks, and local Ollama readiness work locally.
- OIDC bearer-token validation is wired into every protected endpoint; setting `OIDC_ISSUER` and `OIDC_AUDIENCE` is all that is needed on the backend. Map the official role names in `app/core/roles.py` once confirmed.
- Ticket access audit records are written to the append-only `audit_events` table.
- The ticket provider interface is in `app/domain/tickets/provider.py`; the Freshservice adapter plugs in there and is selected with `TICKET_PROVIDER`.
- Controlled ticket changes (draft, confirm, two-person approval, idempotent
  apply, undo and full audit) work end to end against the development provider;
  only the `TicketWriter` half of the real adapter is missing.
- Frontend login is still to be built: replace `NEXT_PUBLIC_DEV_USER` with the OIDC bearer token.

## When access becomes available

Complete the Phase 0 decisions first, then connect OIDC/MFA (Phase 4), then the
read-only ticket sandbox (Phase 5), and only then enable writes (Phase 11).
Validate each connection in the sandbox before any production access is considered.
