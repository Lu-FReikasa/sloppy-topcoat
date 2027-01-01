"""Which words of a person's results the hub takes for the name of a machine."""

import pytest

from topcoat_hub import internal_names


@pytest.mark.parametrize(
    "citation",
    [
        "knowledge.read@knowledge#E3",  # live 2027-01-01: refused a public /en/knowledge/ page
        "models.list@models#E1",
        "messages.search@messages#E12",
        "inventory.read@inventory#E2",
        "akte.read@project#E4",
    ],
)
def test_the_hubs_own_source_citations_name_no_machine(citation: str) -> None:
    assert internal_names.hosts_in(f"Source: {citation} (read today)") == set()


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("ssh root@vault7 failed", "vault7"),
        ("docker.ps@vault7#E3", "vault7"),  # a server's citation still names the server
        ("write to admin@knowledge", "knowledge"),  # not a citation: a machine may be called so
    ],
)
def test_a_machine_written_with_an_at_sign_is_still_learned(text: str, name: str) -> None:
    assert name in internal_names.hosts_in(text)
