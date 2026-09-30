"""Build or refresh the similar-incidents index.

    python -m app.similarity index

Safe to re-run: unchanged tickets are skipped, removed tickets are dropped.
"""

import asyncio
import sys

from app.core.config import get_settings
from app.services.similar import build_similar_index


def main(argv: list[str]) -> int:
    if argv[:1] != ["index"]:
        print(__doc__)
        return 2
    report = asyncio.run(build_similar_index(get_settings()))
    if report is None:
        print("Indexing failed; see the log above.")
        return 1
    print(
        f"Indexed {report.indexed}, unchanged {report.unchanged}, "
        f"removed {report.removed}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
