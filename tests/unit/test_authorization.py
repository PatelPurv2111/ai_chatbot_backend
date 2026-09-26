import pytest
from fastapi import HTTPException

from app.core.auth import _user_from_claims
from app.core.authorization import require_resource_access, require_role
from app.core.development_identities import DEVELOPMENT_USERS


def test_claims_create_typed_user_and_tenant_context() -> None:
    user = _user_from_claims(
        {
            "sub": "user-1",
            "preferred_username": "alex",
            "roles": ["technician"],
            "customer_ids": ["customer-a"],
            "site_ids": ["site-a"],
        }
    )

    require_role(user, "technician")
    require_resource_access(user, "customer-a", "site-a")


def test_tenant_policy_rejects_another_customer() -> None:
    user = _user_from_claims({"sub": "user-1", "customer_ids": ["customer-a"]})

    with pytest.raises(HTTPException, match="Customer access denied"):
        require_resource_access(user, "customer-b")


def test_development_soc_analyst_cannot_access_noc_customer() -> None:
    rohan = DEVELOPMENT_USERS["rohan"]

    with pytest.raises(HTTPException, match="Customer access denied"):
        require_resource_access(rohan, "customer-alpha")
