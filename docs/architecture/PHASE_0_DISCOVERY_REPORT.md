# Phase 0 — Discovery and Access Confirmation

**Status:** In progress
**Date started:** 25 September 2026
**Scope:** AI Service Assistant frontend and backend

## Confirmed findings from the Laravel handover

| Area | Finding | Decision / impact |
| --- | --- | --- |
| Legacy application | The handed-over project is a Laravel public website and CMS with an administrator area. | Keep it separate from the new AI platform. |
| Existing chatbot | The browser chatbot uses rules, keywords, and menu flows. | It is not an LLM, RAG, or ticket-assistant implementation. |
| Ticket platform | The chatbot links users to the Alterego Technology Freshservice ticket-creation portal. | Freshservice is the leading ticket-system candidate; API access and production scope still need confirmation. |
| Ticket integration | No Freshservice API client, API key, webhook, ticket schema, or ticket sync exists in the Laravel source. | Build a new backend provider adapter in Phase 5 after sandbox access is received. |
| Legacy authentication | Laravel uses local session authentication, a local users table, and a role field. | This does not establish the new platform identity provider or enterprise RBAC model. |
| Legacy data | Website/CMS, chatbot sessions, logs, feedback, contact enquiries, and career application records are present. | Do not migrate these records without a named owner and approved use case. |
| Existing APIs | The Laravel application exposes public search and chatbot endpoints only. | The FastAPI service will define its own contract in Phase 2. |
| Local model setup | Ollama is installed locally; the selected chat model is qwen2.5:3b (run `ollama pull qwen2.5:3b` before Phase 7). | The model is not pulled yet and is not connected to either application. |

## System boundaries

| Repository or system | Responsibility |
| --- | --- |
| ai_frontend | Next.js interface for the new service assistant |
| ai_backend | FastAPI API, authorization, ticket tools, RAG, audit, and integrations |
| Laravel handover | Existing public website, CMS, and rules-based chatbot |

## Information required to complete Phase 0

### Ticket platform

- Confirm that Freshservice is the production source of truth.
- Provide a sandbox URL, a least-privilege test account or API key, and API documentation through a secure channel.
- Provide 10–20 sanitized tickets with comments, status, requester/customer, site, priority, and attachment metadata.
- Define permitted actions by phase: search, read, draft, update, add note, assign, and create.
- Name the ticket platform owner and escalation contact.

### Identity and authorization

- Confirm the identity provider: Microsoft Entra ID, Google Workspace, Okta, or another provider.
- Provide OIDC issuer URL, client ID, audience, and test tenant details through a secure channel.
- Define roles and permissions: requester, technician, manager, administrator, and auditor.
- Define customer, site, department, and technician access boundaries.
- Name the approver for authorization policy.

### Knowledge documents

- Supply approved and sanitized pilot documents.
- Identify each document owner, classification, customer/site scope, retention period, and review date.
- Confirm permitted formats: PDF, DOCX, Markdown, HTML export, or plain text.
- Confirm whether information must remain local or may use a hosted provider in the future.

### Infrastructure and operations

- Record development and production operating systems, CPU, RAM, GPU, disk capacity, and network restrictions.
- Confirm Docker Desktop and WSL 2 availability for local development.
- Choose production hosting for PostgreSQL, Qdrant, and Redis.
- Name owners for secrets, logs, monitoring, backups, and incident response.

### Legacy website decision

- Confirm if the new assistant will replace the public chatbot, link from it, or remain an internal application.
- Confirm whether historical chatbot logs or contact enquiries are in scope for migration. Default: no migration.
- Use a sanitized schema export only if legacy data review becomes necessary.

## Security rules

- Use only sandbox or sanitized data.
- Do not place API keys, OIDC secrets, database passwords, or production exports in Git.
- Keep local secrets in ignored environment files.
- Do not enable ticket write actions during discovery.
- Record every data owner and access decision.

## Completion checklist

| Item | Status |
| --- | --- |
| Legacy Laravel handover reviewed | Complete |
| Freshservice portal reference identified | Complete |
| Production ticket source confirmed | Pending |
| Freshservice sandbox and API documentation received | Pending |
| Sanitized ticket samples received | Pending |
| Identity provider and role mapping confirmed | Pending |
| Knowledge inventory, classifications, and owners received | Pending |
| Development and production hardware documented | Pending |
| Legacy integration or replacement decision confirmed | Pending |
| No production credentials used in development | Complete |

## Exit condition

Phase 0 is complete when every pending item has a confirmed answer and named owner. Phase 2 can then begin with correct ticket, authorization, and infrastructure assumptions.
