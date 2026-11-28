"""Domain dictionary and query expansion for technical knowledge retrieval."""

import json
from pathlib import Path

# Built-in baseline terminology & abbreviations
DEFAULT_SYNONYMS: dict[str, list[str]] = {
    "fiber": ["optical", "uplink"],
    "optical": ["fiber", "uplink"],
    "cellular": ["lte", "mobile", "backup"],
    "mobile": ["lte", "cellular", "backup"],
    "wireless": ["wifi", "wlan", "access point"],
    "wifi": ["wireless", "wlan"],
    "wlan": ["wireless", "wifi"],
    "ap": ["access point", "wireless"],
    "fw": ["firewall"],
    "firewall": ["fw"],
    "auth": ["authentication", "login"],
    "authentication": ["auth", "login"],
    "down": ["outage", "failure", "offline"],
    "latency": ["slow", "delay", "lag"],
    "slow": ["latency", "delay"],
    "vpn": ["tunnel", "remote access"],
    "siem": ["soc", "security events", "alert"],
}


class DomainDictionary:
    """Manages business term expansions with optional runtime file overrides."""

    def __init__(self, dictionary_path: Path | None = None) -> None:
        self._synonyms: dict[str, list[str]] = dict(DEFAULT_SYNONYMS)
        if dictionary_path and dictionary_path.is_file():
            try:
                data = json.loads(dictionary_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for k, v in data.items():
                        if isinstance(v, list):
                            self._synonyms[k.lower()] = [str(item).lower() for item in v]
            except Exception:
                pass

    def get_synonyms(self, term: str) -> list[str]:
        return list(self._synonyms.get(term.lower(), []))

    def generate_alternate_queries(self, query: str) -> list[str]:
        """Generate alternate search query reformulations using mapped synonyms."""
        words = query.strip().split()
        if not words:
            return []

        alternates: list[str] = []
        # Attempt word-by-word substitution
        for idx, word in enumerate(words):
            clean_word = word.strip(".,;:?!'\"").lower()
            syns = self.get_synonyms(clean_word)
            for syn in syns[:2]:  # Top 2 synonyms
                new_words = list(words)
                new_words[idx] = syn
                alt_query = " ".join(new_words)
                if alt_query.lower() != query.lower() and alt_query not in alternates:
                    alternates.append(alt_query)

        return alternates[:3]  # Return up to 3 alternate queries
