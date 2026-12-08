"""Roles and what each one may do: the single rule book for authorization.

Every role gets one access level per ticket category, a few account-wide
permissions, and the roles it may create user accounts for. Endpoints and
services ask this module; nothing else hard-codes a list of role names. To
change who may do what, edit ``ROLES`` below.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import IntEnum

MANAGING_DIRECTOR = "managing_director"
PROJECT_HEAD = "project_head"
PROJECT_COORDINATOR = "project_coordinator"
NOC_TEAM_LEAD = "noc_team_lead"
SOC_TEAM_LEAD = "soc_team_lead"
REGIONAL_DELIVERY_MANAGER = "regional_delivery_manager"
SUPPORT = "support"
JUNIOR_NETWORK_ENGINEER = "junior_network_engineer"
SOC_ANALYST = "soc_analyst"
IT_OT_SPECIALIST = "it_ot_specialist"
NOC_INTERN = "noc_intern"
SOC_INTERN = "soc_intern"
INFRA_INTERN = "infra_intern"


class TicketAccess(IntEnum):
    """What a role may do with tickets of one category. Each level includes the
    ones below it."""

    NONE = 0
    # Open the ticket, its comments and its changes.
    READ = 1
    # Also add a work note.
    COMMENT = 2
    # Also request a status or priority change (someone else approves it).
    WORK = 3
    # Also approve or reject other people's status and priority changes.
    MANAGE = 4

    @property
    def label(self) -> str:
        return self.name.lower()


NONE, READ, COMMENT, WORK, MANAGE = (
    TicketAccess.NONE,
    TicketAccess.READ,
    TicketAccess.COMMENT,
    TicketAccess.WORK,
    TicketAccess.MANAGE,
)

NETWORK = "Network"
SECURITY = "Security"
ACCESS = "Access"
TICKET_CATEGORIES: tuple[str, ...] = (NETWORK, SECURITY, ACCESS)
# Access level for a ticket whose category is not listed above.
OTHER = "*"

# Account-wide permissions.
# Opens the Users page: create and manage accounts of the roles in ``assignable``,
# within the manager's own customers and sites.
MANAGE_USERS = "users.manage"
# No customer or site limit when managing users, and every account is visible.
MANAGE_ALL_USERS = "users.manage_all"
READ_RESTRICTED = "knowledge.restricted"
PERMISSIONS: tuple[str, ...] = (MANAGE_USERS, MANAGE_ALL_USERS, READ_RESTRICTED)
# In ``assignable``: every role.
ANY_ROLE = "*"


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    key: str
    label: str
    description: str
    tickets: Mapping[str, TicketAccess]
    permissions: frozenset[str] = frozenset()
    # Roles this role may create and manage accounts for (with MANAGE_USERS).
    assignable: frozenset[str] = frozenset()

    def access(self, category: str) -> TicketAccess:
        for name, level in self.tickets.items():
            if name.casefold() == category.strip().casefold():
                return level
        return self.tickets.get(OTHER, NONE)


def _role(
    key: str,
    label: str,
    description: str,
    *,
    network: TicketAccess,
    security: TicketAccess,
    access: TicketAccess,
    other: TicketAccess = READ,
    permissions: Iterable[str] = (),
    assignable: Iterable[str] = (),
) -> RoleDefinition:
    return RoleDefinition(
        key=key,
        label=label,
        description=description,
        tickets={NETWORK: network, SECURITY: security, ACCESS: access, OTHER: other},
        permissions=frozenset(permissions),
        assignable=frozenset(assignable),
    )


ROLES: dict[str, RoleDefinition] = {
    role.key: role
    for role in (
        _role(
            MANAGING_DIRECTOR,
            "Managing Director",
            "Full control of every ticket, and manages every user account.",
            network=MANAGE,
            security=MANAGE,
            access=MANAGE,
            other=MANAGE,
            permissions=(MANAGE_USERS, MANAGE_ALL_USERS, READ_RESTRICTED),
            assignable=(ANY_ROLE,),
        ),
        _role(
            PROJECT_HEAD,
            "Project Head",
            "Runs delivery for their projects and adds their team's accounts.",
            network=MANAGE,
            security=READ,
            access=MANAGE,
            permissions=(MANAGE_USERS, READ_RESTRICTED),
            assignable=(
                PROJECT_COORDINATOR,
                NOC_TEAM_LEAD,
                SOC_TEAM_LEAD,
                SUPPORT,
                JUNIOR_NETWORK_ENGINEER,
                SOC_ANALYST,
                IT_OT_SPECIALIST,
            ),
        ),
        _role(
            PROJECT_COORDINATOR,
            "Project Coordinator",
            "Follows tickets and adds notes; cannot change status or priority.",
            network=COMMENT,
            security=COMMENT,
            access=COMMENT,
        ),
        _role(
            NOC_TEAM_LEAD,
            "NOC Team Lead",
            "Manages network and access tickets, and adds NOC team accounts.",
            network=MANAGE,
            security=READ,
            access=MANAGE,
            permissions=(MANAGE_USERS, READ_RESTRICTED),
            assignable=(JUNIOR_NETWORK_ENGINEER, IT_OT_SPECIALIST, SUPPORT),
        ),
        _role(
            SOC_TEAM_LEAD,
            "SOC Team Lead",
            "Manages security tickets, and adds SOC analyst accounts.",
            network=READ,
            security=MANAGE,
            access=READ,
            permissions=(MANAGE_USERS, READ_RESTRICTED),
            assignable=(SOC_ANALYST, SOC_INTERN),
        ),
        _role(
            REGIONAL_DELIVERY_MANAGER,
            "Regional Delivery Manager",
            "Manages network and access tickets in their region.",
            network=MANAGE,
            security=READ,
            access=MANAGE,
            permissions=(READ_RESTRICTED,),
        ),
        _role(
            SUPPORT,
            "Support",
            "Works access tickets and adds notes to network tickets.",
            network=COMMENT,
            security=READ,
            access=WORK,
        ),
        _role(
            JUNIOR_NETWORK_ENGINEER,
            "Junior Network Engineer",
            "Works network tickets; a lead approves status and priority changes.",
            network=WORK,
            security=READ,
            access=READ,
        ),
        _role(
            SOC_ANALYST,
            "SOC Analyst",
            "Works security tickets; a SOC lead approves status and priority changes.",
            network=READ,
            security=WORK,
            access=READ,
            permissions=(READ_RESTRICTED,),
        ),
        _role(
            IT_OT_SPECIALIST,
            "IT/OT Specialist",
            "Works network and access tickets; a lead approves changes.",
            network=WORK,
            security=READ,
            access=WORK,
            permissions=(READ_RESTRICTED,),
        ),
        _role(
            NOC_INTERN,
            "NOC Intern",
            "Assists on network tickets under NOC supervision.",
            network=WORK,
            security=READ,
            access=READ,
        ),
        _role(
            SOC_INTERN,
            "SOC Intern",
            "Assists on security tickets under SOC supervision.",
            network=READ,
            security=WORK,
            access=READ,
        ),
        _role(
            INFRA_INTERN,
            "INFRA Intern",
            "Assists on network and access tickets under INFRA supervision.",
            network=WORK,
            security=READ,
            access=WORK,
        ),
    )
}


def ticket_access(roles: Iterable[str], category: str) -> TicketAccess:
    """The highest access any of ``roles`` has to tickets of ``category``."""
    return max(
        (ROLES[role].access(category) for role in roles if role in ROLES),
        default=NONE,
    )


def has_permission(roles: Iterable[str], permission: str) -> bool:
    return any(permission in ROLES[role].permissions for role in roles if role in ROLES)


def permissions_of(roles: Iterable[str]) -> list[str]:
    return [name for name in PERMISSIONS if has_permission(roles, name)]


def assignable_roles(roles: Iterable[str]) -> list[str]:
    """Roles that ``roles`` may create accounts for, in rule-book order."""
    allowed: set[str] = set()
    for role in roles:
        if role in ROLES and has_permission({role}, MANAGE_USERS):
            allowed |= ROLES[role].assignable
    if ANY_ROLE in allowed:
        return list(ROLES)
    return [key for key in ROLES if key in allowed]


def roles_with_access(category: str, level: TicketAccess) -> tuple[str, ...]:
    """Roles with at least ``level`` on ``category``, in rule-book order."""
    return tuple(key for key, role in ROLES.items() if role.access(category) >= level)


def _roles_reaching(level: TicketAccess) -> tuple[str, ...]:
    return tuple(
        key
        for key, role in ROLES.items()
        if any(value >= level for value in role.tickets.values())
    )


# Coarse route gates: may this role use the endpoint at all? The category check on
# the actual ticket happens in the service.
TICKET_READ_ROLES: tuple[str, ...] = _roles_reaching(READ)
TICKET_DRAFT_ROLES: tuple[str, ...] = _roles_reaching(COMMENT)
KNOWLEDGE_READ_ROLES: tuple[str, ...] = TICKET_READ_ROLES
# Chat itself only needs a reader role; each tool re-checks its own roles.
CHAT_ROLES: tuple[str, ...] = TICKET_READ_ROLES

# Document classifications, least to most sensitive.
PUBLIC = "public"
INTERNAL = "internal"
RESTRICTED = "restricted"
CLASSIFICATIONS: tuple[str, ...] = (PUBLIC, INTERNAL, RESTRICTED)

# Every knowledge reader sees public and internal documents of their customers and
# sites; only these roles also see restricted ones.
RESTRICTED_READ_ROLES: frozenset[str] = frozenset(
    key for key, role in ROLES.items() if READ_RESTRICTED in role.permissions
)
