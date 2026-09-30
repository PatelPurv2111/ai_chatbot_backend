"""Role names used by backend authorization.

These match the development identities. Replace or map them to the official
company role claims once the identity provider is connected (see
docs/DEFERRED_COMPANY_INTEGRATION_CHECKLIST.md).
"""

MANAGING_DIRECTOR = "managing_director"
NOC_TEAM_LEAD = "noc_team_lead"
SOC_TEAM_LEAD = "soc_team_lead"
REGIONAL_DELIVERY_MANAGER = "regional_delivery_manager"
SUPPORT = "support"
JUNIOR_NETWORK_ENGINEER = "junior_network_engineer"
SOC_ANALYST = "soc_analyst"
IT_OT_SPECIALIST = "it_ot_specialist"

TICKET_READ_ROLES: tuple[str, ...] = (
    MANAGING_DIRECTOR,
    NOC_TEAM_LEAD,
    SOC_TEAM_LEAD,
    REGIONAL_DELIVERY_MANAGER,
    SUPPORT,
    JUNIOR_NETWORK_ENGINEER,
    SOC_ANALYST,
    IT_OT_SPECIALIST,
)

# Phase 11: who may draft a ticket change. Nothing is written until the author
# confirms it and, for status and priority changes, a second person approves it.
TICKET_DRAFT_ROLES: tuple[str, ...] = TICKET_READ_ROLES

# Who may approve someone else's status or priority change on a ticket they can
# access. Security tickets need a SOC lead (or the managing director) instead.
TICKET_APPROVER_ROLES: tuple[str, ...] = (
    MANAGING_DIRECTOR,
    NOC_TEAM_LEAD,
    SOC_TEAM_LEAD,
    REGIONAL_DELIVERY_MANAGER,
)
SECURITY_TICKET_APPROVER_ROLES: tuple[str, ...] = (MANAGING_DIRECTOR, SOC_TEAM_LEAD)

KNOWLEDGE_READ_ROLES: tuple[str, ...] = TICKET_READ_ROLES

# Chat itself only needs a reader role; each tool re-checks its own roles.
CHAT_ROLES: tuple[str, ...] = TICKET_READ_ROLES

# Document classifications, least to most sensitive.
PUBLIC = "public"
INTERNAL = "internal"
RESTRICTED = "restricted"
CLASSIFICATIONS: tuple[str, ...] = (PUBLIC, INTERNAL, RESTRICTED)

# Every knowledge reader sees public and internal documents of their customers and
# sites; only these roles also see restricted ones. Placeholder until the company
# confirms its classification policy.
RESTRICTED_READ_ROLES: frozenset[str] = frozenset(
    {
        MANAGING_DIRECTOR,
        NOC_TEAM_LEAD,
        SOC_TEAM_LEAD,
        REGIONAL_DELIVERY_MANAGER,
        SOC_ANALYST,
        IT_OT_SPECIALIST,
    }
)
