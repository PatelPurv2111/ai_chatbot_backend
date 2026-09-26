"""Development-only authorization fixtures; never load these as production users."""

from app.core.authorization import CurrentUser

DEVELOPMENT_USERS: dict[str, CurrentUser] = {
    "nikunj": CurrentUser(
        subject="dev-nikunj",
        username="Nikunj Mateida",
        roles=frozenset({"managing_director"}),
        customer_ids=frozenset({"customer-alpha", "customer-bravo"}),
        site_ids=frozenset({"alpha-north", "alpha-west", "bravo-central"}),
    ),
    "kuldeep": CurrentUser(
        subject="dev-kuldeep",
        username="Kuldeep",
        roles=frozenset({"noc_team_lead"}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-north", "alpha-west"}),
    ),
    "tanmay": CurrentUser(
        subject="dev-tanmay",
        username="Tanmay",
        roles=frozenset({"soc_team_lead"}),
        customer_ids=frozenset({"customer-alpha", "customer-bravo"}),
        site_ids=frozenset({"alpha-north", "bravo-central"}),
    ),
    "tushar": CurrentUser(
        subject="dev-tushar",
        username="Tushar",
        roles=frozenset({"regional_delivery_manager"}),
        customer_ids=frozenset({"customer-alpha", "customer-bravo"}),
        site_ids=frozenset({"alpha-north", "alpha-west", "bravo-central"}),
    ),
    "aastha": CurrentUser(
        subject="dev-aastha",
        username="Aastha",
        roles=frozenset({"support"}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-north"}),
    ),
    "milind": CurrentUser(
        subject="dev-milind",
        username="Milind",
        roles=frozenset({"junior_network_engineer"}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-west"}),
    ),
    "hridaay": CurrentUser(
        subject="dev-hridaay",
        username="Hridaay",
        roles=frozenset({"junior_network_engineer"}),
        customer_ids=frozenset({"customer-alpha"}),
        site_ids=frozenset({"alpha-west"}),
    ),
    "rohan": CurrentUser(
        subject="dev-rohan",
        username="Rohan",
        roles=frozenset({"soc_analyst"}),
        customer_ids=frozenset({"customer-bravo"}),
        site_ids=frozenset({"bravo-central"}),
    ),
    "diya": CurrentUser(
        subject="dev-diya",
        username="Diya",
        roles=frozenset({"soc_analyst"}),
        customer_ids=frozenset({"customer-bravo"}),
        site_ids=frozenset({"bravo-central"}),
    ),
    "vishal": CurrentUser(
        subject="dev-vishal",
        username="Vishal",
        roles=frozenset({"it_ot_specialist"}),
        customer_ids=frozenset({"customer-alpha", "customer-bravo"}),
        site_ids=frozenset({"alpha-north", "alpha-west", "bravo-central"}),
    ),
}
