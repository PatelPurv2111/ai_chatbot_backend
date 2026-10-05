"""User administration: who may create whom, and every change audited.

The managing director manages everyone. Project head and the NOC and SOC team
leads create accounts only for the roles below them, and only within their own
customers and sites.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.users.model import UserRecord
from tests.conftest import TEST_PASSWORD, bearer, sign_in

USERS = "/api/v1/users"
NIKUNJ = {"X-Development-User": "nikunj"}

NEW_USER = {
    "email": "Priya@Company.test",
    "display_name": "Priya",
    "role": "soc_analyst",
    "customer_ids": ["customer-bravo"],
    "site_ids": ["bravo-central"],
    "password": "a long enough secret",
}


@pytest.fixture
def admin(
    client: TestClient,
    make_account: Callable[..., UserRecord],
) -> dict[str, str]:
    make_account("md@company.test", "managing_director")
    return bearer(sign_in(client, "md@company.test"))


def create(client: TestClient, headers: dict[str, str], **over: Any) -> Any:
    return client.post(USERS, json=NEW_USER | over, headers=headers)


def update_body(user: dict[str, Any], **over: Any) -> dict[str, Any]:
    fields = ("email", "display_name", "role", "customer_ids", "site_ids", "is_active")
    return {name: user[name] for name in fields} | over


@pytest.mark.usefixtures("user_repository")
@pytest.mark.parametrize("name", ["aastha", "milind", "rohan", "tushar", "coordinator"])
def test_roles_without_user_management_are_refused(
    client: TestClient, name: str
) -> None:
    headers = {"X-Development-User": name}

    assert client.get(USERS, headers=headers).status_code == 403
    assert create(client, headers).status_code == 403


@pytest.mark.usefixtures("user_repository")
@pytest.mark.parametrize("name", ["nikunj", "projecthead", "kuldeep", "tanmay"])
def test_leads_and_the_director_open_the_users_page(
    client: TestClient, name: str
) -> None:
    assert client.get(USERS, headers={"X-Development-User": name}).status_code == 200


def test_creating_a_user_lets_them_sign_in(
    client: TestClient, admin: dict[str, str]
) -> None:
    response = create(client, admin)

    assert response.status_code == 201, response.text
    user = response.json()
    assert user["email"] == "priya@company.test"
    assert user["is_active"] is True
    assert "password" not in str(user)
    token = sign_in(client, "priya@company.test", NEW_USER["password"])
    me = client.get("/api/v1/me", headers=bearer(token)).json()
    assert me["roles"] == ["soc_analyst"]
    assert me["ticket_access"]["Security"] == "work"


def test_the_list_suggests_known_customers_and_sites(
    client: TestClient, admin: dict[str, str]
) -> None:
    create(client, admin)

    body = client.get(USERS, headers=admin).json()

    assert [item["email"] for item in body["items"]] == [
        "md@company.test",
        "priya@company.test",
    ]
    assert body["items"][0]["is_me"] is True
    assert body["known_customer_ids"] == ["customer-alpha", "customer-bravo"]
    assert "bravo-central" in body["known_site_ids"]


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"email": "md@company.test"}, 409),
        ({"role": "superuser"}, 422),
        ({"password": "short"}, 422),
        ({"email": "not-an-email"}, 422),
        ({"site_ids": ["bad site!"]}, 422),
    ],
)
def test_invalid_users_are_refused(
    client: TestClient, admin: dict[str, str], over: dict[str, Any], status: int
) -> None:
    assert create(client, admin, **over).status_code == status


def test_changing_a_role_applies_at_once(
    client: TestClient, admin: dict[str, str]
) -> None:
    user = create(client, admin).json()
    token = sign_in(client, "priya@company.test", NEW_USER["password"])

    response = client.put(
        f"{USERS}/{user['id']}",
        json=update_body(user, role="soc_team_lead"),
        headers=admin,
    )

    assert response.status_code == 200, response.text
    me = client.get("/api/v1/me", headers=bearer(token)).json()
    assert me["roles"] == ["soc_team_lead"]
    assert me["ticket_access"]["Security"] == "manage"


def test_disabling_a_user_ends_their_session(
    client: TestClient, admin: dict[str, str]
) -> None:
    user = create(client, admin).json()
    token = sign_in(client, "priya@company.test", NEW_USER["password"])

    client.put(
        f"{USERS}/{user['id']}", json=update_body(user, is_active=False), headers=admin
    )

    assert client.get("/api/v1/me", headers=bearer(token)).status_code == 401


def test_an_admin_cannot_lock_themselves_out(
    client: TestClient, admin: dict[str, str]
) -> None:
    me = client.get(USERS, headers=admin).json()["items"][0]

    disable = client.put(
        f"{USERS}/{me['id']}", json=update_body(me, is_active=False), headers=admin
    )
    demote = client.put(
        f"{USERS}/{me['id']}", json=update_body(me, role="support"), headers=admin
    )

    assert disable.status_code == demote.status_code == 409


def test_resetting_a_password_unlocks_and_signs_out(
    client: TestClient, admin: dict[str, str]
) -> None:
    user = create(client, admin).json()
    token = sign_in(client, "priya@company.test", NEW_USER["password"])
    for _ in range(5):
        client.post(
            "/api/v1/auth/login",
            json={"email": "priya@company.test", "password": "guess"},
        )

    response = client.post(
        f"{USERS}/{user['id']}/password",
        json={"password": TEST_PASSWORD},
        headers=admin,
    )

    assert response.status_code == 200
    assert response.json()["locked_until"] is None
    assert client.get("/api/v1/me", headers=bearer(token)).status_code == 401
    sign_in(client, "priya@company.test", TEST_PASSWORD)


def test_unlocking_a_locked_account(client: TestClient, admin: dict[str, str]) -> None:
    user = create(client, admin).json()
    for _ in range(5):
        client.post(
            "/api/v1/auth/login",
            json={"email": "priya@company.test", "password": "guess"},
        )
    assert client.get(USERS, headers=admin).json()["items"][1]["locked_until"]

    response = client.post(f"{USERS}/{user['id']}/unlock", headers=admin)

    assert response.json()["locked_until"] is None
    sign_in(client, "priya@company.test", NEW_USER["password"])


def test_an_unknown_user_is_a_404(client: TestClient, admin: dict[str, str]) -> None:
    response = client.post(
        f"{USERS}/00000000-0000-0000-0000-000000000000/unlock", headers=admin
    )

    assert response.status_code == 404


def test_every_admin_action_is_audited(
    client: TestClient, admin: dict[str, str], audit_log: Any
) -> None:
    user = create(client, admin).json()
    client.put(
        f"{USERS}/{user['id']}", json=update_body(user, role="support"), headers=admin
    )
    client.post(
        f"{USERS}/{user['id']}/password",
        json={"password": TEST_PASSWORD},
        headers=admin,
    )

    events = [e.event_type for e in audit_log.events if e.event_type.startswith("user")]
    assert events == ["user.created", "user.updated", "user.password.reset"]
    assert TEST_PASSWORD not in str(audit_log.events)
    assert NEW_USER["password"] not in str(audit_log.events)


@pytest.mark.usefixtures("user_repository")
def test_development_director_can_manage_users(client: TestClient) -> None:
    assert client.get(USERS, headers=NIKUNJ).status_code == 200


# --- Team leads create their own team's accounts --------------------------------------

JR_ENGINEER = {
    "email": "jr@alterego-technology.com",
    "display_name": "Junior",
    "role": "junior_network_engineer",
    "customer_ids": ["customer-alpha"],
    "site_ids": ["alpha-west"],
    "password": "Pass@123",
}


@pytest.fixture
def noc_lead(
    client: TestClient, make_account: Callable[..., UserRecord]
) -> dict[str, str]:
    make_account(
        "kuldeep@alterego-technology.com",
        "noc_team_lead",
        customers=("customer-alpha",),
        sites=("alpha-north", "alpha-west"),
    )
    return bearer(sign_in(client, "kuldeep@alterego-technology.com"))


def test_a_noc_lead_creates_a_junior_engineer_who_can_sign_in(
    client: TestClient, noc_lead: dict[str, str]
) -> None:
    response = client.post(USERS, json=JR_ENGINEER, headers=noc_lead)

    assert response.status_code == 201, response.text
    token = sign_in(client, "jr@alterego-technology.com", "Pass@123")
    me = client.get("/api/v1/me", headers=bearer(token)).json()
    assert me["roles"] == ["junior_network_engineer"]
    assert me["site_ids"] == ["alpha-west"]


@pytest.mark.parametrize(
    ("role", "label"),
    [
        ("soc_analyst", "SOC Analyst"),
        ("noc_team_lead", "NOC Team Lead"),
        ("managing_director", "Managing Director"),
    ],
)
def test_a_noc_lead_cannot_create_other_roles(
    client: TestClient, noc_lead: dict[str, str], role: str, label: str
) -> None:
    response = client.post(USERS, json=JR_ENGINEER | {"role": role}, headers=noc_lead)

    assert response.status_code == 403
    assert response.json()["detail"] == f"Your role cannot create {label} accounts"


@pytest.mark.parametrize(
    "scope",
    [
        {"customer_ids": ["customer-bravo"]},
        {"site_ids": ["bravo-central"]},
    ],
)
def test_a_lead_can_only_give_their_own_customers_and_sites(
    client: TestClient, noc_lead: dict[str, str], scope: dict[str, list[str]]
) -> None:
    response = client.post(USERS, json=JR_ENGINEER | scope, headers=noc_lead)

    assert response.status_code == 403
    assert "your own customers and sites" in response.json()["detail"]


def test_a_lead_sees_only_the_accounts_they_manage(
    client: TestClient, admin: dict[str, str], noc_lead: dict[str, str]
) -> None:
    create(client, admin)  # a SOC analyst: not the NOC lead's to manage
    client.post(USERS, json=JR_ENGINEER, headers=noc_lead)

    body = client.get(USERS, headers=noc_lead).json()

    assert [item["email"] for item in body["items"]] == ["jr@alterego-technology.com"]
    assert body["assignable_roles"] == [
        "support",
        "junior_network_engineer",
        "it_ot_specialist",
    ]
    assert body["allowed_customer_ids"] == ["customer-alpha"]
    assert body["allowed_site_ids"] == ["alpha-north", "alpha-west"]
    assert body["known_site_ids"] == ["alpha-north", "alpha-west"]


def test_the_director_has_no_limits(client: TestClient, admin: dict[str, str]) -> None:
    body = client.get(USERS, headers=admin).json()

    assert "managing_director" in body["assignable_roles"]
    assert body["allowed_customer_ids"] is None
    assert body["allowed_site_ids"] is None
    assert body["password_min_length"] == 8


def test_a_lead_cannot_touch_accounts_outside_their_reach(
    client: TestClient, admin: dict[str, str], noc_lead: dict[str, str]
) -> None:
    analyst = create(client, admin).json()

    reset = client.post(
        f"{USERS}/{analyst['id']}/password",
        json={"password": "Pass@1234"},
        headers=noc_lead,
    )
    edit = client.put(
        f"{USERS}/{analyst['id']}", json=update_body(analyst), headers=noc_lead
    )

    # The same answer as an account that does not exist.
    assert reset.status_code == edit.status_code == 404


def test_a_lead_cannot_promote_someone_above_what_they_may_give(
    client: TestClient, noc_lead: dict[str, str]
) -> None:
    junior = client.post(USERS, json=JR_ENGINEER, headers=noc_lead).json()

    response = client.put(
        f"{USERS}/{junior['id']}",
        json=update_body(junior, role="noc_team_lead"),
        headers=noc_lead,
    )

    assert response.status_code == 403


def test_a_lead_resets_and_disables_their_own_team(
    client: TestClient, noc_lead: dict[str, str]
) -> None:
    junior = client.post(USERS, json=JR_ENGINEER, headers=noc_lead).json()
    token = sign_in(client, "jr@alterego-technology.com", "Pass@123")

    reset = client.post(
        f"{USERS}/{junior['id']}/password",
        json={"password": "Fresh@123"},
        headers=noc_lead,
    )
    disable = client.put(
        f"{USERS}/{junior['id']}",
        json=update_body(junior, is_active=False),
        headers=noc_lead,
    )

    assert reset.status_code == disable.status_code == 200
    assert client.get("/api/v1/me", headers=bearer(token)).status_code == 401


def test_a_soc_lead_creates_soc_analysts_only(
    client: TestClient, make_account: Callable[..., UserRecord]
) -> None:
    make_account(
        "tanmay@alterego-technology.com",
        "soc_team_lead",
        customers=("customer-bravo",),
        sites=("bravo-central",),
    )
    soc_lead = bearer(sign_in(client, "tanmay@alterego-technology.com"))
    analyst = NEW_USER | {"email": "analyst@alterego-technology.com"}

    allowed = client.post(USERS, json=analyst, headers=soc_lead)
    refused = client.post(
        USERS, json=analyst | {"role": "junior_network_engineer"}, headers=soc_lead
    )

    assert allowed.status_code == 201, allowed.text
    assert refused.status_code == 403


def test_a_project_head_can_create_team_leads(
    client: TestClient, make_account: Callable[..., UserRecord]
) -> None:
    make_account("head@alterego-technology.com", "project_head")
    head = bearer(sign_in(client, "head@alterego-technology.com"))
    lead = JR_ENGINEER | {
        "email": "lead@alterego-technology.com",
        "role": "noc_team_lead",
        "site_ids": ["alpha-north"],
    }

    assert client.post(USERS, json=lead, headers=head).status_code == 201
    md = lead | {"email": "md2@alterego-technology.com", "role": "managing_director"}
    assert client.post(USERS, json=md, headers=head).status_code == 403
