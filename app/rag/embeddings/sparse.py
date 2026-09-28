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


def tokenize(text: str) -> list[str]:
    tokens = [token for token in TOKEN.findall(text.lower()) if token not in STOPWORDS]
    # Also index the parts of compound tokens: "err-503" matches "503" too.
    parts = [
        part
        for token in tokens
        if any(sep in token for sep in "._-")
        for part in re.split(r"[._-]", token)
        if part and part not in STOPWORDS
    ]
    return tokens + parts


def _index(token: str) -> int:
    return zlib.crc32(token.encode()) & 0x7FFFFFFF


def sparse_vector(text: str) -> models.SparseVector:
    counts = Counter(_index(token) for token in tokenize(text))
    indices = sorted(counts)
    values = [counts[i] * (K1 + 1) / (counts[i] + K1) for i in indices]
    return models.SparseVector(indices=indices, values=values)
