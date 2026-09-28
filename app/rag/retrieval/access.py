"""Who may read which knowledge.

A document is scoped by customer (or ``*`` for every customer), site (or ``*``
for every site of that customer) and classification. The same rules build the
Qdrant filter and re-check each returned chunk, so a filter bug cannot leak data.
"""

from qdrant_client import models

from app.core.authorization import CurrentUser
from app.core.roles import INTERNAL, PUBLIC, RESTRICTED, RESTRICTED_READ_ROLES

ANY = "*"


def allowed_classifications(user: CurrentUser) -> frozenset[str]:
    allowed = {PUBLIC, INTERNAL}
    if user.roles & RESTRICTED_READ_ROLES:
        allowed.add(RESTRICTED)
    return frozenset(allowed)


def can_read(
    user: CurrentUser, customer_id: str, site_id: str, classification: str
) -> bool:
    return (
        (customer_id == ANY or customer_id in user.customer_ids)
        and (site_id == ANY or site_id in user.site_ids)
        and classification in allowed_classifications(user)
    )


def qdrant_filter(user: CurrentUser) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key="customer_id",
                match=models.MatchAny(any=sorted(user.customer_ids | {ANY})),
            ),
            models.FieldCondition(
                key="site_id", match=models.MatchAny(any=sorted(user.site_ids | {ANY}))
            ),
            models.FieldCondition(
                key="classification",
                match=models.MatchAny(any=sorted(allowed_classifications(user))),
            ),
        ]
    )
