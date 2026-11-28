"""Keyword (lexical) vectors for the sparse half of hybrid search.

Dense BGE-M3 vectors capture meaning; these catch exact terms such as error
codes, hostnames and product names. Values are saturated term frequencies;
Qdrant applies inverse document frequency (``Modifier.IDF``), giving BM25-style
scoring without a separate model.
"""

import re
import zlib
from collections import Counter

from qdrant_client import models

TOKEN = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")

STOPWORDS = frozenset(
    "a an and are as at be by for from has have how if in into is it its of on or "
    "that the their then there these this to was were what when where which who "
    "why will with you your".split()
)

K1 = 1.2

# Domain synonyms and standard abbreviations mapping
SYNONYMS: dict[str, tuple[str, ...]] = {
    "fiber": ("optical", "uplink"),
    "optical": ("fiber", "uplink"),
    "cellular": ("lte", "mobile", "backup"),
    "mobile": ("lte", "cellular", "backup"),
    "wireless": ("wifi", "wlan"),
    "wifi": ("wireless", "wlan"),
    "fw": ("firewall",),
    "firewall": ("fw",),
    "auth": ("authentication",),
    "authentication": ("auth",),
    "down": ("outage", "failure", "offline"),
    "latency": ("slow", "delay", "lag"),
    "slow": ("latency", "delay"),
}


def expand_term_synonyms(term: str) -> list[str]:
    """Return mapped domain abbreviations and synonyms for a given term."""
    return list(SYNONYMS.get(term.lower(), ()))


def tokenize(text: str, expand: bool = False) -> list[str]:
    tokens = [token for token in TOKEN.findall(text.lower()) if token not in STOPWORDS]
    # Also index the parts of compound tokens: "err-503" matches "503" too.
    parts = [
        part
        for token in tokens
        if any(sep in token for sep in "._-")
        for part in re.split(r"[._-]", token)
        if part and part not in STOPWORDS
    ]
    all_tokens = tokens + parts
    if expand:
        expansions = [
            syn
            for t in all_tokens
            for syn in expand_term_synonyms(t)
            if syn not in STOPWORDS
        ]
        return all_tokens + expansions
    return all_tokens


def _index(token: str) -> int:
    return zlib.crc32(token.encode()) & 0x7FFFFFFF


def sparse_vector(text: str, is_query: bool = False) -> models.SparseVector:
    counts = Counter(_index(token) for token in tokenize(text, expand=is_query))
    indices = sorted(counts)
    values = [counts[i] * (K1 + 1) / (counts[i] + K1) for i in indices]
    return models.SparseVector(indices=indices, values=values)
