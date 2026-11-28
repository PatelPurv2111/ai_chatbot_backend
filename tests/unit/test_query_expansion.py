import json
from pathlib import Path

from app.rag.retrieval.expansion import DomainDictionary


def test_domain_dictionary_returns_synonyms() -> None:
    dd = DomainDictionary()
    assert "optical" in dd.get_synonyms("fiber")
    assert "lte" in dd.get_synonyms("cellular")
    assert "firewall" in dd.get_synonyms("fw")
    assert dd.get_synonyms("nonexistent_term") == []


def test_domain_dictionary_generates_alternate_queries() -> None:
    dd = DomainDictionary()
    alternates = dd.generate_alternate_queries("fiber uplink failure")
    assert len(alternates) >= 1
    # Check that fiber was substituted by optical
    assert any("optical" in alt for alt in alternates)


def test_domain_dictionary_loads_custom_json(tmp_path: Path) -> None:
    custom_dict = tmp_path / "custom.json"
    custom_dict.write_text(json.dumps({"sfp": ["transceiver", "optic"]}))

    dd = DomainDictionary(custom_dict)
    assert "transceiver" in dd.get_synonyms("sfp")
    # Base synonyms should still exist
    assert "optical" in dd.get_synonyms("fiber")
